"""事项163 第三轮：换代全链路矩阵（理由 × 状态 × 批次）。

每格都从真实的接件、整理（inventory/compose）、核验与归档（local-verify）造出起点，经公开入口走：
到期判定 → 申请采集 → 详情 → 建基线 → 接包（等待并接包）→ 打包 → 整理核验归档 → 下一代，
并核对代链（从链头走到第一代）、到期判定不再是“包情况不明”、归档件逐字节不变。只用合成编号与合成 PDF，不联网。
近期不合格（RECENT_UNQUALIFIED）的来源进展场景沿用独立复验给出的合成字段（待结果、出不合格、已复查、合格结案、复查到期）。"""

from __future__ import annotations

import hashlib
import json
import socket
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts import amendment
from scripts import capture_source_case as capture
from scripts import ledger_views as views
from scripts import package_source_case as package
from scripts import source_intake as source
from scripts import test_known_case_collection as T
from scripts import test_local_completion as L
from scripts import workspace_state as ws
from scripts.test_known_case_collection import case  # noqa: F401  (夹具)

P = L.PROJECT
LAT = date.today() + timedelta(days=30)          # 第 1 代接件 30 天后：已过 7 天回看间隔
FIRST_AT = "2026-10-06T10:00:00+08:00"
LATER = "2026-12-01T10:00:00+08:00"              # 原批次再建基线：与第 1 代那次区分开（基线文件名按秒）
BATCH3 = "fixture-known-annual-third"
BATCH4 = "fixture-known-annual-fourth"
USER, SPECIAL, RECENT, BAD = "USER_REQUEST", "SPECIAL_ISSUE", "RECENT_UNQUALIFIED", "BAD_LOCAL"
_PAGES = {"第一代": 1, "第二代": 2, "第三代": 3, "第四代": 4}


def _pdf_zip(path, text):
    staging = path.parent.parent / "zip-src" / hashlib.sha256(text.encode()).hexdigest()[:12]
    if not staging.exists():
        L.make_pdf(staging / "通知书.pdf", _PAGES.get(text, 5))
        L.make_pdf(staging / "检验报告.pdf", 1)
    with zipfile.ZipFile(path, "w") as archive:
        for item in sorted(staging.iterdir()):
            archive.writestr(zipfile.ZipInfo(item.name, (2026, 1, 1, 0, 0, 0)), item.read_bytes())


def F(status, quality, res="[检]", recheck=None):
    """来源详情（合成）：检查情况、产品质量情况、检查结果，可带一条复查记录。"""
    rows = [{"页面记录": {"SFCPFC": "0", "JCRQ": "2026-10-01 10:00:00", "SFHG": "0"},
             "产品质量现场检查情况": quality, "市场准入检查情况": "未发现不合格现象", "检查结果": res,
             "检查结果标记": ["el-icon-error"] if res == "不合格" else []}]
    if recheck:
        rows.append({"页面记录": {"SFCPFC": "1", "JCRQ": "2026-12-20 10:00:00"},
                     "产品质量现场检查情况": "未发现不合格现象", "市场准入检查情况": "未发现不合格现象",
                     "检查结果": "合格", "检查结果标记": ["el-icon-success"]})
    kids = [{"title": "合成检查记录"}] + ([{"title": "合成复查记录"}] if recheck else [])
    return {"项目编号": P, "单位名称": T.UNIT, "单位地址": "合成地址", "单位类别": "重点单位",
            "受理日期": "2026年10月01日", "消防管辖": "合成甲大队", "检查情况": status, "检查产品信息": rows,
            "文书目录": [{"title": f"[产]监督检查-{P}-1", "currentProject": True, "children": kids}]}


PEND = F("处理中", "抽样送检")
UNQ = F("处理中", "1项不合格", "不合格")
UNQ_R = F("已结案", "1项不合格", "不合格", recheck=True)
QUAL = F("已结案[合格]", "未发现不合格现象", "合格")
# 名称：第 1 代时来源的样子 → 换代时来源的样子；值：(第 1 代详情, 第 1 代有无整改通知书, 换代时详情)
PROGRESS = {
    "待结果→仍待结果": (PEND, False, PEND),
    "待结果→出不合格": (PEND, False, UNQ),
    "待结果→出不合格且已复查": (PEND, False, UNQ_R),
    "待结果→合格结案": (PEND, False, QUAL),
    "复查到期→仍无复查": (UNQ, True, UNQ),
    "复查到期→已复查合格": (UNQ, True, UNQ_R),
}


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def forbidden(*_a, **_k):
        raise AssertionError("换代全流程不得联网")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


_ORIGINAL_FIELDS, _ORIGINAL_FULL = T.fields, T.full_fields


class Source:
    """来源当前显示的详情：身份详情、完整详情、浏览器读取都读它（换代前后切换）。"""

    def __init__(self):
        self.fields = None

    def identity(self, *_a, **_k):
        return self.fields if self.fields is not None else _ORIGINAL_FIELDS(*_a, **_k)

    def full(self):
        return self.fields if self.fields is not None else _ORIGINAL_FULL()


