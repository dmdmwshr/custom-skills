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
LOOKED_OUTCOMES = frozenset({"UNCHANGED", "CHANGED", "BASELINE_ONLY", "NEEDS_HUMAN"})  # 算“看过一次”（定回看 7 天起点）
CALM_OUTCOMES = frozenset({"UNCHANGED", "BASELINE_ONLY"})  # 看过且无需换包：也推迟原有到期更新的 7 天起点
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


def _title_key(entry: dict[str, str]) -> tuple[str, ...]:
    return (entry["group"], _TRAILING_MARKS.sub("", entry["title"]).strip())


def compare(baseline: list[dict[str, str]], observed: list[dict[str, str]]) -> dict[str, Any]:
    """观察相对基线多出的（added，即多了或换了）与少掉的（removed）；读数种类不同时只比名称（TITLE_ONLY）。"""
    method = "FULL" if catalog_format(baseline) == catalog_format(observed) else "TITLE_ONLY"
    key = _full_key if method == "FULL" else _title_key
    base, seen = Counter(key(e) for e in baseline), Counter(key(e) for e in observed)
    added, removed = seen - base, base - seen

    def expand(counter: Counter) -> list[list[str]]:
        return [list(item) for item, count in sorted(counter.items()) for _ in range(count)]

    return {"method": method, "added": expand(added), "removed": expand(removed),
            "baselineCount": len(baseline), "observedCount": len(observed)}


