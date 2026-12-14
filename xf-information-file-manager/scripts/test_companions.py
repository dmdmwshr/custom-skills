"""Registration, impact, drift, manual-value and recovery tests for live companion outputs."""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape, quoteattr

import companions as cp
import file_manager as fm

WNS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
SNS = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
RNS = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
LINK = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink'


def make_docx(path, bookmarks, anchors=None, files=(), fields=(), marker=''):
    anchors = bookmarks if anchors is None else anchors
    body, rels = [], []
    for i, name in enumerate(bookmarks):
        body.append(f'<w:p><w:bookmarkStart w:id="{i}" w:name={quoteattr(name)}/><w:r><w:t>{escape(name)}</w:t></w:r>'
                    f'<w:bookmarkEnd w:id="{i}"/></w:p>')
    for name in anchors:
        body.append(f'<w:p><w:hyperlink w:anchor={quoteattr(name)}><w:r><w:t>目录</w:t></w:r></w:hyperlink></w:p>')
    for i, target in enumerate(files):
        body.append(f'<w:p><w:hyperlink r:id="rId{i + 10}"><w:r><w:t>源</w:t></w:r></w:hyperlink></w:p>')
        rels.append(f'<Relationship Id="rId{i + 10}" Type="{LINK}" Target={quoteattr(target)} TargetMode="External"/>')
    for instr in fields:
        body.append('<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>' + escape(instr)
                    + '</w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>x</w:t></w:r>'
                    '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
    body.append(f'<w:p><w:r><w:t>{escape(marker)}</w:t></w:r></w:p>')
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('word/document.xml', f'<w:document {WNS}><w:body>{"".join(body)}</w:body></w:document>')
        z.writestr('word/_rels/document.xml.rels', f'<Relationships {RNS}>{"".join(rels)}</Relationships>')
    return path


def make_xlsx(path, sheets):
    """sheets: list of (name, {ref: value}, {ref: link target}, [merged ranges])."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as z:
        entries, wb_rels = [], []
        for i, (name, cells, links, merged) in enumerate(sheets, 1):
            entries.append(f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>')
            wb_rels.append(f'<Relationship Id="rId{i}" Type="worksheet" Target="worksheets/sheet{i}.xml"/>')
            cell_xml = ''.join(f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' for ref, v in cells.items())
            link_xml, rels = '', []
            for j, (ref, target) in enumerate(links.items(), 1):
                link_xml += f'<hyperlink ref="{ref}" r:id="rId{j}"/>'
                rels.append(f'<Relationship Id="rId{j}" Type="{LINK}" Target={quoteattr(target)} TargetMode="External"/>')
            merge_xml = ''.join(f'<mergeCell ref="{m}"/>' for m in merged)
            z.writestr(f'xl/worksheets/sheet{i}.xml',
                       f'<worksheet {SNS}><sheetData><row r="1">{cell_xml}</row></sheetData>'
                       + (f'<mergeCells>{merge_xml}</mergeCells>' if merged else '')
                       + (f'<hyperlinks>{link_xml}</hyperlinks>' if link_xml else '') + '</worksheet>')
            z.writestr(f'xl/worksheets/_rels/sheet{i}.xml.rels', f'<Relationships {RNS}>{"".join(rels)}</Relationships>')
        z.writestr('xl/workbook.xml', f'<workbook {SNS}><sheets>{"".join(entries)}</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels', f'<Relationships {RNS}>{"".join(wb_rels)}</Relationships>')
    return path


def make_standalone(path, rows, header=('序号', '流程名称', '流程进度', '应备文件'), files=(), anchors=(), tables=1,
                    rel_noise=False, cell_links=None):
    """Synthetic stand-alone process Word: one table, names of each node on separate lines of the last cell.

    rows: tuples of cell strings followed by the list of material names; cell_links: {(row index, name): target}."""
    rels, counter = [], [10]
    def link(target, text):
        counter[0] += 1; rid = f'rId{counter[0]}'
        if target.startswith('#') and not target.startswith('#!'):
            pass
        rels.append(f'<Relationship Id="{rid}" Type="{LINK}" Target={quoteattr(target)} TargetMode="External"/>')
        return f'<w:hyperlink r:id="{rid}"><w:r><w:t>{escape(text)}</w:t></w:r></w:hyperlink>'
    def cell(lines):
        runs = '<w:br/>'.join(f'<w:r><w:t>{escape(x)}</w:t></w:r>' for x in lines)
        return f'<w:tc><w:p>{runs}</w:p></w:tc>'
    def names_cell(index, names):
        parts = []
        for name in names:
            target = (cell_links or {}).get((index, name))
            if isinstance(target, tuple):  # ('simple'|'complex', 目标)：字段形式的 HYPERLINK
                mode, where = target
                instr = ' HYPERLINK "' + where + '" '
                if mode == 'include':  # 不能核验的活链接字段
                    instr = ' INCLUDETEXT "' + where + '" '
                    mode = 'simple'
                if mode == 'simple':
                    parts.append(f'<w:fldSimple w:instr={quoteattr(instr)}><w:r><w:t>{escape(name)}</w:t></w:r></w:fldSimple>')
                else:
                    parts.append('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                                 f'<w:r><w:instrText xml:space="preserve">{escape(instr)}</w:instrText></w:r>'
                                 '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
                                 f'<w:r><w:t>{escape(name)}</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>')
                continue
            parts.append(link(target, name) if target else f'<w:r><w:t>{escape(name)}</w:t></w:r>')
        return '<w:tc><w:p>' + '<w:r><w:br/></w:r>'.join(parts) + '</w:p></w:tc>'
    def table():
        out = ['<w:tbl><w:tr>' + ''.join(cell([h]) for h in header) + '</w:tr>']
        for index, row in enumerate(rows):
            *first, names = row
            out.append('<w:tr>' + ''.join(cell([x] if x else []) for x in first) + names_cell(index, list(names)) + '</w:tr>')
        return ''.join(out) + '</w:tbl>'
    body = '<w:p><w:r><w:t>软件开发流程</w:t></w:r></w:p>' + table() * tables
    for i, target in enumerate(files):
        body += f'<w:p>{link(target, "源")}</w:p>'
    for name in anchors:
        body += f'<w:p><w:hyperlink w:anchor={quoteattr(name)}><w:r><w:t>跳</w:t></w:r></w:hyperlink></w:p>'
    if rel_noise:
        rels.append(f'<Relationship Id="rId99" Type="{LINK}" Target="https://example.invalid/x" TargetMode="External"/>')
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('word/document.xml', f'<w:document {WNS}><w:body>{body}</w:body></w:document>')
        z.writestr('word/_rels/document.xml.rels', f'<Relationships {RNS}>{"".join(rels)}</Relationships>')
    return path


class CompanionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / 'business'
        for prefix in fm.MANAGED:
            (self.root / prefix).mkdir(parents=True)
        fixed = self.root / fm.COLLECTION / '固定专项' / '原件.txt'
        fixed.parent.mkdir(parents=True); fixed.write_text('固定', encoding='utf-8')
        self.round = 0
        d1 = self.document('D1', '建设管理办法', '2026-02-01')
        attachment = self.root / '附件1申请表.docx'; attachment.write_bytes(b'attachment form')
        d1['members'].append(dict(source=attachment.name, sha256=fm.digest(attachment), role='attachment',
                                  name='附件1申请表.docx', in_compilation=True))
        fm.apply(self.root, dict(schema_version=1, documents=[d1, self.document('D2', '验收规范', '2026-01-01')],
                                 issues=[], changes=[], coverage_sources=[]))

    def tearDown(self):
        self.temp.cleanup()

    def document(self, id, title, date, content=None):
        source = self.root / ('输入-' + id + '.doc')
        source.write_text(content or title, encoding='utf-8')
        return dict(id=id, title=title, issuer='测试支队', level='支队', topic='管理', business=fm.BUSINESS[0],
                    date=date, number='', archive_category=3, section=1, status='现行', included=True,
                    replaced_by=[], evidence='测试',
                    members=[dict(source=source.name, sha256=fm.digest(source), role='main', name='', in_compilation=True)])

    def ledger(self):
        return fm.load(self.root / fm.RECORDS[0])

    def rel_live(self, rel):
        return rel[len(fm.LIVE) + 1:]

    def member(self, manifest, doc_id, role='main'):
        doc = next(d for d in manifest['documents'] if d['id'] == doc_id)
        ranked = sorted((m for m in doc['members'] if m['role'] == role), key=lambda m: not m.get('in_compilation'))
        return ranked[0]

    def candidate(self, manifest=None, templates=None, sheet_cells=None, sheet_links=None, word_files=None,
                  coverage=None, manual=None, rows=None, merged=None, sources=None, retired_sources=None,
                  index_cells_extra=None):
        """Write a full candidate set into a fresh folder outside the business root."""
        self.round += 1
        folder = self.base / f'候选{self.round}'
        laid, _ = fm.layout(self.root, manifest or self.ledger())
        templates = templates or {'T001': ('T001_立项申请表.docx', '原附件', 'D1'),
                                  'T002': ('T002_验收报告参考.docx', '自编参考', None)}
        items = []
        for code, (filename, kind, source_doc) in templates.items():
            path = folder / '文件模板' / filename; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(('模板' + code + filename).encode('utf-8'))
            item = dict(code=code, file=filename, title=filename[5:], kind=kind, evidence='测试依据')
            if source_doc:
                item['source'] = dict(doc_id=source_doc, member_sha256=self.member(laid, source_doc, 'attachment')['sha256'],
                                      locator='附件1')
            items.append(item)
        linked = next(d['id'] for d in laid['documents'] if d['included'])
        main_link = self.rel_live(self.member(laid, linked)['compilation_path'])
        cells = {'A1': '阶段', 'B1': '节点', 'E1': '完成情况', 'H1': '应备材料及依据'}
        cells.update(rows or {'A2': '立项', 'B2': '编制方案', 'H2': '立项申请表 T001（依据D1附件1）',
                              'A3': '验收', 'B3': '组织验收', 'H3': '验收报告 T002'})
        cells.update(manual or {})
        if sheet_cells:
            cells.update(sheet_cells)
        links = {'C2': main_link}
        links.update(sheet_links or {})
        index_cells = {'A1': '编号'}
        index_links = {}
        for i, (code, (filename, _, _)) in enumerate(templates.items(), 2):
            index_cells[f'A{i}'] = code; index_links[f'A{i}'] = '文件模板/' + filename
        index_cells.update(index_cells_extra or {})
        sheets = [('立项验收流程', cells, links, merged or []), ('模板索引', index_cells, index_links, [])]
        if sources is not None:
            # 标题和说明行也会提到F号（含未定义的F014），只有数据行定义记录。
            list_cells = {'A1': '依据文件与模板索引', 'A3': '查找：备注及H列写文件号＋条款，例如F014',
                          'A5': '文件编号', 'B5': '文件名称', 'F5': '实时位置（点击打开）'}
            list_links = {}
            for row, (code, target) in enumerate(sources.items(), 6):
                if isinstance(target, str) and target in {d['id'] for d in laid['documents']}:
                    target = quote(self.rel_live(self.member(laid, target)['compilation_path']), safe='/')
                list_cells[f'A{row}'] = code; list_cells[f'B{row}'] = '文书' + code
                if target:
                    list_links[f'F{row}'] = target
            sheets.append(('文件清单', list_cells, list_links, ['A1:F1', 'A3:F3']))
        sheet = make_xlsx(folder / cp.SHEET_NAME, sheets)
        bookmarks = ['doc_' + d['id'] for d in laid['documents'] if d['included']] + ['flow_tables']
        word = make_docx(folder / cp.WORD_NAME, bookmarks, files=word_files or [main_link], marker=str(self.round))
        if coverage is None:
            coverage = [dict(id=d['id'], anchor='doc_' + d['id'],
                             members=[dict(sha256=m['sha256'], form='可编辑正文', locator='正文')
                                      for m in d['members'] if m['in_compilation']])
                        for d in laid['documents'] if d['included']]
        live_sheet = self.root / fm.LIVE / cp.SHEET_NAME
        base = fm.digest(live_sheet) if live_sheet.exists() else None
        return {
            'word': dict(source=str(word), built_from_sheet_sha256=fm.digest(sheet), coverage=coverage,
                         sections=[dict(name='五类办理流程表', anchor='flow_tables')]),
            'sheet': dict(source=str(sheet), base_sha256=base, business_sheets=['立项验收流程'], index_sheet='模板索引',
                          reference_columns={'立项验收流程': ['H'], '模板索引': ['A']},
                          row_rules={'立项验收流程': dict(key_column='B', material_column='H', first_row=2)},
                          manual_columns={'立项验收流程': ['E']}, row_key_columns={'立项验收流程': ['A', 'B']}),
            'templates': dict(source_dir=str(folder / '文件模板'), items=items, retired=[]),
        } | ({} if sources is None else {'_source_index': dict(
            sheet='文件清单', code_column='A', link_column='F', first_row=6,
            reference_columns={'立项验收流程': ['G', 'H']}), '_retired': retired_sources})

    def with_index(self, spec):
        spec = copy.deepcopy(spec)
        index = spec.pop('_source_index', None); retired = spec.pop('_retired', None)
        if index:
            spec['sheet']['source_index'] = index
        if retired:
            spec['sheet']['retired_source_codes'] = retired
        return spec

    def prepare(self, spec, manifest=None):
        spec = self.with_index(spec)
        manifest = copy.deepcopy(manifest or self.ledger())
        manifest['compilation_companions_required'] = True
        path = self.base / f'候选台账{self.round}.json'; fm.save(path, manifest)
        spec_path = self.base / f'spec{self.round}.json'; fm.save(spec_path, spec)
        result = cp.prepare(self.root, path, spec_path)
        return result, fm.load(path)

    def register(self, **kwargs):
        spec = self.candidate(**kwargs)
        result, manifest = self.prepare(spec)
        applied = fm.apply(self.root, manifest)
        return spec, result, applied

    def live(self, name):
        return self.root / fm.LIVE / name

    # ------------------------------------------------------------ cases

    def test_first_registration_then_reuse_and_verify(self):
        spec, prepared, applied = self.register()
        self.assertEqual({'word': 'create', 'sheet': 'create', 'templates': 'create'}, prepared['actions'])
        self.assertTrue(applied['companions_verified'])
        self.assertEqual(2, applied['templates'])
        saved = self.ledger()
        self.assertTrue(saved['compilation_companions_required'])
        self.assertNotIn('compilation_companions_candidate', saved)
        self.assertEqual(fm.digest(Path(spec['word']['source'])), fm.digest(self.live(cp.WORD_NAME)))
        self.assertEqual(['T001_立项申请表.docx', 'T002_验收报告参考.docx'],
                         sorted(p.name for p in self.live(cp.TEMPLATE_DIR).iterdir()))
        note = (self.root / applied['report']).read_text(encoding='utf-8-sig')
        self.assertIn('完整Word新增；流程表新增；文件模板新增，现有2份', note)
        self.assertTrue(fm.check(self.root, saved, saved['protected_files'])['companions_verified'])
        self.assertFalse(fm.apply(self.root, saved)['changed'])
        result, manifest = self.prepare({})
        self.assertEqual({'word': 'reuse', 'sheet': 'reuse', 'templates': 'reuse'}, result['actions'])
        self.assertFalse(fm.apply(self.root, manifest)['changed'])

    def test_registration_cannot_be_dropped_or_bypassed(self):
        self.register()
        saved = self.ledger(); saved.pop('compilation_companions_required')
        with self.assertRaisesRegex(ValueError, '不得取消'):
            fm.apply(self.root, saved)
        saved = self.ledger(); saved['compilation_companions_required'] = False
        with self.assertRaisesRegex(ValueError, '绕过'):
            cp.verify(self.root, saved)

    def test_attachment_change_requires_word_rebuild_and_sheet_review(self):
        self.register()
        manifest = self.ledger()
        extra = self.root / '附件2清单.xlsx'; extra.write_bytes(b'checklist')
        next(d for d in manifest['documents'] if d['id'] == 'D2')['members'].append(
            dict(source=extra.name, sha256=fm.digest(extra), role='attachment', name='附件2清单.xlsx', in_compilation=True))
        with self.assertRaisesRegex(ValueError, 'prepare-companions'):
            fm.apply(self.root, dict(manifest, compilation_companions_required=True))
        out, _ = fm.layout(self.root, manifest)
        effect = cp.impact(out, self.ledger()['compilation_companions'])
        self.assertTrue(effect['word']['rebuild'])
        self.assertEqual(['D2'], effect['sheet']['review_docs'])
        self.assertFalse(effect['sheet']['regenerate'])
        with self.assertRaisesRegex(ValueError, '重新制作'):
            self.prepare({'review': {'sheet': {'doc_ids': ['D2'], 'conclusion': '核对'}}}, manifest)
        spec = self.candidate(manifest)
        spec['word']['coverage'][1]['members'].pop()
        with self.assertRaisesRegex(ValueError, '逐件覆盖'):
            self.prepare(spec, manifest)
        spec = self.candidate(manifest)
        spec['sheet'] = dict(source=None); spec['templates'] = dict(source_dir=None)
        spec['word']['built_from_sheet_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        with self.assertRaisesRegex(ValueError, '复核流程表'):
            self.prepare(spec, manifest)
        spec['review'] = {'sheet': {'doc_ids': ['D2'], 'conclusion': '新增附件为填报清单，节点材料不变'}}
        result, candidate = self.prepare(spec, manifest)
        self.assertEqual({'word': 'update', 'sheet': 'review', 'templates': 'reuse'}, result['actions'])
        applied = fm.apply(self.root, candidate)
        note = (self.root / applied['report']).read_text(encoding='utf-8-sig')
        self.assertIn('完整Word更新；流程表经复核沿用', note)
        self.assertTrue(fm.check(self.root, self.ledger(), self.ledger()['protected_files'])['companions_verified'])

    def test_renumbering_makes_source_links_stale(self):
        self.register()
        manifest = self.ledger()
        manifest['documents'].append(self.document('D0', '新建设管理办法', '2026-03-01'))
        out, _ = fm.layout(self.root, manifest)
        effect = cp.impact(out, self.ledger()['compilation_companions'])
        self.assertTrue(effect['sheet']['stale_links'])
        spec = self.candidate(manifest)
        reuse = copy.deepcopy(spec)
        reuse.update(sheet=dict(source=None), review={'sheet': {'doc_ids': ['D0', 'D1', 'D2'], 'conclusion': '核对'}})
        reuse['word']['built_from_sheet_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        with self.assertRaisesRegex(ValueError, '悬空链接'):
            self.prepare(reuse, manifest)
        result, candidate = self.prepare(spec, manifest)
        self.assertEqual('update', result['actions']['sheet'])
        self.assertTrue(fm.apply(self.root, candidate)['companions_verified'])

    def test_template_rules_block_missing_unreferenced_and_deleted_registrations(self):
        spec = self.candidate(sheet_cells={'H3': '验收报告 T003'})
        with self.assertRaisesRegex(ValueError, '不存在或已停用'):
            self.prepare(spec)
        spec = self.candidate(sheet_cells={'H3': '验收报告'})
        with self.assertRaisesRegex(ValueError, '未被任何流程节点引用'):
            self.prepare(spec)
        spec = self.candidate()
        (Path(spec['templates']['source_dir']) / 'T009_多余.docx').write_bytes(b'x')
        with self.assertRaisesRegex(ValueError, '未登记文件'):
            self.prepare(spec)
        spec = self.candidate()
        spec['templates']['items'][0].pop('source')
        with self.assertRaisesRegex(ValueError, '来源文书成员'):
            self.prepare(spec)
        spec = self.candidate(sheet_cells={'B4': '归档', 'H4': ''})
        with self.assertRaisesRegex(ValueError, '缺少应备材料'):
            self.prepare(spec)
        self.register()
        only_t1 = {'T001': ('T001_立项申请表.docx', '原附件', 'D1')}
        spec = self.candidate(templates=only_t1, sheet_cells={'H3': '验收报告由第三方出具 T001'})
        spec['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        with self.assertRaisesRegex(ValueError, '无说明删除'):
            self.prepare(spec)
        spec['templates']['retired'] = [{'code': 'T002', 'reason': '并入T001'}]
        result, candidate = self.prepare(spec)
        fm.apply(self.root, candidate)
        retired = self.ledger()['compilation_companions']['templates']['retired']
        self.assertEqual('T002', retired[0]['code'])
        self.assertFalse(self.live(cp.TEMPLATE_DIR + '/T002_验收报告参考.docx').exists())
        reuse = self.candidate()
        reuse['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        with self.assertRaisesRegex(ValueError, '不得复用'):
            self.prepare(reuse)

    def test_links_must_close_and_be_portable(self):
        spec = self.candidate(sheet_links={'D2': 'D:\\资料\\原件.pdf'})
        with self.assertRaisesRegex(ValueError, '绝对路径'):
            self.prepare(spec)
        spec = self.candidate(sheet_links={'D2': '1、消防内部文件/不存在.pdf'})
        with self.assertRaisesRegex(ValueError, '悬空链接'):
            self.prepare(spec)
        spec = self.candidate(word_files=['文件模板/T404_不存在.docx'])
        with self.assertRaisesRegex(ValueError, '悬空链接'):
            self.prepare(spec)
        spec = self.candidate()
        make_docx(Path(spec['word']['source']), ['doc_D1', 'doc_D2', 'flow_tables'], fields=['PAGEREF missing_mark \\h'])
        with self.assertRaisesRegex(ValueError, '不存在的书签'):
            self.prepare(spec)
        make_docx(Path(spec['word']['source']), ['doc_D1', 'doc_D2', 'flow_tables'], anchors=['doc_D1', 'flow_tables'])
        with self.assertRaisesRegex(ValueError, '目录不可点击'):
            self.prepare(spec)

    def test_drift_unknown_same_name_and_lock_files(self):
        unknown = self.live(cp.WORD_NAME); unknown.write_bytes(b'user copy')
        spec = self.candidate()
        with self.assertRaisesRegex(ValueError, '未登记同名文件'):
            self.prepare(spec)
        spec['accept_drift'] = [{'path': fm.LIVE + '/' + cp.WORD_NAME, 'sha256': fm.digest(unknown), 'reason': '用户手放旧稿'}]
        _, manifest = self.prepare(spec)
        applied = fm.apply(self.root, manifest)
        retained = self.root / self.ledger()['transaction'] / 'replaced' / fm.LIVE / cp.WORD_NAME
        self.assertEqual(b'user copy', retained.read_bytes())
        self.assertTrue(applied['companions_verified'])
        saved = self.ledger()
        template = self.live(cp.TEMPLATE_DIR + '/T001_立项申请表.docx'); original = template.read_bytes()
        template.write_bytes(b'edited in place')
        with self.assertRaisesRegex(ValueError, '被修改'):
            fm.check(self.root, saved, saved['protected_files'])
        template.write_bytes(original)
        stray = self.live(cp.TEMPLATE_DIR + '/T099_临时.docx'); stray.write_bytes(b'stray')
        with self.assertRaisesRegex(ValueError, '未登记'):
            fm.check(self.root, saved, saved['protected_files'])
        stray.unlink()
        lock = self.live('~$' + cp.WORD_NAME); lock.write_bytes(b'owner')
        with self.assertRaisesRegex(ValueError, 'Office 临时锁文件'):
            fm.check(self.root, saved, saved['protected_files'])
        lock.unlink()
        template.unlink()
        with self.assertRaisesRegex(ValueError, '缺失'):
            fm.check(self.root, saved, saved['protected_files'])
        template.write_bytes(original)
        self.assertTrue(fm.check(self.root, saved, saved['protected_files'])['companions_verified'])

    def test_manual_values_are_preserved_across_versions(self):
        self.register()
        saved = self.ledger()
        live_sheet = self.live(cp.SHEET_NAME)
        filled = self.candidate(manual={'E2': '2026-12-01已完成'})
        live_sheet.write_bytes(Path(filled['sheet']['source']).read_bytes())
        result = fm.check(self.root, saved, saved['protected_files'])
        self.assertTrue(result['sheet_manual_edits'])
        edited = fm.digest(live_sheet)
        shifted = {'A2': '准备', 'B2': '需求调研', 'H2': '调研纪要 T002',
                   'A3': '立项', 'B3': '编制方案', 'H3': '立项申请表 T001',
                   'A4': '验收', 'B4': '组织验收', 'H4': '验收报告 T002'}
        spec = self.candidate(rows=shifted)
        spec['sheet']['base_sha256'] = None
        with self.assertRaisesRegex(ValueError, 'base_sha256'):
            self.prepare(spec)
        spec['sheet']['base_sha256'] = edited
        with self.assertRaisesRegex(ValueError, '未保留正式表手工填写'):
            self.prepare(spec)
        spec['sheet']['manual_overrides'] = [{'sheet': '立项验收流程', 'column': 'E', 'row_key': ['立项', '编制方案'],
                                              'reason': '用户要求清空'}]
        self.assertEqual(2, self.prepare(spec)[0]['preserved_manual_values'])  # 表头与1个手工值
        spec = self.candidate(rows=dict(shifted, E3='2026-12-01已完成'))
        self.assertEqual(edited, spec['sheet']['base_sha256'])
        result, manifest = self.prepare(spec)
        self.assertEqual(2, result['preserved_manual_values'])
        fm.apply(self.root, manifest)
        history = self.root / self.ledger()['transaction'] / 'replaced' / fm.LIVE / cp.SHEET_NAME
        self.assertEqual(edited, fm.digest(history))
        corrupted = self.candidate(rows=dict(shifted, E3='2026-12-01已完成', H3='改写的材料 T001'))
        live_sheet.write_bytes(Path(corrupted['sheet']['source']).read_bytes())
        with self.assertRaisesRegex(ValueError, '受管内容'):
            fm.check(self.root, self.ledger(), self.ledger()['protected_files'])

    def test_merged_row_keys_follow_inserted_rows(self):
        self.register(rows={'A2': '立项', 'B2': '编制方案', 'H2': '申请表 T001', 'B3': '专家论证', 'H3': '论证意见 T002',
                            'E3': '已办', 'A4': '验收', 'B4': '组织验收', 'H4': '验收报告 T002'}, merged=['A2:A3'])
        spec = self.candidate(rows={'A2': '立项', 'B2': '需求调研', 'H2': '纪要 T002', 'B3': '编制方案',
                                    'H3': '立项申请表 T001', 'B4': '专家论证', 'H4': '论证意见 T002', 'E4': '已办',
                                    'A5': '验收', 'B5': '组织验收', 'H5': '验收报告 T002'}, merged=['A2:A4'])
        result, _ = self.prepare(spec)
        self.assertEqual(2, result['preserved_manual_values'])
        spec = self.candidate(rows={'A2': '立项', 'B2': '需求调研', 'H2': '纪要 T002', 'B3': '编制方案',
                                    'H3': '立项申请表 T001', 'E3': '已办', 'B4': '专家论证', 'H4': '论证意见 T002',
                                    'A5': '验收', 'B5': '组织验收', 'H5': '验收报告 T002'}, merged=['A2:A4'])
        with self.assertRaisesRegex(ValueError, '未保留'):
            self.prepare(spec)

    def test_failed_commit_recovers_previous_companions(self):
        self.register()
        before = cp.scan_live(self.root); records = fm.record_snapshot(self.root)
        manifest = self.ledger()
        spec = self.candidate()
        spec['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        _, candidate = self.prepare(spec, manifest)
        with patch.object(fm, 'txt', side_effect=OSError('injected record write failure')):
            with self.assertRaisesRegex(RuntimeError, '执行失败'):
                fm.apply(self.root, candidate)
        self.assertNotEqual(before, cp.scan_live(self.root))
        failed = [p for p in (self.root / fm.MGMT / '事务').iterdir()
                  if fm.load(p / 'transaction.json')['phase'] == 'failed'][0]
        self.assertTrue(fm.recover(self.root, failed.relative_to(self.root).as_posix())['recovered'])
        self.assertEqual(before, cp.scan_live(self.root))
        self.assertEqual(records, fm.record_snapshot(self.root))
        self.assertTrue(fm.check(self.root, self.ledger(), self.ledger()['protected_files'])['companions_verified'])

    def test_recover_refuses_foreign_companion_change(self):
        self.register()
        spec = self.candidate(); spec['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        _, candidate = self.prepare(spec)
        with patch.object(fm, 'txt', side_effect=OSError('injected')):
            with self.assertRaises(RuntimeError):
                fm.apply(self.root, candidate)
        self.live(cp.TEMPLATE_DIR + '/T050_外来.docx').write_bytes(b'foreign')
        failed = [p for p in (self.root / fm.MGMT / '事务').iterdir()
                  if fm.load(p / 'transaction.json')['phase'] == 'failed'][0]
        with self.assertRaisesRegex(ValueError, '事务之外'):
            fm.recover(self.root, failed.relative_to(self.root).as_posix())
        self.assertEqual(b'foreign', self.live(cp.TEMPLATE_DIR + '/T050_外来.docx').read_bytes())

    def test_template_source_replaced_requires_template_review(self):
        self.register()
        manifest = self.ledger()
        d1 = next(d for d in manifest['documents'] if d['id'] == 'D1')
        d1.update(included=False, status='已替代', replaced_by=['D3'])
        for m in d1['members']:
            m['in_compilation'] = False
        manifest['documents'].append(self.document('D3', '建设管理办法（修订）', '2026-04-01'))
        out, _ = fm.layout(self.root, manifest)
        effect = cp.impact(out, self.ledger()['compilation_companions'])
        self.assertEqual(['T001'], effect['templates']['stale'])
        self.assertIn('D1', effect['sheet']['stale_refs'])
        self.assertTrue(effect['sheet']['regenerate'])

    def test_candidate_changed_after_prepare_is_rejected(self):
        spec = self.candidate()
        _, manifest = self.prepare(spec)
        Path(spec['word']['source']).write_bytes(Path(spec['word']['source']).read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, '候选文件缺失或内容变化'):
            fm.apply(self.root, manifest)
        spec = self.candidate()
        _, manifest = self.prepare(spec)
        self.live(cp.SHEET_NAME).write_bytes(b'appeared after prepare')
        with self.assertRaisesRegex(ValueError, '准备候选后'):
            fm.apply(self.root, manifest)

    def test_metadata_only_change_is_committed_and_standard_numbers_are_not_codes(self):
        spec, _, _ = self.register(sheet_cells={'H3': '验收报告 T002，参照GB/T123-2020'})
        same = copy.deepcopy(spec)
        same['word'] = dict(source=None); same['sheet'] = dict(source=None); same['templates'] = dict(source_dir=None)
        result, manifest = self.prepare(same)
        self.assertEqual({'word': 'reuse', 'sheet': 'reuse', 'templates': 'reuse'}, result['actions'])
        self.assertFalse(fm.apply(self.root, manifest)['changed'])
        renamed = copy.deepcopy(spec)
        renamed['word'] = dict(source=None); renamed['sheet'] = dict(source=None)
        renamed['templates']['items'][1]['title'] = '验收报告（工作参考，非官方）'
        result, manifest = self.prepare(renamed)
        self.assertEqual('update', result['actions']['templates'])
        self.assertTrue(fm.apply(self.root, manifest)['changed'])
        items = self.ledger()['compilation_companions']['templates']['items']
        self.assertEqual('验收报告（工作参考，非官方）', items[1]['title'])
        self.assertEqual(['T001', 'T002'], sorted(self.ledger()['compilation_companions']['sheet']['template_refs']))

    FREFS = {'G2': '依据F001第五条', 'H2': '立项申请表 T001（F001附件1）', 'H3': '验收报告 T002（F002）'}

    def test_source_index_records_codes_and_rejects_undefined_references(self):
        spec, _, applied = self.register(sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=self.FREFS)
        index = self.ledger()['compilation_companions']['sheet']['source_index']
        self.assertEqual(['F001', 'F002'], list(index['codes']))
        self.assertEqual('D1', index['codes']['F001']['doc_id'])
        self.assertEqual(self.member(self.ledger(), 'D1')['sha256'], index['codes']['F001']['member_sha256'])
        self.assertEqual(['立项验收流程!G2', '立项验收流程!H2'], index['references']['F001'])
        self.assertNotIn('F014', index['codes'])
        self.assertTrue(fm.check(self.root, self.ledger(), self.ledger()['protected_files'])['companions_verified'])
        cases = [(dict(sheet_cells=dict(self.FREFS, H3='验收报告 T002（F009）')), '未定义的文件编号'),
                 (dict(sources={'F001': 'D1', 'F002': ''}), '缺少原件链接'),
                 (dict(sources={'F001': 'D1', 'F002': 'D1'}), '同一成员'),
                 (dict(sources={'F001': 'D1', 'F002': '1、消防内部文件/不存在.pdf'}), '悬空链接'),
                 (dict(sources={'F001': 'D1', 'F002': 'D:/资料/原件.pdf'}), '绝对路径')]
        for kwargs, message in cases:
            options = dict(sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=self.FREFS); options.update(kwargs)
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                self.prepare(self.candidate(**options))

    def test_source_codes_keep_document_identity_across_revisions(self):
        self.register(sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=self.FREFS)
        with self.assertRaisesRegex(ValueError, '不同文书'):
            self.prepare(self.candidate(sources={'F001': 'D2', 'F002': 'D1'}, sheet_cells=self.FREFS))
        with self.assertRaisesRegex(ValueError, '无说明移除'):
            self.prepare(self.candidate(sources={'F001': 'D1'}, sheet_cells=dict(self.FREFS, H3='验收报告 T002')))
        # 同一文书换新版主文：编号保持，成员变化记入history。
        manifest = self.ledger()
        d1 = next(d for d in manifest['documents'] if d['id'] == 'D1')
        newer = self.root / '输入-D1新版.doc'; newer.write_text('建设管理办法新版扫描', encoding='utf-8')
        d1['members'][0]['in_compilation'] = False
        d1['members'].append(dict(source=newer.name, sha256=fm.digest(newer), role='main', name='', in_compilation=True))
        out, _ = fm.layout(self.root, manifest)
        self.assertEqual(['F001'], cp.impact(out, self.ledger()['compilation_companions'])['sheet']['affected_source_codes'])
        spec = self.candidate(manifest, sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=self.FREFS)
        spec['review'] = {'templates': [{'code': 'T001', 'conclusion': '换版仅为清晰扫描，附件表未变'}]}
        result, candidate = self.prepare(spec, manifest)
        fm.apply(self.root, candidate)
        codes = self.ledger()['compilation_companions']['sheet']['source_index']['codes']
        self.assertEqual(fm.digest(newer), codes['F001']['member_sha256'])
        self.assertEqual(1, len(codes['F001']['history']))
        # 正当替代：旧文书已替代且replaced_by指向新文书，F号改指新版本；另停用F002须写原因。
        manifest = self.ledger()
        d1 = next(d for d in manifest['documents'] if d['id'] == 'D1')
        d1.update(included=False, status='已替代', replaced_by=['D3'])
        for m in d1['members']:
            m['in_compilation'] = False
        manifest['documents'].append(self.document('D3', '建设管理办法（修订）', '2026-04-01'))
        templates = {'T001': ('T001_立项申请表.docx', '自编参考', None), 'T002': ('T002_验收报告参考.docx', '自编参考', None)}
        spec = self.candidate(manifest, templates=templates, sources={'F001': 'D3'},
                              sheet_cells=dict(self.FREFS, H3='验收报告 T002'), retired_sources=[{'code': 'F002', 'reason': '不再作依据'}])
        spec['word']['coverage'] = [c for c in spec['word']['coverage'] if c['id'] != 'D1']
        result, candidate = self.prepare(spec, manifest)
        fm.apply(self.root, candidate)
        index = self.ledger()['compilation_companions']['sheet']['source_index']
        self.assertEqual('D3', index['codes']['F001']['doc_id'])
        self.assertEqual('F002', index['retired'][0]['code'])
        with self.assertRaisesRegex(ValueError, '不得复用'):
            self.prepare(self.candidate(sources={'F001': 'D3', 'F002': 'D2'}, templates=templates, sheet_cells=self.FREFS))

    def test_inventory_reports_companions_only_when_present(self):
        plain = fm.scan(self.root, fm.MANAGED)
        self.assertIsNone(cp.inventory(self.root, self.ledger()))
        self.register(sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=self.FREFS)
        summary = cp.inventory(self.root, self.ledger())
        self.assertEqual((True, True, True, 2, 2, [], []), (summary['word'], summary['sheet'], summary['registered'],
                         summary['registered_templates'], summary['source_codes'], summary['missing_templates'],
                         summary['extra_template_files']))
        self.live(cp.TEMPLATE_DIR + '/T002_验收报告参考.docx').unlink()
        self.live(cp.TEMPLATE_DIR + '/T009_临时.docx').write_bytes(b'x')
        summary = cp.inventory(self.root, self.ledger())
        self.assertEqual(['T002'], summary['missing_templates'])
        self.assertEqual(['T009_临时.docx'], summary['extra_template_files'])
        self.assertEqual(['T001', 'T009'], summary['numbered_templates'])
        self.assertEqual(set(plain) - set(fm.scan(self.root, fm.MANAGED)), set())

    def multi_source_spec(self, manifest=None):
        spec = self.candidate(manifest)
        laid, _ = fm.layout(self.root, manifest or self.ledger())
        t1, t2 = spec['templates']['items']
        # T001：主来源D1附件，补充同文书另一成员；T002：自编参考，仅补充来源D2主文与D1主文。
        t1['additional_sources'] = [dict(doc_id='D1', member_sha256=self.member(laid, 'D1')['sha256'], locator='第五条')]
        t2['additional_sources'] = [dict(doc_id='D2', member_sha256=self.member(laid, 'D2')['sha256'], locator='第三章'),
                                    dict(doc_id='D1', member_sha256=self.member(laid, 'D1')['sha256'], locator='第八条')]
        return spec

    def test_additional_sources_are_registered_and_validated(self):
        spec = self.multi_source_spec()
        dup = copy.deepcopy(spec); dup['templates']['items'][0]['additional_sources'].append(
            dict(dup['templates']['items'][0]['source']))
        with self.assertRaisesRegex(ValueError, '模板来源重复'):
            self.prepare(dup)
        unknown = copy.deepcopy(spec); unknown['templates']['items'][1]['additional_sources'][0]['member_sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, '真实成员'):
            self.prepare(unknown)
        unknown['templates']['items'][1]['additional_sources'][0].update(doc_id='DX')
        with self.assertRaisesRegex(ValueError, '真实成员'):
            self.prepare(unknown)
        nolocator = copy.deepcopy(spec); nolocator['templates']['items'][1]['additional_sources'][0]['locator'] = ''
        with self.assertRaisesRegex(ValueError, '缺少定位'):
            self.prepare(nolocator)
        _, manifest = self.prepare(spec)
        fm.apply(self.root, manifest)
        items = {i['code']: i for i in self.ledger()['compilation_companions']['templates']['items']}
        self.assertEqual(['D1'], [x['doc_id'] for x in items['T001']['additional_sources']])
        self.assertEqual(['D2', 'D1'], [x['doc_id'] for x in items['T002']['additional_sources']])
        self.assertTrue(all(x['in_compilation'] for x in items['T002']['additional_sources']))
        self.assertTrue(fm.check(self.root, self.ledger(), self.ledger()['protected_files'])['companions_verified'])

    def test_secondary_source_change_and_exit_name_the_template(self):
        _, manifest = self.prepare(self.multi_source_spec())
        fm.apply(self.root, manifest)
        # 次要来源D2内容变化（新增附件）：只有T002以补充来源关联D2，必须被点名。
        changed = self.ledger()
        extra = self.root / '附件2清单.xlsx'; extra.write_bytes(b'checklist')
        next(d for d in changed['documents'] if d['id'] == 'D2')['members'].append(
            dict(source=extra.name, sha256=fm.digest(extra), role='attachment', name='附件2清单.xlsx', in_compilation=True))
        out, _ = fm.layout(self.root, changed)
        effect = cp.impact(out, self.ledger()['compilation_companions'])['templates']
        self.assertEqual(([], ['T002']), (effect['stale'], effect['review']))
        self.assertEqual(['D2'], [x.split(':')[0] for x in effect['sources']['T002']['review']])
        spec = self.candidate(changed)
        spec['sheet'] = dict(source=None); spec['templates'] = dict(source_dir=None)
        spec['word']['built_from_sheet_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        spec['review'] = {'sheet': {'doc_ids': ['D2'], 'conclusion': '核对'}}
        with self.assertRaisesRegex(ValueError, '模板须更新、停用或写复核结论：T002'):
            self.prepare(spec, changed)
        spec['review']['templates'] = [{'code': 'T002', 'conclusion': '新增附件不影响验收报告字段'}]
        result, candidate = self.prepare(spec, changed)
        self.assertEqual('reuse', result['actions']['templates'])
        fm.apply(self.root, candidate)
        # 次要来源退出：D2被D3替代，T002归并一次列入stale，主来源D1未变的T001不受影响。
        replaced = self.ledger()
        d2 = next(d for d in replaced['documents'] if d['id'] == 'D2')
        d2.update(included=False, status='已替代', replaced_by=['D3'])
        for m in d2['members']:
            m['in_compilation'] = False
        replaced['documents'].append(self.document('D3', '验收规范（修订）', '2026-05-01'))
        out, _ = fm.layout(self.root, replaced)
        effect = cp.impact(out, self.ledger()['compilation_companions'])['templates']
        self.assertEqual(['T002'], effect['stale'])
        self.assertNotIn('T001', effect['stale'] + effect['review'])
        self.assertEqual(1, effect['stale'].count('T002'))

    def legacy_v1(self):
        """Register, then strip the fields added after v1 so the ledger looks like a v1 whole-workbook record."""
        self.register(sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=self.FREFS)
        saved = self.ledger(); record = saved['compilation_companions']
        record['sheet'].pop('managed_sheets'); record['word'].pop('sheets', None)
        fm.save(self.root / fm.RECORDS[0], saved)
        return saved

    def scoped(self, **kwargs):
        spec = self.candidate(sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=self.FREFS, **kwargs)
        spec['word']['sheets'] = ['立项验收流程', '文件清单']
        spec['word']['sections'] = [dict(name='软件开发流程', anchor='flow_tables')]
        return spec

    def test_v1_whole_workbook_record_verifies_and_migrates_to_word_sheet_scope(self):
        saved = self.legacy_v1()
        self.assertTrue(fm.check(self.root, saved, saved['protected_files'])['companions_verified'])
        # v1 rule kept: any managed sheet change still forces a new Word until the scope is declared.
        spec = self.candidate(sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=self.FREFS,
                              index_cells_extra={'C1': '说明列'})
        spec['word'] = dict(source=None)
        with self.assertRaisesRegex(ValueError, '重新制作'):
            self.prepare(spec)
        with self.assertRaisesRegex(ValueError, '新Word候选'):
            self.prepare(dict(spec, word=dict(source=None, sheets=['文件清单'])))
        bad = self.scoped(); bad['word']['sheets'] = ['软件开发']
        with self.assertRaisesRegex(ValueError, '不存在的工作表'):
            self.prepare(bad)
        result, candidate = self.prepare(self.scoped())
        self.assertEqual('update', result['actions']['word'])
        self.assertEqual(['立项验收流程', '文件清单'], result['word_scope']['sheets'])
        self.assertTrue(fm.apply(self.root, candidate)['companions_verified'])
        record = self.ledger()['compilation_companions']
        self.assertEqual(['立项验收流程', '文件清单'], record['word']['sheets'])
        self.assertEqual(['文件清单', '模板索引', '立项验收流程'], sorted(record['sheet']['managed_sheets']))
        self.assertEqual(['立项验收流程', '文件清单'], cp.impact(fm.layout(self.root, self.ledger())[0], record)['word']['sheets'])

    def test_word_scope_reuses_word_for_unconsumed_sheets_and_catches_consumed_changes(self):
        self.legacy_v1()
        _, candidate = self.prepare(self.scoped())
        fm.apply(self.root, candidate)
        word_sha = fm.digest(self.live(cp.WORD_NAME))
        # Only the template index (not reproduced in the Word) changes: the Word is reviewed and kept.
        spec = self.scoped(index_cells_extra={'C1': '模板说明列'}); spec['word'] = dict(source=None)
        result, candidate = self.prepare(spec)
        self.assertEqual({'word': 'review', 'sheet': 'update', 'templates': 'reuse'}, result['actions'])
        self.assertEqual(['模板索引'], result['word_scope']['outside_sheet_changes'])
        applied = fm.apply(self.root, candidate)
        self.assertIn('完整Word经复核沿用', (self.root / applied['report']).read_text(encoding='utf-8-sig'))
        self.assertEqual(word_sha, fm.digest(self.live(cp.WORD_NAME)))
        self.assertTrue(fm.check(self.root, self.ledger(), self.ledger()['protected_files'])['companions_verified'])
        # A consumed sheet (process rows or the F list) changing must be found.
        laid = fm.layout(self.root, self.ledger())[0]
        form = quote(self.rel_live(self.member(laid, 'D1', 'attachment')['compilation_path']), safe='/')
        for kwargs, where in ((dict(sources={'F001': 'D1', 'F002': 'D2'}, sheet_cells=dict(self.FREFS, I1='新增列')),
                               '立项验收流程'),
                              (dict(sources={'F001': 'D1', 'F002': 'D2', 'F003': form}, sheet_cells=self.FREFS),
                               '文件清单')):
            spec = self.candidate(index_cells_extra={'C1': '模板说明列'}, **kwargs); spec['word'] = dict(source=None)
            with self.subTest(where), self.assertRaisesRegex(ValueError, '重新制作：.*' + where):
                self.prepare(spec)

    # ------------------------------------------------------------ 独立软件开发Word（可选派生成果）

    STAND_ROWS = {'A2': '立项', 'B2': '编制方案', 'H2': '立项申请表〔T001；原附件〕\n论证记录〔内部填报；与T002择一〕',
                  'A3': '验收', 'B3': '组织验收', 'H3': '验收报告〔T002；自编参考〕\n第三方测评报告〔外部出具〕'}
    STAND_NODES = [('立项', '编制方案', ['立项申请表', '论证记录']), ('验收', '组织验收', ['验收报告', '第三方测评报告'])]

    def stand_spec(self, nodes=None, rows=None, manual=None, standalone_extra=None, **doc):
        spec = self.candidate(rows=rows or self.STAND_ROWS, manual=manual)
        folder = Path(spec['sheet']['source']).parent
        progress = lambda i: (manual or {}).get(f'E{i + 2}', '')
        path = make_standalone(folder / cp.STANDALONE_NAME,
                               [(o, t, progress(i), n) for i, (o, t, n) in enumerate(nodes or self.STAND_NODES)], **doc)
        spec['standalone'] = dict(source=str(path), built_from_sheet_sha256=fm.digest(Path(spec['sheet']['source'])),
                                  sheet='立项验收流程', first_row=2, order_column='A', title_column='B',
                                  material_column='H', columns={'A': 0, 'B': 1, 'E': 2},
                                  headers=['序号', '流程名称', '流程进度'], format_authorization='测试自定义合成格式')
        spec['standalone'].update(standalone_extra or {})
        return spec

    def register_standalone(self, **kwargs):
        result, manifest = self.prepare(self.stand_spec(**kwargs))
        return result, fm.apply(self.root, manifest)

    def snapshot(self):
        return (cp.scan_live(self.root, [cp.standalone_rel()]), fm.record_snapshot(self.root))

    def test_standalone_is_optional_registered_verified_and_reported(self):
        result, applied = self.register_standalone()
        self.assertEqual('create', result['actions']['standalone'])
        self.assertEqual({'nodes': 2, 'names': 4}, applied['standalone_verified'])
        saved = self.ledger()
        self.assertEqual(fm.digest(self.live(cp.STANDALONE_NAME)), saved['compilation_companions']['standalone']['sha256'])
        self.assertIn('独立简版Word新增', (self.root / applied['report']).read_text(encoding='utf-8-sig'))
        self.assertEqual({'present': True, 'registered': True}, cp.inventory(self.root, saved)['standalone'])
        self.assertEqual([], cp.inventory(self.root, saved)['drift'])
        again, manifest = self.prepare({})
        self.assertEqual({'word': 'reuse', 'sheet': 'reuse', 'templates': 'reuse', 'standalone': 'reuse'}, again['actions'])
        self.assertFalse(fm.apply(self.root, manifest)['changed'])

    def test_unregistered_legacy_standalone_keeps_history_and_calls_compatible(self):
        legacy = self.live(cp.STANDALONE_NAME); legacy.parent.mkdir(parents=True, exist_ok=True)
        make_standalone(legacy, [('x', 'y', '', ['z'])])
        raw = legacy.read_bytes()
        spec = self.candidate(rows=self.STAND_ROWS)
        result, manifest = self.prepare(spec)
        self.assertEqual({'word': 'create', 'sheet': 'create', 'templates': 'create'}, result['actions'])
        self.assertTrue(result['standalone']['legacy_unregistered_present'])
        self.assertFalse(result['standalone']['registered'])
        applied = fm.apply(self.root, manifest)
        self.assertNotIn('standalone_verified', applied)
        self.assertEqual(raw, legacy.read_bytes())
        report = cp.drift_report(self.root, self.ledger()['compilation_companions'])
        self.assertEqual(['未登记旧版本（仅提示，不强制补登）'], [x['state'] for x in report])
        self.assertTrue(fm.check(self.root, self.ledger(), self.ledger()['protected_files'])['companions_verified'])
        # 补登已存在的旧简版必须精确确认，旧版进入事务replaced
        late = self.stand_spec()
        late['sheet'] = dict(source=None); late['templates'] = dict(source_dir=None); late['word'] = dict(source=None)
        late['standalone']['built_from_sheet_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        with self.assertRaisesRegex(ValueError, '未登记同名文件'):
            self.prepare(late)
        late['accept_drift'] = [{'path': cp.standalone_rel(), 'sha256': fm.digest(legacy), 'reason': '未登记旧简版先保留'}]
        result, manifest = self.prepare(late)
        self.assertEqual('create', result['actions']['standalone'])
        fm.apply(self.root, manifest)
        kept = self.root / self.ledger()['transaction'] / 'replaced' / cp.standalone_rel()
        self.assertEqual(raw, kept.read_bytes())

    def test_standalone_independent_checks_catch_missing_drifted_and_leaked_names(self):
        N = self.STAND_NODES
        cases = [
            ('缺少文件名：论证记录', [N[0][:2] + (['立项申请表'],), N[1]]),
            ('多出文件名：多余材料', [N[0][:2] + (['立项申请表', '论证记录', '多余材料'],), N[1]]),
            ('文件名顺序', [N[0][:2] + (['论证记录', '立项申请表'],), N[1]]),
            ('缺少节点：验收「组织验收」', [N[0]]),
            ('节点顺序', [N[1], N[0]]),
            ('多出或标题不符', [N[0], ('验收', '组织验收（改）', N[1][2])]),
            ('含模板号', [N[0][:2] + (['立项申请表', '论证记录T001'],), N[1]]),
        ]
        for message, nodes in cases:
            with self.subTest(message), self.assertRaisesRegex(ValueError, '独立简版Word校验未通过.*' + message):
                self.prepare(self.stand_spec(nodes=nodes))
        with self.assertRaisesRegex(ValueError, '不得含「备注」列'):
            self.prepare(self.stand_spec(header=('序号', '流程名称', '备注', '应备文件')))
        with self.assertRaisesRegex(ValueError, '恰有一张流程表'):
            self.prepare(self.stand_spec(tables=2))
        with self.assertRaisesRegex(ValueError, '悬空链接'):
            self.prepare(self.stand_spec(files=['文件模板/T404_不存在.docx']))
        with self.assertRaisesRegex(ValueError, '不存在的书签'):
            self.prepare(self.stand_spec(anchors=['缺失书签']))
        spec = self.stand_spec(); spec['standalone']['built_from_sheet_sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, '基于最终流程表'):
            self.prepare(spec)
        spec = self.stand_spec(files=['文件模板/T001_立项申请表.docx'])
        self.assertEqual(1, self.prepare(spec)[0]['standalone']['file_links'])

    def test_standalone_long_material_names_and_many_nodes_follow_excel(self):
        rows, nodes = {}, []
        for i in range(1, 61):
            names = [f'长文件名材料{i}-' + '甲乙丙丁' * 30, f'第{i}项补充说明及依据']
            rows.update({f'A{i + 1}': str(i), f'B{i + 1}': f'节点{i}',
                         f'H{i + 1}': '\n'.join(n + '〔内部填报；T001〕' for n in names)})
            nodes.append((str(i), f'节点{i}', names))
        rows['H2'] += '\n验收报告〔T002〕'; nodes[0][2].append('验收报告')
        result, applied = self.register_standalone(rows=rows, nodes=nodes)
        self.assertEqual({'nodes': 60, 'names': 121}, applied['standalone_verified'])
        saved = self.ledger()['compilation_companions']['standalone']
        self.assertEqual(121, saved['names'])

    def test_managed_node_change_needs_same_batch_but_manual_columns_do_not(self):
        self.register_standalone()
        base = fm.digest(self.live(cp.STANDALONE_NAME))
        manual = self.candidate(rows=self.STAND_ROWS, manual={'E2': '2026-12-14已完成'})
        manual['word'] = dict(source=None); manual['templates'] = dict(source_dir=None)
        result, manifest = self.prepare(manual)
        self.assertEqual(('reuse', 'update'), (result['actions']['standalone'], result['actions']['sheet']))
        self.assertFalse(result['impact']['standalone']['rebuild_required'])
        fm.apply(self.root, manifest)
        self.assertEqual(base, fm.digest(self.live(cp.STANDALONE_NAME)))
        changed = dict(self.STAND_ROWS, H3='验收报告〔T002；自编参考〕\n第三方测评报告〔外部出具〕\n整改闭环记录〔内部填报〕')
        only_excel = self.candidate(rows=changed, manual={'E2': '2026-12-14已完成'})
        only_excel['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        with self.assertRaisesRegex(ValueError, '独立简版Word须与Excel、完整Word同批重新制作'):
            self.prepare(only_excel)
        stale = self.stand_spec(rows=changed, manual={'E2': '2026-12-14已完成'})
        with self.assertRaisesRegex(ValueError, '缺少文件名：整改闭环记录'):
            self.prepare(stale)
        nodes = [self.STAND_NODES[0], ('验收', '组织验收', ['验收报告', '第三方测评报告', '整改闭环记录'])]
        spec = self.stand_spec(rows=changed, nodes=nodes, manual={'E2': '2026-12-14已完成'})
        result, manifest = self.prepare(spec)
        self.assertEqual({'word': 'update', 'sheet': 'update', 'templates': 'reuse', 'standalone': 'update'},
                         result['actions'])
        self.assertTrue(result['impact']['standalone']['rebuild_required'])
        self.assertEqual([], result['impact']['sheet_template_refs_changed'])
        applied = fm.apply(self.root, manifest)
        self.assertEqual({'nodes': 2, 'names': 5}, applied['standalone_verified'])
        history = self.root / self.ledger()['transaction'] / 'replaced' / cp.standalone_rel()
        self.assertEqual(base, fm.digest(history))

    def test_standalone_drift_report_exact_confirmation_and_lock_objects(self):
        self.register_standalone()
        live = self.live(cp.STANDALONE_NAME); registered = fm.digest(live)
        saved = self.ledger()
        with zipfile.ZipFile(live) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        parts['word/_rels/document.xml.rels'] = parts['word/_rels/document.xml.rels'].replace(b'</Relationships>',
                                                                                              b'<!--rewritten-ids--></Relationships>')
        with zipfile.ZipFile(live, 'w') as z:
            for name, raw in parts.items():
                z.writestr(name, raw)
        drifted = fm.digest(live)
        report = cp.drift_report(self.root, saved['compilation_companions'])
        self.assertEqual(['word/_rels/document.xml.rels'], report[0]['changed_parts'])
        self.assertEqual((registered, drifted), (report[0]['registered_sha256'], report[0]['live_sha256']))
        with self.assertRaisesRegex(ValueError, '被修改.*现物摘要 ' + drifted[:8]):
            fm.check(self.root, saved, saved['protected_files'])
        spec = self.stand_spec()
        spec['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        with self.assertRaisesRegex(ValueError, '被修改'):
            self.prepare(spec)
        spec['accept_drift'] = [{'path': cp.standalone_rel(), 'sha256': '0' * 64, 'reason': '核对旧版'}]
        with self.assertRaisesRegex(ValueError, '被修改'):
            self.prepare(spec)
        spec['accept_drift'] = [{'path': cp.standalone_rel(), 'sha256': drifted, 'reason': '核对后接受用户保存版'}]
        _, manifest = self.prepare(spec)
        live.write_bytes(live.read_bytes() + b'\0')  # 精确确认之后再次漂移
        with self.assertRaisesRegex(ValueError, '再次漂移.*' + cp.STANDALONE_NAME):
            fm.apply(self.root, manifest)
        live.write_bytes(live.read_bytes()[:-1])
        fm.apply(self.root, manifest)
        kept = self.root / self.ledger()['transaction'] / 'replaced' / cp.standalone_rel()
        self.assertEqual(drifted, fm.digest(kept))
        # 活动锁：准确列出对象、受阻命令，候选仍可在业务根外完成
        for name in (cp.STANDALONE_NAME, cp.WORD_NAME):
            self.live('~$' + name[1:]).write_bytes(b'owner')
        self.live(cp.TEMPLATE_DIR + '/~$002_验收报告参考.docx').write_bytes(b'owner')
        locks = cp.lock_report(self.root)
        self.assertEqual({'独立简版Word', '完整Word', '编号模板'}, {x['role'] for x in locks})
        outside = self.stand_spec(); self.assertTrue(Path(outside['standalone']['source']).is_file())
        with self.assertRaisesRegex(ValueError, '独立简版Word：.*受阻命令：prepare-companions、preview、verify、apply'):
            self.prepare(outside)
        with self.assertRaisesRegex(ValueError, 'Office 临时锁文件'):
            fm.check(self.root, self.ledger(), self.ledger()['protected_files'])
        for x in locks:
            (self.root / x['lock']).unlink()
        locked = fm.digest(live)
        live.write_bytes(b'changed while lock existed')  # 锁消失但现物摘要已变：停止待对账
        with self.assertRaisesRegex(ValueError, '被修改'):
            self.prepare(self.stand_spec())
        self.assertNotEqual(locked, fm.digest(live))

    def test_failed_commit_midway_restores_every_object_and_rerun_verifies(self):
        self.register_standalone()
        before = self.snapshot(); old_ledger = self.ledger()
        changed = dict(self.STAND_ROWS, H3='验收报告〔T002；自编参考〕\n第三方测评报告〔外部出具〕\n整改闭环记录〔内部填报〕')
        nodes = [self.STAND_NODES[0], ('验收', '组织验收', ['验收报告', '第三方测评报告', '整改闭环记录'])]
        _, manifest = self.prepare(self.stand_spec(rows=changed, nodes=nodes))
        original = Path.rename; hits = []
        def flaky(self_path, target):
            if str(self_path).replace('\\', '/').endswith('stage/' + cp.standalone_rel()):
                hits.append(str(self_path)); raise OSError('injected failure on the second managed Word')
            return original(self_path, target)
        with patch.object(Path, 'rename', flaky):
            with self.assertRaisesRegex(RuntimeError, '执行失败'):
                fm.apply(self.root, manifest)
        self.assertTrue(hits)
        self.assertNotEqual(before, self.snapshot())  # 前面两件已被换成新版
        failed = [p for p in (self.root / fm.MGMT / '事务').iterdir() if fm.load(p / 'transaction.json')['phase'] == 'failed'][0]
        self.assertTrue(fm.recover(self.root, failed.relative_to(self.root).as_posix())['recovered'])
        self.assertEqual(before, self.snapshot())
        self.assertEqual(old_ledger, self.ledger())
        self.assertTrue(fm.check(self.root, self.ledger(), self.ledger()['protected_files'])['standalone_verified'])
        with self.assertRaises(ValueError):
            fm.recover(self.root, failed.relative_to(self.root).as_posix())  # 已恢复事务不得重放
        _, manifest = self.prepare(self.stand_spec(rows=changed, nodes=nodes))
        self.assertEqual({'nodes': 2, 'names': 5}, fm.apply(self.root, manifest)['standalone_verified'])

    def test_recover_keeps_first_registration_clean_and_refuses_foreign_standalone_edit(self):
        before = self.snapshot()
        _, manifest = self.prepare(self.stand_spec())
        with patch.object(fm, 'txt', side_effect=OSError('injected')):
            with self.assertRaises(RuntimeError):
                fm.apply(self.root, manifest)
        self.assertTrue(self.live(cp.STANDALONE_NAME).exists())
        failed = [p for p in (self.root / fm.MGMT / '事务').iterdir() if fm.load(p / 'transaction.json')['phase'] == 'failed'][0]
        rel = failed.relative_to(self.root).as_posix()
        self.live(cp.STANDALONE_NAME).write_bytes(b'someone saved it meanwhile')
        with self.assertRaisesRegex(ValueError, '事务之外'):
            fm.recover(self.root, rel)
        self.assertEqual(b'someone saved it meanwhile', self.live(cp.STANDALONE_NAME).read_bytes())
        self.live(cp.STANDALONE_NAME).unlink()
        self.assertTrue(fm.recover(self.root, rel)['recovered'])
        self.assertEqual(before, self.snapshot())

    def cli(self, *args, ok=True):
        run = subprocess.run([sys.executable, '-B', str(Path(fm.__file__)), '--root', str(self.root), *map(str, args)],
                             capture_output=True, text=True, encoding='utf-8',
                             env=dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(ok, run.returncode == 0, run.stderr or run.stdout)
        return json.loads(run.stdout) if ok else run.stderr

    def test_standalone_runs_through_the_normal_command_entries(self):
        def stage(nodes, rows=None):
            spec = self.with_index(self.stand_spec(nodes=nodes, rows=rows))
            manifest = self.ledger(); manifest['compilation_companions_required'] = True
            fm.save(self.base / 'cli-manifest.json', manifest); fm.save(self.base / 'cli-spec.json', spec)
        short = [(self.STAND_NODES[0][0], self.STAND_NODES[0][1], ['立项申请表']), self.STAND_NODES[1]]
        stage(short)
        message = self.cli('prepare-companions', '--manifest', self.base / 'cli-manifest.json', '--spec',
                           self.base / 'cli-spec.json', ok=False)
        self.assertIn('缺少文件名：论证记录', message)
        stage(self.STAND_NODES)
        prepared = self.cli('prepare-companions', '--manifest', self.base / 'cli-manifest.json', '--spec',
                            self.base / 'cli-spec.json')
        self.assertEqual('create', prepared['actions']['standalone'])
        preview = self.cli('preview', '--manifest', self.base / 'cli-manifest.json')
        self.assertIn(cp.standalone_rel(), preview['companions']['write'])
        applied = self.cli('apply', '--manifest', self.base / 'cli-manifest.json')
        self.assertEqual({'nodes': 2, 'names': 4}, applied['standalone_verified'])
        self.assertTrue(self.cli('verify')['standalone_verified'])
        inventory = self.cli('inventory')
        self.assertEqual([], inventory['companions']['drift'])
        mirror = self.base / 'E盘'
        for rel in list(cp.record_files(self.ledger()['compilation_companions'])) + [fm.RECORDS[0]]:
            target = mirror.joinpath(*rel.split('/')); target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((self.root / rel).read_bytes())
        self.assertTrue(self.cli('mirror-check', '--mirror', mirror)['complete'])
        self.live(cp.STANDALONE_NAME).write_bytes(b'hand edited')
        self.assertIn('现物摘要', self.cli('verify', ok=False))

    def test_mirror_check_treats_sync_delay_as_pending_and_unknown_content_as_conflict(self):
        self.register_standalone()
        mirror = self.base / 'E盘'
        def sync():
            ledger = self.ledger()
            for rel in list(cp.record_files(ledger['compilation_companions'])) + [fm.RECORDS[0]]:
                target = mirror.joinpath(*rel.split('/')); target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((self.root / rel).read_bytes())
        first = cp.mirror_check(self.root, mirror, self.ledger())
        self.assertFalse(first['complete']); self.assertEqual(0, first['matched'])
        sync()
        self.assertTrue(cp.mirror_check(self.root, mirror, self.ledger())['complete'])
        changed = dict(self.STAND_ROWS, H3='验收报告〔T002；自编参考〕\n第三方测评报告〔外部出具〕\n整改闭环记录〔内部填报〕')
        nodes = [self.STAND_NODES[0], ('验收', '组织验收', ['验收报告', '第三方测评报告', '整改闭环记录'])]
        _, manifest = self.prepare(self.stand_spec(rows=changed, nodes=nodes)); fm.apply(self.root, manifest)
        lag = cp.mirror_check(self.root, mirror, self.ledger())
        self.assertFalse(lag['complete'])
        self.assertIn(cp.standalone_rel(), [x['path'] for x in lag['pending']])
        self.assertTrue(all('上一版' in x['reason'] for x in lag['pending']))
        sync()
        self.assertEqual((True, 0), (cp.mirror_check(self.root, mirror, self.ledger())['complete'],
                                      len(cp.mirror_check(self.root, mirror, self.ledger())['pending'])))
        mirror.joinpath(*cp.standalone_rel().split('/')).write_bytes(b'conflicting edit on the mirror')
        with self.assertRaisesRegex(ValueError, '既非新版也非上一版'):
            cp.mirror_check(self.root, mirror, self.ledger())

    # ------------------------------------------------------------ 独验返工：恢复、人工列、格式、链接、预览锁

    SEVEN_ROWS = {'A2': '1', 'B2': '编制方案', 'F2': '业务部门', 'H2': STAND_ROWS['H2'],
                  'A3': '2', 'B3': '组织验收', 'F3': '信息化科', 'H3': STAND_ROWS['H3']}
    SEVEN_HEADER = ['序号', '流程名称', '流程开始时间', '完成时间（预计最快完成时间）', '流程进度', '牵头部门',
                    '应备文件（按适用路径选用，详见同目录《信息化项目建设流程表格（材料及依据索引版）》）']

    def seven_spec(self, manual=None, rows=None, nodes=None, extra=None, cell_links=None, header=None):
        """七列现行格式：A序号 B流程名称 C开始 D完成 E进度 F牵头部门 + 应备文件；C/D/E为人工列。"""
        cells = dict(rows or self.SEVEN_ROWS); manual = manual or {}
        spec = self.candidate(rows=cells, manual=manual)
        spec['sheet']['manual_columns'] = {'立项验收流程': ['C', 'D', 'E']}
        folder = Path(spec['sheet']['source']).parent
        out = []
        for i, (order, title, names) in enumerate(nodes or self.STAND_NODES):
            r = i + 2
            out.append((cells[f'A{r}'], cells[f'B{r}'], manual.get(f'C{r}', ''), manual.get(f'D{r}', ''),
                        manual.get(f'E{r}', ''), cells[f'F{r}'], names))
        path = make_standalone(folder / cp.STANDALONE_NAME, out, header=header or self.SEVEN_HEADER, cell_links=cell_links)
        spec['standalone'] = dict(source=str(path), built_from_sheet_sha256=fm.digest(Path(spec['sheet']['source'])),
                                  header_profile='seven-column', sheet='立项验收流程', first_row=2)
        spec['standalone'].update(extra or {})
        return spec

    def tree(self):
        return {p.relative_to(self.root).as_posix(): fm.digest(p) for p in sorted(self.root.rglob('*')) if p.is_file()}

    def failed_transactions(self):
        return [p for p in (self.root / fm.MGMT / '事务').iterdir() if fm.load(p / 'transaction.json')['phase'] == 'failed']

    def late_failure(self, spec):
        """Apply through the real function, failing while the record lists are written (after ledger + current directory)."""
        _, manifest = self.prepare(spec)
        real = fm.txt; seen = []
        def faulty(path, value):
            seen.append(Path(path).name)
            if Path(path).name == '待核实事项.txt':
                raise OSError('injected fault at the issues list')
            return real(path, value)
        with patch.object(fm, 'txt', faulty):
            with self.assertRaisesRegex(RuntimeError, '执行失败'):
                fm.apply(self.root, manifest)
        self.assertIn('当前目录.txt', seen)
        return self.failed_transactions()[-1]

    def test_late_failure_recover_refuses_foreign_ledger_edit_and_moves_nothing(self):
        self.register_standalone()
        baseline = self.snapshot()
        changed = dict(self.STAND_ROWS, H3=self.STAND_ROWS['H3'] + '\n整改闭环记录〔内部填报〕')
        nodes = [self.STAND_NODES[0], ('验收', '组织验收', ['验收报告', '第三方测评报告', '整改闭环记录'])]
        failed = self.late_failure(self.stand_spec(rows=changed, nodes=nodes))
        rel = failed.relative_to(self.root).as_posix()
        late = fm.load(failed / 'transaction.json')
        self.assertEqual(4, len(late['records_after']))
        ledger = self.root / fm.RECORDS[0]
        self.assertNotEqual(baseline[1][fm.RECORDS[0]], fm.digest(ledger))  # 台账与当前目录已写入新值
        ledger.write_bytes(ledger.read_bytes() + '\n{"同期人工记录": "用户追加"}\n'.encode('utf-8'))
        before = self.tree()
        message = self.cli('recover', '--transaction', rel, ok=False)
        self.assertIn('未移动任何对象', message)
        self.assertIn(fm.RECORDS[0], message)
        self.assertEqual(before, self.tree())  # 每个对象的位置与摘要逐件未变（含失败现场）
        # 去掉追加，现值回到事务后值：证明属于本事务，可正常恢复
        ledger.write_bytes(ledger.read_bytes().replace('\n{"同期人工记录": "用户追加"}\n'.encode('utf-8'), b''))
        self.assertEqual(late['records_after'][fm.RECORDS[0]], fm.digest(ledger))
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(baseline, self.snapshot())
        self.assertTrue(self.cli('recover', '--transaction', rel, ok=False))  # 已恢复事务拒绝重放
        _, manifest = self.prepare(self.stand_spec(rows=changed, nodes=nodes))  # 恢复后可重新办理
        self.assertEqual({'nodes': 2, 'names': 5}, fm.apply(self.root, manifest)['standalone_verified'])
        self.assertTrue(self.cli('verify')['standalone_verified'])

    def test_late_failure_with_foreign_note_or_list_and_legacy_transactions_are_conservative(self):
        self.register_standalone()
        baseline = self.snapshot()
        changed = dict(self.STAND_ROWS, H3=self.STAND_ROWS['H3'] + '\n整改闭环记录〔内部填报〕')
        nodes = [self.STAND_NODES[0], ('验收', '组织验收', ['验收报告', '第三方测评报告', '整改闭环记录'])]
        failed = self.late_failure(self.stand_spec(rows=changed, nodes=nodes))
        rel = failed.relative_to(self.root).as_posix()
        listing = self.root / fm.RECORDS[1]; original = listing.read_bytes()
        listing.write_bytes(original + b'manual line\n')
        before = self.tree()
        self.assertIn('未移动任何对象', self.cli('recover', '--transaction', rel, ok=False))
        self.assertEqual(before, self.tree())
        listing.write_bytes(original)
        # 旧事务（无records_after）：现值不是原值也无法证明属于本事务 → 保守拒绝；现场不动
        data = fm.load(failed / 'transaction.json'); after = data.pop('records_after')
        fm.save(failed / 'transaction.json', data)
        before = self.tree()
        message = self.cli('recover', '--transaction', rel, ok=False)
        self.assertIn('旧事务缺少后值证据', message)
        self.assertEqual(before, self.tree())
        # 旧事务但记录仍是原值（中途失败形态）：可恢复
        for r, sha in fm.load(failed / 'transaction.json')['records'].items():
            shutil_copy = (failed / 'before' / r)
            if shutil_copy.exists():
                (self.root / r).write_bytes(shutil_copy.read_bytes())
        note = self.root / fm.load(failed / 'transaction.json')['version_note']
        if note.exists():
            note.unlink()
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(baseline, self.snapshot())

    def test_change_between_preflight_and_move_stops_recovery(self):
        self.register_standalone()
        failed = self.late_failure(self.stand_spec(rows=dict(self.STAND_ROWS, H3=self.STAND_ROWS['H3'] + '\n补充记录〔内部填报〕'),
                                                   nodes=[self.STAND_NODES[0], ('验收', '组织验收', ['验收报告', '第三方测评报告', '补充记录'])]))
        rel = failed.relative_to(self.root).as_posix()
        real = fm.observe; calls = []
        def racing(root, record):
            calls.append(1)
            if len(calls) == 2:
                (root / fm.RECORDS[2]).write_bytes(b'someone wrote this after the preflight')
            return real(root, record)
        before_ledger = fm.digest(self.root / fm.RECORDS[0])
        with patch.object(fm, 'observe', racing):
            with self.assertRaisesRegex(ValueError, '预检之后'):
                fm.recover(self.root, rel)
        self.assertEqual(before_ledger, fm.digest(self.root / fm.RECORDS[0]))
        self.assertEqual(b'someone wrote this after the preflight', (self.root / fm.RECORDS[2]).read_bytes())

    def test_manual_columns_follow_registered_snapshot_not_independent_excel_edits(self):
        spec = self.seven_spec()
        result, manifest = self.prepare(spec)
        self.assertEqual('create', result['actions']['standalone'])
        fm.apply(self.root, manifest)
        registered = self.ledger()['compilation_companions']['standalone']
        self.assertEqual('seven-column', registered['config']['format'])
        self.assertEqual([{'C': '', 'D': '', 'E': ''}] * 2, registered['manual_snapshot'])
        word_before = fm.digest(self.live(cp.STANDALONE_NAME))
        # 用户在Excel独立填写开始、完成日期与进度：简版沿用，核验通过，不被误判结构异常
        filled = {'C2': '2026-12-01', 'D2': '2026-12-20', 'E2': '进行中'}
        live_sheet = self.live(cp.SHEET_NAME)
        live_sheet.write_bytes(Path(self.candidate(rows=self.SEVEN_ROWS, manual=filled)['sheet']['source']).read_bytes())
        checked = fm.check(self.root, self.ledger(), self.ledger()['protected_files'])
        self.assertTrue(checked['sheet_manual_edits'])
        self.assertEqual({'nodes': 2, 'names': 4}, checked['standalone_verified'])
        # 沿用路径提交不要求简版更新；Excel人工值保护仍在：候选丢失人工值被拒
        reuse = self.candidate(rows=self.SEVEN_ROWS, manual=filled)
        reuse['sheet']['manual_columns'] = {'立项验收流程': ['C', 'D', 'E']}
        reuse['word'] = dict(source=None); reuse['templates'] = dict(source_dir=None)
        reuse['sheet']['base_sha256'] = fm.digest(live_sheet)
        self.assertEqual('reuse', self.prepare(reuse)[0]['actions']['standalone'])
        lost = self.candidate(rows=self.SEVEN_ROWS, manual={'C2': '2026-12-01'})
        lost['sheet']['manual_columns'] = {'立项验收流程': ['C', 'D', 'E']}
        lost['word'] = dict(source=None); lost['templates'] = dict(source_dir=None)
        with self.assertRaisesRegex(ValueError, '未保留正式表手工填写'):
            self.prepare(lost)
        # 同批新简版：人工格须与候选Excel同批一致，否则拒绝；一致则登记新快照
        spec = self.seven_spec(manual=filled)
        spec['sheet']['base_sha256'] = fm.digest(live_sheet)
        spec['standalone']['source'] = str(make_standalone(
            Path(spec['standalone']['source']).parent / 'x.docx',
            [('1', '编制方案', '2026-12-01', '', '进行中', '业务部门', self.STAND_NODES[0][2]),
             ('2', '组织验收', '', '', '', '信息化科', self.STAND_NODES[1][2])], header=self.SEVEN_HEADER))
        spec['standalone']['built_from_sheet_sha256'] = fm.digest(Path(spec['sheet']['source']))
        with self.assertRaisesRegex(ValueError, '节点1「编制方案」第4列与流程表D列不一致'.replace('节点1', '1')):
            self.prepare(spec)
        spec = self.seven_spec(manual=filled)
        spec['sheet']['base_sha256'] = fm.digest(live_sheet)
        result, manifest = self.prepare(spec)
        self.assertNotEqual(word_before, fm.digest(Path(spec['standalone']['source'])))
        self.assertEqual('update', result['actions']['standalone'])
        fm.apply(self.root, manifest)
        self.assertEqual('进行中', self.ledger()['compilation_companions']['standalone']['manual_snapshot'][0]['E'])
        # 受管列变化（材料名）而只改人工列映射/删列绕不过：改变取数规则被拒
        wrong = self.seven_spec(manual=filled)
        wrong['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        wrong['standalone']['columns'] = {'A': 0, 'B': 1}
        wrong['standalone'].pop('header_profile'); wrong['standalone']['headers'] = ['序号', '流程名称']
        wrong['standalone']['format_authorization'] = '试图删去人工列'
        wrong['standalone'].update(order_column='A', title_column='B', material_column='H')
        with self.assertRaisesRegex(ValueError, '取数规则'):
            self.prepare(wrong)

    def test_header_contract_known_custom_legacy_and_pseudo_formats(self):
        with self.assertRaisesRegex(ValueError, '须指定header_profile'):
            self.prepare(self.stand_spec(standalone_extra=dict(headers=None, format_authorization=None, columns=None)))
        spec = self.stand_spec(standalone_extra=dict(format_authorization=''))
        with self.assertRaisesRegex(ValueError, 'format_authorization'):
            self.prepare(spec)
        with self.assertRaisesRegex(ValueError, '表头与登记格式不符'):
            self.prepare(self.stand_spec(header=('甲', '乙', '丙', '丁')))  # 伪标题
        with self.assertRaisesRegex(ValueError, '列数不符'):
            self.prepare(self.stand_spec(header=('序号', '流程名称', '流程进度', '多余列', '应备文件')))
        with self.assertRaisesRegex(ValueError, '须以「应备文件」开头'):
            self.prepare(self.stand_spec(header=('序号', '流程名称', '流程进度', '材料')))
        with self.assertRaisesRegex(ValueError, '表头与登记格式不符'):
            self.prepare(self.seven_spec(header=['序号', '流程名称', '流程开始时间', '完成时间', '流程进度', '牵头部门',
                                                '应备文件（按适用路径选用）']))
        with self.assertRaisesRegex(ValueError, '不可改写'):
            self.prepare(self.seven_spec(extra=dict(columns={'A': 0, 'B': 1})))
        with self.assertRaisesRegex(ValueError, '未知的简版格式'):
            self.prepare(self.seven_spec(extra=dict(header_profile='eight-column')))
        _, manifest = self.prepare(self.seven_spec())
        fm.apply(self.root, manifest)
        self.assertEqual({'present': True, 'registered': True}, self.cli('inventory')['companions']['standalone'])
        # 旧登记（无表头契约、无链接绑定）仍可核验，但明确记为未覆盖；改版须明确授权格式
        data = self.ledger()
        config = data['compilation_companions']['standalone']['config']
        for key in ('headers', 'format', 'link_binding', 'material_targets'):
            config.pop(key, None)
        data['compilation_companions']['standalone'].pop('manual_snapshot', None)
        data['compilation_companions']['standalone']['config']['columns'] = {'A': 0, 'B': 1}
        fm.save(self.root / fm.RECORDS[0], data)
        # 旧登记的Word是七列简版；旧契约列映射只核序号与标题，表头不核
        result = cp.verify(self.root, self.ledger())
        self.assertEqual('uncovered-legacy', result['standalone_uncovered']['link_binding'])
        self.assertEqual('legacy-unspecified', result['standalone_uncovered']['format'])
        spec = self.seven_spec(); spec['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        spec['standalone'].pop('header_profile')
        with self.assertRaisesRegex(ValueError, '须指定header_profile'):
            self.prepare(spec)

    def test_link_targets_are_bound_to_known_materials_and_external_credentials(self):
        tpl = '文件模板/T001_立项申请表.docx'
        ok = self.stand_spec(cell_links={(0, '立项申请表'): tpl})
        self.assertEqual('create', self.prepare(ok)[0]['actions']['standalone'])  # 模板编号→已知索引目标
        cases = [
            ('未授权目标.*外部出具', {(1, '第三方测评报告'): tpl}),                  # 第三方测评空来源误绑内部表
            ('未授权目标', {(0, '论证记录'): tpl}),                                  # 只换标签仍指向原内部文件
            ('未授权目标', {(1, '验收报告'): tpl}),                                  # T002材料绑到T001文件
            ('链接文字不是该节点材料文件名', None),
            ('关系片段指向不存在的书签', {(0, '立项申请表'): '#missing-bookmark'}),
        ]
        for message, links in cases:
            if links is None:
                spec = self.stand_spec(cell_links={(0, '立项申请表'): tpl})
                make_standalone(Path(spec['standalone']['source']), [('立项', '编制方案', '', ['立项申请表', '论证记录']),
                                                                   ('验收', '组织验收', '', ['验收报告', '第三方测评报告'])],
                                header=('序号', '流程名称', '流程进度', '应备文件'), files=[], cell_links={(0, '立项申请表'): tpl})
                import xml.etree.ElementTree as ET
                with zipfile.ZipFile(spec['standalone']['source']) as z:
                    parts = {n: z.read(n) for n in z.namelist()}
                parts['word/document.xml'] = parts['word/document.xml'].replace('<w:t>立项申请表</w:t></w:r></w:hyperlink>'.encode(),
                                                                                  '<w:t>别的名称</w:t></w:r></w:hyperlink>'.encode())
                with zipfile.ZipFile(spec['standalone']['source'], 'w') as z:
                    for n, raw in parts.items():
                        z.writestr(n, raw)
                spec['standalone']['built_from_sheet_sha256'] = fm.digest(Path(spec['sheet']['source']))
            else:
                spec = self.stand_spec(cell_links=links)
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                self.prepare(spec)
        # 合法外部凭据：显式绑定https出具凭据后接受；未知或内部目标绑定被拒
        cert = 'https://example.invalid/third-party-report'
        spec = self.stand_spec(cell_links={(1, '第三方测评报告'): cert},
                               standalone_extra=dict(material_targets={'第三方测评报告': [cert]}))
        self.assertEqual('create', self.prepare(spec)[0]['actions']['standalone'])
        with self.assertRaisesRegex(ValueError, '材料绑定目标不是已知索引'):
            self.prepare(self.stand_spec(standalone_extra=dict(material_targets={'第三方测评报告': ['文件模板/T404.docx']})))
        # 旧合约无绑定：不能视为已验
        _, manifest = self.prepare(ok); fm.apply(self.root, manifest)
        data = self.ledger()
        data['compilation_companions']['standalone']['config'].pop('link_binding')
        fm.save(self.root / fm.RECORDS[0], data)
        self.assertEqual(1, cp.verify(self.root, self.ledger())['standalone_uncovered']['unbound_cell_links'])

    def test_full_word_relationship_fragment_must_hit_a_bookmark(self):
        spec = self.candidate(word_files=['#missing-bookmark'])
        with self.assertRaisesRegex(ValueError, '关系片段指向不存在的书签'):
            self.prepare(spec)
        spec = self.candidate(word_files=['#flow_tables'])
        self.assertEqual('create', self.prepare(spec)[0]['actions']['word'])

    def test_external_issued_templates_cannot_be_relabelled_internal_files(self):
        self.register()
        spec = self.candidate(templates={'T001': ('T001_立项申请表.docx', '原附件', 'D1'),
                                         'T002': ('T002_验收报告参考.docx', '外部出具', None)})
        spec['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        spec['templates']['items'][1]['issuer'] = '某第三方测评机构'
        with self.assertRaisesRegex(ValueError, '须在kind_changes写明原因'):
            self.prepare(spec)
        spec['templates']['kind_changes'] = [{'code': 'T002', 'reason': '改由第三方出具'}]
        with self.assertRaisesRegex(ValueError, '只更换类型标签'):
            self.prepare(spec)
        (Path(spec['templates']['source_dir']) / 'T002_验收报告参考.docx').write_bytes(b'issued by the third party')
        self.assertEqual('update', self.prepare(spec)[0]['actions']['templates'])
        new = self.candidate(templates={'T001': ('T001_立项申请表.docx', '原附件', 'D1'),
                                        'T002': ('T002_验收报告参考.docx', '外部出具', None)})
        new['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        new['templates']['items'][1]['issuer'] = '某第三方测评机构'
        new['templates']['kind_changes'] = [{'code': 'T002', 'reason': '改由第三方出具'}]
        (Path(new['templates']['source_dir']) / 'T002_验收报告参考.docx').write_bytes(
            (Path(new['templates']['source_dir']) / 'T001_立项申请表.docx').read_bytes())
        with self.assertRaisesRegex(ValueError, '不得与内部文件字节相同'):
            self.prepare(new)
        stray = self.candidate(); stray['templates']['kind_changes'] = [{'code': 'T001', 'reason': '无变化'}]
        stray['sheet']['base_sha256'] = fm.digest(self.live(cp.SHEET_NAME))
        with self.assertRaisesRegex(ValueError, 'kind_changes仅用于'):
            self.prepare(stray)

    # ---- 第二次定点返工：恢复执行中的并发路径 ----
    def recovery_case(self):
        """已登记简版后，在写历史版本台账前晚期失败：所有配套、台账、目录、待核和说明都处于事务后值。"""
        self.register_standalone()
        baseline = self.snapshot()
        changed = dict(self.STAND_ROWS, H3=self.STAND_ROWS['H3'] + '\n整改闭环记录〔内部填报〕')
        nodes = [self.STAND_NODES[0], ('验收', '组织验收', ['验收报告', '第三方测评报告', '整改闭环记录'])]
        failed = self.late_failure(self.stand_spec(rows=changed, nodes=nodes))
        return baseline, failed, failed.relative_to(self.root).as_posix()

    def faulty_cli(self, hook, rel):
        """真实 recover 命令入口 + 故障注入：hook 为在子进程内执行的补丁代码。"""
        code = ('import sys,os\nsys.path.insert(0,%r)\nimport file_manager as fm, companions as cp\nfrom pathlib import Path\n'
                'root=Path(%r)\n%s\nsys.argv=["fm","--root",str(root),"recover","--transaction",%r]\n'
                'try:\n    fm.main()\nexcept SystemExit: raise\nexcept Exception as e:\n    print(e,file=sys.stderr); sys.exit(1)\n'
                % (str(Path(fm.__file__).parent), str(self.root), hook, rel))
        run = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, encoding='utf-8',
                             env=dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1'))
        return run.returncode, run.stdout, run.stderr

    def state(self, failed):
        return fm.load(failed / 'transaction.json')

    AFTER_FIRST = ('real=fm.take_file\ndef hooked(r,rel,*a):\n    out=real(r,rel,*a)\n    if rel==cp.sheet_rel():\n        %s\n    return out\n'
                   'fm.take_file=hooked')

    def test_recovery_stops_at_standalone_changed_after_first_object_and_can_continue_after_review(self):
        baseline, failed, rel = self.recovery_case()
        standalone = self.live(cp.STANDALONE_NAME)
        keep = standalone.read_bytes()  # 事务后值
        code, out, err = self.faulty_cli(self.AFTER_FIRST % '(root/cp.standalone_rel()).write_bytes(b"saved by someone else after the first object")', rel)
        self.assertNotEqual(0, code)
        self.assertIn('恢复未完成', err); self.assertIn('未写 recovered', err)
        self.assertEqual(b'saved by someone else after the first object', standalone.read_bytes())  # 外来内容仍在原位置
        data = self.state(failed)
        self.assertEqual('failed', data['phase'])
        partial = data['recovery']
        self.assertEqual('partial', partial['status'])
        self.assertIn(cp.sheet_rel(), partial['done'])  # 已办对象
        self.assertNotIn(cp.standalone_rel(), partial['done'])
        self.assertIn(cp.standalone_rel(), partial['pending'])  # 余项
        self.assertEqual(keep_sha := fm.sha_bytes(keep), partial['observed']['companions'][cp.standalone_rel()])  # 断点摘要
        self.assertTrue(list((self.root / partial['evidence']).rglob(cp.SHEET_NAME)))  # 已办对象的证据位置
        # 人工核定前再次恢复：外来改动被点名拒绝，现场不动
        before = self.tree()
        self.assertIn('事务之外', self.cli('recover', '--transaction', rel, ok=False))
        self.assertEqual(before, self.tree())
        # 核定后撤销外来改动回到事务后值，同一事务可安全继续并完成
        standalone.write_bytes(keep)
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(baseline, self.snapshot())
        data = self.state(failed)
        self.assertEqual('recovered', data['phase']); self.assertNotIn('recovery', data)
        self.assertTrue(self.cli('recover', '--transaction', rel, ok=False))  # 已恢复事务拒绝重放
        self.assertTrue(self.cli('verify')['standalone_verified'])

    def test_recovery_stops_when_a_later_object_disappears(self):
        baseline, failed, rel = self.recovery_case()
        code, _, err = self.faulty_cli(self.AFTER_FIRST % '(root/cp.standalone_rel()).unlink()', rel)
        self.assertNotEqual(0, code)
        self.assertIn('消失', err)
        self.assertEqual(('failed', 'partial'), (self.state(failed)['phase'], self.state(failed)['recovery']['status']))
        self.assertFalse(self.live(cp.STANDALONE_NAME).exists())
        self.assertIn(cp.standalone_rel(), self.state(failed)['recovery']['pending'])

    def test_recovery_stops_at_later_record_objects_and_keeps_the_foreign_value(self):
        # 目录、待核实事项在前一项恢复后被外人改写：停在原位，前面的已办，永不写 recovered
        cases = ((fm.RECORDS[0], fm.RECORDS[1], '恢复后验证失败'), (fm.RECORDS[0], fm.RECORDS[2], '恢复后验证失败'),
                 (cp.sheet_rel(), fm.RECORDS[0], '与观察值不符'))
        for index, (first, victim, message) in enumerate(cases):
            with self.subTest(victim=victim):
                if index:
                    self.tearDown(); self.setUp()
                baseline, failed, rel = self.recovery_case()
                hook = ('real=fm.take_file\ndef hooked(r,rel,*a):\n    out=real(r,rel,*a)\n    if rel==%r:\n'
                        '        (r/%r).write_bytes(b"manual edit in the middle")\n    return out\nfm.take_file=hooked' % (first, victim))
                code, _, err = self.faulty_cli(hook, rel)
                self.assertNotEqual(0, code)
                self.assertRegex(err, message)
                self.assertEqual(b'manual edit in the middle', (self.root / victim).read_bytes())
                data = self.state(failed)
                self.assertEqual(('failed', 'partial'), (data['phase'], data['recovery']['status']))
                self.assertIn(cp.sheet_rel(), data['recovery']['done'])

    def test_last_moment_change_goes_back_in_place_and_concurrent_new_file_keeps_both(self):
        _, failed, rel = self.recovery_case()
        standalone = self.live(cp.STANDALONE_NAME)
        # 校验之后、移动之前：对象被改写。移走的实际字节与观察值不符 → 驻回原处，不覆盖
        hook = ('real=os.rename\ndef hooked(a,b,*x):\n    if str(a).replace(chr(92),"/").endswith(cp.standalone_rel()):\n'
                '        Path(a).write_bytes(b"changed at the last moment")\n    return real(a,b,*x)\nos.rename=hooked')
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertIn('已原样驻回原位置', err)
        self.assertEqual(b'changed at the last moment', standalone.read_bytes())
        partial = self.state(failed)['recovery']
        self.assertFalse(any(self.root.joinpath(partial['evidence']).rglob(cp.STANDALONE_NAME)))
        self.assertNotEqual('recovered', self.state(failed)['phase'])

    def test_last_moment_change_with_a_concurrent_new_file_keeps_both_copies(self):
        _, failed, rel = self.recovery_case()
        standalone = self.live(cp.STANDALONE_NAME)
        hook = ('real=os.rename\ndef hooked(a,b,*x):\n    hit=str(a).replace(chr(92),"/").endswith(cp.standalone_rel())\n'
                '    if hit:\n        Path(a).write_bytes(b"changed at the last moment")\n    result=real(a,b,*x)\n'
                '    if hit:\n        Path(a).write_bytes(b"a new file in the gap")\n    return result\nos.rename=hooked')
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertIn('两份均保留', err)
        self.assertEqual(b'a new file in the gap', standalone.read_bytes())
        partial = self.state(failed)['recovery']
        held = list(self.root.joinpath(partial['evidence']).rglob(cp.STANDALONE_NAME))
        self.assertEqual([b'changed at the last moment'], [p.read_bytes() for p in held])

    def test_write_back_does_not_overwrite_an_object_created_in_the_gap(self):
        _, failed, rel = self.recovery_case()
        standalone = self.live(cp.STANDALONE_NAME)
        hook = ('real=fm.take_file\ndef hooked(r,rel,*a):\n    out=real(r,rel,*a)\n    if rel==cp.standalone_rel():\n'
                '        (r/rel).write_bytes(b"created in the gap")\n    return out\nfm.take_file=hooked')
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertIn('拒绝覆盖', err)
        self.assertEqual(b'created in the gap', standalone.read_bytes())
        partial = self.state(failed)['recovery']
        self.assertTrue(list(self.root.joinpath(partial['evidence']).rglob(cp.STANDALONE_NAME)))  # 取走的事务后值留存可追
        self.assertIn(cp.standalone_rel(), partial['taken'])

    def test_managed_directory_changed_in_the_gap_goes_back_without_overwriting(self):
        manifest = self.ledger(); manifest['documents'].append(self.document('D3', '新增办法', '2026-03-01'))
        with patch.object(fm, 'txt', side_effect=OSError('injected')):
            with self.assertRaises(RuntimeError):
                fm.apply(self.root, manifest)
        failed = self.failed_transactions()[-1]; rel = failed.relative_to(self.root).as_posix()
        self.assertNotEqual(fm.load(failed / 'transaction.json')['before'], fm.scan(self.root, fm.MANAGED))  # 经管目录已换新
        prefix = fm.MANAGED[0]
        hook = ('real=os.rename\ndef hooked(a,b,*x):\n    if str(a).replace(chr(92),"/").endswith(%r):\n'
                '        (Path(a)/"途中新增.txt").write_bytes(b"new in managed dir")\n    return real(a,b,*x)\nos.rename=hooked' % prefix)
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertIn('经管目录形态或内容与观察值不符', err); self.assertIn('已原样驻回原位置', err)
        self.assertEqual(b'new in managed dir', (self.root / prefix / '途中新增.txt').read_bytes())
        self.assertEqual('failed', self.state(failed)['phase'])
        # 管理员核定后撤销外来文件，同一事务继续并完成
        (self.root / prefix / '途中新增.txt').unlink()
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertIn('protected_files', self.ledger())

    # ---- 第三次定点修订：受管目录写回逐件独占创建 ----
    def tree_failure(self):
        """正常 apply 新增一份受管文书后晚期故障：经管目录内容已不同于上版。"""
        before_tree = fm.scan(self.root, fm.MANAGED)
        manifest = self.ledger(); manifest['documents'].append(self.document('D3', '新增办法', '2026-03-01'))
        with patch.object(fm, 'txt', side_effect=OSError('injected')):
            with self.assertRaises(RuntimeError):
                fm.apply(self.root, manifest)
        failed = self.failed_transactions()[-1]
        self.assertNotEqual(before_tree, fm.scan(self.root, fm.MANAGED))
        return before_tree, failed, failed.relative_to(self.root).as_posix()

    LINK_GAP = ('real=os.link\ndef hooked(a,b,*x):\n    if str(b).replace(chr(92),"/").endswith(%r):\n'
                '        Path(b).write_bytes(%r)\n    return real(a,b,*x)\nos.link=hooked')

    def test_tree_write_back_gap_keeps_the_concurrent_file_and_the_snapshot(self):
        before_tree, failed, rel = self.tree_failure()
        paths = sorted(before_tree)
        for index, victim in enumerate((paths[0], paths[-1])):  # 首件与目录中后续文件的碰撞
            with self.subTest(victim=victim):
                if index:
                    self.tearDown(); self.setUp()
                    before_tree, failed, rel = self.tree_failure()
                    paths = sorted(before_tree)
                snapshot_sha = fm.digest(failed / 'before' / victim)
                other = [p for p in paths if p != victim]
                code, _, err = self.faulty_cli(self.LINK_GAP % (victim, b'concurrent same-name original'), rel)
                self.assertNotEqual(0, code)
                self.assertIn('拒绝覆盖', err); self.assertIn(victim, err)
                self.assertEqual(b'concurrent same-name original', (self.root / victim).read_bytes())  # 同期字节仍在原位
                data = self.state(failed)
                self.assertEqual('failed', data['phase'])
                tree = data['recovery']['tree']
                self.assertNotIn(victim, tree['written'])
                self.assertIn(victim, tree['pending'])
                self.assertEqual(sorted(paths), sorted(tree['written'] + tree['pending']))  # 已办与余项合起来恰为全部条目
                self.assertEqual(snapshot_sha, fm.digest(failed / 'before' / victim))  # 上版快照未动
                for done in tree['written']:  # 相邻已办条目是快照原字节
                    self.assertEqual(fm.digest(failed / 'before' / done), fm.digest(self.root / done))
                held = list((self.root / data['recovery']['evidence']).rglob('*'))
                self.assertTrue(any(h.is_file() for h in held))  # 被移走的事务后值目录副本仍在
                # 未人工核定前再次恢复被拒（外来内容不被认领为本事务）；核定撤销后可续办
                before = self.tree()
                self.assertIn('事务之外', self.cli('recover', '--transaction', rel, ok=False))
                self.assertEqual(before, self.tree())
                (self.root / victim).unlink()
                self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
                self.assertEqual(before_tree, fm.scan(self.root, fm.MANAGED))
                self.assertTrue(self.cli('recover', '--transaction', rel, ok=False))  # 已完成不能重放

    def test_tree_write_back_gap_before_the_existence_check_and_shape_changes(self):
        before_tree, failed, rel = self.tree_failure()
        victim = sorted(before_tree)[0]
        # 存在性检查前同期创建同名对象；对象是目录时同样拒绝覆盖
        hook = ('real=fm.put_file\ndef hooked(r,rel,*a):\n    if rel==%r:\n        (r/rel).mkdir()\n        (r/rel/"x.txt").write_bytes(b"dir in the gap")\n'
                '    return real(r,rel,*a)\nfm.put_file=hooked' % victim)
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code); self.assertIn('拒绝覆盖', err)
        self.assertEqual(b'dir in the gap', (self.root / victim / 'x.txt').read_bytes())
        self.assertEqual('failed', self.state(failed)['phase'])
        self.assertIn(victim, self.state(failed)['recovery']['tree']['pending'])

    def test_file_replaced_by_a_directory_before_being_moved_goes_back_whole(self):
        _, failed, rel = self.recovery_case()
        standalone = self.live(cp.STANDALONE_NAME)
        hook = ('real=os.rename\nseen=[]\ndef hooked(a,b,*x):\n    if not seen and str(a).replace(chr(92),"/").endswith(cp.standalone_rel()):\n'
                '        seen.append(1); Path(a).unlink(); Path(a).mkdir(); (Path(a)/"inner.txt").write_bytes(b"directory made in the gap")\n'
                '    return real(a,b,*x)\nos.rename=hooked')
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertIn('已原样驻回原位置', err)
        self.assertEqual(b'directory made in the gap', (standalone / 'inner.txt').read_bytes())
        self.assertEqual('failed', self.state(failed)['phase'])

    def test_ordinary_tree_recovery_without_conflict_still_completes_through_the_cli(self):
        before_tree, failed, rel = self.tree_failure()
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(before_tree, fm.scan(self.root, fm.MANAGED))
        data = self.state(failed)
        self.assertEqual('recovered', data['phase']); self.assertNotIn('recovery', data)
        self.assertTrue(self.cli('recover', '--transaction', rel, ok=False))

    # ---- 第四次定点修订：受管目录本身被不明对象占位 ----
    PREFIX_FILE = ('real=fm.restore_tree\ndef hooked(*a,**k):\n    p=root/fm.MANAGED[0]\n    p.write_bytes(b"unknown plain file at the managed directory")\n'
                   '    return real(*a,**k)\nfm.restore_tree=hooked')

    def prefix_case(self):
        before_tree, failed, rel = self.tree_failure()
        code, _, err = self.faulty_cli(self.PREFIX_FILE, rel)
        self.assertNotEqual(0, code)
        place = self.root / fm.MANAGED[0]
        self.assertEqual(b'unknown plain file at the managed directory', place.read_bytes())
        return before_tree, failed, rel, place

    def test_unknown_file_at_the_managed_directory_stays_put_across_unreviewed_retries(self):
        before_tree, failed, rel, place = self.prefix_case()
        first = self.state(failed)
        self.assertEqual(('failed', 'partial'), (first['phase'], first['recovery']['status']))
        evidence = self.root / first['recovery']['evidence']
        snapshot = {p.relative_to(failed / 'before').as_posix(): fm.digest(p) for p in (failed / 'before').rglob('*') if p.is_file()}
        held = {p.relative_to(evidence).as_posix(): fm.digest(p) for p in evidence.rglob('*') if p.is_file()}
        for attempt in range(2):  # 未经核定的重复重试：均拒绝，未知文件始终在原路径且内容不变
            before = self.tree()
            message = self.cli('recover', '--transaction', rel, ok=False)
            self.assertIn('未移动任何对象', message); self.assertIn(fm.MANAGED[0], message)
            self.assertEqual(before, self.tree())
            self.assertEqual(b'unknown plain file at the managed directory', place.read_bytes())
            self.assertTrue(place.is_file() and not place.is_symlink())
            data = self.state(failed)
            self.assertEqual(('failed', 'partial'), (data['phase'], data['recovery']['status']))
            self.assertEqual(first['recovery'], data['recovery'])  # 可信断点不被改写
        self.assertEqual(held, {p.relative_to(evidence).as_posix(): fm.digest(p) for p in evidence.rglob('*') if p.is_file()})
        self.assertEqual(snapshot, {p.relative_to(failed / 'before').as_posix(): fm.digest(p) for p in (failed / 'before').rglob('*') if p.is_file()})
        # 人工核定：把未知文件移存到事务外，再续办 → recovered，verify 与重放拒绝
        saved = self.base / '人工核定移存.bin'
        shutil.move(str(place), str(saved))
        self.assertEqual(b'unknown plain file at the managed directory', saved.read_bytes())
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(before_tree, fm.scan(self.root, fm.MANAGED))
        self.assertTrue(place.is_dir())
        self.assertTrue(self.cli('verify')['verified'])
        self.assertTrue(self.cli('recover', '--transaction', rel, ok=False))

    def test_managed_directory_shapes_missing_empty_dir_and_links(self):
        # 真实空目录与合法缺失都是合法形态：不当作未知对象
        self.assertEqual('dir', fm.shape(self.root / fm.MANAGED[0]))
        empty = self.base / 'empty-dir'; empty.mkdir()
        self.assertEqual('dir', fm.shape(empty)); self.assertEqual('missing', fm.shape(self.base / 'nothing'))
        plain = self.base / 'plain.txt'; plain.write_bytes(b'x')
        self.assertEqual('file', fm.shape(plain))
        before_tree, failed, rel = self.tree_failure()
        gone = self.root / fm.MANAGED[-1]  # 事务进行中某个经管目录缺失（合法缺失）：恢复仍可完成
        if gone.exists() and not any(gone.rglob('*')):
            gone.rmdir()
            self.assertEqual('missing', fm.shape(gone))
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(before_tree, fm.scan(self.root, fm.MANAGED))
        for prefix in fm.MANAGED:
            self.assertEqual('dir', fm.shape(self.root / prefix))

    def test_link_or_junction_at_the_managed_directory_is_refused_without_following_it(self):
        before_tree, failed, rel = self.tree_failure()
        target = self.base / '链接目标'; target.mkdir(); (target / 'secret.txt').write_bytes(b'outside')
        place = self.root / fm.MANAGED[0]
        shutil.rmtree(place)  # 合成：把受管目录位置换成链接/联接（不是后值也不是前值，属不明对象）
        made = None
        try:
            os.symlink(target, place, target_is_directory=True); made = 'symlink'
        except (OSError, NotImplementedError):
            if os.name == 'nt':
                run = subprocess.run(['cmd', '/c', 'mklink', '/J', str(place), str(target)], capture_output=True)
                made = 'junction' if run.returncode == 0 else None
        if not made:
            self.skipTest('本机无法构造链接或联接')
        self.assertEqual('link', fm.shape(place))
        before = self.tree_no_follow()
        message = self.cli('recover', '--transaction', rel, ok=False)
        self.assertRegex(message, '未移动任何对象|路径越界|拒绝重解析点|链接')
        self.assertEqual('link', fm.shape(place))
        self.assertEqual(b'outside', (target / 'secret.txt').read_bytes())
        self.assertEqual(before, self.tree_no_follow())
        self.assertEqual('failed', self.state(failed)['phase'])

    def tree_no_follow(self):
        found = {}
        for d, dirs, files in os.walk(self.root, followlinks=False):
            for n in files + dirs:
                p = Path(d) / n
                found[p.relative_to(self.root).as_posix()] = fm.digest(p) if fm.shape(p) == 'file' else fm.shape(p)
        return found

    # ---- 第五次定点修订：先判形态再下钻，不枚举联接目标 ----
    PROBE = ('import builtins\nlog=open(%(log)r,"a",encoding="utf-8")\ntarget=os.path.normcase(os.path.abspath(%(target)r))\n'
             'def hit(p,name):\n    try:\n        q=os.path.normcase(os.path.abspath(os.fspath(p)))\n    except Exception:\n        return False\n'
             '    if name=="stat" and q==target:\n        return False  # 链接路径自身的元数据（路径解析），不是枚举或读取目标内容\n'
             '    return q==target or q.startswith(target+os.sep)\n'
             'def wrap(name,mod):\n    real=getattr(mod,name)\n    def w(p=".",*a,**k):\n        if isinstance(p,(str,bytes,os.PathLike)) and hit(p,name):\n'
             '            log.write(name+" "+str(p)+"\\n"); log.flush()\n        return real(p,*a,**k)\n    setattr(mod,name,w)\n'
             'for n in ("scandir","listdir","stat"):\n    wrap(n,os)\n'
             'wrap("open",builtins)\nwrap("open",os)\n')

    def make_link(self, place, target):
        try:
            os.symlink(target, place, target_is_directory=True)
            return 'symlink'
        except (OSError, NotImplementedError):
            pass
        if os.name == 'nt':
            run = subprocess.run(['cmd', '/c', 'mklink', '/J', str(place), str(target)], capture_output=True)
            if run.returncode == 0:
                return 'junction'
        return None

    def test_links_at_any_depth_are_refused_before_the_target_is_listed_or_read(self):
        cases = (('受管目录本身', ()), ('受管目录内第1层', ('a', 'link')), ('受管目录内第3层', ('a', 'b', 'c', 'link')))
        for label, parts in cases:
            for where in ('业务根内受管树外', '业务根外'):
                with self.subTest(label=label, target=where):
                    self.tearDown(); self.setUp()
                    before_tree, failed, rel = self.tree_failure()
                    target = (self.root / '链接目标') if where == '业务根内受管树外' else (self.base / '外部目标')
                    target.mkdir(); (target / 'sentinel.txt').write_bytes(b'synthetic target file')
                    (target / 'deep').mkdir(); (target / 'deep' / 'inner.txt').write_bytes(b'deeper synthetic file')
                    prefix = self.root / fm.MANAGED[0]
                    if parts:
                        container = prefix.joinpath(*parts[:-1]); container.mkdir(parents=True, exist_ok=True)
                        place = container / parts[-1]
                    else:
                        shutil.rmtree(prefix); place = prefix
                    kind = self.make_link(place, target)
                    if not kind:
                        self.skipTest('本机无法构造链接或联接')
                    log = self.base / 'probe.log'
                    hook = self.PROBE % {'log': str(log), 'target': str(target)}
                    snapshot = self.tree_no_follow()
                    txn = (failed / 'transaction.json').read_bytes()
                    evidence = sorted(p.name for p in failed.iterdir())
                    code, _, err = self.faulty_cli(hook, rel)
                    self.assertNotEqual(0, code)
                    self.assertRegex(err, '未移动任何对象|拒绝重解析点|路径越界')
                    self.assertEqual('', log.read_text(encoding='utf-8') if log.exists() else '')  # 零次枚举、零次读取目标
                    self.assertEqual(snapshot, self.tree_no_follow())  # 两边字节与形态均不变
                    self.assertEqual(b'synthetic target file', (target / 'sentinel.txt').read_bytes())
                    self.assertEqual(txn, (failed / 'transaction.json').read_bytes())  # 事务与断点不变
                    self.assertEqual(evidence, sorted(p.name for p in failed.iterdir()))  # 未生成证据目录
                    self.assertEqual('failed', self.state(failed)['phase'])
                    if parts and '未移动任何对象' in err:
                        self.assertIn('link', err)  # 报出可定位的受管位置

    def test_normal_multilevel_empty_and_missing_directories_still_recover(self):
        deep = self.root / fm.MANAGED[0] / '甲' / '乙' / '丙'
        deep.mkdir(parents=True)  # 多层空目录（只含目录，不新增文件，不改变台账）
        before_tree, failed, rel = self.tree_failure()
        self.assertGreater(len([p for p in before_tree if '/' in p]), 2)  # 原有多层文件目录
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(before_tree, fm.scan(self.root, fm.MANAGED, True))
        self.assertEqual('dir', fm.shape(deep))  # 多层真实空目录保留
        self.assertEqual(sorted(before_tree), sorted(fm.scan(self.root, fm.MANAGED)))  # 严格与普通扫描同序同键

    # ---- 第六次定点修订：事务备份读取入口逐级判形态 ----
    def move_out_and_link(self, place, label):
        """合成：把 place 原内容移存到事务外的目录，原位置换成指向它的联接/链接（内容字节原样保留）。"""
        outside = self.base / label
        shutil.move(str(place), str(outside))
        kind = self.make_link(place, outside)
        if not kind:
            shutil.move(str(outside), str(place))
            self.skipTest('本机无法构造链接或联接')
        return outside

    def reject_case(self, failed, rel, outside, expect):
        log = self.base / ('probe-%s.log' % outside.name)
        hook = self.PROBE % {'log': str(log), 'target': str(outside)}
        snapshot = self.tree_no_follow()
        txn = (failed / 'transaction.json').read_bytes()
        listing = sorted(p.name for p in failed.iterdir())
        outside_before = {p.relative_to(outside).as_posix(): fm.digest(p) for p in outside.rglob('*') if p.is_file()}
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertRegex(err, expect)
        self.assertEqual('', log.read_text(encoding='utf-8') if log.exists() else '')  # 未枚举、未打开、未摘要目标
        self.assertEqual(snapshot, self.tree_no_follow())  # 实时现场与事务快照形态、字节均不变（无写回）
        self.assertEqual(txn, (failed / 'transaction.json').read_bytes())  # 原断点不变
        self.assertEqual(listing, sorted(p.name for p in failed.iterdir()))  # 无新证据目录
        self.assertEqual(outside_before, {p.relative_to(outside).as_posix(): fm.digest(p) for p in outside.rglob('*') if p.is_file()})
        self.assertEqual('failed', self.state(failed)['phase'])

    def test_old_template_snapshot_directory_and_files_are_judged_before_they_are_read(self):
        live = fm.LIVE
        for label in ('旧模板目录为联接', '旧模板文件为目录', '旧模板文件为链接', '模板目录的父目录为联接', '旧台账记录备份为联接目录'):
            with self.subTest(label):
                self.tearDown(); self.setUp()
                baseline, failed, rel = self.recovery_case()
                before = failed / 'before'
                templates = before / live / cp.TEMPLATE_DIR
                self.assertTrue(templates.is_dir())
                if label == '旧模板目录为联接':
                    outside = self.move_out_and_link(templates, 'ext-templates'); expect = '形态不符'
                elif label == '旧模板文件为目录':
                    victim = sorted(templates.iterdir())[0]
                    data = victim.read_bytes(); victim.unlink(); victim.mkdir(); (victim / 'x.bin').write_bytes(data)
                    outside = victim; expect = '形态不符'
                    self.reject_case(failed, rel, outside, expect)
                    continue
                elif label == '旧模板文件为链接':
                    victim = sorted(templates.iterdir())[0]
                    ext = self.base / 'ext-file.bin'; shutil.move(str(victim), str(ext))
                    try:
                        os.symlink(ext, victim)
                    except (OSError, NotImplementedError):
                        shutil.move(str(ext), str(victim)); self.skipTest('本机无法构造文件符号链接')
                    log = self.base / 'probe-file.log'
                    hook = self.PROBE % {'log': str(log), 'target': str(ext)}
                    txn = (failed / 'transaction.json').read_bytes()
                    code, _, err = self.faulty_cli(hook, rel)
                    self.assertNotEqual(0, code); self.assertIn('形态不符', err)
                    self.assertEqual('', log.read_text(encoding='utf-8') if log.exists() else '')
                    self.assertEqual(txn, (failed / 'transaction.json').read_bytes())
                    continue
                elif label == '模板目录的父目录为联接':
                    parent = before / live
                    outside = self.move_out_and_link(parent, 'ext-live'); expect = '形态不符|拒绝重解析点|路径越界'
                else:  # 台账记录备份位置：事务 before 下的归档管理目录为联接
                    outside = self.move_out_and_link(before / fm.MGMT, 'ext-mgmt'); expect = '形态不符|拒绝重解析点|路径越界|备份损坏'
                self.reject_case(failed, rel, outside, expect)

    def test_pdf_backup_entry_judges_every_level_before_reading(self):
        baseline, failed, rel = self.recovery_case()
        pdf_rel = fm.LIVE + '/汇编PDF/汇编.pdf'
        outside = self.base / 'ext-pdf'; outside.mkdir()
        (outside / '汇编.pdf').write_bytes(b'%PDF synthetic backup bytes')
        data = fm.load(failed / 'transaction.json')
        data['book_before'] = {pdf_rel: fm.sha_bytes(b'%PDF synthetic backup bytes')}
        fm.save(failed / 'transaction.json', data)
        holder = failed / 'before' / fm.LIVE
        if not self.make_link(holder / '汇编PDF', outside):
            self.skipTest('本机无法构造链接或联接')
        self.reject_case(failed, rel, outside, '形态不符')

    def test_ordinary_old_template_and_pdf_style_backups_still_restore(self):
        # 对照：普通旧模板快照目录与文件、普通无冲突恢复正常完成，重放被拒
        baseline, failed, rel = self.recovery_case()
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(baseline, self.snapshot())
        self.assertTrue(self.cli('recover', '--transaction', rel, ok=False))
        self.assertTrue(self.cli('verify')['standalone_verified'])

    def test_write_back_source_swapped_after_the_check_is_not_written(self):
        # 备份文件在写回前的形态重核之后、复制之前被换成内容不同的文件：摘要对不上，不写回，保持 failed 并留断点
        baseline, failed, rel = self.recovery_case()
        key = cp.standalone_rel()  # 事务里发生变化的配套成果，写回时才会再次读取其备份
        victim = failed / 'before' / key
        hook = ('real=fm.check_backup_path\ncalls=[]\ndef hooked(base,path,kind="file"):\n    out=real(base,path,kind)\n'
                '    if str(path).replace(chr(92),"/").endswith(%r):\n        calls.append(1)\n'
                '        if len(calls)==2:\n            Path(path).write_bytes(b"swapped after the shape check")\n    return out\nfm.check_backup_path=hooked' % key)
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertIn('与登记摘要不符', err)
        live = self.root / key
        self.assertFalse(live.exists())  # 未把被换掉的字节写回
        data = self.state(failed)
        self.assertEqual(('failed', 'partial'), (data['phase'], data['recovery']['status']))
        self.assertIn(key, data['recovery']['pending'])
        self.assertEqual(b'swapped after the shape check', victim.read_bytes())  # 被换的备份字节原样保留，供核定

    # ---- 第七次定点修订：写回前核对预期摘要与来源对象身份 ----
    SWAP = ('import shutil, subprocess\nreal=fm.check_backup_path\ncalls=[]\n'
            'def link(place,target):\n    try:\n        os.symlink(target,place,target_is_directory=True)\n    except (OSError,NotImplementedError):\n'
            '        subprocess.run(["cmd","/c","mklink","/J",str(place),str(target)],capture_output=True,check=True)\n'
            'def hooked(base,path,kind="file"):\n    out=real(base,path,kind)\n    norm=str(path).replace(chr(92),"/")\n'
            '    if %(match)s:\n        calls.append(1)\n        if len(calls)==%(nth)d:\n            parent=Path(%(parent)s)\n'
            '            copy=Path(str(parent)+".同字节副本"); shutil.copytree(parent,copy); parent.rename(Path(str(parent)+".原位保留"))\n'
            '            link(parent,copy)\n    return out\nfm.check_backup_path=hooked')

    def test_managed_snapshot_file_changed_before_publish_never_reaches_the_live_path(self):
        before_tree, failed, rel = self.tree_failure()
        victim = sorted(before_tree)[0]
        source = failed / 'before' / victim
        hook = ('real=fm.check_backup_path\ndef hooked(base,path,kind="file"):\n    out=real(base,path,kind)\n'
                '    if str(path).replace(chr(92),"/").endswith(%r):\n        Path(path).write_bytes(b"changed after the pre-check")\n    return out\n'
                'fm.check_backup_path=hooked' % victim)
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertIn('与登记摘要不符', err); self.assertIn(victim, err)
        self.assertFalse((self.root / victim).exists())  # 错误字节没有出现在实时路径
        data = self.state(failed)
        self.assertEqual(('failed', 'partial'), (data['phase'], data['recovery']['status']))
        self.assertIn(victim, data['recovery']['tree']['pending'])  # 断点准确
        self.assertNotIn(victim, data['recovery']['tree']['written'])
        self.assertEqual(b'changed after the pre-check', source.read_bytes())  # 被改的快照字节原样保留供核定
        self.assertTrue(list((self.root / data['recovery']['evidence']).rglob('*')))  # 已移出证据保留

    def test_source_replaced_by_a_same_bytes_copy_is_rejected_by_identity(self):
        # 备份来源的父目录被换成指向“字节完全相同的副本”的联接：摘要相同，但打开的不是预检确认的那个对象
        for label, key in (('经管快照文件', None), ('旧配套成果（简版Word）', cp.standalone_rel())):
            with self.subTest(label):
                self.tearDown(); self.setUp()
                if key is None:
                    before_tree, failed, rel = self.tree_failure()
                    victim = sorted(before_tree)[0]
                else:
                    baseline, failed, rel = self.recovery_case()
                    victim = key
                parent_path = failed / 'before' / Path(victim).parent
                hook = self.SWAP % {'match': 'norm.endswith(%r)' % victim, 'nth': 1 if key is None else 2, 'parent': '%r' % str(parent_path)}
                code, _, err = self.faulty_cli(hook, rel)
                if 'mklink' in err or 'CalledProcess' in err:
                    self.skipTest('本机无法构造链接或联接')
                self.assertNotEqual(0, code, err)
                self.assertIn('身份不一致', err)
                self.assertFalse((self.root / victim).exists())  # 未成位
                data = self.state(failed)
                self.assertEqual(('failed', 'partial'), (data['phase'], data['recovery']['status']))
                self.assertIn(victim, data['recovery']['tree']['pending'] if key is None else data['recovery']['pending'])
                # 核定：撤销联接并还原原位保留的目录后，同一事务续办完成，重放拒绝
                if fm.shape(parent_path) == 'link':
                    try:
                        os.rmdir(parent_path)
                    except OSError:
                        os.unlink(parent_path)
                Path(str(parent_path) + '.原位保留').rename(parent_path)
                shutil.rmtree(str(parent_path) + '.同字节副本')
                self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
                self.assertEqual('recovered', self.state(failed)['phase'])
                self.assertTrue(self.cli('recover', '--transaction', rel, ok=False))

    def test_identity_cannot_be_proven_without_a_file_id_and_conservative_failure_is_reported(self):
        plain = self.base / 'identity.bin'; plain.write_bytes(b'x')
        real = os.fstat
        class Info:
            st_mode = os.stat(plain).st_mode; st_ino = 0; st_dev = 1
        with patch.object(os, 'fstat', lambda h: Info):
            with self.assertRaisesRegex(ValueError, '不能提供文件标识|无法证明'):
                fm.bind_source(plain, fm.digest(plain))
        self.assertEqual(2, len(fm.bind_source(plain, fm.digest(plain))))

    def test_precheck_digest_and_identity_come_from_the_same_opened_object(self):
        plain = self.base / 'bound.bin'; plain.write_bytes(b'bound bytes')
        seen = []
        real_open, real_fstat = fm.open_source, os.fstat
        def spy(path):
            handle, identity = real_open(path); seen.append((handle, identity)); return handle, identity
        with patch.object(fm, 'open_source', spy):
            identity = fm.bind_source(plain, fm.digest(plain))
        self.assertEqual(1, len(seen)); self.assertEqual(identity, seen[0][1])  # 一次打开，摘要与身份同源
        # 路径在“打开”与“按路径看形态”之间被换成另一个对象：拒绝，不采信
        real_lstat = os.lstat
        class Other:
            def __init__(self, info): self.__dict__.update(st_mode=info.st_mode, st_dev=info.st_dev, st_ino=info.st_ino + 1)
        with patch.object(os, 'lstat', lambda p, *a, **k: Other(real_lstat(p, *a, **k)) if str(p) == str(plain) else real_lstat(p, *a, **k)):
            with self.assertRaisesRegex(ValueError, '被换成了另一个对象'):
                fm.bind_source(plain, fm.digest(plain))
        with self.assertRaisesRegex(ValueError, '与登记摘要不符'):
            fm.bind_source(plain, '0' * 64)

    def test_preflight_swap_between_digest_and_capture_is_rejected_at_write_back(self):
        # 旧反例：预检读完原文件后、采集身份前换入同字节新文件。现在摘要与身份同取自一个句柄，换入者身份不符
        baseline, failed, rel = self.recovery_case()
        victim = cp.standalone_rel()
        source = failed / 'before' / victim
        hook = ('real=fm.bind_source\nseen=[]\ndef hooked(path,expected):\n    out=real(path,expected)\n'
                '    if not seen and str(path).replace(chr(92),"/").endswith(%r):\n        seen.append(1)\n'
                '        data=Path(path).read_bytes(); old=Path(str(path)+".原件")\n        Path(path).rename(old); Path(path).write_bytes(data)\n'
                '    return out\nfm.bind_source=hooked' % victim)
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code, err)
        self.assertIn('身份不一致', err)
        self.assertFalse((self.root / victim).exists())
        self.assertEqual('failed', self.state(failed)['phase'])
        self.assertTrue(Path(str(source) + '.原件').exists())

    STAGE_PROBE = ('import os as _os, json as _json\nreal=_os.link\nrep=[]\n'
                   'def probe(path):\n    out={}\n'
                   '    for name,act in (("写入",lambda: open(path,"r+b").write(b"X")),("追加",lambda: open(path,"ab").write(b"X")),'
                   '("删除",lambda: _os.remove(path)),("改名",lambda: _os.rename(path,str(path)+".moved")),'
                   '("覆盖替换",lambda: (open(str(path)+".new","wb").write(b"swapped"), _os.replace(str(path)+".new",path)))):\n'
                   '        try:\n            act(); out[name]="成功"\n        except OSError as e:\n            out[name]="拒绝:"+type(e).__name__+":"+str(getattr(e,"winerror",None) or e.errno)\n'
                   '    return out\n'
                   'def hooked(a,b,*x):\n    if str(b).replace(chr(92),"/").endswith(%r):\n'
                   '        open(%r,"w",encoding="utf-8").write(_json.dumps(probe(a),ensure_ascii=False))\n'
                   '    return real(a,b,*x)\n_os.link=hooked')

    def test_staged_bytes_are_protected_from_verification_to_publication_on_windows(self):
        if os.name != 'nt':
            self.skipTest('暂存期写保护按 Windows 共享模式实测；其他平台不作保证')
        before_tree, failed, rel = self.tree_failure()
        victim = sorted(before_tree)[0]
        report = self.base / 'stage-probe.json'
        code, _, err = self.faulty_cli(self.STAGE_PROBE % (victim, str(report)), rel)
        self.assertEqual(0, code, err)
        probe = json.loads(report.read_text(encoding='utf-8'))
        for name in ('写入', '追加', '删除', '改名', '覆盖替换'):
            self.assertTrue(probe[name].startswith('拒绝'), (name, probe))  # 系统阻挡，而非事后发现
        self.assertEqual(before_tree[victim], fm.digest(self.root / victim))  # 成位的正是被验证字节
        self.assertEqual('recovered', self.state(failed)['phase'])
        (self.root / victim).write_bytes(b'edited after success')  # 保护只覆盖本次操作时段，成功后外部编辑照常
        self.assertEqual(b'edited after success', (self.root / victim).read_bytes())
        self.assertEqual([], [x.name for x in failed.parent.rglob('.写回暂存/*') if not x.name.endswith('.new')])  # 暂存件已清理（探测自留的 .new 除外）

    def test_occupied_staging_place_fails_cleanly_and_retry_succeeds(self):
        before_tree, failed, rel = self.tree_failure()
        victim = sorted(before_tree)[0]
        hook = ('real=fm.put_file\nhold=[]\ndef hooked(r,rel,source,evidence,*a,**k):\n    if rel==%r and not hold:\n'
                '        import hashlib\n        t=Path(evidence)/".写回暂存"/hashlib.sha256(rel.encode("utf-8")).hexdigest()[:16]\n'
                '        t.parent.mkdir(parents=True,exist_ok=True); hold.append(open(t,"wb")); hold[0].write(b"occupied")\n'
                '    return real(r,rel,source,evidence,*a,**k)\nfm.put_file=hooked' % victim)
        code, _, err = self.faulty_cli(hook, rel)
        if os.name == 'nt':
            self.assertNotEqual(0, code, err); self.assertIn('暂存位置被占用', err)
            self.assertFalse((self.root / victim).exists())
            data = self.state(failed)
            self.assertEqual('partial', data['recovery']['status']); self.assertIn(victim, data['recovery']['tree']['pending'])
        else:
            self.assertEqual(0, code, err)  # 非 Windows 上占位文件可被清掉，不作阻挡保证
        if os.name == 'nt':
            self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])  # 占位释放后同一事务重试
        self.assertEqual(before_tree[victim], fm.digest(self.root / victim))

    def test_managed_directory_replaced_between_check_and_move_goes_back_whole(self):
        before_tree, failed, rel = self.tree_failure()
        prefix = fm.MANAGED[0]
        hook = ('real=os.rename\nseen=[]\ndef hooked(a,b,*x):\n    if not seen and str(a).replace(chr(92),"/").endswith(%r):\n'
                '        seen.append(1)\n        import shutil; shutil.rmtree(a); Path(a).write_bytes(b"file made between the check and the move")\n'
                '    return real(a,b,*x)\nos.rename=hooked' % prefix)
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertIn('已原样驻回原位置', err)
        self.assertEqual(b'file made between the check and the move', (self.root / prefix).read_bytes())
        self.assertEqual('failed', self.state(failed)['phase'])
        before = self.tree()
        self.assertIn('未移动任何对象', self.cli('recover', '--transaction', rel, ok=False))
        self.assertEqual(before, self.tree())

    def test_interrupted_between_taking_and_writing_back_can_be_continued(self):
        baseline, failed, rel = self.recovery_case()
        hook = ('real=fm.put_file\ndef hooked(r,rel,*a):\n    if rel==fm.RECORDS[0]:\n        raise OSError("injected: disk error while writing the ledger back")\n'
                '    return real(r,rel,*a)\nfm.put_file=hooked')
        code, _, err = self.faulty_cli(hook, rel)
        self.assertNotEqual(0, code)
        self.assertFalse((self.root / fm.RECORDS[0]).exists())  # 台账已取走、尚未写回
        partial = self.state(failed)['recovery']
        self.assertIn(fm.RECORDS[0], partial['taken']); self.assertIn(fm.RECORDS[0], partial['pending'])
        self.assertTrue(list((self.root / partial['evidence']).rglob('文件台账.json')))
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])  # 取走未写回的对象可由事务备份续办
        self.assertEqual(baseline, self.snapshot())

    def test_record_missing_before_recovery_starts_is_refused_without_moving_anything(self):
        _, failed, rel = self.recovery_case()
        (self.root / fm.RECORDS[0]).unlink()
        before = self.tree()
        message = self.cli('recover', '--transaction', rel, ok=False)
        self.assertIn('未移动任何对象', message); self.assertIn(fm.RECORDS[0], message)
        self.assertEqual(before, self.tree())
        self.assertEqual('failed', self.state(failed)['phase'])

    def test_failed_recovery_exit_is_nonzero_and_ordinary_recoveries_still_pass(self):
        # 普通已知前后版本：中途失败与晚期失败各自可恢复；断点字段不残留
        baseline, failed, rel = self.recovery_case()
        self.assertTrue(self.cli('recover', '--transaction', rel)['recovered'])
        self.assertEqual(baseline, self.snapshot())
        self.assertNotIn('recovery', self.state(failed))

    # ---- 第二次定点返工：外部材料链接 ----
    EXTERNAL_ROWS = {'A2': '立项', 'B2': '编制方案', 'H2': '立项申请表〔T001；原附件〕\n论证记录〔内部填报；与T002择一〕',
                     'A3': '验收', 'B3': '组织验收', 'H3': '验收报告〔T002；自编参考〕\n第三方测评报告〔外部出具；内部样式T001，供对照〕'}

    def external_spec(self, links, rows=None, extra=None, templates=None):
        spec = self.stand_spec(rows=rows or self.EXTERNAL_ROWS, cell_links=links, standalone_extra=extra)
        return spec

    def test_external_material_cannot_be_promoted_from_an_internal_table(self):
        tpl = '文件模板/T001_立项申请表.docx'
        # explicit-internal：material_targets 把内部表登记为外部材料的目标
        explicit = self.external_spec({(1, '第三方测评报告'): tpl}, rows=self.STAND_ROWS,
                                      extra=dict(material_targets={'第三方测评报告': [fm.LIVE + '/' + tpl]}))
        with self.assertRaisesRegex(ValueError, '外部出具.*内部表不能充当'):
            self.prepare(explicit)
        # inferred-internal：备注里“内部样式T001，供对照”不能让该内部表成为外部凭据
        inferred = self.external_spec({(1, '第三方测评报告'): tpl})
        with self.assertRaisesRegex(ValueError, '外部出具.*内部表不能充当'):
            self.prepare(inferred)
        # field-hyperlink：fldSimple 与复合字段同样逐格校验
        for mode in ('simple', 'complex'):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, '外部出具.*内部表不能充当'):
                self.prepare(self.external_spec({(1, '第三方测评报告'): (mode, tpl)}))
        # 字段指向不存在的目标依旧拒绝；活链接字段（INCLUDETEXT 等）无法核验，按契约拒绝
        with self.assertRaisesRegex(ValueError, '不能可靠核验的活链接'):
            self.prepare(self.external_spec({(0, '立项申请表'): ('include', tpl)}, rows=self.STAND_ROWS))
        with self.assertRaisesRegex(ValueError, '悬空链接'):
            self.prepare(self.external_spec({(0, '立项申请表'): ('simple', '文件模板/不存在.docx')}))

    def test_legitimate_relationship_field_and_external_links_still_pass(self):
        tpl = '文件模板/T001_立项申请表.docx'
        for mode in ('rel', 'simple', 'complex'):
            with self.subTest(mode=mode):
                link = tpl if mode == 'rel' else (mode, tpl)
                self.assertEqual('create', self.prepare(self.external_spec({(0, '立项申请表'): link},
                                                                         rows=self.STAND_ROWS))[0]['actions']['standalone'])
        cert = 'https://example.invalid/third-party-report'
        for mode in ('rel', 'simple', 'complex'):
            with self.subTest(external=mode):
                link = cert if mode == 'rel' else (mode, cert)
                spec = self.external_spec({(1, '第三方测评报告'): link}, rows=self.STAND_ROWS,
                                          extra=dict(material_targets={'第三方测评报告': [cert]}))
                self.assertEqual('create', self.prepare(spec)[0]['actions']['standalone'])
        # 无链接材料、普通内部材料与合法书签都不被当成外部链接
        self.assertEqual('create', self.prepare(self.external_spec({}, rows=self.STAND_ROWS))[0]['actions']['standalone'])

    def test_external_issued_template_registered_as_such_is_a_valid_credential_target(self):
        templates = {'T001': ('T001_立项申请表.docx', '原附件', 'D1'), 'T002': ('T002_验收报告参考.docx', '自编参考', None),
                     'T003': ('T003_测评报告样张.docx', '外部出具', None)}
        rows = dict(self.STAND_ROWS, H3='验收报告〔T002；自编参考〕\n第三方测评报告〔外部出具；T003〕')
        spec = self.candidate(rows=rows, templates=templates)
        for item in spec['templates']['items']:
            if item['code'] == 'T003':
                item['issuer'] = '某第三方测评机构'
        folder = Path(spec['sheet']['source']).parent
        ext = 'https://example.invalid/third-party-report'
        for label, links in (('已登记外部模板', {(1, '第三方测评报告'): '文件模板/T003_测评报告样张.docx'}),
                             ('内部T002冒充', {(1, '第三方测评报告'): '文件模板/T002_验收报告参考.docx'})):
            path = make_standalone(folder / cp.STANDALONE_NAME,
                                   [(o, t, '', n) for o, t, n in self.STAND_NODES], cell_links=links)
            spec['standalone'] = dict(source=str(path), built_from_sheet_sha256=fm.digest(Path(spec['sheet']['source'])),
                                      sheet='立项验收流程', first_row=2, order_column='A', title_column='B', material_column='H',
                                      columns={'A': 0, 'B': 1, 'E': 2}, headers=['序号', '流程名称', '流程进度'],
                                      format_authorization='测试自定义合成格式')
            with self.subTest(label):
                if label == '已登记外部模板':
                    self.assertEqual('create', self.prepare(spec)[0]['actions']['standalone'])
                else:
                    with self.assertRaisesRegex(ValueError, '内部表不能充当'):
                        self.prepare(spec)

    def test_preview_names_protected_history_lock_while_outside_candidate_work_continues(self):
        self.register_standalone()
        lock = self.root / fm.COLLECTION / '固定专项' / '~$历史专项.xlsx'
        lock.write_bytes(b'owner')
        manifest = self.ledger(); fm.save(self.base / 'preview-manifest.json', manifest)
        preview = self.cli('preview', '--manifest', self.base / 'preview-manifest.json')
        self.assertIn('~$历史专项.xlsx', preview['protected_history_blocked'])
        self.assertIn('受阻命令', preview['protected_history_blocked'])
        self.assertIn('~$历史专项.xlsx', self.cli('verify', ok=False))
        self.assertIn('~$历史专项.xlsx', self.cli('apply', '--manifest', self.base / 'preview-manifest.json', ok=False))
        # 仓外候选准备不受影响
        prepared, _ = self.prepare(self.stand_spec())
        # 重新生成的合成 docx 内含 zip 时间戳，字节可能因跨秒不同；只要求候选准备成功并给出可确认的动作
        self.assertIn(prepared['actions']['standalone'], ('reuse', 'update'))
        lock.unlink()
        self.assertNotIn('protected_history_blocked', self.cli('preview', '--manifest', self.base / 'preview-manifest.json'))

    def test_old_ledger_without_companions_stays_compatible(self):
        saved = self.ledger()
        self.assertEqual({}, cp.verify(self.root, saved))
        self.assertIsNone(cp.transition(self.root, saved, saved))
        self.assertTrue(fm.check(self.root, saved, saved['protected_files'])['verified'])
        self.assertFalse(fm.apply(self.root, saved)['changed'])


if __name__ == '__main__':
    unittest.main()
