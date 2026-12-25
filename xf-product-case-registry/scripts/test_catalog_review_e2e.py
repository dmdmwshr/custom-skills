"""事项179 回看办法：目录回看、新文书登记、“目录有变化”换包（CATALOG_CHANGED）。

测试目录按真实存底的形态构造（2026-12-25 只读统计 901 个有包记录）：
- 标签式（多数）：状态是方括号标签（[已审批]、[已审批][已送达]…），**没有创建时间**，只有部分条目有审批日期（到分钟）；
- 码值式：状态是数字码（0、3…），有创建时间（到秒），已审批的有审批日期（到秒）；
- 附件等条目状态、时间全空；名称可带 [合格]、[抽样送检] 一类尾注；同名文书可重复出现；
- 存了目录但没有本案 [产] 根（22 案），或根本没存目录。
端到端从真实的接件、整理、核验归档造出起点，用可替换的“现在”模拟过了几天。只用合成编号与合成 PDF，不联网。"""

from __future__ import annotations

import json
import shutil
from datetime import date, datetime, timedelta

import pytest

from scripts import capture_source_case as capture
from scripts import catalog_review as CR
from scripts import ledger_views as views
from scripts import package_source_case as package
from scripts import source_intake as source
from scripts import test_known_case_collection as T
from scripts import test_refresh_matrix_e2e as M
from scripts import amendment
from scripts.test_known_case_collection import case  # noqa: F401  (夹具)
from scripts.test_refresh_matrix_e2e import _offline, e  # noqa: F401  (夹具；src 在本文件按起点改写)

P = M.P
CAT = "CATALOG_CHANGED"


# ---------- 真实形态的目录 ----------

def lab(title, status="[已审批]", approval="2026-10-02 10:00"):
    """标签式条目：没有创建时间。"""
    return {"title": title, "createdAt": "", "approvalDate": approval, "status": status, "currentProject": None, "children": []}


def code(title, created="2026-10-01 10:00:00", status="3", approval="2026-10-01 11:00:00"):
    """码值式条目：有创建时间。"""
    return {"title": title, "createdAt": created, "approvalDate": approval, "status": status, "currentProject": None, "children": []}


def blank(title):
    return {"title": title, "createdAt": "", "approvalDate": "", "status": "", "currentProject": None, "children": []}


LABEL = {
    "产品监督检查": [lab("消防产品监督检查记录(编号：〔2026〕第1号)"), lab("锡消产判字〔2026〕第1号[无异议]"),
                    lab("呈请现场检查判定不合格审批表")],
    "责令限期": [lab("锡消限字〔2026〕第1号", "[已审批][已送达]")],
    "附件": [blank("消防产品监督检查记录"), blank("消防产品监督检查记录")],    # 同名附件两份
    "卷内备考表": [lab("卷内备考表", "[待审批]", "")],                          # 待审批：不计
}
CODES = {
    "产品监督检查": [code("消防产品监督检查记录(编号：〔2026〕第1号)", status="0", approval=""),
                    code("锡消产判字〔2026〕第1号", "2026-10-01 10:30:00")],
    "责令限期": [code("锡消限字〔2026〕第1号", "2026-10-05 09:00:00")],
}


def tree(groups, project=P):
    return [{"title": f"[产]监督检查-{project}-1", "currentProject": True, "createdAt": "2026-10-01 09:00:00",
             "approvalDate": "", "status": "5",
             "children": [{"title": g, "createdAt": "", "approvalDate": "", "status": "", "currentProject": None, "children": kids}
                          for g, kids in groups.items()]}]


def grown(groups, group, item):
    out = {g: list(kids) for g, kids in groups.items()}
    out.setdefault(group, []).append(item)
    return out


def with_catalog(base, groups=LABEL, integrity=True, own_root=True):
    out = {**base, "文书目录": tree(groups) if own_root else
           [{"title": "[监]日常监督抽查-32000000J202600001-合成他案", "currentProject": False, "children": [{"title": "他案文书"}]}]}
    if integrity:
        out["文书目录完整性"] = dict(T.INTEGRITY_OK)
    return out


def with_created(groups):
    """以后读数器改读“创建日期”：每个条目都补上日期（存底里没有）。"""
    return {g: [{**kid, "createdAt": kid["createdAt"] or "2026-10-01"} for kid in kids] for g, kids in groups.items()}


RECHECK = lab("消防产品监督检查记录(编号：〔2026〕第9号)", approval="2026-12-20 10:00")


# ---------- 纯逻辑：比对口径（真实形态） ----------

def entries(groups):
    return CR.catalog_entries({"文书目录": tree(groups)}, P)[0]


def test_entries_take_only_the_own_product_tree_and_skip_drafts():
    got = entries(LABEL)
    assert len(got) == 6 and "卷内备考表" not in {e["group"] for e in got}
    assert CR.catalog_entries({"文书目录": tree(LABEL, project="32000000C202600001")}, P) == (None, "OWN_ROOT_MISSING")
    assert CR.catalog_entries({"文书目录": [*tree(LABEL), *tree(LABEL)]}, P)[1] == "OWN_ROOT_NOT_UNIQUE"
    assert CR.catalog_entries({"文书目录": tree({})}, P)[1] == "OWN_ROOT_EMPTY"