@pytest.fixture
def src(monkeypatch, request):
    s = Source()
    params = getattr(getattr(request.node, "callspec", None), "params", {})
    scenario = PROGRESS.get(params.get("scenario") or "")
    if scenario:
        s.fields = scenario[0]
    monkeypatch.setattr(T, "PROJECT", P)
    monkeypatch.setattr(T, "_zip", _pdf_zip)
    monkeypatch.setattr(T, "fields", s.identity)
    monkeypatch.setattr(T, "full_fields", s.full)
    return s


@pytest.fixture
def e(src, case, tmp_path):  # noqa: F811
    c = case
    c.src = src
    c.L = L.Case.__new__(L.Case)
    c.L.config = tmp_path / "workspace.toml"
    ws.configure_workspace(work_root=c.layout.root, download_dir=c.downloads, config_path=c.L.config)
    c.L.layout, c.L.pending, c.L.work = c.layout, c.layout.pending_case_dir(P), c.layout.work_case_dir(P)
    return c


# ---------- 公共步骤 ----------

def _rec(c):
    return ws.load_waterline(c.layout)["cases"][P]


def _completed(c):
    return _rec(c)["state"] == "COMPLETED" and bool(source._verified_completed_waterline(c.layout, P))


def _archive_files(c):
    roots = (c.layout.completed_case_dir(P), c.layout.history_workspaces, c.layout.verification_records)
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for d in roots if d.exists()
            for p in d.rglob("*") if p.is_file()}


def _tree(root):
    """业务根快照（目录也算）；运行记录（写入守卫日志）和命令行计时诊断（批次 diagnostics）不算业务写入。"""
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "DIR"
            for p in sorted(root.rglob("*"))
            if p.relative_to(root).parts[0] != "运行记录" and "diagnostics" not in p.relative_to(root).parts}


