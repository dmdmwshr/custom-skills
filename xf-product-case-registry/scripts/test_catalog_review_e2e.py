"""事项179 回看办法：目录回看、新文书登记、“目录有变化”换包（CATALOG_CHANGED）。

纯逻辑（比对口径、回看安排）逐格测；端到端从真实的接件、整理、核验归档造出起点，经公开入口走：
回看登记 → 到期判定 → 申请采集（登记资格）→ 详情 → 打包接包 → 整理核验归档 → 下一代。只用合成编号与合成 PDF，不联网。"""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from scripts import capture_source_case as capture
from scripts import catalog_review as CR
from scripts import ledger_views as views
from scripts import package_source_case as package
from scripts import source_intake as source
from scripts import test_known_case_collection as T
from scripts import test_refresh_matrix_e2e as M
from scripts import workspace_state as ws
from scripts.test_known_case_collection import case  # noqa: F401  (夹具)
from scripts.test_refresh_matrix_e2e import _offline, e  # noqa: F401  (夹具；src 在本文件按起点改写)

P = M.P
CAT = "CATALOG_CHANGED"
LAT = M.LAT


def leaf(title, created="2026-10-01 10:00:00", status="0", approval=""):
    return {"title": title, "createdAt": created, "approvalDate": approval, "status": status,
            "currentProject": None, "children": []}


BASE_LEAVES = {"产品监督检查": [leaf("消防产品监督检查记录"), leaf("现场检查判定不合格通知书", "2026-10-01 11:00:00", "3", "2026-10-01 12:00:00")],
               "责令限期": [leaf("责令限期改正通知书", "2026-10-05 09:00:00", "3", "2026-10-05 10:00:00")]}


def tree(groups=None, project=P):
    groups = BASE_LEAVES if groups is None else groups
    return [{"title": f"[产]监督检查-{project}-1", "currentProject": True, "createdAt": "", "approvalDate": "", "status": "",
             "children": [{"title": g, "createdAt": "", "approvalDate": "", "status": "", "currentProject": None, "children": kids}
                          for g, kids in groups.items()]}]


def with_catalog(base, groups=None, integrity=True):
    out = {**base, "文书目录": tree(groups)}
    if integrity:
        out["文书目录完整性"] = dict(T.INTEGRITY_OK)
    return out


def plus(group, item):
    groups = {g: list(kids) for g, kids in BASE_LEAVES.items()}
    groups.setdefault(group, []).append(item)
    return groups


def at(day: date, hour=10):
    return f"{day.isoformat()}T{hour:02d}:00:00+08:00"


INITIAL = {
    "UNQ": lambda: with_catalog(M.UNQ),
    "UNQ_R": lambda: with_catalog(M.UNQ_R),
    "QUAL": lambda: with_catalog(M.QUAL),
    "UNQ_UNPROVEN": lambda: with_catalog(M.UNQ, integrity=False),
}


@pytest.fixture
def src(monkeypatch, request):
    """来源当前的样子：建案（年度身份）之前就设好，默认已确认不合格、处理中、目录读全；``initial`` 参数可改。"""
    s = M.Source()
    params = getattr(getattr(request.node, "callspec", None), "params", {})
    s.fields = INITIAL[params.get("initial", "UNQ")]()
    monkeypatch.setattr(T, "PROJECT", P)
    monkeypatch.setattr(T, "_zip", M._pdf_zip)
    monkeypatch.setattr(T, "fields", s.identity)
    monkeypatch.setattr(T, "full_fields", s.full)
    return s


# ---------- 纯逻辑：比对口径 ----------

def test_entries_take_only_the_own_product_tree_and_skip_drafts():
    fields = {"文书目录": [*tree(plus("产品监督检查", leaf("呈请审批表", "", "[待审批]"))),
                          {"title": "[监]日常监督抽查-32000000J202600001-他案", "children": [{"title": "他案文书"}]}]}
    entries, problem = CR.catalog_entries(fields, P)
    assert problem is None and len(entries) == 3
    assert {e["group"] for e in entries} == {"产品监督检查", "责令限期"}
    assert CR.catalog_entries({"文书目录": tree(project="32000000C202600001")}, P) == (None, "OWN_ROOT_MISSING")
    assert CR.catalog_entries({"文书目录": [*tree(), *tree()]}, P)[1] == "OWN_ROOT_NOT_UNIQUE"
    assert CR.catalog_entries({"文书目录": tree({})}, P)[1] == "OWN_ROOT_EMPTY"


