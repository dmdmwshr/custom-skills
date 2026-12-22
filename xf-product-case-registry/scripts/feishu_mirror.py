"""Feishu -> local mirror of brigade-maintained fields, and the independent statistics recount (2026-11-12 mechanism).

Brigade-maintained fields (the yes/no labels, the enterprise record) have Feishu as their authority: every
save takes effect at once. This module copies them back to the business root so the local side always
has the current value, a daily snapshot and a list of what changed and who changed it. It never writes
to Feishu.

Three values are compared per cell:

- last synced   the value in the local mirror from the previous run;
- Feishu now    the value read in this run;
- assistant     the value this tool last wrote and saw confirmed (the write ledger).

A cell whose Feishu value differs from the mirror is a change. It is the assistant's own when Feishu
now equals the ledger value, otherwise somebody saved it in Feishu. Supervision facts go the other way
(local -> Feishu): a fact whose Feishu value no longer equals what the assistant last wrote is reported
as drift and left alone.

``recount`` recomputes the monthly figures from the detail tables and compares them with the formula
columns, so a broken formula or a missed row shows up the same night.

Layout under ``<业务根>/运行记录/飞书镜像``::

    当前镜像/<库>-<表>.json      current mirror (stable key -> field -> value)
    每日快照/<日期>/<库>-<表>.json one snapshot per Asia/Shanghai date (first read of the day is kept as -首次)
    每日快照/<日期>/<库>-<表>-写前-<运行键>.json / -写后-<运行键>.json  one immutable pair per execution (see ``mirror(tag=...)``)
    变更记录/<日期>.jsonl         appended changes

Standard library only.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

if __package__:
    from . import feishu_plans as plans
    from . import feishu_source_sync as sync
    from . import feishu_stats
    from . import field_policy
    from . import write_guard
else:
    import feishu_plans as plans
    import feishu_source_sync as sync
    import feishu_stats
    import field_policy
    import write_guard

MIRROR_DIR = "飞书镜像"
MIRROR_SCHEMA = "FeishuMirrorReportV1"
RECOUNT_SCHEMA = "FeishuStatRecountReportV1"
BRIGADE_CLASSES = frozenset({field_policy.CLASS_LABEL, field_policy.CLASS_BRIGADE, field_policy.CLASS_HUMAN})
MAIN = "案卷库"
SECTION_NAMES = {None: MAIN, "maintenanceBase": "维修库"}


def _atomic(path: Path, value: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    text = json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    write_guard.note_replace(path, text.encode("utf-8"))      # expected digest journaled before the replacement (crash read-back)
    with temp.open("wb") as stream:
        stream.write(text.encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)
    return sync.digest(text)


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _value(field_type: str, cell: Any) -> Any:
    """A cell as the plain comparable value kept in the mirror."""
    if field_type in sync.SCALAR_TYPES:
        return plans._plain(field_type, cell)
    return None if sync.cell_is_empty(cell) else cell


TAGS = {"day": "", "pre": "写前", "post": "写后"}


def _run_snapshot(root: Path, day: str, name: str, tag: str, run_key: str) -> Path:
    return root / "每日快照" / day / f"{name}-{TAGS[tag]}-{run_key}.json"


def _mirror_targets(day: str, tag: str, run_key: str) -> list[str]:
    """The shared baseline / change log and (pre / post) this execution's own snapshot files."""
    wanted = [write_guard.target_key("mirror", "baseline")]
    if tag != "day":
        wanted.append(write_guard.target_key("mirror", "run", day, tag, run_key))
    return wanted


def _mirror_writer(runtime: Path, day: str, tag: str, run_key: str, lane: str = "") -> dict[str, Any]:
    """Who writes the files of a mirror call. The legacy daily mirror (``day``) is manual maintenance. A pre/post snapshot belongs to one
    execution: when ``run_key`` is an execution of lane ``day`` the writer is that execution (current generation, and on the regular lane the
    trusted host - the same rules as ``nightly record-snapshot``); otherwise the lane's live execution (if any) refuses an anonymous writer."""
    if tag == "day":
        return {}
    who = write_guard.identity_for_run_key(runtime, lane or day, run_key)
    return {"identity": who} if who is not None else {"lanes": write_guard.lanes_of_day(runtime, lane or day)}


