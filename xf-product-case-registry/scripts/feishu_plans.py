"""Planners for the two non-source write bases (2026-11-12 mechanism): label default and user-delegated entry.

Both only read the cloud and emit ordinary V2 specs; the write itself stays with ``feishu-source-sync``
(formal ledger, old-value guard, intent before write, read-back). Field ownership is decided by
``field_policy`` from the contract class, so nothing here can reach a supervision fact.

- ``build_label_initial_specs``: every ``business-label`` cell that is empty or still holds the retired
  placeholder "待核实" becomes "否"; explicit 是/否 is left alone. The previous values are saved first.
- ``build_delegated_specs``: values the user asked the assistant to record (enterprise list, online-sale
  list, a one-off migration). Records are matched by stable key; a current value that differs from what the
  plan expected is reported as a conflict and not written.

Standard library only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

if __package__:
    from . import feishu_source_sync as sync
    from . import field_policy
else:
    import feishu_source_sync as sync
    import field_policy

DELEGATED_PLAN_SCHEMA = "FeishuDelegatedPlanV1"
LABEL_REPORT_SCHEMA = "FeishuLabelInitialBuildReportV1"
DELEGATED_REPORT_SCHEMA = "FeishuDelegatedBuildReportV1"


def _contract(contract_path: Path, contract_sha: str, section: str | None, target: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    contract = sync.load_contract(contract_path, contract_sha, section)
    sync._require(target.get("baseToken") == contract["baseId"], "目标 Base 与合同不一致")
    return contract, sync.field_index(contract)


def _ledger(ledger_dir: Path | None, isolated: bool) -> sync.Ledger:
    sync._require(ledger_dir is not None, "生成说明必须沿唯一正式账(--ledger-dir)：缺账会跳过历史封锁，拒绝")
    ledger = sync.Ledger(ledger_dir, isolated_test=isolated)
    ledger.validate_root()
    return ledger


def _emit(*, prefix: str, table_id: str, updates: list[dict[str, Any]], batch_size: int, target: dict[str, str], contract_path: Path,
          contract_sha: str, section: str | None, out_dir: Path, log_root: Path, kind: str, table_name: str) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    specs = []
    for number, start in enumerate(range(0, len(updates), batch_size), start=1):
        chunk = updates[start:start + batch_size]
        name = f"{prefix}-{table_id}-{number:03d}"
        contract_ref: dict[str, Any] = {"path": str(contract_path), "sha256": contract_sha}
        if section:
            contract_ref["section"] = section
        spec = {"mode": "execute", "target": dict(target), "limits": {"maxRecords": batch_size}, "logDir": str(log_root / name),
                "schemaVersion": sync.SPEC_SCHEMA, "contract": contract_ref,
                "allowlist": {table_id: {"records": [c["recordId"] for c in chunk], "fields": sorted({f for c in chunk for f in c["fields"]})}},
                "updates": chunk}
        path = out_dir / f"{name}.json"
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        specs.append({"name": name, "path": str(path), "sha256": sync.file_sha(path), "records": len(chunk), "kind": kind, "table": table_name})
    return specs


def write_protection(ledger: sync.Ledger, base: str, table_id: str, record_id: str, stable_key: str) -> str | None:
    """Why the write gate would refuse this target, or None. Same three protections ``feishu-source-sync`` applies
    before any external call, checked at planning time so one protected record does not stop its whole batch."""
    record_key, create_key = sync.Ledger.target_key(base, table_id, record_id), sync.Ledger.target_key(base, table_id, "create:" + stable_key)
    if any(isinstance(e, dict) and e.get("event") == "human_release" and not e.get("userAcceptance") for key in (record_key, create_key) for e in ledger.events(key)):
        return "历史 human_release 未获用户风险接受，保护继续，不写"          # r8: named first - a release nobody accepted is also what leaves an orphan event BLOCKED
    if ledger.state(record_key)["state"] == "BLOCKED":
        return "该目标账本仍未决(BLOCKED)，先对账"
    if ledger.state(create_key)["state"] == "BLOCKED":
        return "同案稳定键的创建仍未决(BLOCKED)，先对账"
    return None


def _plain(field_type: str, cell: Any) -> Any:
    """The stored cell as the plain value a spec carries (select -> its single option)."""
    if sync.cell_is_empty(cell):
        return None
    try:
        value = sync.norm_cell(field_type, cell)
    except sync.Ambiguous:
        return cell
    if field_type == "datetime":
        return value.strftime("%Y-%m-%d %H:%M") if (value.hour or value.minute) else value.strftime("%Y-%m-%d")
    if field_type == "number" and float(value).is_integer():
        return int(value)
    return value


def build_label_initial_specs(*, contract_path: Path, contract_sha: str, table_name: str, target: dict[str, str], transport: Any,
                              out_dir: Path, log_root: Path, ledger_dir: Path | None, source_ref: str, section: str | None = None,
                              batch_size: int = sync.HARD_CAP_RECORDS, only_keys: frozenset[str] | None = None,
                              isolated_test_ledger: bool = False, fresh_fields: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Specs that set every unidentified label of one table to the rule default "否".

    ``fresh_fields`` names labels created in this very change whose cells are still all empty: nobody could have answered
    them, so their revision history is not read (one service call per record). A fresh field that already holds any value
    in any row is refused: it is then not fresh and the normal history check applies."""
    sync._require(1 <= batch_size <= sync.HARD_CAP_RECORDS, f"batch_size 必须是 1..{sync.HARD_CAP_RECORDS}")
    sync._require(bool(source_ref.strip()), "需要 source_ref（规则依据）")
    contract, index = _contract(contract_path, contract_sha, section, target)
    sync._require(table_name in contract["tables"] and table_name in sync.STABLE_KEYS, f"表不在合同或没有稳定键：{table_name}")
    table_id = contract["tables"][table_name]["tableId"]
    key_field = sync.STABLE_KEYS[table_name]
    labels = {fid: meta for fid, meta in index[table_id].items() if meta["class"] == field_policy.CLASS_LABEL}
    sync._require(bool(labels), f"合同里该表没有 {field_policy.CLASS_LABEL} 字段：{table_name}")
    for meta in labels.values():
        sync._require(meta["type"] == "select" and field_policy.LABEL_DEFAULT in (meta["options"] or []), f"标签字段必须是含“否”的单选：{meta['name']}")
    ledger = _ledger(ledger_dir, isolated_test_ledger)
    rows = transport.list_rows(target["baseToken"], table_id, [key_field, *labels])
    fresh_ids = {fid for fid, meta in labels.items() if meta["name"] in fresh_fields}
    sync._require({meta["name"] for fid, meta in labels.items() if fid in fresh_ids} == set(fresh_fields), "fresh_fields 里有不是该表标签字段的名称")
    for fid in fresh_ids:
        used = sorted(rid for rid, row in rows.items() if _plain("select", row.get(fid)) is not None)
        sync._require(not used, f"{labels[fid]['name']} 已有值（{len(used)} 行），不是全新空字段，不能跳过修订历史检查")
    observed_at = sync.now()
    updates: list[dict[str, Any]] = []
    previous: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    counts = {"rows": len(rows), "explicit": 0, "empty": 0, "placeholder": 0, "protected": 0, "freshSkippedHistory": 0}
    operators = _assistant_operators(contract)
    for record_id, row in sorted(rows.items()):
        key = row.get(key_field)
        if not isinstance(key, str) or not key or (only_keys is not None and key not in only_keys):
            if not isinstance(key, str) or not key:
                held.append({"recordId": record_id, "problem": "没有稳定键，不写"})
            continue
        fields: dict[str, Any] = {}
        for fid, meta in labels.items():
            old = _plain("select", row.get(fid))
            if old in field_policy.LABEL_VALUES:
                counts["explicit"] += 1
                continue
            if old not in field_policy.LABEL_REPLACEABLE:
                held.append({"recordId": record_id, "stableKey": key, "field": meta["name"], "current": old, "problem": "不是空白/待核实/是/否，保留原值"})
                continue
            if fid in fresh_ids:
                state, why = HISTORY_TOOL, ""
                counts["freshSkippedHistory"] += 1
            else:
                state, why = person_history(transport, ledger, target["baseToken"], table_id, record_id, key, fid, operators)
            if state != HISTORY_TOOL:
                counts["protected"] += 1
                held.append({"recordId": record_id, "stableKey": key, "field": meta["name"], "current": old, "history": state,
                             "problem": ("有人填过又改回，按人工值保留：" if state == HISTORY_PERSON else "不确定，先保留：") + why})
                continue
            counts["empty" if old is None else "placeholder"] += 1
            previous.append({"recordId": record_id, "stableKey": key, "fieldId": fid, "field": meta["name"], "old": old})
            fields[fid] = {"new": field_policy.LABEL_DEFAULT, "expectedOld": old,
                           "basis": {"kind": field_policy.BASIS_LABEL_INITIAL, "sourceRef": source_ref, "observedAt": observed_at}}
        if not fields:
            continue
        protected = write_protection(ledger, target["baseToken"], table_id, record_id, key)
        if protected:
            held.append({"recordId": record_id, "stableKey": key, "problem": protected})
            continue
        updates.append({"tableId": table_id, "recordId": record_id, "stableKey": {"fieldId": key_field, "value": key}, "fields": fields})
    out_dir.mkdir(parents=True, exist_ok=True)
    previous_path = out_dir / "previous-values.json"
    previous_path.write_text(json.dumps({"table": table_name, "tableId": table_id, "readAt": observed_at, "values": previous},
                                        ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    specs = _emit(prefix="li", table_id=table_id, updates=updates, batch_size=batch_size, target=target, contract_path=contract_path,
                  contract_sha=contract_sha, section=section, out_dir=out_dir, log_root=log_root, kind="label-initial", table_name=table_name)
    report = {"schema": LABEL_REPORT_SCHEMA, "builtAt": observed_at, "externalCalls": "read-only fresh read", "target": dict(target),
              "table": table_name, "labels": sorted(m["name"] for m in labels.values()),
              "counts": {**counts, "recordsToWrite": len(updates), "held": len(held)},
              "previousValues": {"path": str(previous_path), "sha256": sync.file_sha(previous_path)},
              "specs": specs, "held": held, "status": "OK" if not held else "PARTIAL"}
    (out_dir / "build-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return report


def build_delegated_specs(*, plan_path: Path, plan_sha: str, contract_path: Path, contract_sha: str, target: dict[str, str], transport: Any,
                          out_dir: Path, log_root: Path, ledger_dir: Path | None, batch_size: int = sync.HARD_CAP_RECORDS,
                          isolated_test_ledger: bool = False, authorization_path: Path | None = None,
                          authorization_sha: str | None = None) -> dict[str, Any]:
    """Specs for values the user asked to have recorded.

    Plan (``FeishuDelegatedPlanV1``): ``{authorizedBy:"user", userQuote, sourceRef, section?, table,
    entries:[{stableKey, recordId?, fields:{fieldId|name: {new, expectedOld?}}}]}``. Without ``expectedOld``
    the value read now is the guard between this build and the write; with it, a different current value
    is a conflict that is reported and left untouched. A ``business-label`` cell that already holds an explicit answer is
    changed only when the ledger shows the assistant wrote it last and the revision history has no person's save.
    A ``UserLabelAuthorizationV1`` file (digest fixed by the caller) lifts that protection for exactly the targets it
    lists (项目编号, recordId, 字段, expectedOld, new all equal to what is read now); the file records the user's answer
    relayed by the root, it is not machine proof of a person. Ledger UNKNOWN targets stay blocked either way.
    """
    sync._require(1 <= batch_size <= sync.HARD_CAP_RECORDS, f"batch_size 必须是 1..{sync.HARD_CAP_RECORDS}")
    sync._require(sync.file_sha(plan_path) == plan_sha, "代录计划摘要与固定值不一致")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    sync._require(isinstance(plan, dict) and plan.get("schemaVersion") == DELEGATED_PLAN_SCHEMA, "代录计划版本不支持")
    sync._require(plan.get("authorizedBy") == "user" and sync._text(plan.get("userQuote")) and sync._text(plan.get("sourceRef")),
                  "代录计划需要 authorizedBy=user、用户原话 userQuote 与 sourceRef")
    entries = plan.get("entries")
    sync._require(isinstance(entries, list) and entries, "代录计划没有条目")
    section = plan.get("section") or None
    table_name = sync._text(plan.get("table"))
    contract, index = _contract(contract_path, contract_sha, section, target)
    sync._require(table_name in contract["tables"] and table_name in sync.STABLE_KEYS, f"表不在合同或没有稳定键：{table_name}")
    table_id = contract["tables"][table_name]["tableId"]
    key_field = sync.STABLE_KEYS[table_name]
    by_name = {meta["name"]: fid for fid, meta in index[table_id].items()}
    ledger = _ledger(ledger_dir, isolated_test_ledger)
    granted = _load_authorization(authorization_path, authorization_sha) if authorization_path else {}
    used_grants: set[tuple[str, str, str, str]] = set()
    wanted: set[str] = set()
    for entry in entries:
        for ref in (entry.get("fields") or {}) if isinstance(entry, dict) else {}:
            wanted.add(by_name.get(ref, ref))
    known = [fid for fid in sorted(wanted) if fid in index[table_id]]
    rows = transport.list_rows(target["baseToken"], table_id, [key_field, *known])
    by_key: dict[str, list[str]] = {}
    for record_id, row in rows.items():
        if isinstance(row.get(key_field), str) and row[key_field]:
            by_key.setdefault(row[key_field], []).append(record_id)
    observed_at = sync.now()
    updates: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    unchanged = 0
    seen: set[str] = set()
    for entry in entries:
        key = sync._text(entry.get("stableKey")) if isinstance(entry, dict) else ""
        problems: list[str] = []
        matches = by_key.get(key, [])
        if not key or key in seen:
            problems.append("稳定键为空或重复")
        elif len(matches) != 1:
            problems.append(f"稳定键在云端匹配 {len(matches)} 条（需恰好 1 条）")
        elif entry.get("recordId") not in (None, matches[0]):
            problems.append("recordId 与稳定键匹配到的记录不一致")
        seen.add(key)
        fields_in = entry.get("fields") if isinstance(entry.get("fields"), dict) and entry.get("fields") else None
        if fields_in is None:
            problems.append("fields 为空")
        if problems:
            refused.append({"stableKey": key, "problems": problems})
            continue
        record_id, row = matches[0], rows[matches[0]]
        writes: dict[str, Any] = {}
        entry_conflicts: list[dict[str, Any]] = []
        for ref, item in fields_in.items():
            fid = by_name.get(ref, ref)
            meta = index[table_id].get(fid)
            if meta is None or not isinstance(item, dict) or "new" not in item:
                problems.append(f"字段不在合同或缺 new：{ref}")
                continue
            basis = {"kind": field_policy.BASIS_USER, "authorizedBy": "user", "userQuote": plan["userQuote"],
                     "sourceRef": f"{plan['sourceRef']} | 计划={plan_path.name}", "observedAt": observed_at}
            current = _plain(meta["type"], row.get(fid))
            if current == item["new"]:
                unchanged += 1
                continue
            if "expectedOld" in item and item["expectedOld"] != current:
                entry_conflicts.append({"stableKey": key, "recordId": record_id, "field": meta["name"], "planned": item["new"],
                                        "expectedOld": item["expectedOld"], "current": current, "action": "REPORT_ONLY"})
                continue
            if meta.get("class") == field_policy.CLASS_LABEL and not _blank_answer(current):
                # 用户授权不等于可以覆盖大队自己的答案：标签只在“助手最后写入的值”且修订历史只有工具写入时才改，
                # expectedOld 只是并发门禁。其余列 conflicts，不覆盖。
                ledger_key = sync.Ledger.target_key(target["baseToken"], table_id, record_id)
                if last_assistant_value(ledger, ledger_key, fid) != current:
                    state, why = HISTORY_PERSON, "当前值不是助手最后写入并读回确认的值"
                else:
                    state, why = person_history(transport, ledger, target["baseToken"], table_id, record_id, key, fid, _assistant_operators(contract))
                grant = (key, record_id, meta["name"], str(current), str(item["new"]))
                if state != HISTORY_TOOL and grant in granted and item.get("expectedOld") == current:
                    used_grants.add(grant)
                    basis = {**basis, "userAuthorization": {"sha256": authorization_sha, "answerSha256": granted[grant]}}
                elif state != HISTORY_TOOL:
                    entry_conflicts.append({"stableKey": key, "recordId": record_id, "field": meta["name"], "planned": item["new"], "expectedOld": item.get("expectedOld"),
                                            "current": current, "action": "REPORT_ONLY", "history": state, "reason": why})
                    continue
            candidate = {"new": item["new"], "expectedOld": current, "basis": basis}
            problem = field_policy.write_problem(meta, basis, candidate)
            if problem or meta["type"] not in sync.SCALAR_TYPES or fid == key_field:
                problems.append(problem or f"字段类型或稳定键不可写：{meta['name']}")
                continue
            if meta["type"] == "select" and meta["options"] is not None and item["new"] not in meta["options"]:
                problems.append(f"选项不在合同中：{meta['name']}={item['new']!r}")
                continue
            writes[fid] = candidate
        protected = write_protection(ledger, target["baseToken"], table_id, record_id, key) if writes else None
        if protected:
            problems.append(protected)
        conflicts.extend(entry_conflicts)
        if problems:
            refused.append({"stableKey": key, "recordId": record_id, "problems": problems})
        elif writes:
            updates.append({"tableId": table_id, "recordId": record_id, "stableKey": {"fieldId": key_field, "value": key}, "fields": writes})
    specs = _emit(prefix="ud", table_id=table_id, updates=updates, batch_size=batch_size, target=target, contract_path=contract_path,
                  contract_sha=contract_sha, section=section, out_dir=out_dir, log_root=log_root, kind="user-delegated", table_name=table_name)
    report = {"schema": DELEGATED_REPORT_SCHEMA, "builtAt": observed_at, "externalCalls": "read-only fresh read", "target": dict(target),
              "plan": {"path": str(plan_path), "sha256": plan_sha}, "table": table_name,
              "counts": {"entries": len(entries), "recordsToWrite": len(updates), "alreadyEqualFields": unchanged,
                         "conflicts": len(conflicts), "refused": len(refused)},
              "authorization": {"sha256": authorization_sha, "targets": len(granted), "used": len(used_grants)} if authorization_path else None,
              "specs": specs, "conflicts": conflicts, "refused": refused, "status": "OK" if not refused and not conflicts else "PARTIAL"}
    (out_dir / "build-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return report


AUTHORIZATION_SCHEMA = "UserLabelAuthorizationV1"


def _load_authorization(path: Path, sha: str | None) -> dict[tuple[str, str, str, str, str], str]:
    """Exact targets the user's answer covers: {(项目编号, recordId, 字段名, expectedOld, new): 答复摘要}.

    Nothing outside the list is lifted, and a list that is incomplete or digest-mismatched is refused whole.
    """
    sync._require(sha and sync.file_sha(path) == sha, "授权文件摘要与固定值不一致")
    body = json.loads(Path(path).read_text(encoding="utf-8"))
    sync._require(isinstance(body, dict) and body.get("schemaVersion") == AUTHORIZATION_SCHEMA, "授权文件版本不支持")
    answer = sync._text(body.get("answerSha256"))
    sync._require(len(answer) == 64 and sync._text(body.get("sourceRef")) and sync._text(body.get("quote")), "授权文件需要 sourceRef、quote 与 64 位 answerSha256")
    targets = body.get("targets")
    sync._require(isinstance(targets, list) and targets, "授权文件没有目标")
    granted: dict[tuple[str, str, str, str, str], str] = {}
    for target in targets:
        sync._require(isinstance(target, dict) and all(isinstance(target.get(k), str) and target[k].strip() for k in ("stableKey", "recordId", "field", "expectedOld", "new")),
                      "授权目标需要非空的 stableKey、recordId、field、expectedOld、new")
        grant = (target["stableKey"], target["recordId"], target["field"], target["expectedOld"], target["new"])
        sync._require(grant not in granted, f"授权目标重复：{grant[0]}")
        granted[grant] = answer
    return granted


EVIDENCE_PLAN_SCHEMA = "FeishuLabelEvidencePlanV1"
EVIDENCE_REPORT_SCHEMA = "FeishuLabelEvidenceBuildV1"
_NEVER = object()


def last_assistant_value(ledger: sync.Ledger, key: str, field_id: str) -> Any:
    """The value this tool last wrote into the field and saw confirmed, or ``_NEVER``.

    A cell that still holds exactly this value has not been changed by anyone since; any other
    explicit value was put there by a person and stays.
    """
    intents: dict[str, Any] = {}
    last: Any = _NEVER
    for event in ledger.events(key):
        if event["event"] == "intent":
            intents[event["intentId"]] = event
            continue
        intent = intents.get(event.get("intentId"))
        if intent is None or field_id not in intent["fields"]:
            continue
        confirmed = (event["event"] == "final" and event.get("status") in ("OK", "UNCHANGED")) or \
                    (event["event"] == "reconciled" and event.get("outcome") == "APPLIED")
        if confirmed:
            wire = intent["fields"][field_id].get("wire")
            last = wire[0] if isinstance(wire, list) and len(wire) == 1 else wire
    return last


HISTORY_TOOL, HISTORY_PERSON, HISTORY_UNKNOWN = "tool-only", "person", "unknown"


def _blank_answer(value: Any) -> bool:
    text = "" if value is None else str(value)
    return text in ("", "[]") or "待核实" in text


def person_history(transport: Any, ledger: sync.Ledger, base: str, table_id: str, record_id: str, stable_key: str, field_id: str,
                   assistant_operators: frozenset[str] | None) -> tuple[str, str]:
    """Whether a person ever answered this cell, from the service-side revisions: (state, reason).

    A cell that a person filled and then set back looks exactly like one nobody touched, so the current
    value alone cannot tell. A revision of the field is the tool's own when it falls inside the window of
    a ledger intent that names the field. Any other revision is a person's when its operator is not one
    of the accounts the tools write as, or when it saved an explicit answer. Revisions that cannot be
    read, or that do not say which field changed, leave the answer unknown and the cell protected.
    """
    try:
        history = transport.get_record_history(base, table_id, record_id)
    except (sync.RuntimeSyncError, AttributeError) as error:
        return HISTORY_UNKNOWN, f"修订历史读不到（{error}），不能确定有没有人工填过"
    if not history:
        return HISTORY_UNKNOWN, "修订历史为空，不能确定有没有人工填过"
    windows: list[tuple[float, float]] = []
    for key in (sync.Ledger.target_key(base, table_id, record_id), sync.Ledger.target_key(base, table_id, "create:" + stable_key)):
        opened: dict[str, float] = {}
        for event in ledger.events(key):
            at = sync._iso_epoch(event.get("at"))
            if at is None:
                continue
            if event["event"] == "intent" and field_id in (event.get("fields") or {}):
                opened[event["intentId"]] = at
                windows.append((at - sync.HISTORY_CREATE_SLACK_BEFORE, at + sync.HISTORY_CREATE_SLACK_AFTER))
            elif event.get("intentId") in opened:
                windows.append((opened[event["intentId"]] - sync.HISTORY_CREATE_SLACK_BEFORE, at + sync.HISTORY_CREATE_SLACK_AFTER))
    for revision in history:
        if not revision["fieldIds"]:
            # 记录创建修订本来就不列字段：由工具账号创建的行，创建动作不是任何人对这一格的回答；之后的每次保存都有自己的字段修订，仍逐条判断
            if revision.get("activity") == "create" and assistant_operators is not None and sync._text(revision.get("operator")) in assistant_operators:
                continue
            return HISTORY_UNKNOWN, f"修订 {revision['rev']} 没有列出改了哪些字段，不能确定有没有人工填过"
        change = next((c for c in revision.get("changes") or [] if c["fieldId"] == field_id), None)
        if field_id not in revision["fieldIds"] or any(low <= revision["createTime"] <= high for low, high in windows):
            continue
        operator = sync._text(revision.get("operator"))
        if assistant_operators is None or operator not in assistant_operators:
            return HISTORY_PERSON, f"修订 {revision['rev']} 由 {operator or '未知操作者'} 改过此项"
        if change is None or not _blank_answer(change.get("after")):
            return HISTORY_PERSON, f"修订 {revision['rev']} 在工具写入记录之外保存过明确的值"
    return HISTORY_TOOL, ""


def _assistant_operators(contract: dict[str, Any]) -> frozenset[str] | None:
    names = contract.get("assistantOperators")
    return frozenset(str(n) for n in names) if isinstance(names, list) and names else None


def build_label_evidence_specs(*, plan_path: Path, plan_sha: str, contract_path: Path, contract_sha: str, target: dict[str, str],
                               transport: Any, out_dir: Path, log_root: Path, ledger_dir: Path | None,
                               batch_size: int = sync.HARD_CAP_RECORDS, isolated_test_ledger: bool = False) -> dict[str, Any]:
    """Specs that set a label from verified local evidence without ever overriding a brigade's own value.

    Plan (``FeishuLabelEvidencePlanV1``): ``{sourceRef, section?, table, entries:[{stableKey,
    fields:{fieldId|name: {new: 是|否, evidenceRef, evidenceSha256}}}]}``. Empty and "待核实" cells are
    filled; an explicit different value is replaced only when the ledger shows the assistant wrote it
    last; everything else is listed as a difference for the brigade and left alone.
    """
    sync._require(1 <= batch_size <= sync.HARD_CAP_RECORDS, f"batch_size 必须是 1..{sync.HARD_CAP_RECORDS}")
    sync._require(sync.file_sha(plan_path) == plan_sha, "证据计划摘要与固定值不一致")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    sync._require(isinstance(plan, dict) and plan.get("schemaVersion") == EVIDENCE_PLAN_SCHEMA, "证据计划版本不支持")
    entries = plan.get("entries")
    sync._require(sync._text(plan.get("sourceRef")) and isinstance(entries, list) and entries, "证据计划需要 sourceRef 与条目")
    section = plan.get("section") or None
    table_name = sync._text(plan.get("table"))
    contract, index = _contract(contract_path, contract_sha, section, target)
    sync._require(table_name in contract["tables"] and table_name in sync.STABLE_KEYS, f"表不在合同或没有稳定键：{table_name}")
    table_id = contract["tables"][table_name]["tableId"]
    key_field = sync.STABLE_KEYS[table_name]
    by_name = {meta["name"]: fid for fid, meta in index[table_id].items()}
    labels = [fid for fid, meta in index[table_id].items() if meta["class"] == field_policy.CLASS_LABEL]
    ledger = _ledger(ledger_dir, isolated_test_ledger)
    operators = _assistant_operators(contract)
    rows = transport.list_rows(target["baseToken"], table_id, [key_field, *labels])
    by_key: dict[str, list[str]] = {}
    for record_id, row in rows.items():
        if isinstance(row.get(key_field), str) and row[key_field]:
            by_key.setdefault(row[key_field], []).append(record_id)
    observed_at = sync.now()
    updates: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    unchanged = 0
    seen: set[str] = set()
    for entry in entries:
        key = sync._text(entry.get("stableKey")) if isinstance(entry, dict) else ""
        matches = by_key.get(key, [])
        fields_in = entry.get("fields") if isinstance(entry, dict) and isinstance(entry.get("fields"), dict) else None
        problems: list[str] = []
        if not key or key in seen:
            problems.append("稳定键为空或重复")
        elif len(matches) != 1:
            problems.append(f"稳定键在云端匹配 {len(matches)} 条（需恰好 1 条）")
        if not fields_in:
            problems.append("fields 为空")
        seen.add(key)
        if problems:
            refused.append({"stableKey": key, "problems": problems})
            continue
        record_id, row = matches[0], rows[matches[0]]
        ledger_key = sync.Ledger.target_key(target["baseToken"], table_id, record_id)
        writes: dict[str, Any] = {}
        for ref, item in fields_in.items():
            fid = by_name.get(ref, ref)
            meta = index[table_id].get(fid)
            if meta is None or not isinstance(item, dict):
                problems.append(f"字段不在合同：{ref}")
                continue
            basis = {"kind": field_policy.BASIS_LABEL_EVIDENCE, "sourceRef": f"{plan['sourceRef']} | {sync._text(item.get('evidenceRef'))}",
                     "evidenceSha256": item.get("evidenceSha256"), "observedAt": observed_at}
            current = _plain(meta["type"], row.get(fid))
            candidate = {"new": item.get("new"), "expectedOld": current, "basis": basis}
            problem = field_policy.write_problem(meta, basis, candidate) or \
                (None if sync._text(item.get("evidenceRef")) else f"缺 evidenceRef：{meta['name']}")
            if problem is None and meta["options"] is not None and item["new"] not in meta["options"]:
                problem = f"选项不在合同中：{meta['name']}={item['new']!r}"
            if problem:
                problems.append(problem)
            elif current == item["new"]:
                unchanged += 1
            elif current in field_policy.LABEL_REPLACEABLE or last_assistant_value(ledger, ledger_key, fid) == current:
                state, why = person_history(transport, ledger, target["baseToken"], table_id, record_id, key, fid, operators)
                if state == HISTORY_TOOL:
                    writes[fid] = candidate
                else:
                    differences.append({"stableKey": key, "recordId": record_id, "field": meta["name"], "current": current, "evidence": item["new"],
                                        "evidenceRef": item["evidenceRef"], "action": "REPORT_ONLY", "history": state, "reason": why})
            else:
                differences.append({"stableKey": key, "recordId": record_id, "field": meta["name"], "current": current,
                                    "evidence": item["new"], "evidenceRef": item["evidenceRef"], "action": "REPORT_ONLY"})
        protected = write_protection(ledger, target["baseToken"], table_id, record_id, key) if writes else None
        if protected:
            problems.append(protected)
        if problems:
            refused.append({"stableKey": key, "recordId": record_id, "problems": problems})
        elif writes:
            updates.append({"tableId": table_id, "recordId": record_id, "stableKey": {"fieldId": key_field, "value": key}, "fields": writes})
    specs = _emit(prefix="le", table_id=table_id, updates=updates, batch_size=batch_size, target=target, contract_path=contract_path,
                  contract_sha=contract_sha, section=section, out_dir=out_dir, log_root=log_root, kind="label-evidence", table_name=table_name)
    report = {"schema": EVIDENCE_REPORT_SCHEMA, "builtAt": observed_at, "externalCalls": "read-only fresh read", "target": dict(target),
              "plan": {"path": str(plan_path), "sha256": plan_sha}, "table": table_name,
              "counts": {"entries": len(entries), "recordsToWrite": len(updates), "alreadyEqualFields": unchanged,
                         "differences": len(differences), "refused": len(refused)},
              "specs": specs, "differences": differences, "refused": refused, "status": "OK" if not refused else "PARTIAL"}
    (out_dir / "build-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return report