def _organize_with_notice(c, zip_path, notice):
    """带/不带整改通知书文书位的整理（复查到期场景要有通知书日期）。"""
    w = c.L.work
    assert c.L.run("inventory", str(zip_path), "--work-dir", str(w)) == 0
    product = [{"clientRef": "p1", "name": "合成产品", "modelSpec": "X1", "nominalProducer": "合成厂", "location": "一层",
                "method": "ONSITE", "result": "UNQUALIFIED", "onlineSale": "UNKNOWN", "maintenance": "UNKNOWN",
                "repairSiteId": None, "marketAccessMode": "CCC", "problemDescription": "合成问题"}] if notice else []
    data = {
        "schemaVersion": "CaseImportManifestV2", "createdAt": "2026-11-03T00:00:00Z",
        "extractor": {"name": "fixture", "version": "1"},
        "case": {"projectNo": P, "brigadeCode": "XISHAN", "unitName": T.UNIT, "inspectionForm": "ROUTINE",
                 "notificationTarget": "UNKNOWN"},
        "initialInspection": {"clientRef": "initial", "stage": "INITIAL_CHECK", "inspectionDate": "2026-10-01",
                              "products": product},
        "files": [{"clientRef": "file:notice", "sourceRelativePath": "通知书.pdf", "relativePath": "normalized/notice.pdf"},
                  {"clientRef": "file:report", "sourceRelativePath": "检验报告.pdf", "relativePath": "normalized/report.pdf"}],
        "documentSlots": [{"clientRef": "slot:n", "slotCode": "RECTIFICATION_ORDER", "inspectionRef": "initial",
                           "documentDate": "2026-10-05", "versions": [{"kind": "ELECTRONIC", "fileRef": "file:notice"}]}]
        if notice else [],
        "otherAttachments": ([] if notice else [{"clientRef": "attachment:notice", "slotCode": "OTHER_ATTACHMENT",
                                                 "title": "通知书", "fileRef": "file:notice"}])
        + [{"clientRef": "attachment:report", "slotCode": "OTHER_ATTACHMENT", "title": "检验报告", "fileRef": "file:report"}],
    }
    (w / "case-data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert c.L.run("compose", "--work-dir", str(w), "--case-data", str(w / "case-data.json")) == 0


def _finish(c, notice=False, capsys=None):
    """整理 → 核验 → 归档（真实命令行），返回归档后的当前代。"""
    head = capture.verified_package(c.layout, P)
    zip_path = c.layout.root / head["package"]["relativePath"]
    if c.src.fields is not None:
        _organize_with_notice(c, zip_path, notice)
    else:
        c.L.organize(zip_path)
    assert c.L.run("local-verify", "--project", P) == 0
    if capsys is not None:
        capsys.readouterr()
    assert _completed(c)
    return capture.verified_package(c.layout, P)


def _first_generation(c, state, notice=False):
    """起点：completed（已归档）、pending（已接件未整理）、missing / corrupt（未归档且原包缺失/损坏）。"""
    source.request_case_material_collection(c.layout, T.BATCH, T.RWID, P, requested_at=T.NOW)
    shot = c.layout.root / "synthetic-material-detail.png"
    shot.write_bytes(b"synthetic full detail fixture")
    source.add_detail(c.layout, T.BATCH, T.RWID, T.full_fields(),
                      source_url=f"https://source.example/#/xfjd/projectDetail?RWID={T.RWID}",
                      screenshot=shot, captured_at=FIRST_AT if c.src.fields is not None else T.NOW)
    first = T._attach(c, T.BATCH, "a.zip", "第一代")["records"][T.RWID]["package"]
    if state == "completed":
        _finish(c, notice)
        assert capture.verified_package(c.layout, P)["location"] == "ARCHIVED"
    elif state == "missing":
        (c.layout.root / first["relativePath"]).unlink()
    elif state == "corrupt":
        (c.layout.root / first["relativePath"]).write_bytes(b"PK broken")
    return first


def _open_batch(c, batch):
    """新的年度批次：稳定清单 + 身份详情（来源当前的样子）。"""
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


def _clicking(c, text):
    def start(path):
        request = json.loads(Path(path).read_text(encoding="utf-8"))
        Path(request["checkpointPath"]).write_text(json.dumps({
            "rwid": T.RWID, "projectNo": P, "state": "SUBMITTED", "submitted": True}), encoding="utf-8")
        _pdf_zip(c.downloads / f"pack-{text}.zip", text)

    return start


def _capture(c, batch, reason, today):
    return capture.capture_known_case(c.layout, T.FixtureBrowser(), batch, T.RWID, P,
                                      refresh_reason=reason, today=today)


def _pack(c, batch, reason, text, today, attempt=1):
    return package.package_known_case(c.layout, c.config, T.FixtureBrowser(), batch, T.RWID, P, session="matrix",
                                      timeout=5, refresh_reason=reason, start_request=_clicking(c, text),
                                      today=today, attempt=attempt)


def _cli(c, capsys, *argv):
    capsys.readouterr()
    rc = c.L.run(*argv)
    out = capsys.readouterr()
    return rc, out.out, out.err


def _gen_new_batch(c, batch, reason, text, today):
    _open_batch(c, batch)
    captured = _capture(c, batch, reason, today)
    assert captured["status"] == "DETAIL_CAPTURED", captured
    packed = _pack(c, batch, reason, text, today)
    assert packed["status"] == "ATTACHED", packed


def _gen_same_batch_cli(c, batch, reason, text, capsys):
    """同一换代批次里用公开命令行再接一代：snapshot-downloads + await-download --attach。"""
    rc, out, err = _cli(c, capsys, "source", "snapshot-downloads", "--batch-id", batch, "--rwid", T.RWID,
                        "--refresh-reason", reason)
    assert rc == 0, err
    baseline = json.loads(out)["path"]
    _pdf_zip(c.downloads / f"cli-{text}.zip", text)
    rc, out, err = _cli(c, capsys, "source", "await-download", "--batch-id", batch, "--rwid", T.RWID,
                        "--download-baseline", baseline, "--attach", "--refresh-reason", reason,
                        "--timeout-seconds", "10")
    assert rc == 0, err


def _gen_original_batch(c, reason, text, today):
    ref = package._validated_refresh(c.layout, P, reason, today, batch_id=T.BATCH, rwid=T.RWID)
    baseline = source.record_download_baseline(c.layout, T.BATCH, T.RWID, c.downloads, observed_at=LATER,
                                               refresh_of_sha=ref["ofSha"], refresh_reason=reason)
    path = c.downloads / f"orig-{text}.zip"
    _pdf_zip(path, text)
    source.attach_package(c.layout, T.BATCH, T.RWID, path, download_baseline=baseline,
                          allowed_download_dir=c.downloads, stability_interval=0, sleep_fn=lambda _: None,
                          refresh_of_sha=ref["ofSha"], refresh_reason=reason)


def _assert_chain(c, shas):
    head = capture.verified_package(c.layout, P)
    assert head["package"]["sha256"] == shas[-1]
    assert head.get("generations", [head["package"]["sha256"]]) == shas
    decision = views.package_decision_for_project(c.layout, P, today=LAT)
    assert decision["code"] != "PKG_HOLD_PACKAGE_UNKNOWN", decision
    return head


def _archive_kept(before, c):
    after = _archive_files(c)
    assert all(after.get(path) == digest for path, digest in before.items())


# ---------- 矩阵 ----------

def _cells():
    cells = []
    for scenario in PROGRESS:                                    # 归档案 × 近期不合格 × 六种来源进展（新批次）
        cells.append(("completed", RECENT, scenario, "new", True))
    for pattern in ("same", "orig"):                             # 归档案 × 近期不合格 × 同批连续 / 原批转新批
        cells.append(("completed", RECENT, "待结果→出不合格", pattern, True))
    for state in ("completed", "pending"):
        for reason in (USER, SPECIAL):
            for pattern in ("new", "same", "orig"):
                for between in (True, False):
                    cells.append((state, reason, "", pattern, between))
    for pattern in ("new", "same", "orig"):                      # 未归档 × 近期不合格
        cells.append(("pending", RECENT, "待结果→仍待结果", pattern, True))
    for state in ("missing", "corrupt"):                         # 未归档坏包 × BAD_LOCAL
        for pattern in ("new", "same", "orig"):
            for between in (True, False):
                cells.append((state, BAD, "", pattern, between))
    return cells


@pytest.mark.parametrize(("state", "reason", "scenario", "pattern", "between"), _cells(),
                         ids=lambda v: v if isinstance(v, str) else ("归档后再换" if v else "不归档直接换"))
def test_refresh_matrix(e, capsys, state, reason, scenario, pattern, between):
    progress = PROGRESS.get(scenario)
    notice = bool(progress and progress[1])
    first = _first_generation(e, state, notice)
    today = LAT if reason == RECENT else None
    archived = _archive_files(e)
    # 到期判定：近期不合格的起点必须在名单里（否则不是本格要测的情形）
    if reason == RECENT:
        assert views.package_decision_for_project(e.layout, P, today=LAT)["action"] == "REFRESH_CANDIDATE"
    if progress:
        e.src.fields = progress[2]                               # 来源有了进展
    # 第 2 代
    if pattern in ("new", "same"):
        _gen_new_batch(e, T.BATCH2, reason, "第二代", today)
    else:
        _gen_original_batch(e, reason, "第二代", today)
    second = capture.verified_package(e.layout, P)["package"]
    assert second["supersedes"] == first["sha256"] and second["refreshReason"] == reason
    assert second.get("generation") == 2
    _assert_chain(e, [first["sha256"], second["sha256"]])
    assert not _completed(e)                                     # 新一代待整理：完成态让位
    _archive_kept(archived, e)
    if between:
        _finish(e, notice, capsys)
        _assert_chain(e, [first["sha256"], second["sha256"]])
        archived = _archive_files(e)
    # 第 3 代
    if pattern == "same":
        if reason in (USER, SPECIAL):
            _gen_same_batch_cli(e, T.BATCH2, reason, "第三代", capsys)
        else:
            # 近期不合格：本批登记只覆盖第 1 代，不借给第 3 代（刚接的第 2 代没到回看间隔）；坏包：第 2 代能读回，不成立
            before = _tree(e.layout.root), _tree(e.downloads)
            rc, _out, err = _cli(e, capsys, "source", "snapshot-downloads", "--batch-id", T.BATCH2, "--rwid", T.RWID,
                                 "--refresh-reason", reason)
            assert rc != 0 and ("到期更新候选" in err or "BAD_LOCAL" in err or "不一致" in err), err
            after = _tree(e.layout.root), _tree(e.downloads)
            assert after == before, sorted(k for k in set(before[0]) | set(after[0]) if before[0].get(k) != after[0].get(k))
            _gen_new_batch(e, BATCH3, USER, "第三代", None)
    else:
        _gen_new_batch(e, BATCH3, USER, "第三代", None)
    third = capture.verified_package(e.layout, P)["package"]
    assert third["supersedes"] == second["sha256"] and third.get("generation") == 3
    _assert_chain(e, [first["sha256"], second["sha256"], third["sha256"]])
    _archive_kept(archived, e)
    head = _finish(e, notice, capsys)
    assert head["location"] == "ARCHIVED" and head["generations"][-1] == third["sha256"]
    completions = _rec(e)["history"]["completions"]
    assert completions[-1]["packageSha256"] == third["sha256"]
    # 下一代仍可办：代链完整，显式更新能找到当前代
    assert package._validated_refresh(e.layout, P, USER, None)["ofSha"] == third["sha256"]


# ---------- 到期资格登记：只在申请时核一次，绑定本案本批被替换件 ----------

@pytest.mark.parametrize("scenario", ["待结果→出不合格", "复查到期→已复查合格"])
def test_recent_eligibility_survives_identity_already_showing_progress(e, scenario):
    """新批次的身份详情已经是新内容（来源进展先被看到）：按本批观察之前的证据核资格，登记后打包放行。"""
    first_fields, notice, later = PROGRESS[scenario]
    first = _first_generation(e, "completed", notice)
    e.src.fields = later
    _open_batch(e, T.BATCH2)
    assert views.package_decision_for_project(e.layout, P, today=LAT)["action"] != "REFRESH_CANDIDATE"
    assert views.refresh_eligibility(e.layout, P, batch_id=T.BATCH2, today=LAT)["basis"] == "BEFORE_BATCH"
    assert _capture(e, T.BATCH2, RECENT, LAT)["status"] == "DETAIL_CAPTURED"
    registered = source.registered_refresh_eligibility(e.layout, T.BATCH2, T.RWID, P)
    assert registered["ofSha"] == first["sha256"] and registered["basis"] == "BEFORE_BATCH"
    assert registered["batchId"] == T.BATCH2 and registered["projectNo"] == P
    assert _pack(e, T.BATCH2, RECENT, "第二代", LAT)["status"] == "ATTACHED"


def test_recent_eligibility_is_not_borrowed_by_another_batch_or_a_tampered_registration(e):
    first = _first_generation(e, "completed")
    e.src.fields = None
    _open_batch(e, T.BATCH2)
    # 第 1 代刚接件（真实今天）：不在回看间隔外，按当前证据不是候选
    with pytest.raises(source.SourceIntakeError, match="到期更新候选"):
        _capture(e, T.BATCH2, RECENT, None)
    # 在“30 天后”申请：登记
    _open_batch(e, BATCH3)
    assert _capture(e, BATCH3, RECENT, LAT)["status"] == "DETAIL_CAPTURED"
    assert source.registered_refresh_eligibility(e.layout, BATCH3, T.RWID, P)["ofSha"] == first["sha256"]
    # 别的批次借不到：BATCH2 没有登记，按当前（真实今天）判定仍拒绝，零写入
    before = _tree(e.layout.root)
    with pytest.raises(source.SourceIntakeError, match="到期更新候选"):
        _pack(e, T.BATCH2, RECENT, "第二代", None)
    assert _tree(e.layout.root) == before
    # 别的案号借不到
    assert source.registered_refresh_eligibility(e.layout, BATCH3, T.RWID, T.OTHER_PROJECT) is None
    # 登记被改（被替换件不符）：不认，按当前证据重算 → 拒绝
    path, state = source._load_capture(e.layout, BATCH3)
    state["records"][T.RWID]["materialCollection"]["refreshEligibility"]["ofSha"] = "sha256:" + "0" * 64
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert source.registered_refresh_eligibility(e.layout, BATCH3, T.RWID, P) is None
    with pytest.raises(source.SourceIntakeError, match="到期更新候选"):
        _pack(e, BATCH3, RECENT, "第二代", None)


def test_recent_registration_is_not_borrowed_for_the_next_generation_in_the_same_batch(e, capsys):
    """第 2 代在本批接入（未归档）后，本批登记不能再替第 3 代放行：接件前零写入拒绝。"""
    first = _first_generation(e, "completed", True)
    e.src.fields = None
    _open_batch(e, T.BATCH2)
    assert _capture(e, T.BATCH2, RECENT, LAT)["status"] == "DETAIL_CAPTURED"
    assert _pack(e, T.BATCH2, RECENT, "第二代", LAT)["status"] == "ATTACHED"
    second = capture.verified_package(e.layout, P)["package"]
    assert second["supersedes"] == first["sha256"]
    # 续办（接件完成后进程被杀，同一次打包再跑）：直接回到已接的包，不再等待，水位不退回“等待下载”
    waterline = _rec(e)
    rerun = _pack(e, T.BATCH2, RECENT, "第二代", LAT)
    assert rerun["status"] == "RESUME_ORIGINAL_PACKAGE" and rerun["package"]["sha256"] == second["sha256"]
    assert rerun["packageClickAttempts"] == 0 and _rec(e) == waterline
    rc, out, err = _cli(e, capsys, "source", "snapshot-downloads", "--batch-id", T.BATCH2, "--rwid", T.RWID,
                        "--refresh-reason", RECENT)
    assert rc == 0, err                                        # 基线本身不写业务状态
    baseline = json.loads(out)["path"]
    _pdf_zip(e.downloads / "c.zip", "第三代")
    before = _tree(e.layout.root)
    rc, _out, err = _cli(e, capsys, "source", "await-download", "--batch-id", T.BATCH2, "--rwid", T.RWID,
                         "--download-baseline", baseline, "--attach", "--refresh-reason", RECENT,
                         "--timeout-seconds", "10")
    assert rc != 0 and "不借给下一代" in err, err
    assert _tree(e.layout.root) == before
    assert capture.verified_package(e.layout, P)["package"]["sha256"] == second["sha256"]


# ---------- 坏包更新（BAD_LOCAL） ----------

@pytest.mark.parametrize("bad", ["missing", "corrupt"])
def test_bad_local_on_an_unarchived_case_takes_baseline_and_attach_like_before(e, bad):
    """改前行为：未归档案原包缺失/损坏，带 BAD_LOCAL 在原批次建基线、接包。"""
    first = _first_generation(e, bad)
    of = package._validated_refresh(e.layout, P, BAD, None, batch_id=T.BATCH, rwid=T.RWID)
    assert of["ofSha"] == first["sha256"]
    baseline = source.record_download_baseline(e.layout, T.BATCH, T.RWID, e.downloads, observed_at=LATER,
                                               refresh_of_sha=first["sha256"], refresh_reason=BAD)
    path = e.downloads / "b.zip"
    _pdf_zip(path, "第二代")
    source.attach_package(e.layout, T.BATCH, T.RWID, path, download_baseline=baseline,
                          allowed_download_dir=e.downloads, stability_interval=0, sleep_fn=lambda _: None,
                          refresh_of_sha=first["sha256"], refresh_reason=BAD)
    head = _assert_chain(e, [first["sha256"], capture.verified_package(e.layout, P)["package"]["sha256"]])
    assert head["package"]["refreshReason"] == BAD


def test_bad_local_is_refused_when_the_package_reads_back_or_on_an_archived_case(e):
    first = _first_generation(e, "pending")
    before = _tree(e.layout.root)
    with pytest.raises(source.SourceIntakeError, match="BAD_LOCAL 不成立"):
        source.record_download_baseline(e.layout, T.BATCH, T.RWID, e.downloads, observed_at=LATER,
                                        refresh_of_sha=first["sha256"], refresh_reason=BAD)
    assert _tree(e.layout.root) == before
    (e.layout.root / first["relativePath"]).unlink()
    with pytest.raises(source.SourceIntakeError, match="唯一登记"):
        source.record_download_baseline(e.layout, T.BATCH, T.RWID, e.downloads, observed_at=LATER,
                                        refresh_of_sha="sha256:" + "1" * 64, refresh_reason=BAD)


# ---------- 等待并接包：基线已被消费，先拒绝、不写送达 ----------

def test_await_attach_with_a_consumed_baseline_refuses_before_recording_delivery(e):
    first = _first_generation(e, "completed")
    _open_batch(e, T.BATCH2)
    assert _capture(e, T.BATCH2, USER, None)["status"] == "DETAIL_CAPTURED"
    baseline = source.record_download_baseline(e.layout, T.BATCH2, T.RWID, e.downloads)
    path = e.layout.root / baseline["relativePath"]
    path.with_name(path.name + ".consumed.json").write_text(json.dumps({
        "schemaVersion": "DownloadBaselineConsumptionV1", "batchId": baseline["batchId"], "rwid": baseline["rwid"],
        "projectNo": baseline["projectNo"], "baselineRelativePath": baseline["relativePath"],
        "baselineFingerprint": baseline["fingerprint"], "packageSha256": "sha256:" + "7" * 64,
        "consumedAt": T.NOW}), encoding="utf-8")
    _pdf_zip(e.downloads / "b.zip", "第二代")
    before, waterline = _tree(e.layout.root), _rec(e)
    with pytest.raises(source.SourceIntakeError, match="已被其他案卷包消费"):
        source.await_download(e.layout, T.BATCH2, T.RWID, download_baseline=baseline, download_dir=e.downloads,
                              allowed_download_dir=e.downloads, attach=True, timeout_seconds=2, poll_seconds=0.05,
                              stability_interval=0, refresh_of_sha=first["sha256"], refresh_reason=USER)
    assert _tree(e.layout.root) == before and _rec(e) == waterline and _completed(e)


# ---------- 换代中途停下：显式收口 ----------

def _half_refresh(c):
    """归档案：新批次申请换代并采完详情，没接包（留下“待处理案卷/<案号>/”）。"""
    first = _first_generation(c, "completed")
    _open_batch(c, T.BATCH2)
    assert _capture(c, T.BATCH2, USER, None)["status"] == "DETAIL_CAPTURED"
    pending = c.layout.pending_case_dir(P)
    assert pending.is_dir() and _completed(c)
    return first, pending


def test_close_refresh_moves_the_refresh_residue_and_lets_an_amendment_open(e, capsys):
    first, pending = _half_refresh(e)
    archived, files = _archive_files(e), sorted(p.name for p in pending.iterdir())
    with pytest.raises(ws.WorkspaceStateError, match="待处理目录或活动工作区已存在"):
        amendment.amend(e.layout, P, "合成修订")
    rc, out, err = _cli(e, capsys, "source", "close-refresh", "--batch-id", T.BATCH2, "--rwid", T.RWID,
                        "--outcome", "ABANDONED", "--reason", "合成：本次换代放弃")
    assert rc == 0, err
    closure = json.loads(out)["refreshClosure"]
    residue = closure["residue"]
    assert residue["status"] == "MOVED" and residue["fromRelativePath"].endswith(P)
    moved = e.layout.root / residue["toRelativePath"]
    assert not pending.exists() and sorted(p.name for p in moved.iterdir()) == files
    assert moved.name.startswith(source.REFRESH_RESIDUE_PREFIX) and moved.parent.name == P
    assert closure["refreshOfSha"] == first["sha256"] and closure["reason"] == "合成：本次换代放弃"
    assert _completed(e) and _archive_files(e) == archived
    # 收口后本批不再续办
    with pytest.raises(source.SourceIntakeError, match="已显式收口"):
        source.record_download_baseline(e.layout, T.BATCH2, T.RWID, e.downloads, refresh_of_sha=first["sha256"],
                                        refresh_reason=USER)
    # 同一命令重跑：幂等
    rc, out, err = _cli(e, capsys, "source", "close-refresh", "--batch-id", T.BATCH2, "--rwid", T.RWID,
                        "--outcome", "ABANDONED", "--reason", "合成：本次换代放弃")
    assert rc == 0 and json.loads(out)["refreshClosure"]["residue"]["status"] == "MOVED", err
    # 不同原因改写：拒绝
    rc, _out, err = _cli(e, capsys, "source", "close-refresh", "--batch-id", T.BATCH2, "--rwid", T.RWID,
                         "--outcome", "ABANDONED", "--reason", "另一个原因")
    assert rc != 0 and "不同" in err
    assert amendment.amend(e.layout, P, "合成修订")["status"] == "OPENED"


def test_close_refresh_after_same_bytes_lets_the_next_batch_refresh(e):
    first = _first_generation(e, "completed")
    _open_batch(e, T.BATCH2)
    assert _capture(e, T.BATCH2, USER, None)["status"] == "DETAIL_CAPTURED"
    with pytest.raises(source.SourceIntakeError, match="字节相同"):
        _pack(e, T.BATCH2, USER, "第一代", None)
    assert _completed(e)
    _open_batch(e, BATCH3)
    assert _capture(e, BATCH3, USER, None)["status"] == "RESUME_ORIGINAL_DOWNLOAD"     # 未收口：挡住后续批次
    result = source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成：重取与当前代字节相同",
                                  outcome="UNCHANGED_SAME_BYTES")
    closure = result["refreshClosure"]
    assert closure["downloadRequests"] and closure["downloadRequests"][0]["submitted"] is True
    assert closure["residue"]["status"] == "MOVED"
    for item in e.downloads.glob("*.zip"):
        item.unlink()
    assert _capture(e, BATCH3, USER, None)["status"] == "DETAIL_CAPTURED"
    assert _pack(e, BATCH3, USER, "第二代", None)["status"] == "ATTACHED"
    second = capture.verified_package(e.layout, P)["package"]
    assert second["supersedes"] == first["sha256"]
    _assert_chain(e, [first["sha256"], second["sha256"]])
    assert _finish(e)["location"] == "ARCHIVED"