def mirror_table(**kwargs: Any) -> dict[str, Any]:
    """Guarded entry (CLI or direct call): the mirror files of this table change under the same-target guard (see ``_mirror_table``)."""
    runtime = Path(kwargs["root"]).parent
    tag, day, run_key = kwargs.get("tag", "day"), kwargs["day"], kwargs.get("run_key", "")
    with write_guard.guarded(runtime, _mirror_targets(day, tag, run_key), action=f"mirror.{tag}:{day}:{run_key or '-'}:{os.urandom(4).hex()}",
                             **_mirror_writer(runtime, day, tag, run_key, kwargs.get("lane", ""))):
        return _mirror_table(**kwargs)


def _mirror_table(*, base: str, table_name: str, table_id: str, fields: dict[str, dict[str, Any]], facts: dict[str, dict[str, Any]],
                 transport: Any, ledger: sync.Ledger | None, root: Path, label: str, day: str, observed_at: str,
                 tag: str = "day", run_key: str = "", contract_sha: str = "", lane: str = "") -> dict[str, Any]:
    """Mirror one table; returns its part of the report. Reads Feishu once; writes only under ``root``.

    ``tag`` ``pre`` / ``post`` write an independent snapshot for this execution (``run_key``) that is never overwritten: a
    second call for the same key reuses the file and reads nothing. ``post`` is compared with this execution's own ``pre``
    snapshot, never with the latest mirror or an earlier run's ``post``; ``pre`` and ``day`` are compared with the last
    confirmed mirror, so what happened in between (daytime assistant writes, people's saves) is attributed there.
    """
    key_field = sync.STABLE_KEYS[table_name]
    name = f"{label}-{table_name}"
    run_file = _run_snapshot(root, day, name, tag, run_key) if tag != "day" else None
    if run_file is not None and run_file.is_file():
        kept = _load(run_file)
        checks = kept.get("checks")      # 第一次读取时的检查结果随快照冻结；复用不重读，也不洗掉当时的问题
        return {"table": name, "rows": len(kept["rows"]), "fields": len(kept["fields"]), "firstMirror": False,
                "changes": (checks or {}).get("changes", 0), "changesByUser": (checks or {}).get("changesByUser", 0),
                "changeSample": (checks or {}).get("changeSample", []), "factDrift": (checks or {}).get("factDrift", []),
                "problems": (checks or {}).get("problems") if checks else [{"problem": "快照没有保存当时的检查结果，不能当作已确认读回"}],
                "confirmed": bool((checks or {}).get("confirmed", False)), "reused": True, "tag": tag, "runKey": run_key,
                "snapshotFile": str(run_file), "snapshotSha256": sync.digest(run_file.read_text(encoding="utf-8"))}
    rows = transport.list_rows(base, table_id, [key_field, *fields, *facts])
    current: dict[str, dict[str, Any]] = {}
    record_of: dict[str, str] = {}
    problems: list[dict[str, Any]] = []
    for record_id, row in sorted(rows.items()):
        key = row.get(key_field)
        if not isinstance(key, str) or not key:
            problems.append({"recordId": record_id, "problem": "没有稳定键，不入镜像"})
            continue
        if key in current:
            problems.append({"recordId": record_id, "stableKey": key, "problem": "稳定键重复，只保留先读到的一条"})
            continue
        current[key] = {meta["name"]: _value(meta["type"], row.get(fid)) for fid, meta in fields.items()}
        record_of[key] = record_id
    mirror_path = root / "当前镜像" / f"{name}.json"
    previous = _load(mirror_path)
    if tag == "post":
        baseline = _load(_run_snapshot(root, day, name, "pre", run_key))
        sync._require(baseline is not None, f"{name}：没有本次执行（运行键 {run_key}）的写前快照，写后不能以其他快照作基线")
        sync._require((baseline.get("checks") or {}).get("confirmed", True), f"{name}：本次执行的写前快照有读不清的行，不是已确认读回，不能作写后基线")
        previous = baseline
    changes: list[dict[str, Any]] = []
    if previous is not None:
        old_rows = previous["rows"]
        for key in sorted(set(old_rows) | set(current)):
            if key not in current:
                changes.append({"table": name, "stableKey": key, "change": "record-removed", "previous": old_rows[key]})
                continue
            if key not in old_rows:
                changes.append({"table": name, "stableKey": key, "change": "record-added", "current": current[key]})
                continue
            for fid, meta in fields.items():
                before, after = old_rows[key].get(meta["name"]), current[key][meta["name"]]
                if before == after:
                    continue
                by = "feishu-user"
                if ledger is not None:
                    wrote = plans.last_assistant_value(ledger, sync.Ledger.target_key(base, table_id, record_of[key]), fid)
                    if wrote is not plans._NEVER and _value(meta["type"], wrote) == after:
                        by = "assistant"
                changes.append({"table": name, "stableKey": key, "change": "value", "field": meta["name"], "previous": before, "current": after, "by": by})
    drift: list[dict[str, Any]] = []
    if ledger is not None and facts:
        for key, record_id in sorted(record_of.items()):
            target = sync.Ledger.target_key(base, table_id, record_id)
            if not ledger.events(target):
                continue
            for fid, meta in facts.items():
                wrote = plans.last_assistant_value(ledger, target, fid)
                if wrote is plans._NEVER:
                    continue
                now_value = _value(meta["type"], rows[record_id].get(fid))
                if now_value != _value(meta["type"], wrote):
                    drift.append({"table": name, "stableKey": key, "field": meta["name"], "assistantLastWrote": wrote, "feishuNow": now_value})
    snapshot = {"table": name, "tableId": table_id, "readAt": observed_at, "fields": [m["name"] for m in fields.values()], "rows": current}
    if run_file is not None:
        snapshot["contractSha256"] = contract_sha      # 写前快照的合同身份：写入前检查据此确认快照与当前合同同一份
    if run_file is not None:
        snapshot["checks"] = {"changes": len(changes), "changesByUser": sum(1 for c in changes if c.get("by") == "feishu-user"),
                              "changeSample": changes[:20], "factDrift": drift, "problems": problems, "confirmed": not problems}
    day_dir = root / "每日快照" / day
    first = day_dir / f"{name}-首次.json"
    if run_file is None and not first.is_file():
        _atomic(first, snapshot)
    if run_file is not None:
        snapshot_sha = _atomic(run_file, snapshot)
    else:
        snapshot_sha = _atomic(day_dir / f"{name}.json", snapshot)
    if not problems:      # 有读不清的行（无稳定键、键重复）时这次读取不是已确认的读回，不作为之后的比较基线
        _atomic(mirror_path, snapshot)
    if changes:
        log = root / "变更记录" / f"{day}.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        block = "".join(json.dumps({"at": observed_at, **change}, ensure_ascii=False, sort_keys=True) + "\n" for change in changes).encode("utf-8")
        write_guard.note_append(log, block)
        with log.open("ab") as stream:
            stream.write(block)
            stream.flush()
            os.fsync(stream.fileno())
    return {"table": name, "rows": len(current), "fields": len(fields), "firstMirror": previous is None, "changes": len(changes),
            "changesByUser": sum(1 for c in changes if c.get("by") == "feishu-user"), "changeSample": changes[:20],
            "factDrift": drift, "problems": problems, "confirmed": not problems, "snapshotSha256": snapshot_sha, "tag": tag, "runKey": run_key,
            "snapshotFile": str(run_file) if run_file is not None else str(day_dir / f"{name}.json")}


