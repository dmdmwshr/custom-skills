import json as _json
import os as _os
import shutil as _shutil
import subprocess as _subprocess
from copy import deepcopy

import pytest

from scripts.annual_browser import check_filters
from scripts.source_intake import SourceIntakeError


def observation():
    return {
        "dates": ["2026-01-01", "2026-12-31"],
        "dateFieldLabel": "创建时间",
        "otherDates": ["", ""],
        "lawEnforcementEmpty": True,
        "queryCategory": "日常监督任务",
        "inputs": [
            {"placeholder": "请选择管辖范围", "value": "全部管辖单位(含派出所)"},
            {"placeholder": "请选择状态", "value": ""},
            {"placeholder": "请选择任务检查结果", "value": ""},
        ],
    }


def test_source_query_category_cannot_be_relabelled_as_another_menu():
    check_filters(observation(), 2026, "日常监督任务")
    with pytest.raises(SourceIntakeError, match="实际查询页面不一致"):
        check_filters(observation(), 2026, "消防装备抽查任务")


@pytest.mark.parametrize(
    "patch",
    [
        {"dates": ["2026-06-20", "2026-09-20"]},
        {"otherDates": ["2026-01-01", ""]},
        {"lawEnforcementEmpty": False},
        {"dateFieldLabel": None},
    ],
)
def test_hidden_filters_cannot_claim_all_annual_cases(patch):
    with pytest.raises(SourceIntakeError):
        check_filters({**observation(), **patch}, 2026)


def test_closed_only_and_unqualified_only_filters_are_rejected():
    for index, value in [(0, "本单位"), (1, "已结案"), (2, "不合格")]:
        current = deepcopy(observation())
        current["inputs"][index]["value"] = value
        with pytest.raises(SourceIntakeError):
            check_filters(current, 2026)


class RecordingSession:
    """合成会话：记录每个脚本，按顺序返回预置结果。以真实模块方法为被测对象。"""

    def __init__(self, ab, responses):
        self.__class__ = type("RS", (ab.Session,), {"run": self._run})
        self.cwd = self.session = self.browser = None
        self.list_reader, self.identity_reader = ab.LIST_READER, ab.IDENTITY_READER
        self.scripts, self.responses = [], list(responses)

    def _run(self, code):
        self.scripts.append(code)
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


