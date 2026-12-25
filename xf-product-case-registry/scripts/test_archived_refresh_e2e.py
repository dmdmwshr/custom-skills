"""事项163：已完成并通过完成核验的归档案按受审计换代重新取包。

完成态由真实的接件、整理（inventory/compose）、核验与归档（local-verify）产生，不手工拼水位；
换代从新批次申请采集一直走到第 2 代归档。只用合成编号与合成 PDF，不碰网络和业务资料。"""

from __future__ import annotations

import hashlib
import json
import socket
import zipfile
from pathlib import Path

import pytest

from scripts import capture_source_case as capture
from scripts import local_validity as lv
from scripts import package_source_case as package
from scripts import source_intake as source
from scripts import test_known_case_collection as T
from scripts import test_local_completion as L
from scripts import workspace_state as ws
from scripts.test_known_case_collection import case  # noqa: F401  (夹具)

P = L.PROJECT                      # 本地完成流程的合成编号（C 类）
R = "USER_REQUEST"
LATER = "2026-12-01T10:00:00+08:00"    # 原批次再建基线：与第 1 代那次（同秒、同一空下载目录）区分开
BATCH3 = "fixture-known-annual-third"
_PAGES = {"第一代": 1, "第二代": 2, "第三代": 3}


def _pdf_zip(path, text):
    """同一文字 → 同一组 PDF、同一成员时间：字节可复现（“同字节”反例要靠它）。"""
    staging = path.parent.parent / "zip-src" / hashlib.sha256(text.encode()).hexdigest()[:12]
    if not staging.exists():
        L.make_pdf(staging / "通知书.pdf", _PAGES.get(text, 4))
        L.make_pdf(staging / "检验报告.pdf", 1)
    with zipfile.ZipFile(path, "w") as archive:
        for item in sorted(staging.iterdir()):
            archive.writestr(zipfile.ZipInfo(item.name, (2026, 1, 1, 0, 0, 0)), item.read_bytes())


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def forbidden(*_a, **_k):
        raise AssertionError("换代全流程不得联网")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


@pytest.fixture
def _patched(monkeypatch):
    monkeypatch.setattr(T, "PROJECT", P)
    monkeypatch.setattr(T, "_zip", _pdf_zip)


@pytest.fixture
def e(_patched, case, tmp_path):  # noqa: F811
    c = case
    c.L = L.Case.__new__(L.Case)
    c.L.config = tmp_path / "workspace.toml"
    ws.configure_workspace(work_root=c.layout.root, download_dir=c.downloads, config_path=c.L.config)
    c.L.layout, c.L.pending, c.L.work = c.layout, c.layout.pending_case_dir(P), c.layout.work_case_dir(P)
    return c


def _rec(c):
    return ws.load_waterline(c.layout)["cases"][P]


def _finish(c, pkg):
    """整理 → 核验 → 归档，全走真实命令行。"""
    c.L.organize(c.layout.root / pkg["relativePath"])
    return c.L.run("local-verify", "--project", P)


def _completed_first_generation(c):
    T.promote_and_capture(c)
    first = T._attach(c, T.BATCH, "a.zip", "第一代")["records"][T.RWID]["package"]
    assert _finish(c, first) == 0
    record = _rec(c)
    assert record["state"] == "COMPLETED" and source._verified_completed_waterline(c.layout, P)
    assert capture.verified_package(c.layout, P)["location"] == "ARCHIVED"
    return first


def _archive_files(c):
    roots = (c.layout.completed_case_dir(P), c.layout.history_workspaces, c.layout.verification_records)
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for d in roots for p in d.rglob("*") if p.is_file()}


def _open_batch(c, batch):
    """新的年度批次：稳定清单 + 身份详情（完成案在这里照常记为“已完成跳过”）。"""
    _, first = source._load_capture(c.layout, T.BATCH)
    source.begin_capture(c.layout, first["filters"], now=T.NOW, batch_id=batch, origin="https://source.example/")
    for round_no in (1, 2):
        source.add_page(c.layout, batch, 1, [{"rwid": T.RWID, "unitName": T.UNIT, "sourceOrder": 1}],
                        1, 1, round_no=round_no, observed_at=T.NOW)
        source.finalize_capture(c.layout, batch, now=T.NOW)
    shot = c.layout.root / f"identity-{batch}.png"
    shot.write_bytes(b"synthetic identity " + batch.encode())
    source.add_detail(c.layout, batch, T.RWID, T.fields(),
                      source_url=f"https://source.example/#/xfjd/projectDetail?RWID={T.RWID}",
                      screenshot=shot, captured_at=T.NOW)