def _mirror_plan(contract_path: Path, contract_sha: str, sections: list[str | None], targets: dict[str | None, dict[str, str]]):
    """The tables a mirror covers, in order: (section, table name, table id, brigade fields, supervision facts, base token)."""
    for section in sections:
        contract = sync.load_contract(contract_path, contract_sha, section)
        target = targets[section]
        sync._require(target.get("baseToken") == contract["baseId"], "目标 Base 与合同不一致")
        index = sync.field_index(contract)
        for table_name, table in contract["tables"].items():
            if table_name not in sync.STABLE_KEYS:
                continue
            table_id = table["tableId"]
            fields = {fid: meta for fid, meta in index[table_id].items() if meta["class"] in BRIGADE_CLASSES and meta["type"] not in sync.DERIVED_TYPES}
            facts = {fid: meta for fid, meta in index[table_id].items()
                     if meta["class"] == sync.WHITELIST and meta["type"] in sync.SCALAR_TYPES and fid != sync.STABLE_KEYS[table_name]}
            if fields:
                yield section, table_name, table_id, fields, facts, target["baseToken"]


def expected_tables(contract_path: Path, contract_sha: str, sections: list[str | None], targets: dict[str | None, dict[str, str]]) -> list[str]:
    """Snapshot names (``<库>-<表>``) a complete write-before snapshot of this contract must have."""
    return [f"{SECTION_NAMES.get(section, section or MAIN)}-{name}" for section, name, *_ in _mirror_plan(contract_path, contract_sha, sections, targets)]