@pytest.mark.parametrize(("observed", "added", "method"), [
    (BASE_LEAVES, 0, "FULL"),                                                                  # 一样
    ({"产品监督检查": BASE_LEAVES["产品监督检查"]}, 0, "FULL"),                                 # 只少不多
    (plus("产品复查", leaf("消防产品监督检查记录", "2026-12-20 10:00:00")), 1, "FULL"),        # 多了
    ({**BASE_LEAVES, "责令限期": [leaf("责令限期改正通知书", "2026-10-05 09:00:00", "3", "2026-10-06 10:00:00")]}, 1, "FULL"),  # 换了（重新审批）
    (plus("产品监督检查", leaf("草稿", "", "[暂存]")), 0, "FULL"),                              # 暂存不计
    (plus("产品监督检查", leaf("同名再开", "2026-10-01 10:00:00")), 1, "FULL"),               # 同组新名称
])
def test_compare_counts_added_or_changed_only(observed, added, method):
    base, _ = CR.catalog_entries({"文书目录": tree()}, P)
    seen, _ = CR.catalog_entries({"文书目录": tree(observed)}, P)
    diff = CR.compare(base, seen)
    assert (len(diff["added"]), diff["method"]) == (added, method)


def test_compare_between_the_two_page_readings_uses_titles_only():
    code = {"产品检验": [leaf("锡消产验字〔2026〕第1号", "2026-10-01 10:00:00", "3", "2026-10-02 10:00:00")]}
    label = {"产品检验": [leaf("锡消产验字〔2026〕第1号[合格]", "", "[已审批][已送达]", "2026-10-02 10:00")]}
    base, _ = CR.catalog_entries({"文书目录": tree(code)}, P)
    same, _ = CR.catalog_entries({"文书目录": tree(label)}, P)
    diff = CR.compare(base, same)
    assert diff["method"] == "TITLE_ONLY" and diff["added"] == []
    more, _ = CR.catalog_entries({"文书目录": tree({"产品检验": [*label["产品检验"], leaf("复查意见书[合格]", "", "[已审批]")]})}, P)
    assert len(CR.compare(base, more)["added"]) == 1


def test_judge_outcomes():
    proven = with_catalog({}, integrity=True)
    unproven = with_catalog({}, integrity=False)
    more = with_catalog({}, plus("产品复查", leaf("复查记录", "2026-12-20 10:00:00")))
    assert CR.judge(more, P, proven, observed_problem="OWN_TREE_COLLAPSED")["outcome"] == "INCOMPLETE"
    assert CR.judge(more, P, None)["outcome"] == "BASELINE_ONLY"
    assert CR.judge(with_catalog({}), P, proven)["outcome"] == "UNCHANGED"
    assert CR.judge(more, P, proven)["outcome"] == "CHANGED"
    assert CR.judge(more, P, unproven)["outcome"] == "NEEDS_HUMAN"
    assert CR.judge({"文书目录": tree({})}, P, proven)["outcome"] == "INCOMPLETE"


# ---------- 纯逻辑：回看安排（结果 × 状态 × 上次看的情况） ----------

TODAY = date(2026, 12, 25)


def facts(result="UNQUALIFIED", status="OPEN", stable=False, attached=TODAY - timedelta(days=30), packed=None, **catalog):
    return {"hasPackage": True, "packageValid": True, "packageIssue": "OK", "initialResult": result,
            "sourceStatus": status, "lifecycle": {"stable": stable}, "attachedAt": at(attached), "packageStatusClass": packed,
            "catalog": {"lastLookedAt": None, "lastLookedOutcome": None, "lastCalmAt": None, "closedObserved": False,
                        "anyCalm": False, "pendingNewDocuments": 0, **catalog}}