@pytest.mark.parametrize("intruder", ["extra-file", "package", "subdir"])
def test_close_refresh_refuses_and_keeps_everything_when_the_residue_is_not_only_this_refresh(e, intruder):
    _first, pending = _half_refresh(e)
    if intruder == "extra-file":
        (pending / "人工放的.txt").write_text("x", encoding="utf-8")
    elif intruder == "package":
        _pdf_zip(pending / "别的包.zip", "第四代")
    else:
        (pending / "子目录").mkdir()
    before, waterline = _tree(e.layout.root), _rec(e)
    with pytest.raises(source.SourceIntakeError, match="收口拒绝、原样不动"):
        source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    assert _tree(e.layout.root) == before and _rec(e) == waterline


def test_close_refresh_target_exists_is_not_overwritten(e, monkeypatch):
    _first, pending = _half_refresh(e)
    stamp = "2026-12-24T01:02:03+00:00"
    target = e.layout.batch_dir(T.BATCH2) / "material-capture" / P / (source.REFRESH_RESIDUE_PREFIX + "20261224T010203Z")
    target.mkdir(parents=True)
    before = _tree(e.layout.root)
    with pytest.raises(source.SourceIntakeError, match="目标位置已存在"):
        source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED", closed_at=stamp)
    assert _tree(e.layout.root) == before and pending.is_dir()