@pytest.mark.parametrize(("base", "observed", "added"), [
    (LABEL, LABEL, 0),                                                            # 一样
    (LABEL, with_created(LABEL), 0),                                               # 读数器补读到创建日期：不算变
    (CODES, {g: [{**k, "createdAt": k["createdAt"][:10]} for k in kids] for g, kids in CODES.items()}, 0),  # 只读到日期
    (CODES, {g: [{**k, "approvalDate": k["approvalDate"][:16]} for k in kids] for g, kids in CODES.items()}, 0),  # 审批日期到分钟
    (LABEL, {g: kids for g, kids in LABEL.items() if g != "责令限期"}, 0),          # 只少不多
    (LABEL, grown(LABEL, "产品复查", RECHECK), 1),                                  # 多了
    (LABEL, grown(LABEL, "附件", blank("消防产品监督检查记录")), 1),                 # 同名附件多一份
    (LABEL, {**LABEL, "责令限期": [lab("锡消限字〔2026〕第1号", "[已审批][已送达]", "2026-12-01 10:00")]}, 1),  # 重新审批
    (LABEL, {**LABEL, "卷内备考表": [lab("卷内备考表", "[已审批]", "2026-12-01 10:00")]}, 1),  # 待审批转正式
    (LABEL, grown(LABEL, "产品复查", lab("草稿", "[暂存]", "")), 0),                # 暂存不计
    (CODES, grown(CODES, "产品复查", code("复查记录", "2026-12-20 10:00:00")), 1),
])
def test_compare_on_real_shapes(base, observed, added):
    diff = CR.compare(entries(base), entries(observed))
    assert (len(diff["added"]), diff["method"]) == (added, "FULL"), diff


def test_compare_between_the_two_status_styles_uses_titles_without_trailing_marks():
    code_style = {"产品检验": [code("锡消产验字〔2026〕第1号")]}
    label_style = {"产品检验": [lab("锡消产验字〔2026〕第1号[合格]", "[已审批][已送达]")]}
    diff = CR.compare(entries(code_style), entries(label_style))
    assert diff["method"] == "TITLE_ONLY" and diff["added"] == []
    more = grown(label_style, "产品检验", lab("复查意见书[合格]"))
    assert len(CR.compare(entries(code_style), entries(more))["added"]) == 1


def test_judge_outcomes():
    proven = with_catalog({})
    unproven = with_catalog({}, integrity=False)
    more = with_catalog({}, grown(LABEL, "产品复查", RECHECK))
    assert CR.judge(more, P, proven, observed_problem="OWN_TREE_COLLAPSED")["outcome"] == "INCOMPLETE"
    assert CR.judge(with_catalog({}, own_root=False), P, proven)["outcome"] == "INCOMPLETE"
    assert CR.judge(more, P, None)["outcome"] == "BASELINE_ONLY"
    assert CR.judge(more, P, None, after_change=True)["outcome"] == "NEEDS_HUMAN"
    dated = CR.judge(more, P, None, package_day="2026-11-01")                    # 有条目日期晚于取包
    assert dated["outcome"] == "NEEDS_HUMAN" and dated["datedAfterPackage"] == ["2026-12-20"]
    assert CR.judge(with_catalog({}), P, None, package_day="2026-11-01")["outcome"] == "BASELINE_ONLY"
    assert CR.judge(more, P, with_catalog({}, own_root=False))["outcome"] == "BASELINE_ONLY"  # 存底没有本案根：不可用
    assert CR.judge(with_catalog({}, with_created(LABEL)), P, proven)["outcome"] == "UNCHANGED"
    assert CR.judge(more, P, proven)["outcome"] == "CHANGED"
    assert CR.judge(more, P, unproven)["outcome"] == "NEEDS_HUMAN"
    assert CR.judge(more, P, proven, refresh_possible=False)["reason"] == "NO_CAPTURE_PACKAGE_TO_REFRESH"


def test_new_documents_on_real_shapes():
    known = CR.known_document_keys([with_catalog({})], P)
    listed = [{"documentName": "锡消产判字〔2026〕第1号", "createdAt": "2026-10-01 10:30:00", "status": "已审批"},
              {"documentName": "锡消限字〔2026〕第1号", "createdAt": "2026-10-05", "status": "已审批"},
              {"documentName": "消防产品监督检查记录", "createdAt": "2026-10-01 10:00:00", "status": ""}]
    assert CR.new_documents(listed, known) == []                                 # 存底没有创建时间：按名称和份数认出
    extra = [*listed, {"documentName": "消防产品监督检查记录", "createdAt": "2026-10-01"},
             {"documentName": "消防产品监督检查记录", "createdAt": "2026-12-20"}]   # 附件存底两份，清单三份
    assert [d["createdAt"] for d in CR.new_documents(extra, known)] == ["2026-12-20"]
    assert CR.new_documents([{"documentName": "草稿", "status": "暂存"}], known) == []
    code_known = CR.known_document_keys([with_catalog({}, CODES)], P)
    assert CR.new_documents([{"documentName": "锡消限字〔2026〕第1号", "createdAt": "2026-10-05 09:00:00"}], code_known) == []
    assert len(CR.new_documents([{"documentName": "锡消限字〔2026〕第1号", "createdAt": "2026-12-05 09:00:00"}], code_known)) == 1