def _collect(c, batch):
    shot = c.layout.root / f"material-{batch}.png"
    shot.write_bytes(b"synthetic full detail " + batch.encode())
    source.add_detail(c.layout, batch, T.RWID, T.full_fields(),
                      source_url=f"https://source.example/#/xfjd/projectDetail?RWID={T.RWID}",
                      screenshot=shot, captured_at=T.NOW)


def _refresh_batch(c, batch, of_sha):
    _open_batch(c, batch)
    source.request_case_material_collection(c.layout, batch, T.RWID, P, requested_at=T.NOW,
                                            refresh_of_sha=of_sha, refresh_reason=R)
    _collect(c, batch)


def _attach(c, batch, baseline, text, name="b.zip", **kw):
    path = c.downloads / name
    _pdf_zip(path, text)
    return source.attach_package(c.layout, batch, T.RWID, path, download_baseline=baseline,
                                 allowed_download_dir=c.downloads, stability_interval=0,
                                 sleep_fn=lambda _: None, **kw)["records"][T.RWID]["package"]


def _unchanged(c):
    return T._tree_digest(c.layout.root), T._tree_digest(c.downloads)


def test_completed_archived_case_refreshes_from_a_new_batch_through_the_second_archive(e):
    first = _completed_first_generation(e)
    archived, completions = _archive_files(e), _rec(e)["history"]["completions"]
    of = package._validated_refresh(e.layout, P, R, None)
    assert of["ofSha"] == first["sha256"]
    _open_batch(e, T.BATCH2)
    before = _unchanged(e)
    with pytest.raises(source.SourceIntakeError, match="沿用原断点"):            # 不带理由：完成闸照旧
        source.request_case_material_collection(e.layout, T.BATCH2, T.RWID, P, requested_at=T.NOW)
    with pytest.raises(source.SourceIntakeError, match="无需下载"):
        source.record_download_baseline(e.layout, T.BATCH2, T.RWID, e.downloads)
    assert _unchanged(e) == before and _rec(e)["state"] == "COMPLETED"
    source.request_case_material_collection(e.layout, T.BATCH2, T.RWID, P, requested_at=T.NOW,
                                            refresh_of_sha=of["ofSha"], refresh_reason=R)
    request = source._load_capture(e.layout, T.BATCH2)[1]["records"][T.RWID]["materialCollection"]
    assert (request["refreshOfSha"], request["refreshReason"]) == (first["sha256"], R)
    _collect(e, T.BATCH2)                                                        # 详情按请求里登记的理由放行
    baseline = source.record_download_baseline(e.layout, T.BATCH2, T.RWID, e.downloads,
                                               refresh_of_sha=of["ofSha"], refresh_reason=R)
    assert _rec(e)["state"] == "COMPLETED"                                       # 接件成功前不动完成态
    second = _attach(e, T.BATCH2, baseline, "第二代", refresh_of_sha=of["ofSha"], refresh_reason=R)
    assert (second["generation"], second["supersedes"], second["supersedesLocation"]) == (2, first["sha256"], "ARCHIVED")
    assert _rec(e)["state"] == "PENDING_ORGANIZATION"
    assert _finish(e, second) == 0
    record = _rec(e)
    assert record["state"] == "COMPLETED" and len(record["history"]["completions"]) == 2
    assert record["history"]["completions"][:1] == completions                   # 第 1 代归档登记不改
    assert lv.validate_local_completion(e.layout, P, record) == []
    assert {k: v for k, v in _archive_files(e).items() if k in archived} == archived   # 第 1 代归档件逐字节不变
    head = capture.verified_package(e.layout, P)
    assert head["location"] == "ARCHIVED" and head["generations"] == [first["sha256"], second["sha256"]]
    assert capture.locate_package(e.layout, P, first, T.RWID)["location"] == "ARCHIVED"
    # 第 3 代：与第 1 代字节相同被拒；换正确的当前代（第 2 代）照常
    _refresh_batch(e, BATCH3, second["sha256"])
    baseline = source.record_download_baseline(e.layout, BATCH3, T.RWID, e.downloads)   # 请求里已登记理由
    before = _unchanged(e)
    with pytest.raises(source.SourceIntakeError, match="以前某一代字节相同"):
        _attach(e, BATCH3, baseline, "第一代", name="c.zip", refresh_of_sha=second["sha256"], refresh_reason=R)
    (e.downloads / "c.zip").unlink()
    assert T._tree_digest(e.layout.root) == before[0] and _rec(e)["state"] == "COMPLETED"
    third = _attach(e, BATCH3, baseline, "第三代", name="c.zip", refresh_of_sha=second["sha256"], refresh_reason=R)
    assert third["generation"] == 3 and _finish(e, third) == 0
    assert len(_rec(e)["history"]["completions"]) == 3
    assert capture.verified_package(e.layout, P)["generations"] == [first["sha256"], second["sha256"], third["sha256"]]