def catalog_fingerprint(entries: list[dict[str, str]]) -> str:
    payload = json.dumps(sorted(_full_key(e) for e in entries), ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def judge(
    observed_fields: dict[str, Any], project: str, baseline_fields: dict[str, Any] | None,
    *, observed_problem: str | None = None,
) -> dict[str, Any]:
    """一次目录回看的结论（纯函数）。

    ``observed_problem``：调用方对观察读数的完整性判定（目录没读完整、没展开等）；有就记 INCOMPLETE，不下结论。
    没有可用基线（包里没存目录）记 BASELINE_ONLY，只存底。基线目录未标明读全而比出“多了”，记 NEEDS_HUMAN（要人核一眼）。"""
    observed, problem = catalog_entries(observed_fields, project)
    if observed_problem or problem:
        return {"outcome": "INCOMPLETE", "reason": observed_problem or problem}
    result: dict[str, Any] = {"observedFormat": catalog_format(observed), "observedCount": len(observed),
                              "observedFingerprint": catalog_fingerprint(observed)}
    baseline, base_problem = catalog_entries(baseline_fields or {}, project) if baseline_fields else (None, "NO_BASELINE")
    if baseline is None:
        return {**result, "outcome": "BASELINE_ONLY", "reason": base_problem}
    diff = compare(baseline, observed)
    result.update(diff, baselineFormat=catalog_format(baseline), baselineProven=integrity_proven(baseline_fields or {}))
    if not diff["added"]:
        result["outcome"] = "UNCHANGED"
    elif result["baselineProven"]:
        result["outcome"] = "CHANGED"
    else:
        result.update(outcome="NEEDS_HUMAN", reason="BASELINE_COVERAGE_NOT_PROVEN")
    return result


def new_documents(documents: list[dict[str, Any]], baseline_fields: dict[str, Any] | None, project: str) -> list[dict[str, str]]:
    """法律文书清单条目里不在取包时目录中的（按名称 + 创建时间；包没有存底目录时全部算新）。"""
    baseline, _ = catalog_entries(baseline_fields or {}, project) if baseline_fields else (None, None)
    known = {(e["title"], e["createdAt"]) for e in baseline or []}
    titles = {_TRAILING_MARKS.sub("", e["title"]).strip() for e in baseline or []}
    fresh = []
    for item in documents:
        title, created = _text(item.get("documentName") or item.get("title")), _text(item.get("createdAt"))
        status = _text(item.get("status"))
        if any(mark in status for mark in DRAFT_MARKS):
            continue
        if (title, created) in known or (not created and _TRAILING_MARKS.sub("", title).strip() in titles):
            continue
        fresh.append({"documentName": title, "createdAt": created, "status": status})
    return fresh


def review_facts(source: dict[str, Any], head_sha: str | None) -> dict[str, Any]:
    """水位 source 里对当前代包（``head_sha``）的回看与新文书登记汇总（只读，不核证据文件）。"""
    def bare(value: Any) -> str:
        return str(value or "").removeprefix("sha256:")

    head = bare(head_sha)
    reviews = sorted(
        (entry for entry in (source.get("catalogReviews") or {}).values()
         if isinstance(entry, dict) and head and bare(entry.get("packageSha256")) == head and _instant(entry.get("reviewedAt"))),
        key=lambda entry: _instant(entry["reviewedAt"]),
    )
    looked = [entry for entry in reviews if entry.get("outcome") in LOOKED_OUTCOMES]
    calm = [entry for entry in reviews if entry.get("outcome") in CALM_OUTCOMES]
    last = looked[-1] if looked else None
    notes = sorted(
        (entry for entry in (source.get("newDocumentNotes") or {}).values()
         if isinstance(entry, dict) and head and bare(entry.get("packageSha256")) == head
         and int(entry.get("newCount") or 0) > 0 and _instant(entry.get("notedAt"))),
        key=lambda entry: _instant(entry["notedAt"]),
    )
    pending_notes = [n for n in notes if last is None or _instant(n["notedAt"]) > _instant(last["reviewedAt"])]
    return {
        "lastLookedAt": last["reviewedAt"] if last else None,
        "lastLookedOutcome": last.get("outcome") if last else None,
        "lastLookedReviewId": last.get("reviewId") if last else None,
        "lastCalmAt": calm[-1]["reviewedAt"] if calm else None,
        "closedObserved": any(entry.get("observedStatusClass") == "CLOSED" for entry in calm),
        "anyCalm": bool(calm),
        "pendingNewDocuments": sum(int(n.get("newCount") or 0) for n in pending_notes),
        "pendingNoteIds": [n.get("noteId") for n in pending_notes],
    }


def review_plan(facts: dict[str, Any], *, today: date, refresh_days: int) -> dict[str, Any] | None:
    """本案的目录回看安排（纯函数）。返回 None 表示该案不在回看范围（无包、包有问题）。

    why：NEW_DOCUMENT（法律文书清单见到包里没有的新文书，合格案也看）> CATALOG_CHANGED（已比出变化，等换包）>
    NEEDS_HUMAN（基线目录未读全，比出多了，要人核）> UNQUALIFIED_OPEN（已确认不合格、未结案、无复查结果，每 7 天看一次）>
    CLOSURE_AFTER_PACKAGE（不合格案已结案或复查有结果，但取包时还不是这个状态、之后也没有“没变”的回看：再看一次即停）。"""
    if not facts.get("hasPackage") or not facts.get("packageValid", True) or facts.get("packageIssue") not in {None, "OK", "NO_PACKAGE"}:
        return None
    review = facts.get("catalog") or {}
    plan: dict[str, Any] = {"due": False, "why": None, "lastLookedAt": review.get("lastLookedAt"),
                            "lastLookedOutcome": review.get("lastLookedOutcome")}
    if review.get("pendingNewDocuments"):
        return {**plan, "due": True, "why": "NEW_DOCUMENT", "newDocuments": review["pendingNewDocuments"]}
    if review.get("lastLookedOutcome") == "CHANGED":
        return {**plan, "why": "CATALOG_CHANGED", "refreshReason": "CATALOG_CHANGED",
                "reviewId": review.get("lastLookedReviewId")}
    if review.get("lastLookedOutcome") == "NEEDS_HUMAN":
        return {**plan, "why": "NEEDS_HUMAN", "reviewId": review.get("lastLookedReviewId")}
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
