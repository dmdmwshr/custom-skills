"""目录回看与新文书登记的纯逻辑（事项179 回看办法；只读，不写任何文件）。

办法（主人 2026-12-25 定）：每夜翻法律文书清单找新文书；不合格未收口案每 7 天比一次系统目录；目录变了才用系统打包整包重下，
没变不下载；合格案不设周期，只在出现新文书时才看。这里只做三件事：

* 从详情读数（``文书目录`` / ``文书目录完整性``，与 ``browser_source_capture.mjs`` 的详情读数同一结构）取本案 [产] 树的文书条目；
* 把一次目录观察与“取包时保存的目录”比，给出 UNCHANGED / CHANGED / INCOMPLETE / BASELINE_ONLY / NEEDS_HUMAN；
* 从水位里已登记的回看与新文书登记算出到期判定要用的事实（``review_facts``）和回看计划（``review_plan``）。

比的口径：键为“所在分组 + 文书名称 + 创建时间 + 审批日期 + 状态”，按多重集比；观察里多出的条目即“多了或换了”。
暂存、待审批、审批中、待发送、已退回的条目不计（它们的变化不触发换包；转成正式文书时按“多了”计）。
系统页面有两种目录读数（状态为数字码带创建时间，或状态为方括号标签带审批日期）；两边读数种类不同时只比
“分组 + 去掉末尾方括号标注的名称”（TITLE_ONLY），不拿不同口径的时间和状态互比。
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import date, datetime
from typing import Any, Iterable

CATALOG_REVIEW_VERSION = "CatalogReviewV1"
NEW_DOCUMENT_NOTE_VERSION = "NewDocumentNoteV1"
REVIEW_OUTCOMES = ("UNCHANGED", "CHANGED", "INCOMPLETE", "BASELINE_ONLY", "NEEDS_HUMAN")
LOOKED_OUTCOMES = frozenset({"UNCHANGED", "CHANGED", "BASELINE_ONLY", "NEEDS_HUMAN"})  # 算“看过一次”（只定回看本身的 7 天起点）
COMPARED_OUTCOMES = frozenset({"UNCHANGED", "CHANGED", "NEEDS_HUMAN"})  # 真的和存底比过：消化新文书提醒
# 只有“比过且没变”才算没变：满足停看条件、推后原有到期更新。只存底（BASELINE_ONLY）没有东西可比，不下结论，不算没变。
CALM_OUTCOMES = frozenset({"UNCHANGED"})
DRAFT_MARKS = ("暂存", "待审批", "审批中", "待发送", "已退回")
_TRAILING_MARKS = re.compile(r"(\[[^\[\]]*\])+$")
_OPEN_STATUSES = ("处理中", "已检查", "检查中", "未检查")


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value or ""))).strip()


def _instant(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _day(value: Any) -> date | None:
    parsed = _instant(value)
    if parsed is None:
        return None
    try:
        from zoneinfo import ZoneInfo

        return parsed.astimezone(ZoneInfo("Asia/Shanghai")).date()
    except Exception:  # noqa: BLE001 - 无时区库时按 +08:00
        from datetime import timedelta, timezone

        return parsed.astimezone(timezone(timedelta(hours=8))).date()


def status_class(text: Any) -> str | None:
    value = _text(text)
    if value.startswith("已结案"):
        return "CLOSED"
    if value.startswith(_OPEN_STATUSES):
        return "OPEN"
    return None


def own_roots(fields: dict[str, Any], project: str) -> list[dict[str, Any]]:
    tree = fields.get("文书目录") if isinstance(fields, dict) else None
    return [
        node for node in (tree or [])
        if isinstance(node, dict) and _text(node.get("title")).startswith("[产]") and project in _text(node.get("title"))
    ]


def catalog_entries(fields: dict[str, Any], project: str) -> tuple[list[dict[str, str]] | None, str | None]:
    """本案 [产] 树下的文书条目（叶子）；暂存、审批中等条目不计。没有唯一本案根或根下无内容时返回 (None, 原因)。"""
    roots = own_roots(fields, project)
    if len(roots) != 1:
        return None, "OWN_ROOT_NOT_UNIQUE" if roots else "OWN_ROOT_MISSING"
    entries: list[dict[str, str]] = []

    def walk(node: dict[str, Any], path: tuple[str, ...]) -> None:
        kids = [kid for kid in (node.get("children") or []) if isinstance(kid, dict)]
        if not kids:
            status = _text(node.get("status"))
            if any(mark in status for mark in DRAFT_MARKS):
                return
            entries.append({
                "group": "/".join(path),
                "title": _text(node.get("title")),
                "createdAt": _text(node.get("createdAt")),
                "approvalDate": _text(node.get("approvalDate")),
                "status": status,
            })
            return
        for kid in kids:
            walk(kid, (*path, _text(node.get("title"))))

    children = [kid for kid in (roots[0].get("children") or []) if isinstance(kid, dict)]
    if not children:
        return None, "OWN_ROOT_EMPTY"
    for kid in children:
        walk(kid, ())
    return entries, None


def catalog_format(entries: Iterable[dict[str, str]]) -> list[str]:
    kinds = set()
    for entry in entries:
        status = entry.get("status") or ""
        if status[:1].isdigit():
            kinds.add("CODE")
        elif status.startswith("["):
            kinds.add("LABEL")
    return sorted(kinds)


def integrity_proven(fields: dict[str, Any]) -> bool:
    integrity = fields.get("文书目录完整性") if isinstance(fields, dict) else None
    return isinstance(integrity, dict) and integrity.get("complete") is True and integrity.get("coverageProven") is True


def _full_key(entry: dict[str, str]) -> tuple[str, ...]:
    return (entry["group"], entry["title"], entry["createdAt"], entry["approvalDate"], entry["status"])


def bare_title(title: str) -> str:
    return _TRAILING_MARKS.sub("", _text(title)).strip()


def _title_key(entry: dict[str, str]) -> tuple[str, ...]:
    return (entry["group"], bare_title(entry["title"]))


def _same_time(left: str, right: str) -> bool:
    """时间一侧缺失就不比；两侧都有时按较短一侧比前缀（“创建日期”只有日期、“创建时间”带时分秒，审批日期有的只到分钟）。"""
    if not left or not right:
        return True
    shorter = min(len(left), len(right))
    return left[:shorter] == right[:shorter]


def _loose_match(base: dict[str, str], seen: dict[str, str]) -> bool:
    return (
        base["group"] == seen["group"] and base["title"] == seen["title"] and base["status"] == seen["status"]
        and _same_time(base["createdAt"], seen["createdAt"]) and _same_time(base["approvalDate"], seen["approvalDate"])
    )


def compare(baseline: list[dict[str, str]], observed: list[dict[str, str]]) -> dict[str, Any]:
    """观察相对基线多出的（added，即多了或换了）与少掉的（removed）。

    同一种读数（FULL）：先按完整键配对；剩下的再按“分组、名称、状态相同，创建时间与审批日期一侧缺失不比、两侧都有按前缀比”配对，
    所以读数器以后补读到创建时间、或只读到日期，不会把没变的目录误判成有变化。读数种类不同（TITLE_ONLY）只比分组和去掉尾注的名称。"""
    method = "FULL" if catalog_format(baseline) == catalog_format(observed) else "TITLE_ONLY"
    if method == "TITLE_ONLY":
        base, seen = Counter(_title_key(e) for e in baseline), Counter(_title_key(e) for e in observed)
        added_keys, removed_keys = seen - base, base - seen

        def expand(counter: Counter) -> list[list[str]]:
            return [list(item) for item, count in sorted(counter.items()) for _ in range(count)]

        return {"method": method, "added": expand(added_keys), "removed": expand(removed_keys),
                "baselineCount": len(baseline), "observedCount": len(observed)}
    base_left = sorted(baseline, key=_full_key)
    added: list[dict[str, str]] = []
    exact = Counter(_full_key(e) for e in base_left)
    unmatched_seen = []
    for entry in sorted(observed, key=_full_key):
        if exact[_full_key(entry)] > 0:
            exact[_full_key(entry)] -= 1
        else:
            unmatched_seen.append(entry)
    remaining = []  # 完整键没配上的基线条目
    for entry in base_left:
        if exact[_full_key(entry)] > 0:
            remaining.append(entry)
            exact[_full_key(entry)] -= 1
    for entry in unmatched_seen:
        hit = next((i for i, base in enumerate(remaining) if _loose_match(base, entry)), None)
        if hit is None:
            added.append(entry)
        else:
            remaining.pop(hit)
    return {"method": method, "added": [list(_full_key(e)) for e in added],
            "removed": [list(_full_key(e)) for e in remaining],
            "baselineCount": len(baseline), "observedCount": len(observed)}


def catalog_fingerprint(entries: list[dict[str, str]]) -> str:
    payload = json.dumps(sorted(_full_key(e) for e in entries), ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _entry_day(entry: dict[str, str]) -> str:
    """条目上能看到的最晚日期（创建时间或审批日期的日期部分；都没有返回空串）。"""
    days = [value[:10] for value in (entry.get("createdAt") or "", entry.get("approvalDate") or "") if re.match(r"\d{4}-\d{2}-\d{2}", value)]
    return max(days) if days else ""


def judge(
    observed_fields: dict[str, Any], project: str, baseline_fields: dict[str, Any] | None,
    *, observed_problem: str | None = None, after_change: bool = False, package_day: str | None = None,
    refresh_possible: bool = True,
) -> dict[str, Any]:
    """一次目录回看的结论（纯函数）。``rawOutcome`` 是单纯比对的结果，``outcome`` 是登记的结论。

    - 观察读数不完整（``observed_problem`` 或没有唯一本案根）：INCOMPLETE，不下结论。
    - 没有可用基线：只存底（BASELINE_ONLY）。但若取包之后已有迹象（``after_change``：清单见到新文书、结案或复查晚于取包，
      或目录里有日期晚于取包日 ``package_day`` 的条目），这些文书会混进存底、以后再也比不出来，所以记 NEEDS_HUMAN（要人核）。
    - 比出多了：基线目录读全才记 CHANGED；没标明读全记 NEEDS_HUMAN；包只登记在水位归档、程序换不了包（``refresh_possible``
      为假）也记 NEEDS_HUMAN，不给走不通的换包提示。"""
    observed, problem = catalog_entries(observed_fields, project)
    if observed_problem or problem:
        return {"outcome": "INCOMPLETE", "rawOutcome": "INCOMPLETE", "reason": observed_problem or problem}
    result: dict[str, Any] = {"observedFormat": catalog_format(observed), "observedCount": len(observed),
                              "observedFingerprint": catalog_fingerprint(observed)}
    dated_after = sorted({_entry_day(e) for e in observed if package_day and _entry_day(e) > package_day[:10]})
    if dated_after:
        result["datedAfterPackage"] = dated_after
    baseline, base_problem = catalog_entries(baseline_fields or {}, project) if baseline_fields else (None, "NO_BASELINE")
    if baseline is None:
        result.update(rawOutcome="BASELINE_ONLY", storesBaseline=True, baselineProblem=base_problem)
        if after_change or dated_after:
            return {**result, "outcome": "NEEDS_HUMAN", "reason": "NO_BASELINE_AFTER_CHANGE"}
        return {**result, "outcome": "BASELINE_ONLY", "reason": base_problem}
    diff = compare(baseline, observed)
    result.update(diff, baselineFormat=catalog_format(baseline), baselineProven=integrity_proven(baseline_fields or {}))
    if not diff["added"]:
        result.update(rawOutcome="UNCHANGED", outcome="UNCHANGED")
    elif not result["baselineProven"]:
        result.update(rawOutcome="CHANGED", outcome="NEEDS_HUMAN", reason="BASELINE_COVERAGE_NOT_PROVEN")
    elif not refresh_possible:
        result.update(rawOutcome="CHANGED", outcome="NEEDS_HUMAN", reason="NO_CAPTURE_PACKAGE_TO_REFRESH")
    else:
        result.update(rawOutcome="CHANGED", outcome="CHANGED")
    return result


def known_document_keys(catalogs: list[dict[str, Any] | None], project: str) -> list[tuple[str, str]]:
    """已知文书（去尾注名称, 创建时间）：取各份目录里同一键的最多份数合起来（多份存底不重复累加）。"""
    merged: Counter = Counter()
    for fields in catalogs:
        entries, _ = catalog_entries(fields or {}, project) if fields else (None, None)
        merged |= Counter((bare_title(e["title"]), e["createdAt"]) for e in entries or [])
    return sorted(merged.elements())


def new_documents(
    documents: list[dict[str, Any]], known: list[tuple[str, str]] | list[list[str]],
) -> list[dict[str, str]]:
    """法律文书清单条目里不在已知文书中的（已知 = 当前代包存底目录、此后比过的回看所见目录、已被回看消化的旧提醒）。

    按去掉方括号尾注的名称配对、按份数消耗；创建时间两侧都有时按前缀须相同，一侧缺失就只比名称和份数
    （真实存底大多没有创建时间：页面列名是“创建日期”）。暂存、审批中等条目不计。"""
    pool = [(str(t), str(c or "")) for t, c in known]
    fresh = []
    for item in sorted(documents, key=lambda x: (_text(x.get("documentName") or x.get("title")), _text(x.get("createdAt")))):
        title, created = bare_title(item.get("documentName") or item.get("title") or ""), _text(item.get("createdAt"))
        status = _text(item.get("status"))
        if not title or any(mark in status for mark in DRAFT_MARKS):
            continue
        hit = next((i for i, (t, c) in enumerate(pool) if t == title and c and created and _same_time(c, created)), None)
        if hit is None:
            hit = next((i for i, (t, c) in enumerate(pool) if t == title and (not c or not created)), None)
        if hit is None:
            fresh.append({"documentName": _text(item.get("documentName") or item.get("title")), "createdAt": created, "status": status})
        else:
            pool.pop(hit)
    return fresh


def review_facts(source: dict[str, Any], head_sha: str | None) -> dict[str, Any]:
    """水位 source 里对当前代包（``head_sha``）的回看与新文书登记汇总（只读，不核证据文件）。

    - 回看本身的 7 天起点：最近一次“看过”（没变、有变化、只存底、要人核；没看成不算）。
    - 新文书提醒只被“真的比过”的回看消化（只存底不算）。
    - 停看与推后原到期更新只认“比过且没变”。
    - 要人核一经登记就一直挂着（直到换了当前代，或之后比出有变化转入换包），不会被后来的“没变”悄悄盖掉。"""
    def bare(value: Any) -> str:
        return str(value or "").removeprefix("sha256:")

    head = bare(head_sha)
    reviews = sorted(
        (entry for entry in (source.get("catalogReviews") or {}).values()
         if isinstance(entry, dict) and head and bare(entry.get("packageSha256")) == head and _instant(entry.get("reviewedAt"))),
        key=lambda entry: _instant(entry["reviewedAt"]),
    )
    looked = [entry for entry in reviews if entry.get("outcome") in LOOKED_OUTCOMES]
    compared = [entry for entry in reviews if entry.get("outcome") in COMPARED_OUTCOMES]
    calm = [entry for entry in reviews if entry.get("outcome") in CALM_OUTCOMES]
    last = looked[-1] if looked else None
    last_compared = compared[-1] if compared else None
    human = [entry for entry in reviews if entry.get("outcome") == "NEEDS_HUMAN"]
    changed_after_human = bool(human) and any(
        entry.get("outcome") == "CHANGED" and _instant(entry["reviewedAt"]) > _instant(human[-1]["reviewedAt"]) for entry in reviews
    )
    notes = sorted(
        (entry for entry in (source.get("newDocumentNotes") or {}).values()
         if isinstance(entry, dict) and head and bare(entry.get("packageSha256")) == head
         and int(entry.get("newCount") or 0) > 0 and _instant(entry.get("notedAt"))),
        key=lambda entry: _instant(entry["notedAt"]),
    )
    pending_notes = [n for n in notes if last_compared is None or _instant(n["notedAt"]) > _instant(last_compared["reviewedAt"])]
    return {
        "lastLookedAt": last["reviewedAt"] if last else None,
        "lastLookedOutcome": last.get("outcome") if last else None,
        "lastLookedReviewId": last.get("reviewId") if last else None,
        "lastComparedOutcome": last_compared.get("outcome") if last_compared else None,
        "lastComparedReviewId": last_compared.get("reviewId") if last_compared else None,
        "needsHuman": bool(human) and not changed_after_human,
        "needsHumanReviewId": human[-1].get("reviewId") if human else None,
        "lastCalmAt": calm[-1]["reviewedAt"] if calm else None,
        "closedObserved": any(entry.get("observedStatusClass") == "CLOSED" for entry in calm),
        "anyCalm": bool(calm),
        "pendingNewDocuments": sum(int(n.get("newCount") or 0) for n in pending_notes),
        "pendingNoteIds": [n.get("noteId") for n in pending_notes],
    }


def review_plan(facts: dict[str, Any], *, today: date, refresh_days: int) -> dict[str, Any] | None:
    """本案的目录回看安排（纯函数）。返回 None 表示该案不在回看范围（无包、包有问题）。

    why：NEW_DOCUMENT（法律文书清单见到包里没有的新文书，合格案也看）> CATALOG_CHANGED（已比出变化，等换包）>
    NEEDS_HUMAN（要人核：基线目录未读全却比出多了、取包后已有迹象却只能存底、包只在水位归档换不了）> UNQUALIFIED_OPEN（已确认不合格、未结案、无复查结果，每 7 天看一次）>
    CLOSURE_AFTER_PACKAGE（不合格案已结案或复查有结果，但取包时还不是这个状态、之后也没有“没变”的回看：再看一次即停）。"""
    if not facts.get("hasPackage") or not facts.get("packageValid", True) or facts.get("packageIssue") not in {None, "OK", "NO_PACKAGE"}:
        return None
    review = facts.get("catalog") or {}
    plan: dict[str, Any] = {"due": False, "why": None, "lastLookedAt": review.get("lastLookedAt"),
                            "lastLookedOutcome": review.get("lastLookedOutcome")}
    if review.get("pendingNewDocuments"):
        return {**plan, "due": True, "why": "NEW_DOCUMENT", "newDocuments": review["pendingNewDocuments"]}
    if review.get("lastComparedOutcome") == "CHANGED":
        return {**plan, "why": "CATALOG_CHANGED", "refreshReason": "CATALOG_CHANGED",
                "reviewId": review.get("lastComparedReviewId")}
    if review.get("needsHuman"):
        return {**plan, "why": "NEEDS_HUMAN", "reviewId": review.get("needsHumanReviewId")}
    if facts.get("initialResult") != "UNQUALIFIED":
        return plan  # 合格、未知：不设周期，只看新文书
    life = facts.get("lifecycle") or {}
    closed = facts.get("sourceStatus") == "CLOSED"
    if not closed and not life.get("stable"):
        why = "UNQUALIFIED_OPEN"
    elif (closed and (facts.get("packageStatusClass") == "CLOSED" or review.get("closedObserved"))) or (
        not closed and review.get("anyCalm")
    ):
        return plan  # 停止条件已满足：终态已在包里或已有“没变”的回看
    elif closed or life.get("stable"):
        why = "CLOSURE_AFTER_PACKAGE"
    else:
        return plan
    last = None
    for value in (facts.get("attachedAt"), review.get("lastLookedAt")):
        day = _day(value)
        if day is not None and (last is None or day > last):
            last = day
    plan["why"] = why
    if last is not None and (today - last).days < refresh_days:
        plan["nextReviewOn"] = date.fromordinal(last.toordinal() + refresh_days).isoformat()
        return plan
    plan["due"] = True
    return plan