def test_original_batch_takes_the_refresh_only_with_a_fresh_baseline_and_a_reason(e):
    first = _completed_first_generation(e)
    before = _unchanged(e)
    with pytest.raises(source.SourceIntakeError, match="沿用原断点"):
        source.record_download_baseline(e.layout, T.BATCH, T.RWID, e.downloads)
    assert _unchanged(e) == before
    baseline = source.record_download_baseline(e.layout, T.BATCH, T.RWID, e.downloads, observed_at=LATER,
                                               refresh_of_sha=first["sha256"], refresh_reason=R)
    with pytest.raises(source.SourceIntakeError, match="沿用原断点"):            # 原批次接包不带理由
        _attach(e, T.BATCH, baseline, "第二代")
    second = _attach(e, T.BATCH, baseline, "第二代", refresh_of_sha=first["sha256"], refresh_reason=R)
    assert (second["generation"], second["supersedesLocation"]) == (2, "ARCHIVED")
    assert _finish(e, second) == 0 and _rec(e)["state"] == "COMPLETED"
    assert len(_rec(e)["history"]["completions"]) == 2


@pytest.mark.parametrize("fault", ["no-reason", "wrong-sha", "bad-reason", "waterline-other", "request-mismatch"])
def test_completed_gates_refuse_without_a_proven_refresh_and_write_nothing(e, fault):
    first = _completed_first_generation(e)
    _open_batch(e, T.BATCH2)
    kw = {"refresh_of_sha": first["sha256"], "refresh_reason": R}
    if fault == "no-reason":
        kw = {}
    if fault == "wrong-sha":
        kw["refresh_of_sha"] = "sha256:" + "0" * 64
    if fault == "bad-reason":
        kw["refresh_reason"] = "WHATEVER"
    if fault == "waterline-other":                         # 水位当前包另有其包（如手动交件），不是被替换件
        with ws._waterline_lock(e.layout):
            data = ws.load_waterline(e.layout)
            data["cases"][P]["source"]["packageSha256"] = "sha256:" + "2" * 64
            ws._save_waterline_unlocked(e.layout, data)
    if fault == "request-mismatch":                        # 请求登记的理由与这次传入的不一致
        source.request_case_material_collection(e.layout, T.BATCH2, T.RWID, P, requested_at=T.NOW,
                                                refresh_of_sha=first["sha256"], refresh_reason=R)
        _collect(e, T.BATCH2)
        kw["refresh_reason"] = "SPECIAL_ISSUE"
    state = _rec(e)["state"]
    before = _unchanged(e)
    calls = [
        lambda: source.request_case_material_collection(e.layout, T.BATCH2, T.RWID, P, requested_at=T.NOW, **kw),
        lambda: source.record_download_baseline(e.layout, T.BATCH2, T.RWID, e.downloads, **kw),
    ]
    if fault != "request-mismatch":                        # 原批次的请求没有登记理由，换个合法理由本就可以
        calls.append(lambda: source.record_download_baseline(e.layout, T.BATCH, T.RWID, e.downloads, **kw))
    for call in calls:
        with pytest.raises(source.SourceIntakeError):
            call()
    assert _unchanged(e) == before and _rec(e)["state"] == state
    if fault == "no-reason":
        result = package.package_known_case(e.layout, e.config, T.FixtureBrowser(), T.BATCH2, T.RWID, P,
                                            session="fixture")
        assert result["status"] == "ALREADY_COMPLETED" and result["packageClickAttempts"] == 0
        assert capture.capture_known_case(e.layout, T.FixtureBrowser(), T.BATCH2, T.RWID, P)["status"] == "ALREADY_COMPLETED"
        assert _unchanged(e) == before


def _await(c, batch, baseline, **kw):
    return source.await_download(c.layout, batch, T.RWID, download_baseline=baseline, download_dir=c.downloads,
                                 allowed_download_dir=c.downloads, attach=True, timeout_seconds=1,
                                 poll_seconds=0.05, stability_interval=0, **kw)