def test_close_refresh_interrupted_before_the_move_resumes(e, monkeypatch):
    _first, pending = _half_refresh(e)
    real = source.os.rename

    def boom(*_a, **_k):
        raise OSError("合成：移动前中断")

    monkeypatch.setattr(source.os, "rename", boom)
    with pytest.raises(OSError):
        source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    _, state = source._load_capture(e.layout, T.BATCH2)
    assert state["records"][T.RWID]["refreshClosure"]["residue"]["status"] == "MOVING" and pending.is_dir()
    monkeypatch.setattr(source.os, "rename", real)
    result = source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    assert result["refreshClosure"]["residue"]["status"] == "MOVED" and not pending.exists()


def test_close_refresh_interrupted_after_the_move_resumes(e, monkeypatch):
    _first, pending = _half_refresh(e)
    real = source.os.rename

    def move_then_die(a, b):
        real(a, b)
        raise KeyboardInterrupt

    monkeypatch.setattr(source.os, "rename", move_then_die)
    with pytest.raises(KeyboardInterrupt):
        source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    monkeypatch.setattr(source.os, "rename", real)
    assert not pending.exists()
    result = source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    assert result["refreshClosure"]["residue"]["status"] == "MOVED"


def test_close_refresh_is_refused_once_the_new_generation_is_attached_or_without_a_refresh(e):
    _first_generation(e, "completed")
    with pytest.raises(source.SourceIntakeError, match="没有登记的换代申请"):
        source.close_refresh(e.layout, T.BATCH, T.RWID, reason="合成", outcome="ABANDONED")
    _gen_new_batch(e, T.BATCH2, USER, "第二代", None)
    before = _tree(e.layout.root)
    with pytest.raises(source.SourceIntakeError, match="已接入新一代"):
        source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="ABANDONED")
    assert _tree(e.layout.root) == before