def pre_files(business_root: Path, day: str, run_key: str, names: list[str]) -> dict[str, bool]:
    root = Path(business_root) / "运行记录" / MIRROR_DIR
    return {name: _run_snapshot(root, day, name, "pre", run_key).is_file() for name in names}


def pre_gate(*, contract_path: Path, contract_sha: str, sections: list[str | None], targets: dict[str | None, dict[str, str]],
             business_root: Path, day: str, run_key: str, registered: dict[str, Any] | None) -> dict[str, Any]:
    """Read-only check before any cloud change: this execution has a COMPLETE, confirmed write-before snapshot of the current contract.

    Every expected table has its own file for ``run_key`` (confirmed read, same contract sha), and the run record's mirror registry
    lists exactly those files with their digests. Nothing is read from or written to Feishu."""
    sync._require(bool(re.fullmatch(r"[0-9A-Za-z._-]{3,60}", run_key or "")), "写前快照检查需要本次执行的运行键")
    names = expected_tables(contract_path, contract_sha, sections, targets)
    root = Path(business_root) / "运行记录" / MIRROR_DIR
    reasons: list[str] = []
    missing: list[str] = []
    entry = (registered or {}).get("tables") or {}
    if not registered:
        reasons.append("运行记录里没有本次执行的写前快照登记")
    elif registered.get("contractSha256") != contract_sha:
        reasons.append("登记的合同身份与当前合同不同或缺失")
    for name in names:
        path = _run_snapshot(root, day, name, "pre", run_key)
        snapshot = _load(path) if path.is_file() else None
        if snapshot is None:
            missing.append(name)
            continue
        if not (snapshot.get("checks") or {}).get("confirmed", False):
            reasons.append(f"{name}：写前快照不是已确认读回")
        if snapshot.get("contractSha256") != contract_sha:
            reasons.append(f"{name}：写前快照的合同身份与当前合同不同或缺失")
        listed = entry.get(name)
        if registered and (not listed or listed.get("sha256") != sync.digest(path.read_text(encoding="utf-8"))):
            reasons.append(f"{name}：登记的摘要与快照文件不符或没有登记")
    if missing:
        reasons.append("缺少写前快照的表：" + "、".join(missing))
    return {"schema": "FeishuPreSnapshotGateV1", "day": day, "runKey": run_key, "expected": names, "missing": missing, "reasons": reasons,
            "status": "OK" if not reasons else "INCOMPLETE", "externalCalls": "none"}


def mirror(*, contract_path: Path, contract_sha: str, sections: list[str | None], targets: dict[str | None, dict[str, str]], transport: Any,
           business_root: Path, ledger_dir: Path | None, day: str, isolated_test_ledger: bool = False,
           tag: str = "day", run_key: str = "", lane: str = "") -> dict[str, Any]:
    """Mirror every table that has a stable key and brigade-maintained fields, in each listed contract section.

    ``tag`` is ``day`` (the legacy daily snapshot), ``pre`` or ``post`` (one immutable snapshot per execution, ``run_key`` required).
    A ``pre`` run that was cut short is simply finished by calling it again before any write: tables already kept are reused untouched
    and only the missing ones are read."""
    sync._require(tag in TAGS, "tag 必须是 day/pre/post")
    sync._require(tag == "day" or bool(re.fullmatch(r"[0-9A-Za-z._-]{3,60}", run_key or "")), "写前/写后快照需要运行键（3–60 位字母数字或 ._-）")
    ledger = None
    if ledger_dir is not None:
        ledger = sync.Ledger(ledger_dir, isolated_test=isolated_test_ledger)
        ledger.validate_root()
    root = Path(business_root) / "运行记录" / MIRROR_DIR
    observed_at = sync.now()
    tables: list[dict[str, Any]] = []
    # the shared baseline / change log and (pre / post) this execution's own snapshot files: one holder at a time, until read back and committed
    with write_guard.guarded(Path(business_root) / "运行记录", _mirror_targets(day, tag, run_key), action=f"mirror.{tag}:{day}:{run_key or '-'}:{os.urandom(4).hex()}",
                             **_mirror_writer(Path(business_root) / "运行记录", day, tag, run_key, lane)):
        for section, table_name, table_id, fields, facts, base in _mirror_plan(contract_path, contract_sha, sections, targets):
            tables.append(mirror_table(base=base, table_name=table_name, table_id=table_id, fields=fields, facts=facts,
                                       transport=transport, ledger=ledger, root=root, label=SECTION_NAMES.get(section, section or MAIN),
                                       day=day, observed_at=observed_at, tag=tag, run_key=run_key, contract_sha=contract_sha, lane=lane))
    quiet = not any(t["changes"] or t["factDrift"] or t["problems"] for t in tables)
    return {"schema": MIRROR_SCHEMA, "day": day, "tag": tag, "runKey": run_key, "readAt": observed_at, "externalCalls": "read-only",
            "mirrorRoot": str(root), "reusedAll": bool(tables) and all(t.get("reused") for t in tables), "tables": tables, "quiet": quiet, "status": "OK" if not any(t["factDrift"] or t["problems"] for t in tables) else "ATTENTION"}