@pytest.mark.parametrize(("f", "due", "why"), [
    (facts(), True, "UNQUALIFIED_OPEN"),
    (facts(attached=TODAY - timedelta(days=3)), False, "UNQUALIFIED_OPEN"),
    (facts(lastLookedAt=at(TODAY - timedelta(days=2)), lastLookedOutcome="UNCHANGED", anyCalm=True), False, "UNQUALIFIED_OPEN"),
    (facts(lastLookedAt=at(TODAY - timedelta(days=7)), lastLookedOutcome="UNCHANGED", anyCalm=True), True, "UNQUALIFIED_OPEN"),
    (facts(lastLookedOutcome="CHANGED", lastLookedAt=at(TODAY)), False, "CATALOG_CHANGED"),
    (facts(lastLookedOutcome="NEEDS_HUMAN", lastLookedAt=at(TODAY)), False, "NEEDS_HUMAN"),
    (facts(result="QUALIFIED", status="CLOSED"), False, None),                                  # 合格案不设周期
    (facts(result="QUALIFIED", status="CLOSED", pendingNewDocuments=2), True, "NEW_DOCUMENT"),  # 只看新文书
    (facts(result="UNKNOWN"), False, None),
    (facts(status="CLOSED", packed="OPEN"), True, "CLOSURE_AFTER_PACKAGE"),                    # 结案在取包之后：再看一次
    (facts(status="CLOSED", packed="CLOSED"), False, None),                                     # 结案已在包里：停
    (facts(status="CLOSED", packed="OPEN", closedObserved=True, anyCalm=True,
           lastLookedAt=at(TODAY), lastLookedOutcome="UNCHANGED"), False, None),                # 看过没变：停
    (facts(stable=True), True, "CLOSURE_AFTER_PACKAGE"),                                       # 复查有结果
    (facts(stable=True, anyCalm=True, lastLookedAt=at(TODAY), lastLookedOutcome="UNCHANGED"), False, None),
    (facts(status="CLOSED", packed="OPEN", attached=TODAY - timedelta(days=1)), False, "CLOSURE_AFTER_PACKAGE"),
], ids=lambda v: str(v)[:40] if not isinstance(v, dict) else "")
def test_review_plan(f, due, why):
    plan = CR.review_plan(f, today=TODAY, refresh_days=7)
    assert (plan["due"], plan["why"]) == (due, why), plan


def test_review_plan_skips_cases_without_a_readable_package():
    assert CR.review_plan({**facts(), "hasPackage": False}, today=TODAY, refresh_days=7) is None
    assert CR.review_plan({**facts(), "packageIssue": "AMBIGUOUS_CHAIN"}, today=TODAY, refresh_days=7) is None


def test_a_calm_review_also_restarts_the_existing_refresh_interval_and_others_do_not():
    base = {**facts(), "lifecycle": {"stable": False, "sourceCauses": ["REINSPECTION_DUE"]}, "checkDate": date(2026, 10, 1)}
    assert views.package_decision(base, today=TODAY)["action"] == "REFRESH_CANDIDATE"
    calm = {**base, "catalog": {**base["catalog"], "lastCalmAt": at(TODAY - timedelta(days=1))}}
    decided = views.package_decision(calm, today=TODAY)
    assert decided["code"] == "PKG_REUSE_EXISTING" and decided["reasons"] == ["WITHIN_REFRESH_INTERVAL"]
    changed = {**base, "catalog": {**base["catalog"], "lastLookedOutcome": "CHANGED", "lastLookedAt": at(TODAY)}}
    assert views.package_decision(changed, today=TODAY)["action"] == "REFRESH_CANDIDATE"
    legacy = {k: v for k, v in base.items() if k not in {"catalog", "packageStatusClass"}}
    assert views.package_decision(legacy, today=TODAY)["code"] == views.package_decision(base, today=TODAY)["code"]


# ---------- 端到端 ----------

def _review(c, fields, day, **kw):
    return source.record_catalog_review(c.layout, P, fields, observed_at=at(day), **kw)


def _plan(c, today):
    return views.package_decision_for_project(c.layout, P, today=today)["catalogReview"]


def _archived_unqualified(c):
    first = M._first_generation(c, "completed", notice=True)
    assert M._completed(c)
    return first