def test_close_refresh_on_an_unarchived_case_never_moves_its_pending_folder(e):
    _first_generation(e, "pending")
    _open_batch(e, T.BATCH2)
    assert _capture(e, T.BATCH2, USER, None)["status"] == "DETAIL_CAPTURED"
    pending = e.layout.pending_case_dir(P)
    files = sorted(p.name for p in pending.iterdir())
    result = source.close_refresh(e.layout, T.BATCH2, T.RWID, reason="合成", outcome="NO_NEW_PACKAGE")
    assert result["refreshClosure"]["residue"] is None
    assert sorted(p.name for p in pending.iterdir()) == files


# ---------- 复发场景：进程被杀/重启、未登录/登录过期、网络中断 ----------

class _Killed(BaseException):
    """模拟进程被杀：不是普通异常，任何 except Exception 都接不住。"""


@pytest.mark.parametrize("scenario", ["复查到期→已复查合格"])
@pytest.mark.parametrize("point", ["before-detail", "before-click", "after-click"])
def test_recent_refresh_killed_midway_resumes_on_the_registration_even_after_a_restart(e, monkeypatch, point, scenario):
    """申请时登记的到期资格落了盘：进程被杀、电脑重启后（不再给“30 天后”的日期，按真实今天）原命令续办，不重算资格。"""
    _a, notice, later = PROGRESS[scenario]
    first = _first_generation(e, "completed", notice)
    archived = _archive_files(e)
    assert views.package_decision_for_project(e.layout, P, today=LAT)["action"] == "REFRESH_CANDIDATE"
    e.src.fields = later                                         # 来源已复查合格
    _open_batch(e, T.BATCH2)
    if point == "before-detail":
        real = source.add_detail

        def killed(*_a, **_k):
            raise _Killed

        monkeypatch.setattr(source, "add_detail", killed)
        with pytest.raises(_Killed):
            _capture(e, T.BATCH2, RECENT, LAT)
        monkeypatch.setattr(source, "add_detail", real)
    else:
        assert _capture(e, T.BATCH2, RECENT, LAT)["status"] == "DETAIL_CAPTURED"
        def die(_path):
            if point == "after-click":
                _clicking(e, "第二代")(_path)
            raise _Killed

        with pytest.raises(_Killed):
            package.package_known_case(e.layout, e.config, T.FixtureBrowser(), T.BATCH2, T.RWID, P, session="m",
                                       timeout=5, refresh_reason=RECENT, start_request=die, today=LAT)
    assert _completed(e) and _archive_files(e) == archived
    assert source.registered_refresh_eligibility(e.layout, T.BATCH2, T.RWID, P)["ofSha"] == first["sha256"]
    # 重启后：today 不再给（真实今天，第 1 代刚接件，按当前证据不是候选），凭登记续办
    if point == "before-detail":
        assert _capture(e, T.BATCH2, RECENT, None)["status"] == "DETAIL_CAPTURED"
    result = _pack(e, T.BATCH2, RECENT, "第二代", None)
    assert result["status"] in {"ATTACHED"}, result
    _assert_chain(e, [first["sha256"], capture.verified_package(e.layout, P)["package"]["sha256"]])
    assert _finish(e, notice)["location"] == "ARCHIVED"