# ---------------------------------------------------------------------------------------------
# Independent recount of the monthly statistics
# ---------------------------------------------------------------------------------------------

UNKNOWN_BRIGADE = "待核实"
RECOUNT_COLUMNS = ("R02_初查次数", "R02_复查次数", "R02_初查合格", "R02_初查不合格", "R02_初查案卷数", "R02_初查产品项数",
                   "R02_初查产品数量缺项数", "R02_初查产品数量缺数值项数", "R02_初查现场检查数量有单位项数",
                   "R02_初查现场检查数量缺单位项数", "R02_产品归属缺项案卷数")
# A quantity is a physical amount only together with its unit. Numbers are summed per (meaning, unit); a number
# whose record gives no unit is counted as an item with a missing unit and never enters any sum.
SITE_QUANTITY = "现场检查数量"
QUANTITY_TEXT_COLUMN = "R02_初查现场检查数量（分单位）"
QUANTITY_UNITS = ("具", "只", "个", "套", "台", "樘", "盏", "盘", "根", "米")   # 飞书公式逐一列出的单位；其余单位只报项数
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _plain(number: float) -> str:
    return str(int(number)) if float(number).is_integer() else repr(round(float(number), 6))


def quantity_text(sums: dict[str, float], items: dict[str, int], without_unit: int) -> str:
    """The wording the 月度 formula column shows: per-unit sums only; no unit basis is said so, never a total or 0."""
    with_unit = sum(items.values())
    if not with_unit:
        return f"尚无可分单位汇总：{without_unit}项有数值但未载明单位" if without_unit else "无数量记录"
    parts = [f"{_plain(sums[unit])}{unit}" for unit in QUANTITY_UNITS if sums.get(unit, 0) > 0]
    other = sum(count for unit, count in items.items() if unit not in QUANTITY_UNITS)
    if other:
        parts.append(f"其他单位{other}项见产品明细")
    if without_unit:
        parts.append(f"另{without_unit}项未载明单位未计入")
    return "".join(part + "；" for part in parts)


def _same_text(left: Any, right: str) -> bool:
    left = "" if left is None else str(left)
    numbers = lambda text: [float(n) for n in _NUMBER.findall(text)]   # noqa: E731  飞书与本地的小数写法可能不同
    return _NUMBER.sub("#", left) == _NUMBER.sub("#", right) and all(abs(a - b) < 1e-6 for a, b in zip(numbers(left), numbers(right)))


def _one(cell: Any) -> Any:
    if isinstance(cell, list):
        return None if not cell else (cell[0] if len(cell) == 1 else "|".join(str(c) for c in cell))
    return cell


def _by_name(index: dict[str, dict[str, Any]], names: list[str], table: str) -> dict[str, str]:
    found = {meta["name"]: fid for fid, meta in index.items()}
    missing = [n for n in names if n not in found]
    sync._require(not missing, f"合同里 {table} 缺少字段：{'、'.join(missing)}")
    return {n: found[n] for n in names}