def _list(units, page=1, total=None, size=10):
    total = total if total is not None else len(units)
    items = [{"rwid": None, "unitName": u, "columns": {"消防管辖": "一大队"}, "sourcePage": page,
              "sourceRow": i + 1, "sourceOrder": (page - 1) * size + i + 1} for i, u in enumerate(units)]
    return {"ready": True, "visibleOnly": True, "url": "http://x/#/q?name=日常监督任务", "pageNumber": page,
            "pageSize": size, "totalCount": total, "totalPages": max(1, -(-total // size)), "queryCategory": "日常监督任务",
            **{k: v for k, v in observation().items() if k not in ("queryCategory",)}, "items": items}


def _identity(rwid="32100934444", unit="甲公司", org="一大队"):
    return {"ready": True, "rwid": rwid, "sourceUrl": "http://x/#/xfjd/projectDetail?RWID=" + rwid,
            "fields": {"projectNo": "32002205C202600036", "单位名称": unit, "消防管辖": org}}


def test_default_dom_entries_open_only_a_unique_visible_candidate_and_leave_rwid_pending(monkeypatch):
    from scripts import annual_browser as ab

    s = RecordingSession(ab, [_list(["甲公司", "乙公司"]), {"submitted": True}])
    assert s.open_visible_case("甲公司")["submitted"] is True
    assert len(s.scripts) == 2  # 一次新观察 + 恰一次点击
    s = RecordingSession(ab, [_list(["甲公司", "甲公司"])])
    with pytest.raises(SourceIntakeError, match="VISIBLE_CANDIDATE_NOT_UNIQUE"):
        s.open_visible_case("甲公司")
    assert len(s.scripts) == 1  # 歧义时没有任何点击
    s = RecordingSession(ab, [_list(["乙公司"])])
    with pytest.raises(SourceIntakeError, match="VISIBLE_CANDIDATE_NOT_UNIQUE"):
        s.open_visible_case("甲公司")


def test_open_identity_converges_route_rwid_and_requires_unit_and_org(monkeypatch):
    from scripts import annual_browser as ab

    ok = [_list(["甲公司"]), {"submitted": True}, {"identityReady": True}, _identity(), _identity(), {"captured": True},
          _identity(), {"returned": True}, _list(["甲公司"])]
    s = RecordingSession(ab, ok)
    got = s.open_identity(None, __import__("pathlib").Path("x.png"), unit_name="甲公司", page=1)
    assert got["identity"]["rwid"] == "32100934444"
    cases = [(_identity(unit="乙公司"), "单位"), (_identity(org=""), "大队"), (_identity(rwid="1" * 11), "RWID")]
    for ident, why in cases:
        resp = [_list(["甲公司"]), {"submitted": True}, {"identityReady": True}, ident, ident]
        with pytest.raises(SourceIntakeError, match=why):
            RecordingSession(ab, resp).open_identity("32100934444", None, unit_name="甲公司", page=1)


def test_collect_list_and_identities_use_visible_candidates_and_block_ambiguity(monkeypatch, tmp_path):
    from scripts import annual_browser as ab
    from types import SimpleNamespace

    monkeypatch.setattr(ab.coverage, "execution_year", lambda: 2026)
    layout = SimpleNamespace(capture_batches=tmp_path)
    s = RecordingSession(ab, [_list(["甲公司", "乙公司", "乙公司"])])
    out = ab.collect_list(layout, s, "b1", "base", "日常监督任务")
    assert out["rwidStatus"] == "pending" and out["complete"] is True
    saved = __import__("json").loads((tmp_path / "b1" / "visible-candidates.json").read_text(encoding="utf-8"))
    assert all(i["rwid"] is None for i in saved["pages"]["1"]["items"])
    page = _list(["甲公司", "乙公司", "乙公司"])
    flow = [page,  # collect_identities 初始观察
            page, {"submitted": True}, {"identityReady": True}, _identity(), _identity(), {"captured": True},
            _identity(), {"returned": True}, page]  # 甲公司：新观察→一次点击→详情双读→截图→回列表
    s2 = RecordingSession(ab, flow)
    res = ab.collect_identities(layout, s2, "b1", limit=3)
    saved = __import__("json").loads((tmp_path / "b1" / "visible-candidates.json").read_text(encoding="utf-8"))
    assert res["blocked"] == 2 and res["identitiesSaved"] == 1 and res["pending"] == 0
    assert list(saved["resolved"].values())[0]["rwid"] == "32100934444"
    assert {v["reason"] for v in saved["blocked"].values()} == {"VISIBLE_CANDIDATE_NOT_UNIQUE"}
    assert sum("evaluate(e=>e.click())" in c for c in s2.scripts) == 1  # 歧义候选没有任何点击


def test_legacy_env_switch_cannot_restore_internal_state_paths(monkeypatch):
    """环境变量设为 1 也不会恢复内部状态读取器、旧动作链或旧采集入口：活动模块里根本没有这些代码。"""
    from pathlib import Path
    from scripts import annual_browser as ab

    for value in ("1", "true", "yes"):
        monkeypatch.setenv("XF_ALLOW_LEGACY_INTERNAL_STATE_READER", value)
        s = ab.Session(Path("."), "synthetic")
        assert s.list_reader is ab.LIST_READER and s.identity_reader is ab.IDENTITY_READER
    src = Path(ab.__file__).read_text(encoding="utf-8")
    for needle in ("__vue__", "tableFullData", "$parent", "store?.states", "LEGACY_", "legacy_internal_state",
                   "require_legacy_flow", "XF_ALLOW_LEGACY", "_locate_known_case_rwid", "_open_case_legacy",
                   "_open_identity_legacy", "_collect_list_legacy", "_collect_identities_legacy"):
        assert needle not in src, needle
    assert not hasattr(ab, "LEGACY_ENV") and not hasattr(ab, "LEGACY_LIST_READER")
    # 带环境变量时，正常入口仍是可见候选流程：open_case 没有已定位候选就拒绝，不回落到旧内部读取
    with pytest.raises(SourceIntakeError, match="没有与该 RWID 绑定的已定位可见候选"):
        ab.Session(Path("."), "synthetic").open_case("1")


def test_open_visible_case_requires_a_unit_name():
    from scripts import annual_browser as ab

    with pytest.raises(SourceIntakeError):
        ab.Session(__import__("pathlib").Path("."), "synthetic").open_visible_case("  ")


def test_cross_check_leaf_count_comes_only_from_a_proven_complete_directory():
    from scripts.package_source_case import _cross_check_leaf_count as _declared_leaf_count

    tree = [{"currentProject": True, "children": [{"children": []}, {"children": [{"children": []}]}]},
            {"currentProject": False, "children": [{"children": []}]}]
    assert _declared_leaf_count({"fields": {"文书目录": tree, "文书目录完整性": {"complete": True, "coverageProven": True}}}) == 2
    assert _declared_leaf_count({"fields": {"文书目录": tree, "文书目录完整性": {"complete": False}}}) is None
    assert _declared_leaf_count({"fields": {"文书目录": tree}}) is None
    assert _declared_leaf_count({"fields": {"文书目录": [{"currentProject": None, "children": []}], "文书目录完整性": {"complete": True, "coverageProven": True}}}) is None


class PanelBrowser:
    """合成面板：记录脚本；观察按预置序列返回，用于核对“一个脚本一个状态动作”与全选门禁。"""

    def __init__(self, can_select_all, ids=("1", "2")):
        self.log, self.ids, self.can = [], list(ids), can_select_all
        self.selected = []

    def read_full_detail(self, *args):
        self.log.append("detail")
        return {"fields": {}}

    def run(self, code):
        if "function readPackageSelection" in code or "evaluate(" in code and "expectedLeafIds" in code:
            self.log.append("observe")
            leaves = [{"id": i, "own": True} for i in self.ids]
            return {"ready": True, "leaves": leaves, "selectedLeafIds": list(self.selected),
                    "allCurrentSelected": sorted(self.selected) == sorted(self.ids), "canSelectAll": self.can,
                    "foreignLeafCount": 0 if self.can else 3}   # 不可全选的合成面板含关联根，关联叶数为正
        for name, marker in (("open", "panelOpenSubmitted"), ("panel", "panelOpen:true"), ("clear", "panelReady"),
                             ("all", "selectAllSubmitted"), ("leaf", "clickSubmitted")):
            if marker in code:
                self.log.append(name)
                if name == "all":
                    self.selected = list(self.ids)
                elif name == "clear":
                    self.selected = []
                elif name == "leaf":
                    self.selected.append(next(i for i in self.ids if f'"{i}"' in code and i not in self.selected))
                return {}
        raise AssertionError(code[:80])


def test_select_leaves_uses_one_state_action_per_script_and_select_all_only_when_proven():
    from scripts.package_source_case import _select_leaves

    ctx = {"rwid": "32100934444", "projectNo": "32002205C202600036", "unitName": "甲公司", "org": "一大队"}
    full = PanelBrowser(True)
    _select_leaves(full, ctx)
    assert full.log == ["detail", "open", "panel", "clear", "observe", "all", "observe"]
    part = PanelBrowser(False)
    _select_leaves(part, ctx)
    assert "all" not in part.log
    assert part.log == ["detail", "open", "panel", "clear", "observe", "leaf", "observe", "leaf", "observe", "observe"]


class _TamperedPanel(PanelBrowser):
    """全选后的回读被篡改：short=只选中一部分；extra=关联叶被带选（读取器据此判未就绪）；dup=重复ID。"""

    def __init__(self, tamper, **kw):
        super().__init__(True, **kw)
        self.tamper = tamper

    def run(self, code):
        out = super().run(code)
        if "readPackageSelection" in code or ("evaluate(" in code and "expectedLeafIds" in code):
            if self.tamper == "short" and self.selected:
                out["selectedLeafIds"] = out["selectedLeafIds"][:-1]
                out["allCurrentSelected"] = False
            elif self.tamper == "extra" and self.selected:
                return {"ready": False, "reason": "SELECTION_MISMATCH", "foreignSelectedCount": 1}
            elif self.tamper == "dup" and self.selected:
                out["selectedLeafIds"] = out["selectedLeafIds"] + [out["selectedLeafIds"][0]]
        return out


_CTX = {"rwid": "32100934444", "projectNo": "32002205C202600036", "unitName": "甲公司", "org": "一大队"}


def test_selection_plan_is_pure_and_rejects_unknown_scope():
    from scripts.package_source_case import _selection_plan

    base = {"ready": True, "leaves": [{"id": "1"}], "selectedLeafIds": []}
    assert _selection_plan({**base, "canSelectAll": True}) == "ALL"
    assert _selection_plan({**base, "canSelectAll": False, "foreignLeafCount": 2}) == "LEAVES"   # 已证明面板含关联根：只逐叶选本案
    assert _selection_plan({**base, "canSelectAll": True}, select_all=False) == "LEAVES"
    for bad in ({**base}, {**base, "canSelectAll": None}, {**base, "canSelectAll": "yes"},
                {**base, "canSelectAll": False}, {**base, "canSelectAll": False, "foreignLeafCount": 0},      # 未证明含关联根：全选范围不清
                {**base, "canSelectAll": False, "foreignLeafCount": None}, {**base, "canSelectAll": False, "foreignLeafCount": True},
                {**base, "canSelectAll": True, "selectedLeafIds": ["1"]},
                {**base, "canSelectAll": True, "leaves": []}, {**base, "canSelectAll": True, "ready": False}):
        with pytest.raises(SourceIntakeError):
            _selection_plan(bad)


def test_select_leaves_reports_mode_and_never_falls_back_after_select_all_mismatch():
    from scripts.package_source_case import _select_leaves

    rep = {}
    _select_leaves(PanelBrowser(True), _CTX, report=rep)
    assert rep["mode"] == "ALL" and rep["ownLeafCount"] == 2
    rep = {}
    _select_leaves(PanelBrowser(False), _CTX, report=rep)
    assert rep["mode"] == "LEAVES"
    for tamper in ("short", "extra", "dup"):
        panel = _TamperedPanel(tamper)
        with pytest.raises(SourceIntakeError):
            _select_leaves(panel, _CTX)
        assert panel.log.count("all") == 1 and "leaf" not in panel.log        # 全选只点一次，不回退逐叶补点
    unknown = PanelBrowser(None)
    with pytest.raises(SourceIntakeError):
        _select_leaves(unknown, _CTX)
    assert "all" not in unknown.log and "leaf" not in unknown.log                # 作用域未知：不点击任何选择控件


class _AllControlFails(PanelBrowser):
    """“全选”步骤失败：控件不唯一 / 面板未匹配 / 点击异常；失败时不会有任何选择生效。"""

    def __init__(self, message, **kw):
        super().__init__(True, **kw)
        self.message = message

    def run(self, code):
        if "selectAllSubmitted" in code:
            self.log.append("all_attempt")
            raise SourceIntakeError("浏览器步骤未确认：" + self.message)
        return super().run(code)


def test_select_all_control_ambiguity_or_click_error_blocks_and_never_falls_back_to_leaves():
    from scripts.package_source_case import _select_leaves

    for message in ("SELECT_ALL_CONTROL_NOT_UNIQUE", "SELECT_ALL_PANEL_NOT_MATCHED", "locator.evaluate: Target page closed",
                    "elementHandle.click: Timeout 10000ms exceeded"):
        panel = _AllControlFails(message)
        with pytest.raises(SourceIntakeError, match="浏览器步骤未确认"):
            _select_leaves(panel, _CTX)
        assert panel.log.count("all_attempt") == 1                       # 只尝试过一次全选
        assert "leaf" not in panel.log and panel.selected == []          # 不回退逐叶，也没有任何选择生效
        assert panel.log[-1] == "all_attempt"                            # 失败后不再有观察/提交类后续动作


def test_leaves_branch_requires_proven_related_root_and_never_runs_on_unclear_scope():
    from scripts.package_source_case import _select_leaves

    for foreign in (None, 0, "3"):
        panel = PanelBrowser(False)
        original = panel.run

        def run(code, _o=original, _f=foreign):
            out = _o(code)
            if "foreignLeafCount" in out:
                out = {**out, "foreignLeafCount": _f}
            return out
        panel.run = run
        with pytest.raises(SourceIntakeError):
            _select_leaves(panel, _CTX)
        assert "leaf" not in panel.log and "all" not in panel.log


def test_select_all_script_is_one_panel_anchored_evaluate_that_clicks_only_inside_the_panel():
    from scripts.package_source_case import _SELECT_ALL

    order = [_SELECT_ALL.index(x) for x in ("SELECT_ALL_PANEL_NOT_MATCHED", "panel.querySelectorAll", "SELECT_ALL_CONTROL_NOT_UNIQUE", "control.click()")]
    assert order == sorted(order)                                      # 先锚定面板，再在面板内找控件，最后才点击
    assert _SELECT_ALL.count("page.evaluate(") == 1 and "page.locator" not in _SELECT_ALL     # 单个页面脚本、同一份 DOM，不拼接多次整页计数
    assert "document.querySelectorAll('body *')" not in _SELECT_ALL     # 不做整页“全选”文字计数
    assert "开始打包" in _SELECT_ALL and "取消所选数据" in _SELECT_ALL and "审批日期" in _SELECT_ALL
    assert "group.contains(table)" in _SELECT_ALL and "group.contains(control)" in _SELECT_ALL      # 操作区必须比文书表区域更紧，且控件必须在操作区内（不凭同一个大容器认定）


# ---- 面板锚定“全选”的集成合成回归：同一份脚本文本在 node 里对合成 DOM 真实执行，再接 _select_leaves ----
_FAKE_DOM = r"""
const CLICKS={attempts:[],done:[]};
class El{
  constructor(tag,o){o=o||{};this.tagName=String(tag).toUpperCase();this.cls=String(o.cls||'').split(/\s+/).filter(Boolean);this.id=o.id||'';this.text=o.text||'';
    this.hidden=!!o.hidden;this.vis=o.vis||'visible';this.disabled=!!o.disabled;this.throwOnClick=!!o.throwOnClick;this.children=[];this.parentElement=null;}
  add(c){c.parentElement=this;this.children.push(c);return c;}
  get shown(){for(let e=this;e;e=e.parentElement)if(e.hidden)return false;return true;}
  get offsetWidth(){return this.shown?10:0;}
  get offsetHeight(){return this.shown?10:0;}
  get innerText(){if(!this.shown)return '';return [this.text,...this.children.filter(c=>c.shown).map(c=>c.innerText)].filter(Boolean).join(' ');}
  get visibility(){for(let e=this;e;e=e.parentElement)if(e.vis!=='visible')return e.vis;return 'visible';}
  contains(o){for(let e=o;e;e=e.parentElement)if(e===this)return true;return false;}
  closest(tag){for(let e=this;e;e=e.parentElement)if(e.tagName===String(tag).toUpperCase())return e;return null;}
  all(){const out=[];const walk=e=>{for(const c of e.children){out.push(c);walk(c);}};walk(this);return out;}
  matches(sel){if(sel==='*')return true;if(sel[0]==='.')return this.cls.includes(sel.slice(1));return this.tagName===sel.toUpperCase();}
  querySelectorAll(sel){return this.all().filter(e=>e.matches(sel));}
  querySelector(sel){return this.querySelectorAll(sel)[0]||null;}
  click(){CLICKS.attempts.push(this.id);if(this.throwOnClick)throw new Error('click failed');CLICKS.done.push(this.id);}
}
const build=s=>{const e=new El(s.tag,s);(s.kids||[]).forEach(k=>e.add(build(k)));return e;};
const html=new El('html');const body=html.add(build(JSON.parse(process.env.SPEC)));
globalThis.document={body,documentElement:html,querySelectorAll:s=>html.querySelectorAll(s)};
globalThis.getComputedStyle=e=>({visibility:e.visibility});
const page={evaluate:async fn=>fn()};
const script=eval('('+process.env.SCRIPT+')');
const emit=o=>console.log('RESULT '+JSON.stringify({...o,attempts:CLICKS.attempts,done:CLICKS.done}));
script(page).then(r=>emit({ok:true,r}),e=>emit({ok:false,error:String(e&&e.message||e)}));
"""
_NODE = _shutil.which("node")
needs_node = pytest.mark.skipif(not _NODE, reason="node 不可用")


def run_select_all_in_dom(spec: dict) -> dict:
    from scripts.package_source_case import _SELECT_ALL

    proc = _subprocess.run([_NODE, "-e", _FAKE_DOM], capture_output=True, text=True, timeout=60,
                           env={"PATH": _os.environ["PATH"], "SPEC": _json.dumps(spec, ensure_ascii=False), "SCRIPT": _SELECT_ALL})
    lines = [x for x in proc.stdout.splitlines() if x.startswith("RESULT ")]
    assert lines, proc.stderr[-400:]
    return _json.loads(lines[-1][7:])


def _btn(id_, text, **kw):
    return {"tag": "button", "id": id_, "text": text, **kw}


def _span_btn(id_, text, **kw):
    return {"tag": "button", "id": id_, "kids": [{"tag": "span", "text": text}], **kw}


def _table(header="文书名称 审批日期 状态", cls="el-table"):
    return {"tag": "div", "cls": cls, "kids": [{"tag": "div", "cls": "el-table__header-wrapper", "text": header},
                                                {"tag": "div", "cls": "el-table__body-wrapper", "text": "行"}]}


def _panel(*select_all, clear=True, table=True, start=True, extra_head=()):
    head = ([_btn("clear", "取消所选数据")] if clear else []) + ([_btn("start", "开始打包")] if start else []) + list(select_all) + list(extra_head)
    return {"tag": "div", "cls": "pkg", "kids": [{"tag": "div", "cls": "head", "kids": head}] + ([_table()] if table else [])}


def _page(*kids):
    return {"tag": "body", "kids": [{"tag": "div", "id": "app", "kids": list(kids)}]}


_DECOY = {"tag": "div", "cls": "toolbar", "kids": [_btn("outside", "全选")]}

_POSITIVE = {
    "plain button": _page(_DECOY, _panel(_btn("inside", "全选"))),
    "text inside a span": _page(_DECOY, _panel(_span_btn("inside", "全 选"))),
    "actions in a footer after the table": _page(_DECOY, {"tag": "div", "cls": "pkg", "kids": [_table(), {"tag": "div", "cls": "foot", "kids": [
        _btn("clear", "取消所选数据"), _btn("start", "开始打包"), _btn("inside", "全选")]}]}),
    "hidden duplicate panel is ignored": _page(_panel(_btn("inside", "全选")),
                                               {"tag": "div", "hidden": True, "kids": [_panel(_btn("ghost", "全选"))]}),
}

_NEGATIVE = {
    "no select-all in panel but a unique one outside": (_page(_DECOY, _panel()), "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    "two select-all in panel": (_page(_panel(_btn("a", "全选"), _btn("b", "全选"))), "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    "panel control hidden, unique one outside": (_page(_DECOY, _panel(_btn("inside", "全选", hidden=True))), "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    "panel control visibility hidden": (_page(_DECOY, _panel(_btn("inside", "全选", vis="hidden"))), "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    "panel text is not a button": (_page(_panel({"tag": "span", "id": "inside", "text": "全选"})), "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    "panel control disabled": (_page(_DECOY, _panel(_btn("inside", "全选", disabled=True))), "SELECT_ALL_CONTROL_DISABLED"),
    "two plausible panels": (_page(_panel(_btn("p1", "全选")), _panel(_btn("p2", "全选"))), "SELECT_ALL_PANEL_NOT_MATCHED"),
    "two document tables in one panel": (_page({"tag": "div", "kids": [_panel(_btn("inside", "全选")), _table()]}), "SELECT_ALL_PANEL_NOT_MATCHED"),
    "no clear button": (_page(_panel(_btn("inside", "全选"), clear=False)), "SELECT_ALL_PANEL_NOT_MATCHED"),
    "no start button": (_page(_panel(_btn("inside", "全选"), start=False)), "SELECT_ALL_PANEL_NOT_MATCHED"),
    "no document table": (_page(_panel(_btn("inside", "全选"), table=False)), "SELECT_ALL_PANEL_NOT_MATCHED"),
    "table without approval-date header": (_page({"tag": "div", "kids": [_panel(_btn("inside", "全选"), table=False), _table(header="文书名称 状态")]}), "SELECT_ALL_PANEL_NOT_MATCHED"),
    "panel region reaches the table and holds a second select-all": (
        _page({"tag": "div", "cls": "head", "kids": [_btn("clear", "取消所选数据"), _btn("start", "开始打包"), _btn("inside", "全选")]},
              {"tag": "div", "cls": "tablearea", "kids": [_btn("near_table", "全选"), _table()]}), "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    # 前轮复现：工具栏、文书表、底部操作区在同一个非整页容器里，容器内唯一的“全选”在工具栏，打包操作区里没有 → 不能凭同容器认定
    "same container: select-all only in the toolbar, none in the packaging actions": (
        _page({"tag": "div", "cls": "wrap", "kids": [{"tag": "div", "cls": "toolbar", "kids": [_btn("toolbar_all", "全选")]}, _table(),
                                                      {"tag": "div", "cls": "bottom", "kids": [_btn("clear", "取消所选数据"), _btn("start", "开始打包")]}]}),
        "SELECT_ALL_CONTROL_NOT_IN_PACKAGING_GROUP"),
    "same container: unique select-all outside the panel, none inside": (
        _page(_DECOY, {"tag": "div", "cls": "wrap", "kids": [_table(), {"tag": "div", "cls": "bottom", "kids": [_btn("clear", "取消所选数据"), _btn("start", "开始打包")]}]}),
        "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    "same container: toolbar and packaging actions each hold a select-all": (
        _page({"tag": "div", "cls": "wrap", "kids": [{"tag": "div", "cls": "toolbar", "kids": [_btn("toolbar_all", "全选")]}, _table(),
                                                      {"tag": "div", "cls": "bottom", "kids": [_btn("clear", "取消所选数据"), _btn("start", "开始打包"), _btn("bottom_all", "全选")]}]}),
        "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    "flat container: actions, table and select-all are siblings": (
        _page({"tag": "div", "cls": "wrap", "kids": [_btn("clear", "取消所选数据"), _btn("start", "开始打包"), _btn("inside", "全选"), _table()]}), "SELECT_ALL_PANEL_NOT_MATCHED"),
    "packaging buttons far apart around the table": (
        _page({"tag": "div", "cls": "wrap", "kids": [{"tag": "div", "kids": [_btn("start", "开始打包")]}, _table(), {"tag": "div", "kids": [_btn("clear", "取消所选数据"), _btn("inside", "全选")]}]}),
        "SELECT_ALL_PANEL_NOT_MATCHED"),
    "action group and table meet only at the page body": (
        {"tag": "body", "kids": [{"tag": "div", "cls": "head", "kids": [_btn("clear", "取消所选数据"), _btn("start", "开始打包"), _btn("inside", "全选")]}, _table()]}, "SELECT_ALL_PANEL_NOT_MATCHED"),
    "second select-all beside the table, outside the action group's own parent": (
        _page({"tag": "div", "cls": "wrap1", "kids": [{"tag": "div", "cls": "head", "kids": [_btn("clear", "取消所选数据"), _btn("start", "开始打包"), _btn("inside", "全选")]}]},
              {"tag": "div", "cls": "tablearea", "kids": [_btn("near_table", "全选"), _table()]}), "SELECT_ALL_CONTROL_NOT_UNIQUE"),
    "anchors spread over the whole page (no panel)": (
        {"tag": "body", "kids": [{"tag": "div", "kids": [_btn("start", "开始打包")]}, {"tag": "div", "kids": [_btn("clear", "取消所选数据"), _btn("inside", "全选"), _table()]}]},
        "SELECT_ALL_PANEL_NOT_MATCHED"),
}


@needs_node
@pytest.mark.parametrize("name", list(_POSITIVE))
def test_panel_anchored_select_all_clicks_exactly_the_one_control_inside_the_verified_panel(name):
    out = run_select_all_in_dom(_POSITIVE[name])
    assert out["ok"] and out["r"] == {"selectAllSubmitted": True, "panelAnchored": True}
    assert out["attempts"] == ["inside"] == out["done"]                  # 只点一次，且是面板内的控件，页外同名控件没动


@needs_node
@pytest.mark.parametrize("name", list(_NEGATIVE))
def test_panel_anchored_select_all_refuses_with_zero_clicks(name):
    spec, code = _NEGATIVE[name]
    out = run_select_all_in_dom(spec)
    assert not out["ok"] and out["error"] == code
    assert out["attempts"] == [] and out["done"] == []                   # 零点击（含页外同名控件、重复面板里的控件）


@needs_node
def test_panel_anchored_select_all_surfaces_a_click_error_after_exactly_one_attempt():
    out = run_select_all_in_dom(_page(_DECOY, _panel(_btn("inside", "全选", throwOnClick=True))))
    assert not out["ok"] and "click failed" in out["error"]
    assert out["attempts"] == ["inside"] and out["done"] == []


class DomPanelBrowser(PanelBrowser):
    """正常入口 _select_leaves 的合成浏览器：全选脚本在 node 里对合成 DOM 真实执行，其余沿 PanelBrowser。"""

    def __init__(self, can, spec=None, **kw):
        super().__init__(can, **kw)
        self.spec, self.node_runs = spec, 0

    def run(self, code):
        from scripts.package_source_case import _SELECT_ALL

        if code == _SELECT_ALL:
            self.node_runs += 1
            out = run_select_all_in_dom(self.spec)
            if not out["ok"]:
                self.log.append("all_attempt")
                if out["attempts"]:
                    self.log.append("dom_click_attempted")
                raise SourceIntakeError("浏览器步骤未确认：" + out["error"])
            self.log.append("all")
            self.selected = list(self.ids)
            return out["r"]
        return super().run(code)


@needs_node
def test_normal_entry_select_leaves_clicks_all_once_in_the_verified_panel_then_checks_the_exact_set():
    from scripts.package_source_case import _select_leaves

    for name, spec in _POSITIVE.items():
        panel = DomPanelBrowser(True, spec)
        rep = {}
        _select_leaves(panel, _CTX, report=rep)
        assert panel.log == ["detail", "open", "panel", "clear", "observe", "all", "observe"], name
        assert panel.node_runs == 1 and rep["mode"] == "ALL" and sorted(panel.selected) == ["1", "2"], name


@needs_node
def test_normal_entry_never_falls_back_to_leaves_when_the_panel_control_is_not_provable():
    from scripts.package_source_case import _select_leaves

    for name, (spec, code) in _NEGATIVE.items():
        panel = DomPanelBrowser(True, spec)
        with pytest.raises(SourceIntakeError, match=code):
            _select_leaves(panel, _CTX)
        assert panel.log[-1] == "all_attempt" and "dom_click_attempted" not in panel.log, name   # 零误点，之后没有观察/提交动作
        assert "leaf" not in panel.log and panel.selected == [] and panel.node_runs == 1, name    # 不回退逐叶，没有选择生效
    err = DomPanelBrowser(True, _page(_DECOY, _panel(_btn("inside", "全选", throwOnClick=True))))
    with pytest.raises(SourceIntakeError, match="click failed"):
        _select_leaves(err, _CTX)
    assert "leaf" not in err.log and err.selected == [] and err.log[-1] == "dom_click_attempted"


@needs_node
def test_mixed_root_panel_still_selects_per_leaf_and_never_runs_the_select_all_script():
    from scripts.package_source_case import _select_leaves

    panel = DomPanelBrowser(False, _POSITIVE["plain button"])
    rep = {}
    _select_leaves(panel, _CTX, report=rep)
    assert panel.node_runs == 0 and "all" not in panel.log and rep["mode"] == "LEAVES"
    assert panel.log == ["detail", "open", "panel", "clear", "observe", "leaf", "observe", "leaf", "observe", "observe"]