# ---------- 纯逻辑：回看安排 ----------

TODAY = date(2026, 12, 25)


def at(day: date, hour=10):
    return f"{day.isoformat()}T{hour:02d}:00:00+08:00"


def facts(result="UNQUALIFIED", status="OPEN", stable=False, attached=TODAY - timedelta(days=30), packed=None, **catalog):
    base = {"lastLookedAt": None, "lastLookedOutcome": None, "lastComparedOutcome": None, "needsHuman": False,
            "lastCalmAt": None, "closedObserved": False, "anyCalm": False, "pendingNewDocuments": 0}
    return {"hasPackage": True, "packageValid": True, "packageIssue": "OK", "initialResult": result,
            "sourceStatus": status, "lifecycle": {"stable": stable}, "attachedAt": at(attached), "packageStatusClass": packed,
            "catalog": {**base, **catalog}}


def reviews(*items):
    """(结论, 距今天数) → 水位 source 片段。"""
    return {"catalogReviews": {f"r{i}": {"reviewId": f"r{i}", "packageSha256": "sha256:x", "outcome": o,
                                          "reviewedAt": at(TODAY - timedelta(days=d)),
                                          "observedStatusClass": "CLOSED" if closed else "OPEN"}
                               for i, (o, d, *closed) in enumerate(items)}}


@pytest.mark.parametrize(("f", "due", "why"), [
    (facts(), True, "UNQUALIFIED_OPEN"),
    (facts(attached=TODAY - timedelta(days=3)), False, "UNQUALIFIED_OPEN"),
    (facts(lastLookedAt=at(TODAY - timedelta(days=7)), lastLookedOutcome="UNCHANGED", anyCalm=True), True, "UNQUALIFIED_OPEN"),
    (facts(lastComparedOutcome="CHANGED", lastLookedAt=at(TODAY)), False, "CATALOG_CHANGED"),
    (facts(needsHuman=True, lastLookedAt=at(TODAY)), False, "NEEDS_HUMAN"),
    (facts(result="QUALIFIED", status="CLOSED"), False, None),
    (facts(result="QUALIFIED", status="CLOSED", pendingNewDocuments=2), True, "NEW_DOCUMENT"),
    (facts(status="CLOSED", packed="OPEN"), True, "CLOSURE_AFTER_PACKAGE"),
    (facts(status="CLOSED", packed="CLOSED"), False, None),
    (facts(status="CLOSED", packed="OPEN", closedObserved=True, anyCalm=True, lastLookedAt=at(TODAY)), False, None),
    # 只存底不满足停看条件：7 天后照旧到期
    (facts(status="CLOSED", packed="OPEN", lastLookedAt=at(TODAY - timedelta(days=7)), lastLookedOutcome="BASELINE_ONLY"),
     True, "CLOSURE_AFTER_PACKAGE"),
    (facts(stable=True), True, "CLOSURE_AFTER_PACKAGE"),
    (facts(stable=True, anyCalm=True, lastLookedAt=at(TODAY)), False, None),
], ids=lambda v: str(v)[:40] if not isinstance(v, dict) else "")
def test_review_plan(f, due, why):
    plan = CR.review_plan(f, today=TODAY, refresh_days=7)
    assert (plan["due"], plan["why"]) == (due, why), plan


def test_baseline_only_is_not_unchanged_in_the_facts():
    notes = {"newDocumentNotes": {"n": {"noteId": "n", "packageSha256": "x", "notedAt": at(TODAY - timedelta(days=2)), "newCount": 1}}}
    f = CR.review_facts({**reviews(("BASELINE_ONLY", 1, True)), **notes}, "x")
    assert f["lastLookedOutcome"] == "BASELINE_ONLY" and f["lastCalmAt"] is None and not f["anyCalm"]
    assert f["closedObserved"] is False and f["pendingNewDocuments"] == 1           # 不清新文书提醒
    f = CR.review_facts({**reviews(("UNCHANGED", 1, True)), **notes}, "x")
    assert f["anyCalm"] and f["closedObserved"] and f["pendingNewDocuments"] == 0
    sticky = CR.review_facts(reviews(("NEEDS_HUMAN", 3), ("UNCHANGED", 1)), "x")
    assert sticky["needsHuman"] is True                                          # 要人核不被后来的“没变”盖掉
    assert CR.review_facts(reviews(("NEEDS_HUMAN", 3), ("CHANGED", 1)), "x")["needsHuman"] is False


def test_only_a_compared_unchanged_look_restarts_the_existing_refresh_interval():
    base = {**facts(), "lifecycle": {"stable": False, "sourceCauses": ["REINSPECTION_DUE"]}, "checkDate": date(2026, 10, 1)}
    assert views.package_decision(base, today=TODAY)["action"] == "REFRESH_CANDIDATE"
    for outcome, action in (("UNCHANGED", "REUSE"), ("BASELINE_ONLY", "REFRESH_CANDIDATE"),
                            ("NEEDS_HUMAN", "REFRESH_CANDIDATE"), ("CHANGED", "REFRESH_CANDIDATE")):
        catalog = CR.review_facts(reviews((outcome, 1)), "x")
        assert views.package_decision({**base, "catalog": catalog}, today=TODAY)["action"] == action, outcome
    legacy = {k: v for k, v in base.items() if k not in {"catalog", "packageStatusClass"}}
    assert views.package_decision(legacy, today=TODAY)["code"] == views.package_decision(base, today=TODAY)["code"]