def test_await_download_attach_refuses_before_any_write_and_keeps_the_completed_state(e):
    first = _completed_first_generation(e)
    baseline = source.record_download_baseline(e.layout, T.BATCH, T.RWID, e.downloads, observed_at=LATER,
                                               refresh_of_sha=first["sha256"], refresh_reason=R)
    _pdf_zip(e.downloads / "b.zip", "第一代")                                      # 与当前代字节相同
    for kw in ({}, {"refresh_of_sha": "sha256:" + "0" * 64, "refresh_reason": R},
               {"refresh_of_sha": first["sha256"], "refresh_reason": R}):
        before = _unchanged(e)
        with pytest.raises(source.SourceIntakeError):
            _await(e, T.BATCH, baseline, **kw)
        assert _unchanged(e) == before
        record = _rec(e)
        assert record["state"] == "COMPLETED" and source._verified_completed_waterline(e.layout, P)
    (e.downloads / "b.zip").unlink()
    _pdf_zip(e.downloads / "b.zip", "第二代")
    result = _await(e, T.BATCH, baseline, refresh_of_sha=first["sha256"], refresh_reason=R)
    assert result["status"] == "ATTACHED"
    assert result["capture"]["records"][T.RWID]["package"]["generation"] == 2


def test_await_without_attach_records_delivery_but_never_demotes_a_completed_case(e):
    first = _completed_first_generation(e)
    baseline = source.record_download_baseline(e.layout, T.BATCH, T.RWID, e.downloads, observed_at=LATER,
                                               refresh_of_sha=first["sha256"], refresh_reason=R)
    _pdf_zip(e.downloads / "b.zip", "第二代")
    result = source.await_download(e.layout, T.BATCH, T.RWID, download_baseline=baseline, download_dir=e.downloads,
                                   allowed_download_dir=e.downloads, timeout_seconds=1, poll_seconds=0.05,
                                   stability_interval=0)
    assert result["status"] == "READY"
    assert source._load_capture(e.layout, T.BATCH)[1]["records"][T.RWID]["downloadDelivery"]["status"] == "READY"
    assert _rec(e)["state"] == "COMPLETED" and source._verified_completed_waterline(e.layout, P)


class _Boom(BaseException):
    pass


@pytest.mark.parametrize("retry", ["same-arguments", "recomputed", "without-reason"])
@pytest.mark.parametrize("point", [1, 2], ids=["evidence-written", "capture-written"])
def test_an_interrupted_refresh_resumes_and_archives_the_second_generation(e, monkeypatch, point, retry):
    """真实完成态下换代接件中断：断在“来源证据已写”或“采集状态已写、水位未跟上”，三种续办都接回第 2 代并归档，
    不丢替代关系、不卡在完成闸（重算理由即 package_known_case 每次的做法）。"""
    first = _completed_first_generation(e)
    _refresh_batch(e, T.BATCH2, first["sha256"])
    baseline = source.record_download_baseline(e.layout, T.BATCH2, T.RWID, e.downloads)
    real, count = source._write_json, {"n": 0}

    def crash_after(*a, **k):
        out = real(*a, **k)
        count["n"] += 1
        if count["n"] == point:
            raise _Boom()
        return out

    with monkeypatch.context() as m:
        m.setattr(source, "_write_json", crash_after)
        with pytest.raises(_Boom):
            _attach(e, T.BATCH2, baseline, "第二代", refresh_of_sha=first["sha256"], refresh_reason=R)
    assert _rec(e)["state"] == "COMPLETED" and _rec(e)["source"]["packageSha256"] == first["sha256"]   # 水位未跟上
    if retry == "same-arguments":
        kw = {"refresh_of_sha": first["sha256"], "refresh_reason": R}
    elif retry == "recomputed":
        kw = {"refresh_of_sha": package._validated_refresh(e.layout, P, R, None)["ofSha"], "refresh_reason": R}
    else:
        kw = {}                                        # 采集请求里登记的理由仍在；证据/采集里那次登记的替代关系沿用
    second = _attach(e, T.BATCH2, baseline, "第二代", **kw)
    assert (second["generation"], second["supersedes"], second["refreshReason"]) == (2, first["sha256"], R)
    assert capture.verified_package(e.layout, P)["generations"] == [first["sha256"], second["sha256"]]
    assert _rec(e)["source"]["packageSha256"] == second["sha256"]
    assert _finish(e, second) == 0 and len(_rec(e)["history"]["completions"]) == 2