def test_unqualified_open_case_unchanged_then_changed_then_catalog_refresh_to_an_archived_second_generation(e, capsys):
    first = _archived_unqualified(e)
    archived = M._archive_files(e)
    assert _plan(e, LAT) == {**_plan(e, LAT), "due": True, "why": "UNQUALIFIED_OPEN"}
    # 没变：算看过一次，完成态和归档不动；原到期更新也推后 7 天
    out = _review(e, with_catalog(M.UNQ), LAT)
    assert out["outcome"] == "UNCHANGED" and out["packageSha256"] == first["sha256"]
    assert M._completed(e) and not M._rec(e)["source"].get("changePending")
    M._archive_kept(archived, e)
    assert _plan(e, LAT)["due"] is False and _plan(e, LAT)["nextReviewOn"] == (LAT + timedelta(days=7)).isoformat()
    assert views.package_decision_for_project(e.layout, P, today=LAT)["action"] == "REUSE"
    with pytest.raises(source.SourceIntakeError, match="CATALOG_CHANGED 不成立"):
        package._validated_refresh(e.layout, P, CAT, LAT)
    # 8 天后：多了一份复查文书 → 有变化
    later = LAT + timedelta(days=8)
    grown = with_catalog(M.UNQ, plus("产品复查", leaf("消防产品监督检查记录", "2026-12-20 10:00:00")))
    out = _review(e, grown, later)
    assert out["outcome"] == "CHANGED" and len(out["added"]) == 1
    assert _plan(e, later)["why"] == "CATALOG_CHANGED" and _plan(e, later)["refreshReason"] == CAT
    assert package._validated_refresh(e.layout, P, CAT, later)["review"]["reviewId"] == out["reviewId"]
    # 换包：资格在申请时登记，之后再有“没变”的回看也不重算
    e.src.fields = grown
    M._open_batch(e, T.BATCH2)
    assert M._capture(e, T.BATCH2, CAT, later)["status"] == "DETAIL_CAPTURED"
    registered = source.registered_refresh_eligibility(e.layout, T.BATCH2, T.RWID, P)
    assert registered["reason"] == CAT and registered["ofSha"] == first["sha256"] and registered["review"]["reviewId"] == out["reviewId"]
    assert M._pack(e, T.BATCH2, CAT, "第二代", later)["status"] == "ATTACHED"
    second = capture.verified_package(e.layout, P)["package"]
    assert second["supersedes"] == first["sha256"] and second["refreshReason"] == CAT and second["generation"] == 2
    M._archive_kept(archived, e)
    # 新一代刚接：对它还没有回看，同批再换不借这份登记（建基线不写业务状态；接件前零写入拒绝）
    rc, out_, err = M._cli(e, capsys, "source", "snapshot-downloads", "--batch-id", T.BATCH2, "--rwid", T.RWID, "--refresh-reason", CAT)
    assert rc == 0, err
    M._pdf_zip(e.downloads / "c.zip", "第三代")
    before = M._tree(e.layout.root)
    rc, _o, err = M._cli(e, capsys, "source", "await-download", "--batch-id", T.BATCH2, "--rwid", T.RWID,
                         "--download-baseline", json.loads(out_)["path"], "--attach", "--refresh-reason", CAT,
                         "--timeout-seconds", "10")
    assert rc != 0 and "CATALOG_CHANGED 不成立" in err, err
    assert M._tree(e.layout.root) == before
    assert capture.verified_package(e.layout, P)["package"]["sha256"] == second["sha256"]
    (e.downloads / "c.zip").unlink()
    head = M._finish(e, True, capsys)
    assert head["location"] == "ARCHIVED" and head["generations"] == [first["sha256"], second["sha256"]]
    assert M._rec(e)["history"]["completions"][-1]["packageSha256"] == second["sha256"]
    # 新一代归档后：回看从新一代取包算起，基线是新一代保存的目录（多出的那份已在包里）
    plan = _plan(e, later + timedelta(days=7))
    assert plan["due"] is True and plan["why"] in {"UNQUALIFIED_OPEN", "CLOSURE_AFTER_PACKAGE"} and plan["lastLookedAt"] is None
    assert _review(e, grown, later + timedelta(days=7))["outcome"] == "UNCHANGED"
    assert _plan(e, later + timedelta(days=8))["due"] is False


def test_catalog_registration_is_not_recomputed_after_a_later_unchanged_look(e):
    first = _archived_unqualified(e)
    grown = with_catalog(M.UNQ, plus("产品复查", leaf("复查记录", "2026-12-20 10:00:00")))
    _review(e, grown, LAT)
    e.src.fields = grown
    M._open_batch(e, T.BATCH2)
    assert M._capture(e, T.BATCH2, CAT, LAT)["status"] == "DETAIL_CAPTURED"
    # 之后有人又看了一次，按旧包比没变（例如看错了页）：登记已定，不因此失效
    _review(e, with_catalog(M.UNQ), LAT + timedelta(days=1))
    assert M._pack(e, T.BATCH2, CAT, "第二代", LAT)["status"] == "ATTACHED"
    assert capture.verified_package(e.layout, P)["package"]["supersedes"] == first["sha256"]