@pytest.mark.parametrize("scenario", ["待结果→出不合格"])
@pytest.mark.parametrize("where", ["detail", "panel"])
def test_login_expired_midway_keeps_the_completed_case_and_resumes_after_login(e, where, scenario):
    """监督系统未登录/登录过期：页面读取报错，完成态与归档不动；恢复登录后原命令续办到第 2 代归档。"""
    _a, notice, later = PROGRESS[scenario]
    first = _first_generation(e, "completed", notice)
    archived = _archive_files(e)
    e.src.fields = later
    _open_batch(e, T.BATCH2)

    class Expired(T.FixtureBrowser):
        def read_full_detail(self, *_a):
            raise source.SourceIntakeError("合成：登录已过期，页面跳到登录页")

        def run(self, code):
            raise source.SourceIntakeError("合成：登录已过期，页面跳到登录页")

    if where == "detail":
        with pytest.raises(source.SourceIntakeError, match="登录已过期"):
            capture.capture_known_case(e.layout, Expired(), T.BATCH2, T.RWID, P, refresh_reason=RECENT, today=LAT)
        assert _completed(e) and _archive_files(e) == archived
        assert _capture(e, T.BATCH2, RECENT, LAT)["status"] == "DETAIL_CAPTURED"
    else:
        assert _capture(e, T.BATCH2, RECENT, LAT)["status"] == "DETAIL_CAPTURED"
        with pytest.raises(source.SourceIntakeError, match="登录已过期"):
            package.package_known_case(e.layout, e.config, Expired(), T.BATCH2, T.RWID, P, session="m", timeout=5,
                                       refresh_reason=RECENT, start_request=_clicking(e, "第二代"), today=LAT)
        assert _completed(e) and _archive_files(e) == archived and not list(e.downloads.iterdir())
    assert _pack(e, T.BATCH2, RECENT, "第二代", LAT)["status"] == "ATTACHED"
    _assert_chain(e, [first["sha256"], capture.verified_package(e.layout, P)["package"]["sha256"]])
    assert _finish(e, notice)["location"] == "ARCHIVED"