# ---------- 端到端夹具 ----------

INITIAL = {
    "UNQ": lambda: with_catalog(M.UNQ),
    "UNQ_CODE": lambda: with_catalog(M.UNQ, CODES),
    "UNQ_R": lambda: with_catalog(M.UNQ_R),
    "QUAL": lambda: with_catalog(M.QUAL),
    "UNQ_UNPROVEN": lambda: with_catalog(M.UNQ, integrity=False),
    "UNQ_NOROOT": lambda: {**with_catalog(M.UNQ), "文书目录": [*with_catalog(M.UNQ, own_root=False)["文书目录"],
                                                          {"title": "[产]监督检查-1", "children": [{"title": "合成检查记录"}]}]},
}


@pytest.fixture
def src(monkeypatch, request):
    """来源当前的样子：建案（年度身份）之前就设好，默认已确认不合格、处理中、标签式目录读全；``initial`` 参数可改。"""
    s = M.Source()
    params = getattr(getattr(request.node, "callspec", None), "params", {})
    s.fields = INITIAL[params.get("initial", "UNQ")]()
    monkeypatch.setattr(T, "PROJECT", P)
    monkeypatch.setattr(T, "_zip", M._pdf_zip)
    monkeypatch.setattr(T, "fields", s.identity)
    monkeypatch.setattr(T, "full_fields", s.full)
    return s


@pytest.fixture
def clock(monkeypatch):
    """可替换的“现在”：clock(天数) 表示第 1 代取包之后过了几天（只影响回看与清单登记的时间上下限和到期判定的今天）。"""
    start = datetime.now(source.SHANGHAI)

    class Clock:
        days = 0

        def __call__(self, days):
            self.days = days
            monkeypatch.setattr(source, "_now", lambda: start + timedelta(days=days, hours=1))
            return self

        @property
        def today(self):
            return (start + timedelta(days=self.days, hours=1)).date()

        def at(self, hour_offset=0):
            return (start + timedelta(days=self.days, minutes=30 + hour_offset)).isoformat(timespec="seconds")

    return Clock()


def _review(c, clock, fields, **kw):
    return source.record_catalog_review(c.layout, P, fields, observed_at=clock.at(), **kw)


def _plan(c, clock):
    return views.package_decision_for_project(c.layout, P, today=clock.today)["catalogReview"]


def _archived(c):
    first = M._first_generation(c, "completed", notice=True)
    assert M._completed(c)
    return first


def _grow(base=M.UNQ, groups=LABEL):
    return with_catalog(base, grown(groups, "产品复查", RECHECK))


# ---------- 端到端：回看 → 换包 → 归档 ----------

def test_unchanged_then_changed_then_catalog_refresh_to_an_archived_second_generation(e, capsys, clock):
    first = _archived(e)
    archived = M._archive_files(e)
    clock(30)
    assert _plan(e, clock)["due"] is True and _plan(e, clock)["why"] == "UNQUALIFIED_OPEN"
    # 读数器以后补读到创建日期：没变，算看过一次；完成态和归档不动；原到期更新推后 7 天
    out = _review(e, clock, with_catalog(M.UNQ, with_created(LABEL)))
    assert out["outcome"] == "UNCHANGED" and out["packageSha256"] == first["sha256"]
    assert M._completed(e) and not M._rec(e)["source"].get("changePending")
    M._archive_kept(archived, e)
    assert _plan(e, clock)["due"] is False
    assert views.package_decision_for_project(e.layout, P, today=clock.today)["action"] == "REUSE"
    with pytest.raises(source.SourceIntakeError, match="CATALOG_CHANGED 不成立"):
        package._validated_refresh(e.layout, P, CAT, clock.today)
    clock(38)
    out = _review(e, clock, _grow())
    assert out["outcome"] == "CHANGED" and len(out["added"]) == 1
    assert _plan(e, clock)["why"] == "CATALOG_CHANGED" and _plan(e, clock)["refreshReason"] == CAT
    e.src.fields = _grow()
    M._open_batch(e, T.BATCH2)
    assert M._capture(e, T.BATCH2, CAT, clock.today)["status"] == "DETAIL_CAPTURED"
    registered = source.registered_refresh_eligibility(e.layout, T.BATCH2, T.RWID, P)
    assert registered["reason"] == CAT and registered["ofSha"] == first["sha256"] and registered["review"]["reviewId"] == out["reviewId"]
    assert M._pack(e, T.BATCH2, CAT, "第二代", clock.today)["status"] == "ATTACHED"
    second = capture.verified_package(e.layout, P)["package"]
    assert second["supersedes"] == first["sha256"] and second["refreshReason"] == CAT and second["generation"] == 2
    M._archive_kept(archived, e)
    # 同批再换第 3 代：本批登记只覆盖第 1 代，对第 2 代没有回看 → 建基线就零写入拒绝
    before = M._tree(e.layout.root), M._tree(e.downloads)
    rc, _o, err = M._cli(e, capsys, "source", "snapshot-downloads", "--batch-id", T.BATCH2, "--rwid", T.RWID, "--refresh-reason", CAT)
    assert rc != 0 and "CATALOG_CHANGED 不成立" in err, err
    assert (M._tree(e.layout.root), M._tree(e.downloads)) == before
    head = M._finish(e, True, capsys)
    assert head["location"] == "ARCHIVED" and head["generations"] == [first["sha256"], second["sha256"]]
    # 新一代：基线是它自己保存的目录（多出的那份已在包里）
    clock(46)
    assert _review(e, clock, _grow())["outcome"] == "UNCHANGED"


