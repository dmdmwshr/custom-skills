"""Registration, impact, drift, manual-value and recovery tests for live companion outputs."""
import copy
import json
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

    def test_old_ledger_without_companions_stays_compatible(self):
        saved = self.ledger()
        self.assertEqual({}, cp.verify(self.root, saved))
        self.assertIsNone(cp.transition(self.root, saved, saved))
        self.assertTrue(fm.check(self.root, saved, saved['protected_files'])['verified'])
        self.assertFalse(fm.apply(self.root, saved)['changed'])


if __name__ == '__main__':
    unittest.main()