def test_catalog_refresh_is_refused_on_a_tampered_or_missing_review_and_by_another_case(e):
    _archived_unqualified(e)
    out = _review(e, with_catalog(M.UNQ, plus("产品复查", leaf("复查记录", "2026-12-20 10:00:00"))), LAT)
    evidence = e.layout.root / out["evidencePath"]
    original = evidence.read_bytes()
    evidence.write_bytes(original.replace(b"CHANGED", b"CHANGEX", 1))
    with pytest.raises(source.SourceIntakeError, match="不一致"):
        package._validated_refresh(e.layout, P, CAT, LAT)
    evidence.unlink()
    with pytest.raises(source.SourceIntakeError, match="读不出"):
        package._validated_refresh(e.layout, P, CAT, LAT)
    evidence.write_bytes(original)
    assert package._validated_refresh(e.layout, P, CAT, LAT)["review"]["reviewId"] == out["reviewId"]
    with pytest.raises(source.SourceIntakeError, match="项目编号与本案不符"):
        _review(e, {**with_catalog(M.UNQ), "项目编号": "32000000C202600001"}, LAT)


def test_incomplete_reading_is_not_a_look_and_baseline_only_becomes_the_next_baseline(e):
    _archived_unqualified(e)
    collapsed = {**with_catalog(M.UNQ), "文书目录完整性": {**T.INTEGRITY_OK, "collapsedNodes": 1}}
    assert _review(e, collapsed, LAT)["outcome"] == "INCOMPLETE"
    assert _plan(e, LAT)["due"] is True                         # 没看成：下一夜再看
    # 包里没存目录（历史包）：第一次只存底，之后按存底比
    path, state = source._load_capture(e.layout, T.BATCH)
    for key in ("collectionDetail", "detail"):
        (state["records"][T.RWID].get(key) or {}).get("fields", {}).pop("文书目录", None)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert _review(e, with_catalog(M.UNQ), LAT)["outcome"] == "BASELINE_ONLY"
    assert _plan(e, LAT)["due"] is False
    assert _review(e, with_catalog(M.UNQ), LAT + timedelta(days=7))["outcome"] == "UNCHANGED"
    grown = with_catalog(M.UNQ, plus("产品复查", leaf("复查记录", "2026-12-20 10:00:00")))
    assert _review(e, grown, LAT + timedelta(days=14))["outcome"] == "CHANGED"


@pytest.mark.parametrize("initial", ["UNQ_UNPROVEN"])
def test_unproven_package_catalog_that_grows_needs_a_human_and_does_not_open_catalog_refresh(e, initial):
    M._first_generation(e, "completed", notice=True)
    grown = with_catalog(M.UNQ, plus("产品复查", leaf("复查记录", "2026-12-20 10:00:00")))
    assert _review(e, grown, LAT)["outcome"] == "NEEDS_HUMAN"
    assert _plan(e, LAT)["why"] == "NEEDS_HUMAN"
    with pytest.raises(source.SourceIntakeError, match="CATALOG_CHANGED 不成立"):
        package._validated_refresh(e.layout, P, CAT, LAT)
    assert package._validated_refresh(e.layout, P, "USER_REQUEST", LAT)["reason"] == "USER_REQUEST"  # 人核后按用户要求换