def test_catalog_registration_is_not_recomputed_after_a_later_unchanged_look(e, clock):
    first = _archived(e)
    clock(30)
    _review(e, clock, _grow())
    e.src.fields = _grow()
    M._open_batch(e, T.BATCH2)
    assert M._capture(e, T.BATCH2, CAT, clock.today)["status"] == "DETAIL_CAPTURED"
    clock(31)
    assert _review(e, clock, with_catalog(M.UNQ))["outcome"] == "UNCHANGED"      # 之后又看了一次（例如看错了页）
    assert M._pack(e, T.BATCH2, CAT, "第二代", clock.today)["status"] == "ATTACHED"
    assert capture.verified_package(e.layout, P)["package"]["supersedes"] == first["sha256"]


# ---------- CATALOG_CHANGED 的旁路 ----------

def _direct_attach(c, first, batch=T.BATCH):
    baseline = source.record_download_baseline(c.layout, batch, T.RWID, c.downloads,
                                               refresh_of_sha=first["sha256"], refresh_reason=CAT)
    path = c.downloads / "direct.zip"
    M._pdf_zip(path, "第二代")
    return source.attach_package(c.layout, batch, T.RWID, path, download_baseline=baseline,
                                 allowed_download_dir=c.downloads, stability_interval=0, sleep_fn=lambda _: None,
                                 refresh_of_sha=first["sha256"], refresh_reason=CAT)


@pytest.mark.parametrize("state", ["completed", "pending"])
def test_direct_function_calls_without_a_changed_review_are_refused_with_zero_writes(e, clock, state):
    first = M._first_generation(e, state, notice=True)
    clock(30)
    _review(e, clock, with_catalog(M.UNQ))                                      # 只有“没变”
    before = M._tree(e.layout.root), M._tree(e.downloads)
    with pytest.raises(source.SourceIntakeError, match="CATALOG_CHANGED 不成立"):
        _direct_attach(e, first)
    assert (M._tree(e.layout.root), M._tree(e.downloads)) == before


def test_hand_edited_registration_or_evidence_is_not_trusted(e, clock):
    first = _archived(e)
    clock(30)
    calm = _review(e, clock, with_catalog(M.UNQ))
    clock(31)
    changed = _review(e, clock, _grow())
    e.src.fields = _grow()
    M._open_batch(e, T.BATCH2)
    assert M._capture(e, T.BATCH2, CAT, clock.today)["status"] == "DETAIL_CAPTURED"
    # 1) 手改采集请求里的登记，指向“没变”的回看：登记不认，按被替换件本身的回看核（仍是 CHANGED，照常）
    path, state = source._load_capture(e.layout, T.BATCH2)
    elig = state["records"][T.RWID]["materialCollection"]["refreshEligibility"]
    elig["review"] = {**elig["review"], "reviewId": calm["reviewId"], "evidenceSha256": calm["evidenceSha256"]}
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert source.registered_refresh_eligibility(e.layout, T.BATCH2, T.RWID, P) is None
    # 2) 证据结论、摘要和水位一起改：按保存的读数重算不符，拒绝
    evidence_path = e.layout.root / changed["evidencePath"]
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    calm_evidence = json.loads((e.layout.root / calm["evidencePath"]).read_text(encoding="utf-8"))
    forged = {**calm_evidence, "verdict": {**calm_evidence["verdict"], "outcome": "CHANGED", "rawOutcome": "CHANGED",
                                            "added": [["产品复查", "伪造", "", "", ""]]}}
    (e.layout.root / calm["evidencePath"]).write_text(json.dumps(forged, ensure_ascii=False), encoding="utf-8")
    digest = source._sha256(e.layout.root / calm["evidencePath"])
    rec = M._rec(e)["source"]["catalogReviews"]
    source._maybe_waterline(e.layout, P, source={"catalogReviews": {
        changed["reviewId"]: {**rec[changed["reviewId"]], "outcome": "UNCHANGED"},
        calm["reviewId"]: {**rec[calm["reviewId"]], "outcome": "CHANGED", "evidenceSha256": digest,
                           "reviewedAt": (datetime.fromisoformat(changed["reviewedAt"]) + timedelta(minutes=1)).isoformat()}}})
    with pytest.raises(source.SourceIntakeError, match="重算与登记不符"):
        source.catalog_refresh_basis(e.layout, P, first["sha256"])
    with pytest.raises(source.SourceIntakeError):
        M._pack(e, T.BATCH2, CAT, "第二代", clock.today)
    assert evidence["verdict"]["outcome"] == "CHANGED"