def recount(*, contract_path: Path, contract_sha: str, target: dict[str, str], transport: Any) -> dict[str, Any]:
    """Recompute the monthly figures from 检查明细/产品明细/案卷主表 and compare with the 月度工作统计 formula columns."""
    contract = sync.load_contract(contract_path, contract_sha)
    sync._require(target.get("baseToken") == contract["baseId"], "目标 Base 与合同不一致")
    index = sync.field_index(contract)
    monthly = next((name for name in ("月度工作统计", "月度") if name in contract["tables"]), None)   # 合同里的表名历来写“月度”
    sync._require(monthly is not None, "合同里没有月度统计表")
    ids = {name: contract["tables"][name]["tableId"] for name in ("案卷主表", "检查明细", "产品明细")}
    ids["月度工作统计"] = contract["tables"][monthly]["tableId"]
    base = target["baseToken"]
    cf = _by_name(index[ids["检查明细"]], ["检查键", "通报月份", "所属大队(案卷)", "阶段", "检查结果"], "检查明细")
    pf = _by_name(index[ids["产品明细"]], ["产品键", "数量数值", "数量单位", "数量含义", "是否维修后", "本产品涉及网售"], "产品明细")
    mf = _by_name(index[ids["案卷主表"]], ["项目编号", "是否网售", "是否维修后灭火器"], "案卷主表")
    month_index = {meta["name"]: fid for fid, meta in index[ids["月度工作统计"]].items()}
    sync._require("月份" in month_index and "大队" in month_index, "合同里 月度工作统计 缺少 月份/大队")
    columns = [c for c in RECOUNT_COLUMNS if c in month_index]
    text_columns = [c for c in (QUANTITY_TEXT_COLUMN,) if c in month_index]
    checks = transport.list_rows(base, ids["检查明细"], list(cf.values()))
    products = transport.list_rows(base, ids["产品明细"], list(pf.values()))
    cases = transport.list_rows(base, ids["案卷主表"], list(mf.values()))
    months = transport.list_rows(base, ids["月度工作统计"], [month_index["月份"], month_index["大队"], *[month_index[c] for c in columns + text_columns]])

    info: dict[str, tuple[Any, Any, Any]] = {}
    counts: dict[str, Counter] = {c: Counter() for c in RECOUNT_COLUMNS}
    case_sets: dict[tuple[Any, Any], set[str]] = defaultdict(set)
    for row in checks.values():
        key = row.get(cf["检查键"])
        if not isinstance(key, str) or not key:
            continue
        month, brigade, stage = _one(row.get(cf["通报月份"])), _one(row.get(cf["所属大队(案卷)"])) or UNKNOWN_BRIGADE, _one(row.get(cf["阶段"]))
        info[key] = (month, brigade, stage)
        bucket, result = (month, brigade), _one(row.get(cf["检查结果"]))
        if stage == "初查":
            counts["R02_初查次数"][bucket] += 1
            case_sets[bucket].add(key[:18])
            if result in ("合格", "不合格"):
                counts["R02_初查" + result][bucket] += 1
        elif stage == "复查":
            counts["R02_复查次数"][bucket] += 1
    quantity: dict[str, Counter] = defaultdict(Counter)
    unitless: dict[str, Counter] = defaultdict(Counter)
    site_sums: dict[tuple[Any, Any], Counter] = defaultdict(Counter)
    site_items: dict[tuple[Any, Any], Counter] = defaultdict(Counter)
    located: dict[str, set[str]] = {"网售": set(), "维修后": set()}
    for row in products.values():
        product_key = row.get(pf["产品键"])
        if not isinstance(product_key, str) or "|" not in product_key:
            continue
        check_key = product_key.rsplit("|", 1)[0]
        if _one(row.get(pf["本产品涉及网售"])) == "是":
            located["网售"].add(check_key[:18])
        if _one(row.get(pf["是否维修后"])) == "是":
            located["维修后"].add(check_key[:18])
        if check_key not in info or info[check_key][2] != "初查":
            continue
        bucket = info[check_key][:2]
        counts["R02_初查产品项数"][bucket] += 1
        number, unit, meaning = row.get(pf["数量数值"]), _one(row.get(pf["数量单位"])), _one(row.get(pf["数量含义"]))
        if number is None or not unit or not meaning:
            counts["R02_初查产品数量缺项数"][bucket] += 1   # a missing quantity is a gap, never counted as 1
        if number is None:
            counts["R02_初查产品数量缺数值项数"][bucket] += 1
        elif meaning:
            if unit:
                quantity[f"{bucket[0]}|{bucket[1]}"][f"{meaning}/{unit}"] += number   # 同一含义、同一单位才相加
            else:
                unitless[f"{bucket[0]}|{bucket[1]}"][meaning] += 1                   # 原文没写单位：只记项数，数值不进任何合计
            if meaning == SITE_QUANTITY:
                counts["R02_初查现场检查数量有单位项数" if unit else "R02_初查现场检查数量缺单位项数"][bucket] += 1
                if unit:
                    site_sums[bucket][unit] += number
                    site_items[bucket][unit] += 1
    unlocated: set[str] = set()
    for row in cases.values():
        project = row.get(mf["项目编号"])
        if not isinstance(project, str):
            continue
        if (_one(row.get(mf["是否网售"])) == "是" and project not in located["网售"]) or \
           (_one(row.get(mf["是否维修后灭火器"])) == "是" and project not in located["维修后"]):
            unlocated.add(project)
    for bucket, projects in case_sets.items():
        counts["R02_初查案卷数"][bucket] = len(projects)
        counts["R02_产品归属缺项案卷数"][bucket] = len(projects & unlocated)

    diffs: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any]] = set()
    for record_id, row in sorted(months.items()):
        bucket = (row.get(month_index["月份"]), _one(row.get(month_index["大队"])))
        seen.add(bucket)
        for column in columns:
            cloud = row.get(month_index[column])
            try:
                cloud_number = float(cloud or 0)
            except (TypeError, ValueError):
                diffs.append({"month": bucket[0], "brigade": bucket[1], "column": column, "feishu": cloud, "problem": "不是数字"})
                continue
            if cloud_number != float(counts[column].get(bucket, 0)):
                diffs.append({"month": bucket[0], "brigade": bucket[1], "column": column, "feishu": cloud_number, "independent": counts[column].get(bucket, 0)})
        for column in text_columns:
            cloud, expected = _one(row.get(month_index[column])), quantity_text(
                site_sums[bucket], site_items[bucket], counts["R02_初查现场检查数量缺单位项数"].get(bucket, 0))
            if not _same_text(cloud, expected):
                diffs.append({"month": bucket[0], "brigade": bucket[1], "column": column, "feishu": cloud, "independent": expected})
    uncovered = sorted(f"{m}|{b}" for (m, b) in set(case_sets) - seen)
    fifteen = None
    if feishu_stats.available(contract):
        fifteen = feishu_stats.recount_periods(contract=contract, base=base, transport=transport)
        diffs.extend({"scope": "fifteen", **item} for item in fifteen["diffs"])
        diffs.extend({"scope": "administrative", **item} for item in fifteen["administrativeDiffs"])
        diffs.extend({"scope": "relation", **item} for item in fifteen["relations"])   # 指标间关系与名录有效期重叠/缺人员ID：违反即对账失败(退出 4)，不只是列表
    totals = {column: sum(counts[column].values()) for column in RECOUNT_COLUMNS}
    by_unit: Counter = Counter()
    for values in quantity.values():
        by_unit.update(values)
    without_unit = sum(sum(values.values()) for values in unitless.values())
    physical = {"status": "BY_UNIT" if by_unit else ("NO_UNIT_BASIS" if without_unit else "NO_QUANTITY"), "byMeaningAndUnit": dict(sorted(by_unit.items())),
                "itemsWithoutUnit": without_unit,
                "note": "只对同一含义且同一单位的数值求和；未载明单位的项只计项数，其数值不构成实物数量，也不代表没有实物"}
    return {"schema": RECOUNT_SCHEMA, "readAt": sync.now(), "externalCalls": "read-only",
            "rows": {"案卷主表": len(cases), "检查明细": len(checks), "产品明细": len(products), "月度工作统计": len(months)},
            "comparedColumns": columns + text_columns,
            "notInFeishu": [c for c in (*RECOUNT_COLUMNS, QUANTITY_TEXT_COLUMN) if c not in month_index], "totals": totals,
            "physicalQuantity": physical, "quantityByUnit": {k: dict(v) for k, v in sorted(quantity.items())},
            "quantityWithoutUnit": {k: dict(v) for k, v in sorted(unitless.items())}, "productAttributionGaps": sorted(unlocated),
            "productAttributionPending": {"cases": sorted(unlocated), "count": len(unlocated),
                                          "meaning": "案卷标签为“是”但没有任何产品行为“是”：产品层待确认，单独一轴；不是运行未知，也不因标签归属而视为已解释"},
            "bucketsWithoutMonthlyRow": uncovered, "fifteen": fifteen, "diffs": diffs, "status": "OK" if not diffs else "DIFF"}