def test_resume_with_a_different_reason_than_the_registered_one_is_refused(e, monkeypatch):
    first = _completed_first_generation(e)
    _refresh_batch(e, T.BATCH2, first["sha256"])
    baseline = source.record_download_baseline(e.layout, T.BATCH2, T.RWID, e.downloads)
    real, count = source._write_json, {"n": 0}

    def crash_after_evidence(*a, **k):
        out = real(*a, **k)
        count["n"] += 1
        if count["n"] == 1:
            raise _Boom()
        return out

    with monkeypatch.context() as m:
        m.setattr(source, "_write_json", crash_after_evidence)
        with pytest.raises(_Boom):
            _attach(e, T.BATCH2, baseline, "第二代", refresh_of_sha=first["sha256"], refresh_reason=R)
    with pytest.raises(source.SourceIntakeError, match="不一致"):
        _attach(e, T.BATCH2, baseline, "第二代", refresh_of_sha=first["sha256"], refresh_reason="SPECIAL_ISSUE")


def _clicking_start(c, text):
    """模拟打包动作：写已提交断点，浏览器把 ZIP 放进下载目录。"""

    def start(path):
        request = json.loads(Path(path).read_text(encoding="utf-8"))
        Path(request["checkpointPath"]).write_text(json.dumps({
            "rwid": T.RWID, "projectNo": P, "state": "SUBMITTED", "submitted": True}), encoding="utf-8")
        _pdf_zip(c.downloads / f"pack-{text}.zip", text)

    return start


def test_package_known_case_with_a_reason_packs_a_completed_case_in_a_new_batch(e):
    first = _completed_first_generation(e)
    _open_batch(e, T.BATCH2)
    browser = T.FixtureBrowser()
    assert capture.capture_known_case(e.layout, browser, T.BATCH2, T.RWID, P)["status"] == "ALREADY_COMPLETED"
    captured = capture.capture_known_case(e.layout, browser, T.BATCH2, T.RWID, P, refresh_reason=R)
    assert captured["status"] == "DETAIL_CAPTURED"
    result = package.package_known_case(e.layout, e.config, browser, T.BATCH2, T.RWID, P, session="fixture",
                                        timeout=5, refresh_reason=R, start_request=_clicking_start(e, "第二代"))
    assert result["status"] == "ATTACHED" and result["packageClickAttempts"] == 1
    head = capture.verified_package(e.layout, P)
    assert head["generations"][0] == first["sha256"] and len(head["generations"]) == 2
    assert _finish(e, head["package"]) == 0 and len(_rec(e)["history"]["completions"]) == 2


def test_package_known_case_in_the_original_batch_of_an_archived_case_stops_before_any_click(e):
    """原批次的完整详情截图已随归档移走：带理由打包在读回详情处拒绝，不点击、不建请求和基线（换代请在新批次办）。"""
    _completed_first_generation(e)
    browser = T.FixtureBrowser()
    before = _unchanged(e)
    with pytest.raises(source.SourceIntakeError, match="完整详情截图无法回读"):
        package.package_known_case(e.layout, e.config, browser, T.BATCH, T.RWID, P, session="fixture",
                                   refresh_reason=R, start_request=_clicking_start(e, "第二代"))
    assert browser.opens == browser.locations == browser.shots == 0 and not browser.selected
    assert _unchanged(e) == before and _rec(e)["state"] == "COMPLETED"


def test_no_reason_is_refused_when_the_original_is_only_registered_in_the_waterline(case):  # noqa: F811
    info, _ = T._archived_for_real(case)
    capture_file = case.layout.batch_dir(T.BATCH) / "browser-capture.json"
    value = json.loads(capture_file.read_text(encoding="utf-8"))
    value["records"][T.RWID].pop("package")                     # 历史归档/手动交件：采集批次里没有原包
    capture_file.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    with ws._waterline_lock(case.layout):
        data = ws.load_waterline(case.layout)
        data["cases"][T.PROJECT]["source"]["packageSha256"] = info["sha256"]
        ws._save_waterline_unlocked(case.layout, data)
    T._second_batch(case)
    result, before = T._attach_snapshotted(case, T.BATCH2, "b.zip", "第二代")
    assert isinstance(result, source.SourceIntakeError) and "换包须带换包理由" in str(result)
    assert T._tree_digest(case.layout.root) == before


def test_no_reason_is_refused_when_pending_evidence_holds_another_rwids_package(case):  # noqa: F811
    T.promote_and_capture(case)
    T._second_batch(case)
    evidence_path = case.layout.pending_case_dir(T.PROJECT) / source.EVIDENCE_FILE_NAME
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    evidence["records"]["80000000001"] = {"projectNo": T.PROJECT, "package": {"sha256": "sha256:" + "1" * 64}}
    evidence_path.write_text(json.dumps(evidence, ensure_ascii=False), encoding="utf-8")
    result, before = T._attach_snapshotted(case, T.BATCH2, "b.zip", "第二代")
    assert isinstance(result, source.SourceIntakeError) and "其他 RWID" in str(result)
    assert T._tree_digest(case.layout.root) == before