def test_reading_times_are_bounded_and_bad_formats_are_plain_errors(e, clock):
    _archived(e)
    clock(5)
    head = capture.verified_package(e.layout, P)["package"]
    before_package = (datetime.fromisoformat(head["attachedAt"].replace("Z", "+00:00")) - timedelta(hours=1)).isoformat()
    with pytest.raises(source.SourceIntakeError, match="早于当前代取包"):
        source.record_catalog_review(e.layout, P, _grow(), observed_at=before_package)
    with pytest.raises(source.SourceIntakeError, match="晚于现在"):
        source.record_catalog_review(e.layout, P, _grow(), observed_at=(source._now() + timedelta(days=1)).isoformat())
    with pytest.raises(source.SourceIntakeError, match="格式不对"):
        source.record_catalog_review(e.layout, P, _grow(), observed_at="明天")
    with pytest.raises(source.SourceIntakeError, match="晚于现在"):
        source.note_new_documents(e.layout, P, [{"documentName": "x"}], listed_at=(source._now() + timedelta(days=1)).isoformat())
    assert not M._rec(e)["source"].get("catalogReviews")


# ---------- 只存底：不算没变 ----------

@pytest.mark.parametrize("initial", ["UNQ_NOROOT"])
def test_package_catalog_without_own_root_falls_back_to_a_later_stored_baseline(e, clock, initial):
    """存了目录但没有本案根（真实 22 案）：第一次只存底（不算没变），之后按这份存底比，比得出变化。"""
    _archived(e)
    clock(30)
    base = with_catalog(M.UNQ)
    first = _review(e, clock, base)
    assert first["outcome"] == "BASELINE_ONLY" and first["storesBaseline"] is True
    decision = views.package_decision_for_project(e.layout, P, today=clock.today)
    assert decision["action"] == "REFRESH_CANDIDATE"                             # 只存底不推后原到期更新
    clock(37)
    assert _review(e, clock, base)["outcome"] == "UNCHANGED"
    clock(44)
    out = _review(e, clock, _grow())
    assert out["outcome"] == "CHANGED" and len(out["added"]) == 1


@pytest.mark.parametrize("initial", ["UNQ_NOROOT"])
def test_closed_after_package_without_a_usable_baseline_needs_a_human_and_never_silently_stops(e, clock, initial):
    _archived(e)
    e.src.fields = _grow(M.UNQ_R)
    M._open_batch(e, T.BATCH2)                                                   # 来源已结案，且多出复查文书
    clock(30)
    assert _plan(e, clock)["why"] == "CLOSURE_AFTER_PACKAGE"
    out = _review(e, clock, _grow(M.UNQ_R))
    assert out["outcome"] == "NEEDS_HUMAN" and out["reason"] == "NO_BASELINE_AFTER_CHANGE"
    for days in (60, 90):
        clock(days)
        assert _plan(e, clock)["why"] == "NEEDS_HUMAN"                           # 挂着要人核，不会悄悄停看
    assert _review(e, clock, _grow(M.UNQ_R))["outcome"] == "UNCHANGED"
    assert _plan(e, clock)["why"] == "NEEDS_HUMAN"


@pytest.mark.parametrize("initial", ["UNQ_NOROOT"])
def test_new_document_on_a_case_without_baseline_is_not_swallowed(e, clock, initial):
    _archived(e)
    clock(30)
    noted = source.note_new_documents(e.layout, P, [{"documentName": "复查意见书", "createdAt": "2026-12-20"}], listed_at=clock.at())
    assert noted["newCount"] == 1 and _plan(e, clock)["why"] == "NEW_DOCUMENT"
    out = _review(e, clock, _grow(), )
    assert out["outcome"] == "NEEDS_HUMAN"                                      # 没有存底：新文书混进存底就再也比不出，要人核
    assert _plan(e, clock)["why"] == "NEEDS_HUMAN"


def test_waterline_only_package_reports_needs_human_instead_of_an_impossible_refresh(e, clock):
    """包只登记在水位归档、采集批次里没有（真实 13 案）：比出变化记要人核，不给走不通的换包提示。"""
    _archived(e)
    path, state = source._load_capture(e.layout, T.BATCH)
    state["records"][T.RWID].pop("package")
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert capture.verified_package(e.layout, P) is None
    clock(30)
    assert _review(e, clock, with_catalog(M.UNQ))["outcome"] == "BASELINE_ONLY"   # 采集批次没存目录：先存底
    clock(37)
    out = _review(e, clock, _grow())
    assert out["outcome"] == "NEEDS_HUMAN" and out["reason"] == "NO_CAPTURE_PACKAGE_TO_REFRESH"
    assert _plan(e, clock)["why"] == "NEEDS_HUMAN" and "refreshReason" not in _plan(e, clock)
    for reason in (CAT, "USER_REQUEST"):
        with pytest.raises(source.SourceIntakeError):
            package._validated_refresh(e.layout, P, reason, clock.today)


@pytest.mark.parametrize("initial", ["UNQ_UNPROVEN"])
def test_unproven_package_catalog_that_grows_needs_a_human(e, clock, initial):
    M._first_generation(e, "completed", notice=True)
    clock(30)
    assert _review(e, clock, _grow())["outcome"] == "NEEDS_HUMAN"
    assert _plan(e, clock)["why"] == "NEEDS_HUMAN"
    with pytest.raises(source.SourceIntakeError, match="CATALOG_CHANGED 不成立"):
        package._validated_refresh(e.layout, P, CAT, clock.today)