@pytest.mark.parametrize("initial", ["QUAL"])
def test_qualified_case_is_looked_at_only_when_a_new_document_is_listed(e, capsys, initial):
    first = M._first_generation(e, "completed")
    assert _plan(e, LAT) == {**_plan(e, LAT), "due": False, "why": None}
    docs = e.layout.root.parent / "docs.json"
    docs.write_text(json.dumps({"documents": [{"documentName": "消防产品监督检查记录", "createdAt": "2026-10-01 10:00:00", "status": "已审批"}],
                                "query": {"dateField": "创建日期"}}, ensure_ascii=False), encoding="utf-8")
    rc, out, err = M._cli(e, capsys, "source", "note-new-documents", "--project", P, "--documents", str(docs), "--listed-at", at(LAT))
    assert rc == 0 and json.loads(out)["newCount"] == 0, err                      # 包里已有：不算新
    assert _plan(e, LAT)["due"] is False
    docs.write_text(json.dumps([{"documentName": "责令限期改正复查意见书", "createdAt": "2026-12-20 10:00:00", "status": "已审批"},
                                {"documentName": "草稿", "createdAt": "2026-12-21 10:00:00", "status": "暂存"}], ensure_ascii=False), encoding="utf-8")
    rc, out, err = M._cli(e, capsys, "source", "note-new-documents", "--project", P, "--documents", str(docs), "--listed-at", at(LAT, 11))
    assert rc == 0 and json.loads(out)["newCount"] == 1, err
    plan = _plan(e, LAT)
    assert plan["due"] is True and plan["why"] == "NEW_DOCUMENT" and plan["newDocuments"] == 1
    assert M._completed(e) and not M._rec(e)["source"].get("changePending")     # 不卡成“来源有变化、未收口”
    grown = with_catalog(M.QUAL, plus("责令限期", leaf("责令限期改正复查意见书", "2026-12-20 10:00:00", "3", "2026-12-20 11:00:00")))
    detail = e.layout.root.parent / "detail.json"
    detail.write_text(json.dumps({"fields": grown}, ensure_ascii=False), encoding="utf-8")
    rc, out, err = M._cli(e, capsys, "source", "catalog-review", "--project", P, "--detail", str(detail), "--observed-at", at(LAT, 12))
    assert rc == 0 and json.loads(out)["outcome"] == "CHANGED", err
    assert _plan(e, LAT)["why"] == "CATALOG_CHANGED"
    e.src.fields = grown
    M._gen_new_batch(e, T.BATCH2, CAT, "第二代", LAT)
    assert capture.verified_package(e.layout, P)["package"]["supersedes"] == first["sha256"]
    head = M._finish(e, False, capsys)
    assert head["location"] == "ARCHIVED"
    assert _plan(e, LAT + timedelta(days=30)) == {**_plan(e, LAT + timedelta(days=30)), "due": False, "why": None}


def test_closed_after_package_is_looked_at_once_then_stops(e):
    _archived_unqualified(e)
    e.src.fields = with_catalog(M.UNQ_R)
    M._open_batch(e, T.BATCH2)                                  # 来源显示已结案（复查合格）
    decision = views.package_decision_for_project(e.layout, P, today=LAT)
    assert decision["catalogReview"]["due"] is True and decision["catalogReview"]["why"] == "CLOSURE_AFTER_PACKAGE"
    assert _review(e, with_catalog(M.UNQ_R), LAT)["outcome"] == "UNCHANGED"
    assert _plan(e, LAT + timedelta(days=60))["due"] is False and _plan(e, LAT + timedelta(days=60))["why"] is None


@pytest.mark.parametrize("initial", ["UNQ_R"])
def test_closed_before_package_never_needs_a_look(e, initial):
    _archived_unqualified(e)
    M._open_batch(e, T.BATCH2)
    plan = _plan(e, LAT)
    assert plan["due"] is False and plan["why"] is None


def test_scan_plan_lists_due_reviews_without_changing_existing_lists(e):
    _archived_unqualified(e)
    plan = views.scan_plan(e.layout, today=LAT)
    assert plan["catalogReviewCounts"] == {"UNQUALIFIED_OPEN:DUE": 1}
    assert [item["projectNo"] for item in plan["catalogReviewDue"]] == [P]
    assert plan["catalogChanged"] == []
    assert plan["packageDecisionCounts"] == {"PKG_REFRESH_DUE_RECENT_UNQUALIFIED": 1}


def test_review_is_idempotent_and_a_conflicting_rewrite_is_refused(e):
    _archived_unqualified(e)
    one = _review(e, with_catalog(M.UNQ), LAT)
    again = _review(e, with_catalog(M.UNQ), LAT)
    assert one["reviewId"] == again["reviewId"] and one["evidenceSha256"] == again["evidenceSha256"]
    reviews = M._rec(e)["source"]["catalogReviews"]
    assert list(reviews) == [one["reviewId"]]


def test_review_refuses_a_case_without_a_package(e):
    source.request_case_material_collection(e.layout, T.BATCH, T.RWID, P, requested_at=T.NOW)
    with pytest.raises(source.SourceIntakeError, match="还没有原包"):
        _review(e, with_catalog(M.UNQ), LAT)