@pytest.mark.parametrize("scenario", ["待结果→仍待结果"])
def test_network_interrupted_download_waits_without_touching_the_completed_case_then_attaches(e, scenario):
    """网络/代理中断：点了打包，只落下半截下载文件——完成态与归档不动，等待；包到齐后原命令续办接件。"""
    _a, notice, later = PROGRESS[scenario]
    first = _first_generation(e, "completed", notice)
    archived = _archive_files(e)
    e.src.fields = later
    _open_batch(e, T.BATCH2)
    assert _capture(e, T.BATCH2, RECENT, LAT)["status"] == "DETAIL_CAPTURED"

    def half(path):
        request = json.loads(Path(path).read_text(encoding="utf-8"))
        Path(request["checkpointPath"]).write_text(json.dumps({
            "rwid": T.RWID, "projectNo": P, "state": "SUBMITTED", "submitted": True}), encoding="utf-8")
        (e.downloads / "pack.zip.crdownload").write_bytes(b"PK partial")

    waiting = package.package_known_case(e.layout, e.config, T.FixtureBrowser(), T.BATCH2, T.RWID, P, session="m",
                                         timeout=1, refresh_reason=RECENT, start_request=half, today=LAT)
    assert waiting["status"] in {"WAITING", "STALLED"} and waiting["packageClickAttempts"] == 1
    assert _completed(e) and _archive_files(e) == archived
    (e.downloads / "pack.zip.crdownload").unlink()
    _pdf_zip(e.downloads / "pack.zip", "第二代")                   # 网络恢复，包到齐
    resumed = _pack(e, T.BATCH2, RECENT, "第二代", None)          # 第二天续办：不重点击，凭登记
    assert resumed["status"] == "ATTACHED" and resumed["packageClickAttempts"] == 0
    _assert_chain(e, [first["sha256"], capture.verified_package(e.layout, P)["package"]["sha256"]])
    assert _finish(e, notice)["location"] == "ARCHIVED"