def test_incomplete_reading_is_not_a_look(e, clock):
    _archived(e)
    clock(30)
    collapsed = {**with_catalog(M.UNQ), "文书目录完整性": {**T.INTEGRITY_OK, "collapsedNodes": 1}}
    assert _review(e, clock, collapsed)["outcome"] == "INCOMPLETE"
    assert _plan(e, clock)["due"] is True


# ---------- 新文书：包里已有的不算新 ----------

@pytest.mark.parametrize("initial", ["QUAL"])
def test_qualified_case_with_real_label_baseline_is_looked_at_only_for_a_really_new_document(e, capsys, clock, initial):
    first = M._first_generation(e, "completed")
    docs = e.layout.root.parent / "docs.json"
    known = [{"documentName": "消防产品监督检查记录(编号：〔2026〕第1号)", "createdAt": "2026-10-01 10:00:00", "status": "已审批"},
             {"documentName": "锡消限字〔2026〕第1号", "createdAt": "2026-10-05 09:00:00", "status": "已审批"}]
    for night in (1, 2, 3):                                                      # 连续三晚清单里都是包里已有的文书
        clock(night)
        docs.write_text(json.dumps({"documents": known, "query": {"dateField": "创建日期"}}, ensure_ascii=False), encoding="utf-8")
        rc, out, err = M._cli(e, capsys, "source", "note-new-documents", "--project", P, "--documents", str(docs),
                              "--listed-at", clock.at())
        assert rc == 0 and json.loads(out)["newCount"] == 0, err
        assert _plan(e, clock)["due"] is False
    clock(10)
    new = {"documentName": "责令限期改正复查意见书", "createdAt": "2026-12-20 10:00:00", "status": "已审批"}
    docs.write_text(json.dumps([*known, new, {"documentName": "草稿", "status": "暂存"}], ensure_ascii=False), encoding="utf-8")
    rc, out, err = M._cli(e, capsys, "source", "note-new-documents", "--project", P, "--documents", str(docs), "--listed-at", clock.at())
    assert rc == 0 and json.loads(out)["newCount"] == 1, err
    assert _plan(e, clock)["why"] == "NEW_DOCUMENT" and M._completed(e) and not M._rec(e)["source"].get("changePending")
    seen = with_catalog(M.QUAL, grown(LABEL, "责令限期", lab("责令限期改正复查意见书", approval="2026-12-20 11:00")))
    detail = e.layout.root.parent / "detail.json"
    detail.write_text(json.dumps({"fields": seen}, ensure_ascii=False), encoding="utf-8")
    rc, out, err = M._cli(e, capsys, "source", "catalog-review", "--project", P, "--detail", str(detail), "--observed-at", clock.at(1))
    assert rc == 0 and json.loads(out)["outcome"] == "CHANGED", err
    clock(11)
    rc, out, err = M._cli(e, capsys, "source", "note-new-documents", "--project", P, "--documents", str(docs), "--listed-at", clock.at())
    assert rc == 0 and json.loads(out)["newCount"] == 0, err                    # 看过之后同一文书不再算新
    assert _plan(e, clock)["why"] == "CATALOG_CHANGED"
    e.src.fields = seen
    M._gen_new_batch(e, T.BATCH2, CAT, "第二代", clock.today)
    assert capture.verified_package(e.layout, P)["package"]["supersedes"] == first["sha256"]
    assert M._finish(e, False, capsys)["location"] == "ARCHIVED"
    clock(40)
    assert _plan(e, clock)["due"] is False and _plan(e, clock)["why"] is None


# ---------- 结案晚于取包 ----------

def test_closed_after_package_is_looked_at_once_then_stops(e, clock):
    _archived(e)
    e.src.fields = with_catalog(M.UNQ_R)
    M._open_batch(e, T.BATCH2)
    clock(30)
    plan = _plan(e, clock)
    assert plan["due"] is True and plan["why"] == "CLOSURE_AFTER_PACKAGE"
    assert _review(e, clock, with_catalog(M.UNQ_R))["outcome"] == "UNCHANGED"
    clock(90)
    assert _plan(e, clock)["due"] is False and _plan(e, clock)["why"] is None


@pytest.mark.parametrize("initial", ["UNQ_R"])
def test_closed_before_package_never_needs_a_look(e, clock, initial):
    _archived(e)
    M._open_batch(e, T.BATCH2)
    clock(30)
    assert _plan(e, clock)["due"] is False and _plan(e, clock)["why"] is None


# ---------- 计划、幂等、无包 ----------

def test_scan_plan_lists_due_reviews_without_changing_existing_lists(e, clock):
    _archived(e)
    clock(30)
    plan = views.scan_plan(e.layout, today=clock.today)
    assert plan["catalogReviewCounts"] == {"UNQUALIFIED_OPEN:DUE": 1}
    assert [item["projectNo"] for item in plan["catalogReviewDue"]] == [P]
    assert plan["catalogChanged"] == []
    assert plan["packageDecisionCounts"] == {"PKG_REFRESH_DUE_RECENT_UNQUALIFIED": 1}


