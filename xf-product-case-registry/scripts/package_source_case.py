"""Resume one known case's native ZIP delivery without replaying package clicks."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from . import annual_browser as browser_api
    from . import capture_source_case as capture
    from . import source_intake as source
    from . import workspace_state as ws
else:
    import annual_browser as browser_api
    import capture_source_case as capture
    import source_intake as source
    import workspace_state as ws


def _read_request(layout, path: Path, context: dict) -> dict:
    request = ws._read_progress_json(path, layout.root, "单案下载请求")
    if any(request.get(key) != context[key] for key in ("batchId", "rwid", "projectNo")):
        raise source.SourceIntakeError("原下载请求不属于当前案卷，拒绝跨案复用")
    baseline = Path(request["baselinePath"])
    checkpoint = Path(request["checkpointPath"])
    ws._validated_workspace_path(baseline, layout.root, "原下载基线", must_exist=True)
    ws._validated_workspace_path(checkpoint, layout.root, "原打包动作", must_exist=False)
    source._validate_bound_download_baseline(
        layout, context["batchId"], context["rwid"], context["projectNo"], baseline,
    )
    return request


def _await_request(layout, config, context: dict, request: dict, timeout: int) -> dict:
    refresh = context.get("refresh") or {}
    result = source.await_download(
        layout, context["batchId"], context["rwid"],
        download_baseline=request["baselinePath"], download_dir=config.download_dir,
        allowed_download_dir=config.download_dir, attach=True, timeout_seconds=timeout,
        refresh_of_sha=refresh.get("ofSha"), refresh_reason=refresh.get("reason"),
    )
    return {key: value for key, value in result.items() if key != "capture"}

# 页面内选择读取器与点击前控制器共用同一份源码：SELECTION_BODY 位于 playwright_cli_download.cjs，护栏位于
# browser_source_capture.mjs(VISIBLE_GUARDS)，两处逐字内联；只读可见 DOM，不读取框架内部数据。
def selection_reader() -> str:
    scripts = Path(__file__).parent
    guards_module = (scripts / "browser_source_capture.mjs").read_text(encoding="utf-8")
    guards = guards_module.split("// VISIBLE_GUARDS_START\n", 1)[1].split("// VISIBLE_GUARDS_END", 1)[0]
    controller = (scripts / "playwright_cli_download.cjs").read_text(encoding="utf-8")
    body = controller.split("// SELECTION_BODY_START\nconst SELECTION_BODY = String.raw`", 1)[1].split(
        "`;\n// SELECTION_BODY_END", 1
    )[0]
    return "function readPackageSelection(r){" + guards + body + "}"


def _cross_check_leaf_count(detail: dict) -> int | None:
    """详情目录的本案叶数，仅当该目录已被证明覆盖完整(coverageProven)时才可作为面板的交叉核对数；
    目录行数本身不是页面声明总数，缺证返回 None(下游不据此放行)。"""
    fields = detail.get("fields", {}) if isinstance(detail, dict) else {}
    if (fields.get("文书目录完整性") or {}).get("coverageProven") is not True:
        return None

    def leaves(node):
        kids = node.get("children") or []
        return sum(leaves(k) for k in kids) if kids else 1

    roots = [n for n in fields.get("文书目录", []) if n.get("currentProject") is True]
    return sum(leaves(n) for n in roots) if roots else None


# 每个脚本只做一个页面状态动作；动作后的效果由随后的独立只读观察核对。
_OPEN_PANEL = r"""async page => {
  const start=page.locator('button:visible').filter({hasText:/^开始打包$/});
  if(await start.count()!==0)return {panelAlreadyOpen:true};
  await page.locator('button:visible').filter({hasText:/^打\s*包$/}).press('Enter');
  return {panelOpenSubmitted:true};}"""
_OBSERVE_PANEL = r"""async page => {
  await page.locator('button:visible').filter({hasText:/^开始打包$/}).waitFor({state:'visible',timeout:10000});
  return {panelOpen:true};}"""
_CLEAR_SELECTION = r"""async page => {
  const clear=page.locator('button:visible').filter({hasText:/^取消所选数据$/});
  if(await clear.count()!==1)throw new Error('PACKAGE_CLEAR_CONTROL_NOT_UNIQUE');
  await clear.press('Enter');return {panelReady:true};}"""
_SELECT_ALL = r"""async page => {
  return await page.evaluate(()=>{
    // 单个页面脚本、同一份 DOM。控件归属不由“同一个非整页大容器”推断，而要同时满足三条独立证明：
    // 1) 打包操作区 = 唯一可见“开始打包”与“取消所选数据”两个按钮的最低公共容器，且它不能同时包含文书目录表（操作区必须比表所在区域更紧）；
    // 2) 打包面板 = 该操作区与唯一带“审批日期”表头的文书目录表的最低公共容器，不得是整个页面；
    // 3) 面板内可见的“全选”按钮恰好 1 个，并且它位于上述打包操作区内。
    // 面板外同名控件不参与也不点击；面板内工具栏等操作区之外的“全选”不会被采信；任何一条不成立、被禁用或点击抛错都直接抛出，调用方不得回退逐叶。
    const vis=e=>e.offsetWidth>0&&e.offsetHeight>0&&getComputedStyle(e).visibility!=='hidden';
    const t=s=>String(s??'').replace(/\s+/g,'');
    const one=(list,code)=>{if(list.length!==1)throw new Error(code);return list[0];};
    const outer=e=>e===document.body||e===document.documentElement;
    const buttons=text=>[...document.querySelectorAll('button')].filter(b=>vis(b)&&t(b.innerText)===text);
    const start=one(buttons('开始打包'),'SELECT_ALL_PANEL_NOT_MATCHED');
    const clear=one(buttons('取消所选数据'),'SELECT_ALL_PANEL_NOT_MATCHED');
    const table=one([...document.querySelectorAll('.el-table')].filter(x=>vis(x)
      &&(x.querySelector('.el-table__header-wrapper')?.innerText||'').includes('审批日期')),'SELECT_ALL_PANEL_NOT_MATCHED');
    let group=start;
    while(group&&!group.contains(clear))group=group.parentElement;
    if(!group||outer(group)||group.contains(table))throw new Error('SELECT_ALL_PANEL_NOT_MATCHED');
    let panel=group;
    while(panel&&!panel.contains(table))panel=panel.parentElement;
    if(!panel||outer(panel))throw new Error('SELECT_ALL_PANEL_NOT_MATCHED');
    const marks=[...panel.querySelectorAll('*')].filter(e=>vis(e)&&t(e.innerText)==='全选'
      &&![...e.children].some(c=>vis(c)&&t(c.innerText)==='全选'));
    const controls=[...new Set(marks.map(e=>e.closest('button')||e))];
    const control=one(controls,'SELECT_ALL_CONTROL_NOT_UNIQUE');
    if(control.tagName!=='BUTTON'||!panel.contains(control)||!vis(control))throw new Error('SELECT_ALL_CONTROL_NOT_UNIQUE');
    if(!group.contains(control))throw new Error('SELECT_ALL_CONTROL_NOT_IN_PACKAGING_GROUP');
    if(control.disabled)throw new Error('SELECT_ALL_CONTROL_DISABLED');
    control.click();
    return {selectAllSubmitted:true,panelAnchored:true};});}"""


def _click_leaf_script(leaf_id: str) -> str:
    return (
        "async page => {const id=" + json.dumps(leaf_id) + ";"
        "const label=page.locator('label.el-checkbox:visible').filter({has:"
        "page.locator('input[type=\"checkbox\"][value=\"'+id+'\"]')});"
        "if(await label.count()!==1)throw new Error('CURRENT_LEAF_CHECKBOX_NOT_UNIQUE');"
        "const box=label.locator('input[type=\"checkbox\"][value=\"'+id+'\"]');"
        "if(await box.isChecked())return {alreadySelected:true};"
        "await label.evaluate(e=>e.click());return {clickSubmitted:true};}"
    )


def _selection_plan(before: dict, *, select_all: bool = True) -> str:
    """纯决策。返回 ALL（先点一次面板“全选”）或 LEAVES（逐叶勾选已证明完整的本案叶集合）。

    只有读取器已证明“面板内没有任何外案/未知叶且本案叶集合完整”(canSelectAll 为真) 才用全选。
    面板带关联/外案叶时，没有可证明作用范围仅为本案的局部全选控件证据，就只逐叶选本案叶。
    作用范围未知（canSelectAll 缺失或非布尔）、本案叶为空、取消后仍有选中：一律拒绝，不猜控件。"""
    if not before.get("ready"):
        raise source.SourceIntakeError("本案完整选择状态未核实，拒绝选择")
    if not before.get("leaves"):
        raise source.SourceIntakeError("本案叶集合为空，拒绝选择")
    if before.get("selectedLeafIds"):
        raise source.SourceIntakeError("取消所选数据后仍有文书被选中，停止打包")
    scope = before.get("canSelectAll")
    if not isinstance(scope, bool):
        raise source.SourceIntakeError("全选作用范围未知，拒绝选择")
    if scope:
        return "ALL" if select_all else "LEAVES"
    # 逐叶只用于“已证明面板含关联根、且本案完整叶集合独立成立”：关联叶数必须是正整数，否则作用域不清，拒绝。
    foreign = before.get("foreignLeafCount")
    if type(foreign) is not int or foreign <= 0:
        raise source.SourceIntakeError("面板未证明含关联根，全选范围不清，拒绝选择")
    return "LEAVES"


def _select_leaves(browser, context: dict, *, select_all: bool = True, report: dict | None = None) -> list[dict]:
    rwid = context["rwid"]
    detail_args = [rwid, context["projectNo"], context["unitName"]]
    if context.get("org"):
        detail_args.append(context["org"])  # 大队预期值来自已保存详情，详情页实测必须相等
    live = browser.read_full_detail(*detail_args)
    # 预期(项目号/RWID/单位/大队)来自已保存的详情证据；实测来自当前页。叶集合完整性由面板自身的覆盖证明提供，
    # 详情目录只在其自身覆盖已证明时才作交叉核对数。
    cross_check = _cross_check_leaf_count(live)
    reader = selection_reader()

    def observe(expected_ids=None):
        request = {
            "rwid": rwid, "expectedLeafIds": expected_ids, "projectNo": context["projectNo"],
            "unitName": context["unitName"], "org": context.get("org"),
            "crossCheckLeafCount": cross_check, "declaredLeafCount": None, "declaredSourceVisible": False,
        }
        selection = browser.run(
            "async page => {return await page.evaluate(" + reader + ","
            + json.dumps(request) + ");}"
        )
        if not selection.get("ready"):
            error = source.SourceIntakeError(
                "本案完整选择状态尚未核实：" + selection.get("reason", "SELECTION_MISMATCH")
            )
            error.observation = selection
            raise error
        return selection

    browser.run(_OPEN_PANEL)           # 动作1：打开面板(若未打开)
    browser.run(_OBSERVE_PANEL)        # 观察：面板已出现
    browser.run(_CLEAR_SELECTION)      # 动作2：取消所选数据
    before = observe()                 # 观察：身份/根归属/完整叶证明后的初始选择
    mode = _selection_plan(before, select_all=select_all)
    ids = [leaf["id"] for leaf in before["leaves"]]
    done = mode == "ALL"
    if done:
        # 仅当面板内没有任何外案/未知叶且本案叶集合已证明完整时，才允许一次“全选”并回读精确集合。
        # 控件不唯一/面板未匹配/点击异常：一律向上抛出，不回退逐叶（异常后的选择状态未知，只会被拒绝，不会被补点）。
        browser.run(_SELECT_ALL)       # 动作3：全选(控件不唯一则在点击前失败)
        after = observe(ids)
    else:
        for leaf_id in ids:            # 逐叶：一个脚本一次点击，之后新观察
            browser.run(_click_leaf_script(leaf_id))
            current = observe(ids)
            if leaf_id not in current["selectedLeafIds"]:
                raise source.SourceIntakeError("CURRENT_LEAF_NOT_SELECTED")
        after = observe(ids)
    if (not after["allCurrentSelected"] or set(after["selectedLeafIds"]) != set(ids)
            or len(after["selectedLeafIds"]) != len(ids) or after.get("foreignSelectedCount")):
        raise source.SourceIntakeError("打包面板完整选中集合与本案 RWID 叶子不一致，停止打包")
    if report is not None:
        report.update({"mode": "ALL" if done else "LEAVES", "ownLeafCount": len(ids),
                       "foreignLeafCount": before.get("foreignLeafCount")})
    return after["leaves"]


def _node_executable() -> Path:
    runtime_path = Path(os.environ["LOCALAPPDATA"]) / "CodexBrowser/playwright/runtime.json"
    runtime = json.loads(runtime_path.read_text(encoding="utf-8-sig"))
    node = Path(runtime["node_executable"])
    if not node.is_absolute() or not node.is_file():
        raise source.SourceIntakeError("官方浏览器运行配置的 Node 入口无法回读")
    return node


def _start_request(request_path: Path) -> None:
    request = json.loads(request_path.read_text(encoding="utf-8"))
    result = subprocess.run(
        [str(_node_executable()), str(Path(__file__).with_name("playwright_cli_download.cjs")),
         str(request_path)],
        cwd=request.get("browserCwd"),
        capture_output=True, text=True, encoding="utf-8", timeout=65,
    )
    if result.returncode and not Path(request["checkpointPath"]).exists():
        raise source.SourceIntakeError("打包动作未建立断点；保留原请求，不重复新建基线")


def _request_outcome(layout, config, context, directory, request, timeout, *, started):
    checkpoint = Path(request["checkpointPath"])
    if checkpoint.exists():
        action = ws._read_progress_json(checkpoint, layout.root, "原打包动作")
        if action.get("submitted") is False:
            if action.get("state") == "SOURCE_DOCUMENT_HIDDEN":
                return {**capture.save_visibility_wait(layout, directory, context, "PACKAGE"),
                        "submitted": False, "packageClickAttempts": 0}
            raise source.SourceIntakeError(
                "原打包动作明确未发出：" + str(action.get("state")) + "；保留原请求，不重复点击"
            )
    return {**_await_request(layout, config, context, request, timeout),
            "packageClickAttempts": int(started)}


def _request_already_attached(layout, batch_id: str, rwid: str, request: dict) -> dict | None:
    """本批这份下载请求已由本批记录现绑的包消费并接入（消费回执登记的正是这个包）：续办直接回到这个包，
    不再进入等待（等待会把已接件的案在水位上退回“等待下载”）。只读。"""
    _, state = source._load_capture(layout, batch_id)
    bound = ((state.get("records") or {}).get(str(rwid)) or {}).get("package") or {}
    baseline = Path(str(request.get("baselinePath") or ""))
    receipt = baseline.with_name(baseline.name + ".consumed.json")
    if not bound.get("sha256") or not receipt.is_file():
        return None
    consumed = ws._read_progress_json(receipt, layout.root, "下载基线消费回执")
    if consumed.get("packageSha256") != bound["sha256"]:
        return None
    return {"status": "RESUME_ORIGINAL_PACKAGE", "projectNo": request.get("projectNo"), "batchId": batch_id,
            "rwid": str(rwid), "package": bound}


def _validated_refresh(layout, project: str, refresh_reason, today, *, batch_id: str | None = None,
                       rwid: str | None = None) -> dict:
    """显式更新：必须有合法理由和当前代包；近期不合格周期更新还须是到期更新候选；目录有变化（CATALOG_CHANGED）
    还须有比对当前代本身、结论为“多了或换了”的目录回看（事项179）。

    到期资格（RECENT_UNQUALIFIED）只在申请采集时核一次并登记进本批本案的采集请求（绑定批次、RWID、案号和被替换件）；
    之后本批的打包、建基线、接包凭这份登记放行，不再按新采到的详情重算——来源有了进展正是要重取包的原因。
    登记只认本批本 RWID、被替换件仍是当前代（或本批已按这次登记接入、尚未归档的新一代）；别的批次、别的案、
    被替换件已变或已归档的旧登记都不借用，改为按当前证据重新判定。"""
    if refresh_reason not in source.REFRESH_REASONS:
        raise source.SourceIntakeError("显式更新理由不在允许集合内，拒绝重新打包")
    if refresh_reason == "BAD_LOCAL":
        # 坏包诊断不静默变成下载：必须确认原包确实无法回读，且只记录过唯一一个包摘要。
        try:
            capture.verified_package(layout, project)
        except capture.PackageUnreadable as error:
            if error.state not in {"FILE_MISSING", "SHA_MISMATCH"}:
                raise  # 路径安全/身份无法确认不是可靠坏包结论
            recorded = capture.recorded_package_shas(layout, project)
            if len(recorded) != 1:
                raise source.SourceIntakeError("坏包更新要求项目只登记过唯一原包，请人工核对")
            return {"ofSha": recorded[0], "reason": refresh_reason}
        raise source.SourceIntakeError("原包可正常回读，BAD_LOCAL 不成立，拒绝重新打包")
    head = capture.verified_package(layout, project)
    if not head:
        raise source.SourceIntakeError("该案没有已验证的原包，无需也不能按更新处理")
    head_sha = head["package"]["sha256"]
    if refresh_reason in source.REGISTERED_REFRESH_REASONS:
        registered = source.registered_refresh_eligibility(layout, batch_id, rwid, project) if batch_id and rwid else None
        if registered is not None and registered.get("reason") != refresh_reason:
            registered = None  # 本批登记的是别的理由：不借用，按这次理由自己的依据判定
        if registered is not None:
            of_sha = registered["ofSha"]
            if of_sha == head_sha:
                return {"ofSha": head_sha, "reason": refresh_reason, "eligibility": registered}
            if (
                head["package"].get("supersedes") == of_sha
                and head.get("batchId") == batch_id
                and str(head.get("rwid")) == str(rwid)
                and head.get("location") != "ARCHIVED"
            ):
                # 本批已按这次登记接入新一代（尚未归档）：续办沿用登记，当前代就是新接入的这一代
                return {"ofSha": head_sha, "reason": refresh_reason, "eligibility": registered}
        if refresh_reason == "CATALOG_CHANGED":
            # 依据是比对当前代本身的“目录有变化”回看（事项179）；不成立时抛出拒绝
            return {"ofSha": head_sha, "reason": refresh_reason,
                    "review": source.catalog_refresh_basis(layout, project, head_sha)}
        if __package__:
            from . import ledger_views as views
        else:
            import ledger_views as views
        verdict = views.refresh_eligibility(layout, project, batch_id=batch_id, today=today)
        if not verdict["eligible"]:
            raise source.SourceIntakeError(
                "当前源证据不构成到期更新候选：" + verdict["decision"]["code"] + "，拒绝重新打包"
            )
    return {"ofSha": head_sha, "reason": refresh_reason}


def _directory_present(path: Path) -> bool:
    """区分确实缺失、断链、父级类型异常和权限错误。"""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        if path.parent == path:
            raise
        _directory_present(path.parent)
        return False
    if not stat.S_ISDIR(mode):
        raise NotADirectoryError(str(path))
    return True


def _nightly_block(layout, rwid: str, project: str) -> str | None:
    """在独立取包入口检查项目侧遗留证据，不消费或重建项目认领。"""
    folder = layout.root / "运行记录" / "打包意图"
    prefix = "rwid-" + re.sub(r"[^0-9A-Za-z_-]", "_", str(rwid))
    try:
        if _directory_present(folder):
            names = os.listdir(folder)
            events = {name for name in names if name.startswith(prefix + ".")
                      and name.endswith(".events.jsonl")}
            if events:
                for name in names:
                    if re.fullmatch(re.escape(prefix) + r"(?:\.a(?:[2-9]|[1-9]\d+))?\.json", name):
                        claim = json.loads((folder / name).read_text(encoding="utf-8"))
                        if not isinstance(claim, dict) or str(claim.get("rwid")) != str(rwid):
                            return "CLAIM_UNREADABLE"
                        events.discard(f"{prefix}.{claim['token']}.events.jsonl")
                if events:
                    return "ORPHAN_EVENT"
    except (OSError, ValueError, KeyError):
        return "INTENT_UNREADABLE"
    night = os.environ.get("NIGHT_RUN")
    if night is not None:
        current = Path(night)
        if not current.is_absolute():
            return "NIGHT_DIRECTORY_UNREADABLE"
        try:
            nights = {current}
            nights.update(p for p in current.parent.iterdir() if "_案卷汇总_夜间运行" in p.name)
            for run in nights:
                for key in (rwid, project):
                    _directory_present(run / "source" / "cases" / str(key))
        except OSError:
            return "CHECKPOINT_UNREADABLE"
    return None


@source.write_guard.guarded_call("source.package-known-case", layout_of=lambda a: a["layout"], targets_of=capture._known_case_targets)
def package_known_case(
    layout, config, browser, batch_id: str, rwid: str, project: str, *,
    session: str, browser_name: str = "edge", attempt: int = 1, timeout: int = 60,
    start_request=_start_request, refresh_reason: str | None = None, today=None,
) -> dict:
    if attempt not in {1, 2} or type(timeout) is not int or not 1 <= timeout <= 60:
        raise source.SourceIntakeError("单案最多两次打包，单次接收观察最多 60 秒")
    context = capture.case_context(layout, batch_id, rwid, project)
    refreshing = refresh_reason is not None
    if refreshing:
        # 显式、受审计的更新：complete 不盖过它，但必须有合法理由与当前代包。
        context["refresh"] = _validated_refresh(layout, project, refresh_reason, today,
                                                 batch_id=batch_id, rwid=context["rwid"])
    else:
        if source._verified_completed_waterline(layout, project):
            return {"status": "ALREADY_COMPLETED", "projectNo": project, "packageClickAttempts": 0}
        existing = capture.verified_package(layout, project)
        if existing:
            return {**existing, "packageClickAttempts": 0}
    reason = _nightly_block(layout, rwid, project)
    if reason:
        return {"status": "UNKNOWN", "reason": reason, "projectNo": project, "packageClickAttempts": 0}
    record, state = context["record"], context["state"]
    annual = state.get("filters", {}).get("selectionMode") == "ANNUAL_CASE_BASELINE"
    refresh = context.get("refresh") or {}
    if annual:
        if not source._material_collection_active(layout, state, rwid, record,
                                                  refresh_of_sha=refresh.get("ofSha"),
                                                  refresh_reason=refresh.get("reason")):
            raise source.SourceIntakeError("年度索引须先显式提升并采集完整详情，才能打包")
        detail = capture.verified_detail(layout, record)
    else:
        detail = record.get("detail")
    if not detail:
        raise source.SourceIntakeError("本案尚无完整详情证据，停止打包")
    context["unitName"] = source._find_first(detail["fields"], source._UNIT_NAME_KEYS)
    # 材料动作的身份期望必须来自打开页面之前已保存的详情证据；缺项由页面读取器的 identityGate 阻断。
    context["org"] = (detail["fields"].get("消防管辖") or "").strip() or None
    pending = capture.pending_download_request(layout, project, ignore_attached=refreshing)
    if pending and pending.get("batchId") != batch_id:
        return {**pending, "packageClickAttempts": 0}
    directory = capture.material_directory(layout, batch_id, project)
    suffix = "" if attempt == 1 else "-2"
    request_path = directory / f"download-request{suffix}.json"
    if pending and attempt == 1:
        request_path = Path(pending["requestPath"])
    if request_path.exists():
        request = _read_request(layout, request_path, context)
        attached = _request_already_attached(layout, batch_id, rwid, request)
        if attached is not None:
            return {**attached, "packageClickAttempts": 0}
        checkpoint = Path(request["checkpointPath"])
        if checkpoint.exists():
            action = ws._read_progress_json(checkpoint, layout.root, "原打包动作")
            if action.get("submitted") is not False or action.get(
                "state"
            ) != "SOURCE_DOCUMENT_HIDDEN":
                return _request_outcome(layout, config, context, directory, request, timeout,
                                        started=False)
            # A hidden-page refusal proves no click happened. Only observe before
            # resuming the same request; the adapter creates an exclusive resume intent.
            try:
                browser.read_full_detail(rwid, project, context["unitName"])
            except source.SourceIntakeError as error:
                if "SOURCE_DOCUMENT_HIDDEN" not in str(error):
                    raise
                return _request_outcome(layout, config, context, directory, request, timeout,
                                        started=False)
        # No checkpoint means the adapter could not issue a click. Reuse its
        # original request and baseline; the adapter still rechecks live identity.
        with suppress(subprocess.TimeoutExpired):
            start_request(request_path)
        return _request_outcome(layout, config, context, directory, request, timeout, started=True)
    if attempt == 2:
        first = directory / "download-request.json"
        request = _read_request(layout, first, context)
        checkpoint = Path(request["checkpointPath"])
        if not checkpoint.exists():
            raise source.SourceIntakeError("第一次动作未确认；续看原请求，不新建第二次打包")
        action = ws._read_progress_json(checkpoint, layout.root, "第一次打包动作")
        if action.get("submitted") is not True:
            raise source.SourceIntakeError("第一次动作结果未知或被拒绝；续看原断点，不再次点击")
        before = _await_request(layout, config, context, request, min(timeout, 3))
        if before["status"] != "WAITING" or before.get("zipCandidates") or before.get(
            "partialCandidates"
        ):
            return {**before, "packageClickAttempts": 0}
    try:
        leaves = _select_leaves(browser, context)
    except source.SourceIntakeError as error:
        if "SOURCE_DOCUMENT_HIDDEN" in str(error):
            return {**capture.save_visibility_wait(layout, directory, context, "PACKAGE"),
                    "packageClickAttempts": 0}
        if getattr(error, "observation", None):
            return {**capture.save_observation_wait(layout, directory, context, "PACKAGE",
                                                   error.observation), "packageClickAttempts": 0}
        raise
    leaf_path = directory / f"leaf-manifest{suffix}.json"
    leaf_value = {"projectNo": project, "rwid": rwid, "leaves": leaves}
    if leaf_path.exists():
        if ws._read_progress_json(leaf_path, layout.root, "打包叶子断点") != leaf_value:
            raise source.SourceIntakeError("原打包叶子发生变化；保留证据，不覆盖")
    else:
        source._write_json_exclusive(leaf_path, leaf_value)
    baseline = source.record_download_baseline(layout, batch_id, rwid, config.download_dir,
                                               refresh_of_sha=refresh.get("ofSha"),
                                               refresh_reason=refresh.get("reason"))
    origin = urlsplit(state["sourceOrigin"])
    request = {
        "browser": browser_name, "session": session,
        "browserCwd": str(getattr(browser, "cwd", Path.cwd())),
        "origin": f"{origin.scheme}://{origin.netloc}",
        "batchId": batch_id, "rwid": rwid, "projectNo": project,
        "unitName": context["unitName"], "org": context.get("org"),
        "crossCheckLeafCount": _cross_check_leaf_count(detail), "declaredSourceVisible": False,
        "expectedLeafCount": len(leaves),
        "expectedLeafIds": [leaf["id"] for leaf in leaves],
        "baselinePath": str(layout.root / baseline["relativePath"]),
        "checkpointPath": str(directory / f"packaging-action{suffix}.json"),
    }
    source._write_json_exclusive(request_path, request)
    with suppress(subprocess.TimeoutExpired):
        start_request(request_path)
    return _request_outcome(layout, config, context, directory, request, timeout, started=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="从原案卷详情和下载请求继续接收来源 ZIP")
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--rwid", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--browser", choices=["edge", "chrome"], default="edge")
    parser.add_argument("--browser-cwd", type=Path, default=Path.cwd())
    parser.add_argument("--workspace-root", type=Path)
    parser.add_argument("--attempt", type=int, choices=[1, 2], default=1)
    parser.add_argument("--timeout-seconds", type=int, default=60)
    parser.add_argument(
        "--refresh-reason", choices=sorted(source.REFRESH_REASONS),
        help="显式更新理由；缺省为只复用已验证原包，不重新打包",
    )
    source.write_guard.add_writer_options(parser)
    args = parser.parse_args()
    config, layout = ws.resolve_workspace(work_root=args.workspace_root, create_layout=False)
    browser = browser_api.Session(args.browser_cwd, args.session, args.browser)
    with source.write_guard.writer_session(args):
        result = package_known_case(
            layout, config, browser, args.batch_id, args.rwid, args.project,
            session=args.session, browser_name=args.browser, attempt=args.attempt,
            timeout=args.timeout_seconds, refresh_reason=args.refresh_reason,
        )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