def test_review_is_idempotent(e, clock):
    _archived(e)
    clock(30)
    observed = clock.at()
    one = source.record_catalog_review(e.layout, P, with_catalog(M.UNQ), observed_at=observed)
    again = source.record_catalog_review(e.layout, P, with_catalog(M.UNQ), observed_at=observed)
    assert one["reviewId"] == again["reviewId"] and one["evidenceSha256"] == again["evidenceSha256"]
    assert list(M._rec(e)["source"]["catalogReviews"]) == [one["reviewId"]]


def test_review_refuses_a_case_without_a_package_or_another_case(e, clock):
    source.request_case_material_collection(e.layout, T.BATCH, T.RWID, P, requested_at=T.NOW)
    with pytest.raises(source.SourceIntakeError, match="还没有原包"):
        _review(e, clock, with_catalog(M.UNQ))
    with pytest.raises(source.SourceIntakeError, match="项目编号与本案不符"):
        _review(e, clock, {**with_catalog(M.UNQ), "项目编号": "32000000C202600001"})


# ---------- 两晚都停在中途的收口 ----------

def _two_half_refreshes(c):
    M._first_generation(c, "completed", notice=True)
    for batch in (T.BATCH2, M.BATCH3):
        M._open_batch(c, batch)
        assert M._capture(c, batch, "USER_REQUEST", None)["status"] in {"DETAIL_CAPTURED", "DETAIL_ALREADY_CAPTURED"}
    pending = c.layout.pending_case_dir(P)
    evidence = json.loads((pending / source.EVIDENCE_FILE_NAME).read_text(encoding="utf-8"))
    assert set(evidence["batchIds"]) == {T.BATCH2, M.BATCH3}
    return pending


def test_two_nights_stopped_midway_close_when_both_batches_are_closed(e):
    pending = _two_half_refreshes(e)
    archived = M._archive_files(e)
    first = source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成：第一晚放弃", outcome="ABANDONED")
    residue = first["refreshClosure"]["residue"]
    assert residue["status"] == "WAITING_OTHER_BATCHES" and residue["waitingFor"] == [M.BATCH3] and pending.is_dir()
    second = source.close_refresh(e.layout, M.BATCH3, T.RWID, reason="合成：第二晚放弃", outcome="ABANDONED")
    moved = second["refreshClosure"]["residue"]
    assert moved["status"] == "MOVED" and set(moved["batches"]) == {T.BATCH2, M.BATCH3} and not pending.exists()
    again = source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成：第一晚放弃", outcome="ABANDONED")
    assert again["refreshClosure"]["residue"]["status"] == "NOT_PRESENT"
    assert M._completed(e) and M._archive_files(e) == archived
    assert amendment.amend(e.layout, P, "合成修订")["status"] == "OPENED"


def test_first_closure_killed_before_the_move_then_the_next_night_captured(e, monkeypatch):
    M._first_generation(e, "completed", notice=True)
    M._open_batch(e, T.BATCH2)
    assert M._capture(e, T.BATCH2, "USER_REQUEST", None)["status"] == "DETAIL_CAPTURED"
    real = source.os.rename
    monkeypatch.setattr(source.os, "rename", lambda *_a, **_k: (_ for _ in ()).throw(OSError("合成：移动前被杀")))
    with pytest.raises(OSError):
        source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    monkeypatch.setattr(source.os, "rename", real)
    M._open_batch(e, M.BATCH3)
    assert M._capture(e, M.BATCH3, "USER_REQUEST", None)["status"] == "DETAIL_CAPTURED"
    resumed = source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    assert resumed["refreshClosure"]["residue"]["status"] == "WAITING_OTHER_BATCHES"
    done = source.close_refresh(e.layout, M.BATCH3, T.RWID, reason="合成", outcome="ABANDONED")
    assert done["refreshClosure"]["residue"]["status"] == "MOVED" and not e.layout.pending_case_dir(P).exists()


def test_two_nights_residue_with_an_intruder_is_still_refused(e):
    pending = _two_half_refreshes(e)
    (pending / "别的文件.txt").write_text("合成", encoding="utf-8")
    before = M._tree(e.layout.root)
    with pytest.raises(source.SourceIntakeError, match="不属于这几次换代采集"):
        source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    assert M._tree(e.layout.root) == before


def test_close_target_under_a_link_is_a_plain_refusal(e, tmp_path):
    M._first_generation(e, "completed", notice=True)
    M._open_batch(e, T.BATCH2)
    assert M._capture(e, T.BATCH2, "USER_REQUEST", None)["status"] == "DETAIL_CAPTURED"
    material = e.layout.batch_dir(T.BATCH2) / "material-capture" / P
    outside = tmp_path / "outside"
    outside.mkdir()
    for item in material.iterdir():
        shutil.move(str(item), str(outside / item.name))
    material.rmdir()
    T._dir_link(material, outside)                                   # Windows 用联接（真实情形），其他平台用符号链接
    with pytest.raises(source.SourceIntakeError, match="不在业务根内"):
        source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    assert e.layout.pending_case_dir(P).is_dir() and not any(p.name.startswith(source.REFRESH_RESIDUE_PREFIX) for p in outside.iterdir())
