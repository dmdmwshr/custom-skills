"""Live companion outputs: full Word, process sheet and numbered templates.

Standard library only.  Companion files live in the live compilation root, are
registered in the single ledger and committed inside the file_manager
transaction; this module validates candidates, explains the impact of ledger
changes and verifies the registered files, links and template references.
"""
from __future__ import annotations

import copy
import hashlib
import json
import posixpath
import re
import shutil
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote
import xml.etree.ElementTree as ET

PROFILE = 'it-guidelines-companions-20261207-v1'
WORD_NAME = '网络安全和信息化工作文件汇编（含附件和流程表，目录跳转版）.docx'
SHEET_NAME = '信息化项目建设流程表格（材料及依据索引版）.xlsx'
TEMPLATE_DIR = '文件模板'
STANDALONE_NAME = '信息化项目建设流程表（软件开发）.docx'
CODE = re.compile(r'(?<![A-Za-z0-9/])T\d{3}(?![0-9])')
FILE_CODE = re.compile(r'^(T\d{3})[_\-、 ]')
SOURCE_CODE = re.compile(r'(?<![A-Za-z0-9/])F\d{3}(?![0-9])')
KINDS = ('原附件', '原表抽取', '自编参考', '外部出具')
SOURCE_KINDS = ('原附件', '原表抽取')
TEMPLATE_SUFFIXES = {'.doc', '.docx', '.xls', '.xlsx', '.pdf', '.wps', '.et', '.odt', '.ods'}
CST = timezone(timedelta(hours=8))
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
S = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
P = '{http://schemas.openxmlformats.org/package/2006/relationships}'


def _fm():
    import file_manager
    return file_manager


def _sha(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def word_rel():
    return _fm().LIVE + '/' + WORD_NAME


def sheet_rel():
    return _fm().LIVE + '/' + SHEET_NAME


def template_root():
    return _fm().LIVE + '/' + TEMPLATE_DIR


def standalone_rel():
    return _fm().LIVE + '/' + STANDALONE_NAME


# ---------------------------------------------------------------- basis / impact

def doc_basis(d):
    return {'id': d['id'], 'section': d['section'], 'sequence': d.get('sequence'),
            'name': d.get('canonical_name'), 'title': d['title'], 'number': d.get('number', ''),
            'date': d.get('date', ''), 'status': d['status'],
            'members': sorted([m['sha256'], m['role'], m.get('name', '') if m['role'] == 'attachment' else '',
                               m.get('compilation_path') or ''] for m in d['members'] if m.get('in_compilation'))}


def doc_content(d):
    """Document identity and members without the variable sequence and live paths."""
    value = doc_basis(d); value['sequence'] = None
    value['members'] = sorted(m[:3] for m in value['members'])
    return _sha(value)


def basis(manifest):
    """Fingerprint of everything the complete Word reproduces: included documents and live members."""
    docs = sorted((d for d in manifest['documents'] if d['included']), key=lambda d: (d['section'], d['sequence']))
    detail = {d['id']: _sha(doc_basis(d)) for d in docs}
    return _sha([[d['id'], detail[d['id']]] for d in docs]), detail


def target_index(manifest, template_files=()):
    """Every relative link must close on one of these planned paths."""
    fm = _fm()
    index = {}
    for d in manifest['documents']:
        for m in d['members']:
            for key in ('compilation_path', 'archive_path'):
                if m.get(key):
                    index[m[key]] = {'kind': key, 'doc_id': d['id'], 'member_sha256': m['sha256']}
    for section in fm.SECTIONS:
        index[fm.LIVE + '/' + section] = {'kind': 'directory'}
    pdf = (manifest.get('compilation_pdf_candidate') or {}).get('record') or manifest.get('compilation_pdf')
    if pdf:
        index[pdf['path']] = {'kind': 'pdf'}
    index[word_rel()] = {'kind': 'word'}
    index[sheet_rel()] = {'kind': 'sheet'}
    index[standalone_rel()] = {'kind': 'standalone'}
    for rel in template_files:
        index[rel] = {'kind': 'template'}
    return index


def impact(manifest, previous):
    """Separate consequences of a ledger change for the Word, the sheet and every template."""
    if not previous:
        return {'first_registration': True}
    fm = _fm()
    total, detail = basis(manifest)
    old = previous['documents_basis_detail']
    added = sorted(set(detail) - set(old)); removed = sorted(set(old) - set(detail))
    changed = sorted(i for i in detail if i in old and detail[i] != old[i])
    affected = added + removed + changed
    docs = {d['id']: d for d in manifest['documents']}
    layout = target_index(manifest)
    stale_links, stale_refs = [], set()
    for link in previous['sheet'].get('source_links', []):
        now = layout.get(link['target'])
        if not now or now.get('doc_id') != link['doc_id'] or now.get('member_sha256') != link['member_sha256']:
            stale_links.append(link['cell'] + ' -> ' + link['target'])
        doc = docs.get(link['doc_id'])
        if doc is None or doc['status'] in fm.VOID_STATUSES or (
                link['kind'] == 'compilation_path' and not doc['included']):
            stale_refs.add(link['doc_id'])
    linked = {link['doc_id'] for link in previous['sheet'].get('source_links', [])}
    content = {d['id']: doc_content(d) for d in manifest['documents']}
    old_content = previous.get('documents_content_detail') or {}
    stale_templates, review_templates, template_sources_hit = [], [], {}
    for item in previous['templates']['items']:
        stale, review = [], []
        for source in template_sources(item):
            label = source['doc_id'] + ':' + source['member_sha256'][:12]
            if _source_state(manifest, source) == 'stale':
                stale.append(label)
            elif content.get(source['doc_id']) != old_content.get(source['doc_id']):
                review.append(label)
        if stale:
            stale_templates.append(item['code'])
        elif review:
            review_templates.append(item['code'])
        if stale or review:
            template_sources_hit[item['code']] = {'stale': stale, 'review': review}
    sheet_review = sorted(set(affected) - stale_refs)
    index_codes = ((previous['sheet'].get('source_index') or {}).get('codes') or {})
    affected_codes = sorted(code for code, item in index_codes.items()
                            if item['doc_id'] in set(affected) | stale_refs)
    return {
        'documents': {'added': added, 'removed': removed, 'changed': changed},
        'word': {'rebuild': total != previous['documents_basis'], 'documents': affected,
                 'sheets': previous['word'].get('sheets')},
        'sheet': {'stale_links': stale_links, 'stale_refs': sorted(stale_refs),
                  'review_docs': sheet_review, 'linked_review_docs': sorted(set(sheet_review) & linked),
                  'regenerate': bool(stale_links or stale_refs), 'affected_source_codes': affected_codes},
        'templates': {'stale': stale_templates, 'review': review_templates, 'sources': template_sources_hit},
    }


# ---------------------------------------------------------------- OOXML reading

def _rels(z, part):
    folder, name = posixpath.split(part)
    path = posixpath.join(folder, '_rels', name + '.rels')
    if path not in z.namelist():
        return {}
    result = {}
    for rel in ET.fromstring(z.read(path)).findall(P + 'Relationship'):
        target = rel.get('Target', ''); external = rel.get('TargetMode') == 'External'
        if not external:
            target = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join(folder, target))
        result[rel.get('Id')] = (target, external)
    return result


def _column(ref):
    return re.match(r'\$?([A-Z]+)', ref).group(1)


def _row(ref):
    return int(re.match(r'\$?[A-Z]+\$?(\d+)', ref).group(1))


def _col_index(col):
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


def _col_name(n):
    s = ''
    while n:
        n, r = divmod(n - 1, 26); s = chr(65 + r) + s
    return s


def _text(node):
    """Visible text of a shared/inline string: direct t or rich-text runs, skipping phonetic guides."""
    if node is None:
        return ''
    parts = [node.find(S + 't')] + [r.find(S + 't') for r in node.findall(S + 'r')]
    return ''.join(t.text or '' for t in parts if t is not None)


def read_xlsx(path):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError('流程表不是有效的xlsx：' + str(path)) from exc
    with z:
        names = set(z.namelist())
        if 'xl/workbook.xml' not in names:
            raise ValueError('流程表缺少workbook：' + str(path))
        shared = []
        if 'xl/sharedStrings.xml' in names:
            shared = [_text(si) for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall(S + 'si')]
        rels = _rels(z, 'xl/workbook.xml')
        book = {'order': [], 'sheets': {}}
        for sheet in ET.fromstring(z.read('xl/workbook.xml')).iter(S + 'sheet'):
            name = sheet.get('name'); part = rels[sheet.get(R + 'id')][0]
            root = ET.fromstring(z.read(part)); sheet_rels = _rels(z, part)
            cells, formulas, links, merged = {}, {}, [], []
            for c in root.iter(S + 'c'):
                ref = c.get('r'); kind = c.get('t'); v = c.find(S + 'v'); f = c.find(S + 'f')
                if kind == 's' and v is not None:
                    value = shared[int(v.text)]
                elif kind == 'inlineStr':
                    value = _text(c.find(S + 'is'))
                else:
                    value = v.text if v is not None and v.text is not None else ''
                if value != '':
                    cells[ref] = value
                if f is not None and f.text:
                    formulas[ref] = f.text
                    for target in re.findall(r'HYPERLINK\(\s*"([^"]*)"', f.text, re.I):
                        links.append({'cell': ref, 'target': target, 'location': None, 'formula': True})
            for h in root.iter(S + 'hyperlink'):
                ref = h.get('ref').split(':')[0]; rid = h.get(R + 'id')
                target = sheet_rels[rid][0] if rid and rid in sheet_rels else None
                links.append({'cell': ref, 'target': target, 'location': h.get('location'), 'formula': False})
            for m in root.iter(S + 'mergeCell'):
                merged.append(m.get('ref'))
            book['order'].append(name)
            book['sheets'][name] = {'cells': cells, 'formulas': formulas, 'links': links, 'merged': merged}
    return book


def _expanded(sheet):
    """Cell values with merged ranges filled from their top-left cell (for row keys only)."""
    values = dict(sheet['cells'])
    for ref in sheet['merged']:
        if ':' not in ref:
            continue
        a, b = ref.split(':'); top = values.get(a.replace('$', ''), '')
        for r in range(_row(a), _row(b) + 1):
            for c in range(_col_index(_column(a)), _col_index(_column(b)) + 1):
                values.setdefault(_col_name(c) + str(r), top)
    return values


def _hyperlink_instruction(rest):
    """(file target, bookmark anchor) of one HYPERLINK field instruction."""
    target, anchor = None, None
    for switch, value in re.findall(r'(\\[a-zA-Z])?\s*"([^"]*)"', rest):
        if switch.lower() == '\\l':
            anchor = value
        elif not switch and target is None:
            target = value
    return target, anchor


def read_docx(path):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError('完整Word不是有效的docx：' + str(path)) from exc
    with z:
        if 'word/document.xml' not in z.namelist():
            raise ValueError('完整Word缺少正文：' + str(path))
        rels = _rels(z, 'word/document.xml')
        root = ET.fromstring(z.read('word/document.xml'))
        embeddings = sum(n.startswith('word/embeddings/') for n in z.namelist())
        media = sum(n.startswith('word/media/') for n in z.namelist())
    bookmarks = {e.get(W + 'name') for e in root.iter(W + 'bookmarkStart')}
    anchors, refs, files = [], [], []
    for h in root.iter(W + 'hyperlink'):
        if h.get(W + 'anchor'):
            anchors.append(h.get(W + 'anchor'))
        rid = h.get(R + 'id')
        if rid:
            if rid not in rels:
                raise ValueError('完整Word超链接关系缺失：' + rid)
            files.append(rels[rid][0])
    instructions, stack = [], []
    for e in root.iter():
        if e.tag == W + 'fldChar':
            kind = e.get(W + 'fldCharType')
            if kind == 'begin':
                stack.append({'text': [], 'done': False})
            elif stack and kind == 'separate' and not stack[-1]['done']:
                instructions.append(''.join(stack[-1]['text'])); stack[-1]['done'] = True
            elif stack and kind == 'end':
                top = stack.pop()
                if not top['done']:
                    instructions.append(''.join(top['text']))
        elif e.tag == W + 'instrText' and stack and not stack[-1]['done']:
            stack[-1]['text'].append(e.text or '')
        elif e.tag == W + 'fldSimple':
            instructions.append(e.get(W + 'instr', ''))
    for instr in instructions:
        head = re.match(r'\s*(\w+)\s*(.*)', instr, re.S)
        if not head:
            continue
        verb, rest = head.group(1).upper(), head.group(2)
        if verb == 'HYPERLINK':
            target, anchor = _hyperlink_instruction(rest)
            if anchor:
                anchors.append(anchor)
            if target:
                files.append(target)
        elif verb in ('REF', 'PAGEREF', 'NOTEREF'):
            name = rest.split()[0] if rest.split() else ''
            refs.append(name.strip('"'))
    return {'bookmarks': bookmarks, 'anchors': anchors, 'refs': refs, 'files': files,
            'embeddings': embeddings, 'media': media}


def resolve_link(target, base=None):
    """Classify one hyperlink; relative paths resolve against the live root."""
    base = base or _fm().LIVE
    raw = (target or '').strip(); low = raw.lower()
    if not raw or raw.startswith('#'):
        return 'internal', raw.lstrip('#')
    if low.startswith(('http://', 'https://', 'mailto:')):
        return 'web', raw
    if low.startswith('file:') or re.match(r'^[a-z]:', low) or raw.startswith(('/', '\\')):
        raise ValueError('不可移植的本机绝对路径链接：' + raw)
    path = unquote(raw).replace('\\', '/').split('#', 1)[0]
    joined = posixpath.normpath(posixpath.join(base, path))
    if joined.startswith('../') or joined == '..' or joined.startswith('/'):
        raise ValueError('链接越出业务根：' + raw)
    return 'file', joined


# ---------------------------------------------------------------- validators

def _check_file_link(target, layout, where):
    kind, value = resolve_link(target)
    if kind == 'file' and value not in layout:
        raise ValueError('悬空链接：' + where + ' -> ' + str(target))
    return kind, value


def validate_sheet(book, config, layout, templates):
    """Template references, index links, source links and row rules of the process sheet."""
    for name in config['business_sheets'] + [config['index_sheet']]:
        if name not in book['sheets']:
            raise ValueError('流程表缺少工作表：' + name)
    active = {t['code']: t for t in templates}
    columns = config.get('reference_columns') or {}
    refs = {}
    for name in config['business_sheets'] + [config['index_sheet']]:
        sheet = book['sheets'][name]; allowed = set(columns.get(name, []))
        for ref, value in sheet['cells'].items():
            if allowed and _column(ref) not in allowed:
                continue
            for code in CODE.findall(value):
                if code not in active:
                    raise ValueError('流程表引用了不存在或已停用的模板：' + name + '!' + ref + ' ' + code)
                refs.setdefault(code, []).append(name + '!' + ref)
    for code in active:
        if not any(cell.split('!', 1)[0] in config['business_sheets'] for cell in refs.get(code, [])):
            raise ValueError('模板未被任何流程节点引用：' + code)
    source_links, index_links, web = [], {}, 0
    for name in book['order']:
        for link in book['sheets'][name]['links']:
            where = name + '!' + link['cell']
            if link['location']:
                sheet_name = link['location'].split('!', 1)[0].strip("'")
                if '!' in link['location'] and sheet_name not in book['sheets']:
                    raise ValueError('流程表内部链接指向不存在的工作表：' + where)
            if link['target'] is None:
                continue
            kind, value = _check_file_link(link['target'], layout, where)
            if kind == 'internal':
                sheet_name = value.split('!', 1)[0].strip("'")
                if '!' in value and sheet_name not in book['sheets']:
                    raise ValueError('流程表内部链接指向不存在的工作表：' + where)
                continue
            if kind == 'web':
                web += 1; continue
            info = layout[value]
            if info['kind'] == 'template':
                code = FILE_CODE.match(posixpath.basename(value)).group(1)
                if name == config['index_sheet']:
                    index_links.setdefault(code, value)
            elif info.get('doc_id'):
                source_links.append({'cell': where, 'target': value, 'kind': info['kind'],
                                     'doc_id': info['doc_id'], 'member_sha256': info['member_sha256']})
    for code, item in active.items():
        if index_links.get(code) != item['path']:
            raise ValueError('模板索引缺少指向编号文件的超链接：' + code)
    for name, rule in (config.get('row_rules') or {}).items():
        sheet = book['sheets'].get(name)
        if sheet is None:
            raise ValueError('行规则指向不存在的工作表：' + name)
        rows = sorted({_row(ref) for ref in sheet['cells']})
        for r in rows:
            if r >= rule.get('first_row', 1) and sheet['cells'].get(rule['key_column'] + str(r), '').strip() \
                    and not sheet['cells'].get(rule['material_column'] + str(r), '').strip():
                raise ValueError('流程节点缺少应备材料：' + name + '!' + rule['material_column'] + str(r))
    return {'template_refs': {k: sorted(v) for k, v in sorted(refs.items())}, 'source_links': source_links,
            'web_links': web}


def _reference_area(value):
    """reference_columns entry: list of columns, or {"columns": [...], "first_row": n}."""
    if isinstance(value, dict):
        return set(value.get('columns') or []), int(value.get('first_row') or 1)
    return set(value or []), 1


def validate_source_index(book, config, layout, manifest, previous=None, retire=None, revision=''):
    """F-numbered source list: unique codes, real registered members, all references defined, stable identity."""
    fm = _fm()
    if not config:
        return None
    docs = {d['id']: d for d in manifest['documents']}
    sheet = book['sheets'].get(config.get('sheet'))
    if sheet is None:
        raise ValueError('文件编号清单工作表不存在：' + str(config.get('sheet')))
    code_col, link_col = config['code_column'], config['link_column']
    first = int(config.get('first_row') or 1)
    links = {l['cell']: l for l in sheet['links'] if l['target']}
    codes, members = {}, {}
    for r in sorted({_row(ref) for ref in sheet['cells']}):
        raw = sheet['cells'].get(code_col + str(r), '').strip()
        if r < first or not re.fullmatch(r'F\d{3}', raw):
            continue  # titles and notes may mention F numbers; only data-row codes define records
        if raw in codes:
            raise ValueError('文件编号重复：' + raw)
        link = links.get(link_col + str(r))
        if not link:
            raise ValueError('文件编号缺少原件链接：' + raw)
        kind, value = resolve_link(link['target'])
        info = layout.get(value) if kind == 'file' else None
        if not info or not info.get('doc_id'):
            raise ValueError('文件编号链接不是台账登记的真实成员：' + raw + ' -> ' + str(link['target']))
        doc = docs[info['doc_id']]
        if doc['status'] in fm.VOID_STATUSES:
            raise ValueError('文件编号指向已作废或已替代文书，须按替代关系改指新版本：' + raw)
        key = (info['doc_id'], info['member_sha256'])
        if key in members:
            raise ValueError('两个文件编号指向同一成员：' + members[key] + '、' + raw)
        members[key] = raw
        codes[raw] = {'doc_id': info['doc_id'], 'member_sha256': info['member_sha256'], 'kind': info['kind'],
                      'target': value, 'row': r}
    if not codes:
        raise ValueError('文件编号清单未识别到任何F编号记录')
    references = {}
    for name, value in (config.get('reference_columns') or {}).items():
        target = book['sheets'].get(name)
        if target is None:
            raise ValueError('文件编号引用区工作表不存在：' + name)
        columns, start = _reference_area(value)
        for ref, text in target['cells'].items():
            if _column(ref) not in columns or _row(ref) < start:
                continue
            for code in SOURCE_CODE.findall(text):
                if code not in codes:
                    raise ValueError('引用了文件清单未定义的文件编号：' + name + '!' + ref + ' ' + code)
                references.setdefault(code, []).append(name + '!' + ref)
    previous = previous or {}
    retired = copy.deepcopy(previous.get('retired', []))
    retired_codes = {r['code'] for r in retired}
    requested = {}
    for item in retire or []:
        if not str(item.get('reason', '')).strip():
            raise ValueError('停用文件编号必须说明原因：' + str(item.get('code')))
        requested[item['code']] = item['reason']
    for code in codes:
        if code in retired_codes:
            raise ValueError('已停用文件编号不得复用：' + code)
    for code, old in (previous.get('codes') or {}).items():
        new = codes.get(code)
        if new is None:
            if code not in requested:
                raise ValueError('已登记文件编号不得无说明移除，请写retired_source_codes：' + code)
            retired.append(dict(old, code=code, reason=requested.pop(code), revision=revision))
            continue
        new['history'] = copy.deepcopy(old.get('history', []))
        if new['doc_id'] != old['doc_id']:
            before = docs.get(old['doc_id'])
            if not (before and before['status'] == '已替代' and new['doc_id'] in before.get('replaced_by', [])):
                raise ValueError('已登记文件编号改指了不同文书（仅允许按台账替代关系改指新版本）：' + code)
        if (new['doc_id'], new['member_sha256']) != (old['doc_id'], old['member_sha256']):
            new['history'].append({'doc_id': old['doc_id'], 'member_sha256': old['member_sha256'], 'revision': revision})
    if requested:
        raise ValueError('停用文件编号未登记或仍在使用：' + '、'.join(sorted(requested)))
    return {'sheet': config['sheet'], 'codes': dict(sorted(codes.items())),
            'references': {k: sorted(v) for k, v in sorted(references.items())},
            'unreferenced': sorted(set(codes) - set(references)), 'retired': retired}


def managed_digest(book, manual_columns, only=None):
    """Fingerprint of managed (non-manual) content; ``only`` restricts it to the named sheets."""
    data = []
    for name in book['order']:
        if only is not None and name not in only:
            continue
        sheet = book['sheets'][name]; manual = set((manual_columns or {}).get(name, []))
        keep = lambda ref: _column(ref) not in manual
        data.append([name, sorted((r, v) for r, v in sheet['cells'].items() if keep(r) and v.strip()),
                     sorted((r, v) for r, v in sheet['formulas'].items() if keep(r)),
                     sorted([l['cell'], l['target'] or '', l['location'] or ''] for l in sheet['links']),
                     sorted(sheet['merged'])])
    return _sha(data)


def manual_values(book, manual_columns, key_columns):
    result = {}
    for name, columns in (manual_columns or {}).items():
        sheet = book['sheets'].get(name)
        if sheet is None:
            raise ValueError('手工列指向不存在的工作表：' + name)
        values = _expanded(sheet); keys = (key_columns or {}).get(name)
        for r in sorted({_row(ref) for ref in sheet['cells']}):
            key = tuple(values.get(c + str(r), '').strip() for c in keys) if keys else (str(r),)
            for c in columns:
                value = sheet['cells'].get(c + str(r), '')
                if value.strip():
                    k = (name, c, key)
                    if k in result:
                        raise ValueError('手工值行键不唯一，请调整row_key_columns：' + name + '!' + c + str(r))
                    result[k] = value
    return result


def sheet_digests(book, manual_columns):
    """Per-sheet managed fingerprints, used to name sheets changed outside the Word's scope."""
    return {name: managed_digest(book, manual_columns, [name]) for name in book['order']}


def word_sheets(book, names):
    """Sheets the complete Word reproduces; None keeps the v1 whole-workbook rule."""
    if names is None:
        return None
    if not isinstance(names, list) or not names or len(set(names)) != len(names):
        raise ValueError('word.sheets须为不重复的工作表名列表')
    missing = [n for n in names if n not in book['sheets']]
    if missing:
        raise ValueError('word.sheets指向流程表中不存在的工作表：' + '、'.join(missing))
    return list(names)


def check_manual_preserved(live_book, candidate_book, config, overrides):
    keys = config.get('row_key_columns') or {}
    current = manual_values(live_book, config.get('manual_columns'), keys)
    candidate = manual_values(candidate_book, config.get('manual_columns'), keys)
    allowed = set()
    for item in overrides or []:
        if not str(item.get('reason', '')).strip():
            raise ValueError('手工值覆盖必须说明原因')
        allowed.add((item['sheet'], item['column'], tuple(item.get('row_key') or [])))
    lost = [k for k, v in current.items() if candidate.get(k) != v and k not in allowed]
    if lost:
        raise ValueError('候选流程表未保留正式表手工填写：' + '; '.join(
            f'{s}!{c} {"/".join(key)}' for s, c, key in lost[:6]))
    return len(current)


def validate_word(info, coverage, sections, manifest, layout):
    docs = {d['id']: d for d in manifest['documents'] if d['included']}
    linked = set(info['anchors'])
    for name in info['anchors'] + info['refs']:
        if name and name not in info['bookmarks']:
            raise ValueError('完整Word内部链接指向不存在的书签：' + name)
    seen, normalized = set(), []
    for entry in coverage:
        doc = docs.get(entry.get('id'))
        if doc is None or entry['id'] in seen:
            raise ValueError('完整Word覆盖登记含未入编或重复文书：' + str(entry.get('id')))
        seen.add(entry['id'])
        anchor = entry.get('anchor')
        if anchor not in info['bookmarks'] or anchor not in linked:
            raise ValueError('完整Word文书锚点不存在或目录不可点击：' + entry['id'])
        live = {m['sha256'] for m in doc['members'] if m.get('in_compilation')}
        members = [m['sha256'] for m in entry.get('members', [])]
        excluded = [m['sha256'] for m in entry.get('excluded', [])]
        if any(not str(m.get('reason', '')).strip() for m in entry.get('excluded', [])):
            raise ValueError('完整Word未收成员必须说明原因：' + entry['id'])
        if any(not str(m.get('form', '')).strip() for m in entry.get('members', [])):
            raise ValueError('完整Word收录成员必须注明收录形式：' + entry['id'])
        if len(members + excluded) != len(set(members + excluded)) or set(members + excluded) != live:
            raise ValueError('完整Word未逐件覆盖该文书全部实时成员：' + entry['id'])
        normalized.append(copy.deepcopy(entry))
    missing = sorted(set(docs) - seen)
    if missing:
        raise ValueError('完整Word缺少入编文书：' + '、'.join(missing))
    for item in sections or []:
        if item.get('anchor') not in info['bookmarks'] or item['anchor'] not in linked:
            raise ValueError('完整Word章节不可跳转：' + str(item.get('name')))
    file_links, web = [], 0
    for target in info['files']:
        kind, value = _check_file_link(target, layout, '完整Word')
        if kind == 'internal' and value and value not in info['bookmarks']:
            raise ValueError('完整Word关系片段指向不存在的书签：' + target)
        if kind == 'web':
            web += 1
        elif kind == 'file':
            entry = layout[value]
            file_links.append({'target': value, 'doc_id': entry.get('doc_id'), 'member_sha256': entry.get('member_sha256')})
    return normalized, file_links, web


# ---------------------------------------------------------------- standalone Word (optional derived output)

STANDALONE_FORBIDDEN = re.compile(r'(?<![A-Za-z0-9])[TF]\d{3}(?![0-9])|[〔〕]')
LAST_HEADER_PREFIX = '应备文件'
PROFILES = {
    # 现行目标七列：序号、流程名称、开始、完成、进度、牵头部门 + 应备文件（逐行只列文件名）
    'seven-column': {'sheet': '软件开发', 'first_row': 6, 'order_column': 'A', 'title_column': 'B', 'material_column': 'H',
                     'columns': {'A': 0, 'B': 1, 'C': 2, 'D': 3, 'E': 4, 'F': 5},
                     'headers': ['序号', '流程名称', '流程开始时间', '完成时间（预计最快完成时间）', '流程进度', '牵头部门']},
}
CORE_KEYS = ('sheet', 'first_row', 'order_column', 'title_column', 'material_column', 'name_cut', 'columns', 'forbid_headers')


def standalone_config(spec, previous=None):
    """Normalise the optional standalone-Word contract; a registered contract is reused as is."""
    if not spec or not spec.get('source'):
        if previous:
            return copy.deepcopy(previous['config'])
        raise ValueError('首次登记独立简版Word必须提供候选source')
    profile, custom = spec.get('header_profile'), spec.get('headers')
    if profile and custom:
        raise ValueError('header_profile与自定义headers不能同时给出')
    if profile:
        if profile not in PROFILES:
            raise ValueError('未知的简版格式配置：' + str(profile))
        base = copy.deepcopy(PROFILES[profile]); base['format'] = profile
        base.update({k: spec[k] for k in ('sheet', 'first_row', 'order_column', 'title_column', 'material_column',
                                          'name_cut', 'forbid_headers') if spec.get(k) not in (None, '')})
        base.setdefault('name_cut', '〔'); base.setdefault('forbid_headers', ['备注'])
        if spec.get('columns') and {k: int(v) for k, v in spec['columns'].items()} != base['columns']:
            raise ValueError('已知格式的列映射不可改写；需要不同列请用经授权的自定义headers')
        config = base
    elif custom:
        if not str(spec.get('format_authorization') or '').strip():
            raise ValueError('自定义简版表头须在format_authorization写明授权依据，任意表头不得进入现行格式')
        if not isinstance(custom, list) or not custom or any(not str(h).strip() for h in custom):
            raise ValueError('自定义headers须为非空表头列表（不含末列应备文件）')
        for key in ('sheet', 'first_row', 'order_column', 'title_column', 'material_column'):
            if spec.get(key) in (None, ''):
                raise ValueError('独立简版Word配置缺少' + key)
        config = {'format': 'custom', 'authorization': spec['format_authorization'], 'headers': list(custom),
                  'sheet': spec['sheet'], 'first_row': spec['first_row'], 'order_column': spec['order_column'],
                  'title_column': spec['title_column'], 'material_column': spec['material_column'],
                  'name_cut': spec.get('name_cut', '〔'),
                  'columns': copy.deepcopy(spec.get('columns') or {spec['order_column']: 0, spec['title_column']: 1}),
                  'forbid_headers': list(spec.get('forbid_headers') or ['备注'])}
    else:
        raise ValueError('须指定header_profile（如seven-column）或带授权的自定义headers；旧版本改版也须明确授权格式')
    config['first_row'] = int(config['first_row'])
    config['columns'] = {k: int(v) for k, v in config['columns'].items()}
    config['link_binding'] = True
    config['material_targets'] = copy.deepcopy(spec.get('material_targets') or {})
    if previous:
        old = previous['config']
        if any(old.get(k) != config.get(k) for k in CORE_KEYS):
            raise ValueError('改变独立简版Word取数规则须先停用并说明，不得随候选静默更改')
        if old.get('headers') and old['headers'] != config['headers'] and not str(spec.get('format_authorization') or '').strip():
            raise ValueError('改变已登记的简版表头须写明format_authorization')
    return config


def _cell_lines(tc):
    lines = []
    for paragraph in tc.iter(W + 'p'):
        current = ''
        for e in paragraph.iter():
            if e.tag == W + 't':
                current += e.text or ''
            elif e.tag == W + 'br':
                lines.append(current); current = ''
        lines.append(current)
    return [x.strip() for x in lines if x.strip()]


LIVE_FIELDS = {'INCLUDETEXT', 'LINK', 'DDE', 'DDEAUTO', 'INCLUDEPICTURE', 'IMPORT', 'AUTOTEXT'}


def _field_link(instr, text):
    """One field instruction in a material cell -> link dict, or None when it is not a link at all."""
    head = re.match(r'\s*(\w+)\s*(.*)', instr or '', re.S)
    if not head:
        return None
    verb, rest = head.group(1).upper(), head.group(2)
    if verb == 'HYPERLINK':
        target, anchor = _hyperlink_instruction(rest)
        if target:
            return {'text': text, 'target': target + ('#' + anchor if anchor else '')}
        if anchor:
            return {'text': text, 'target': '#' + anchor}
        return {'text': text, 'target': None, 'unverified': 'HYPERLINK字段无法解析目标'}
    if verb in LIVE_FIELDS:
        return {'text': text, 'target': None, 'unverified': verb + '字段含无法核验的活链接'}
    return None


def _cell_links(tc, rels):
    """Every live link of one material cell: relationship hyperlinks, simple/complex fields and
    relationship-bound drawing links all go through the same list, so none bypasses material binding."""
    links = []
    for h in tc.iter(W + 'hyperlink'):
        text = ''.join(t.text or '' for t in h.iter(W + 't')).strip()
        if h.get(W + 'anchor') and h.get(R + 'id') in rels:
            links.append({'text': text, 'target': rels[h.get(R + 'id')][0] + '#' + h.get(W + 'anchor')})
        elif h.get(W + 'anchor'):
            links.append({'text': text, 'target': '#' + h.get(W + 'anchor')})
        elif h.get(R + 'id') in rels:
            links.append({'text': text, 'target': rels[h.get(R + 'id')][0]})
        elif h.get(R + 'id'):
            links.append({'text': text, 'target': None, 'unverified': '超链接关系缺失：' + h.get(R + 'id')})
    for f in tc.iter(W + 'fldSimple'):
        link = _field_link(f.get(W + 'instr', ''), ''.join(t.text or '' for t in f.iter(W + 't')).strip())
        if link:
            links.append(link)
    stack = []
    for e in tc.iter():
        if e.tag == W + 'fldChar':
            kind = e.get(W + 'fldCharType')
            if kind == 'begin':
                stack.append({'instr': [], 'result': [], 'phase': 'instr'})
            elif stack and kind == 'separate':
                stack[-1]['phase'] = 'result'
            elif stack and kind == 'end':
                top = stack.pop()
                link = _field_link(''.join(top['instr']), ''.join(top['result']).strip())
                if link:
                    links.append(link)
        elif e.tag == W + 'instrText' and stack:
            stack[-1]['instr'].append(e.text or '')
        elif e.tag == W + 't' and stack and stack[-1]['phase'] == 'result':
            for frame in stack:
                if frame['phase'] == 'result':
                    frame['result'].append(e.text or '')
        if e.tag.endswith('}hlinkClick') or e.get(R + 'link'):
            rid = e.get(R + 'id') or e.get(R + 'link')
            links.append({'text': '', 'target': rels[rid][0] if rid in rels else None,
                          'unverified': '绘图或对象链接不属于材料文件名链接'})
    if stack:
        links.append({'text': '', 'target': None, 'unverified': '字段未闭合，无法核验'})
    return links


def read_standalone(path):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError('独立简版Word不是有效的docx：' + str(path)) from exc
    with z:
        if 'word/document.xml' not in z.namelist():
            raise ValueError('独立简版Word缺少正文：' + str(path))
        root = ET.fromstring(z.read('word/document.xml'))
        rels = _rels(z, 'word/document.xml')
    body = root.find(W + 'body')
    tables = body.findall(W + 'tbl') if body is not None else []
    rows, links = [], []
    for t in tables[:1]:
        for tr in t.findall(W + 'tr'):
            cells = tr.findall(W + 'tc')
            rows.append([_cell_lines(tc) for tc in cells]); links.append([_cell_links(tc, rels) for tc in cells])
    return {'tables': len(tables), 'rows': rows, 'links': links}


def docx_parts(path):
    """Per-part content digests: a read-only index of what differs between two saves of one document."""
    with zipfile.ZipFile(path) as z:
        return {n: hashlib.sha256(z.read(n)).hexdigest() for n in sorted(z.namelist()) if not n.endswith('/')}


def part_diff(path, registered):
    try:
        now = docx_parts(path)
    except (zipfile.BadZipFile, OSError):
        return None
    return sorted(n for n in set(now) | set(registered or {}) if now.get(n) != (registered or {}).get(n))


def expected_nodes(book, config):
    """Nodes, order, titles, material file names and their declared basis, derived from the process sheet."""
    sheet = book['sheets'].get(config['sheet'])
    if sheet is None:
        raise ValueError('独立简版Word取数工作表不存在：' + config['sheet'])
    cells, cut = sheet['cells'], config.get('name_cut')
    nodes = []
    for r in sorted({_row(ref) for ref in cells if _row(ref) >= config['first_row']}):
        title = cells.get(config['title_column'] + str(r), '').strip()
        if not title:
            continue
        names, meta = [], {}
        for line in cells.get(config['material_column'] + str(r), '').split('\n'):
            line = line.strip()
            if not line:
                continue
            name = line.split(cut)[0].strip() if cut else line
            if not name:
                raise ValueError('材料行缺少文件名：' + config['sheet'] + '!' + config['material_column'] + str(r))
            rest = line[len(line.split(cut)[0]):] if cut else ''
            names.append(name)
            meta[name] = {'templates': sorted(set(CODE.findall(rest))), 'sources': sorted(set(SOURCE_CODE.findall(rest))),
                          'external': '外部出具' in rest}
        if not names:
            raise ValueError('流程节点缺少应备材料：' + config['sheet'] + '!' + config['material_column'] + str(r))
        nodes.append({'row': r, 'order': cells.get(config['order_column'] + str(r), '').strip(), 'title': title,
                      'names': names, 'meta': meta,
                      'cols': {c: cells.get(c + str(r), '').replace('\n', '').strip() for c in config['columns']}})
    if not nodes:
        raise ValueError('独立简版Word取数工作表没有流程节点：' + config['sheet'])
    return nodes


def manual_snapshot(nodes, manual):
    return [{c: n['cols'][c] for c in sorted(manual) if c in n['cols']} for n in nodes]


def _allowed_targets(config, node, name, templates, sources, external_paths=None):
    """Targets a material may link to. Externally issued materials may only reach an https credential or a
    template registered as 外部出具; internal T/F references in the remark and explicit bindings to internal
    members never turn an internal table into an external credential."""
    info = node['meta'].get(name) or {}
    explicit = set((config.get('material_targets') or {}).get(name, []))
    if info.get('external'):
        external_paths = external_paths or set()
        allowed = {templates[c] for c in info.get('templates', []) if templates.get(c) in external_paths}
        allowed |= {t for t in explicit if str(t).lower().startswith('https://') or t in external_paths}
        return allowed
    allowed = {templates[c] for c in info.get('templates', []) if c in templates}
    allowed |= {sources[c] for c in info.get('sources', []) if c in sources}
    return allowed | explicit


def check_material_targets(config, layout):
    """Bound targets must be known live members or https credentials; nothing is guessed."""
    for name, targets in (config.get('material_targets') or {}).items():
        if not isinstance(targets, list) or not targets:
            raise ValueError('material_targets须为非空目标列表：' + name)
        for target in targets:
            if str(target).lower().startswith('https://'):
                continue
            if target not in layout or layout[target].get('kind') not in ('template', 'compilation_path', 'archive_path'):
                raise ValueError('材料绑定目标不是已知索引内的成员或https凭据：' + name + ' -> ' + str(target))


def validate_standalone(path, nodes, config, layout, manual=(), fresh=True, snapshot=None, templates=None, sources=None, external_paths=None):
    """Independent check: header contract, title, order, per-node names, manual-column semantics, link bindings."""
    info = read_standalone(path)
    if info['tables'] != 1:
        raise ValueError('独立简版Word须恰有一张流程表，实际' + str(info['tables']) + '张')
    rows, links = info['rows'], info['links']
    templates, sources = templates or {}, sources or {}
    contract = config.get('headers')
    width = (len(contract) + 1) if contract else max(list(config['columns'].values()) + [1]) + 2
    if not rows or any(len(r) < width for r in rows) or (contract and any(len(r) != width for r in rows)):
        raise ValueError('独立简版Word表格列数不符，应' + ('恰为' if contract else '至少') + str(width) + '列且末列为应备文件')
    problems = []
    header_cells = [''.join(c) for c in rows[0]]
    header = ''.join(header_cells)
    if contract:
        if header_cells[:-1] != contract:
            problems.append('表头与登记格式不符：应为' + '｜'.join(contract) + '，实际' + '｜'.join(header_cells[:-1]))
        if not header_cells[-1].startswith(LAST_HEADER_PREFIX):
            problems.append('末列表头须以「' + LAST_HEADER_PREFIX + '」开头')
    for forbidden in config.get('forbid_headers') or []:
        if forbidden in header:
            problems.append('简版表头不得含「' + forbidden + '」列')
    body = rows[1:]; body_links = links[1:]
    word_keys = [(''.join(r[config['columns'].get(config['order_column'], 0)]),
                  ''.join(r[config['columns'].get(config['title_column'], 1)])) for r in body]
    exp_keys = [(n['order'], n['title']) for n in nodes]
    missing = [k for k in exp_keys if k not in word_keys]; extra = [k for k in word_keys if k not in exp_keys]
    if missing:
        problems.append('缺少节点：' + '、'.join(f'{a}「{b}」' for a, b in missing[:6]))
    if extra:
        problems.append('多出或标题不符的节点：' + '、'.join(f'{a}「{b}」' for a, b in extra[:6]))
    if not missing and not extra and word_keys != exp_keys:
        problems.append('节点顺序与流程表不一致')
    if not missing and not extra and len(body) != len(nodes):
        problems.append(f'节点行数{len(body)}与流程表{len(nodes)}不符（含重复行）')
    total, unbound = 0, 0
    manual = set(manual)
    if word_keys == exp_keys and len(body) == len(nodes):
        for index, (node, row, row_links) in enumerate(zip(nodes, body, body_links)):
            names = row[-1]; total += len(node['names']); tag = f"{node['order']}「{node['title']}」"
            for col, position in config['columns'].items():
                actual = ''.join(row[position])
                if col in manual:
                    # 人工列：新候选须与候选Excel现值同批一致；沿用旧简版则只核登记快照，不随Excel独立人工更改而失败
                    if fresh:
                        want = node['cols'][col]
                    elif snapshot is not None and index < len(snapshot) and col in snapshot[index]:
                        want = snapshot[index][col]
                    else:
                        continue
                else:
                    want = node['cols'][col]
                if actual != want:
                    problems.append(f'{tag}第{position + 1}列与' + ('登记快照' if col in manual and not fresh else '流程表') + f'{col}列不一致')
            lost = list(node['names']); extras = []
            for name in names:
                if name in lost:
                    lost.remove(name)
                else:
                    extras.append(name)
            if lost:
                problems.append(f'{tag}缺少文件名：' + '、'.join(lost))
            if extras:
                problems.append(f'{tag}多出文件名：' + '、'.join(extras))
            if not lost and not extras and names != node['names']:
                problems.append(f'{tag}文件名顺序与流程表不一致')
            for name in names:
                if STANDALONE_FORBIDDEN.search(name):
                    problems.append(f'{tag}文件名含模板号、文号或说明符号：' + name)
            for link in row_links[-1]:
                if link.get('unverified'):
                    problems.append(f"{tag}材料格含不能可靠核验的活链接（{link['unverified']}），按契约拒绝")
                    continue
                if link['text'] not in node['names']:
                    problems.append(f"{tag}链接文字不是该节点材料文件名：{link['text']}")
                    continue
                if not config.get('link_binding'):
                    unbound += 1; continue
                try:
                    kind, value = resolve_link(link['target'])
                except ValueError as exc:
                    problems.append(f"{tag}「{link['text']}」{exc}"); continue
                if kind == 'internal':
                    continue  # 书签是否存在由下方文档级检查核对
                if value not in _allowed_targets(config, node, link['text'], templates, sources, external_paths):
                    problems.append(f"{tag}材料「{link['text']}」链接指向未授权目标：{link['target']}"
                                    + ('（该材料为外部出具，仅可链接https出具凭据或已登记为外部出具的模板，内部表不能充当）'
                                       if node['meta'].get(link['text'], {}).get('external') else ''))
    docx = read_docx(path)
    for name in docx['anchors'] + docx['refs']:
        if name and name not in docx['bookmarks']:
            problems.append('内部链接指向不存在的书签：' + name)
    for target in docx['files']:
        try:
            kind, value = _check_file_link(target, layout, '独立简版Word')
            if kind == 'internal' and value and value not in docx['bookmarks']:
                problems.append('关系片段指向不存在的书签：' + target)
        except ValueError as exc:
            problems.append(str(exc))
    if problems:
        raise ValueError('独立简版Word校验未通过（共' + str(len(problems)) + '项）：' + '；'.join(problems[:10]))
    return {'nodes': len(nodes), 'names': total, 'columns': len(rows[0]),
            'file_links': len(docx['files']), 'internal_links': len(docx['anchors']),
            'format': config.get('format', 'legacy-unspecified'),
            'link_binding': 'bound' if config.get('link_binding') else 'uncovered-legacy',
            'unbound_cell_links': unbound}


# ---------------------------------------------------------------- live scope

def _lock_labels(root, record):
    fm = _fm()
    labels = {WORD_NAME: '完整Word', SHEET_NAME: '流程表', STANDALONE_NAME: '独立简版Word'}
    folder = fm.safe(root, template_root())
    if folder.is_dir():
        for p in folder.iterdir():
            if p.is_file() and not p.name.startswith('~$'):
                labels.setdefault(p.name, '编号模板')
    return labels


def lock_report(root, record=None):
    """Every Office owner file with the object it most likely holds and what it blocks."""
    fm = _fm(); labels = _lock_labels(root, record); found = []
    for rel in (fm.LIVE, template_root()):
        folder = fm.safe(root, rel)
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if p.is_file() and p.name.startswith('~$') and p.suffix.lower() in fm.OFFICE_SUFFIXES:
                body = p.name[2:]
                target = next((n for n in labels if n.endswith(body)), None)
                found.append({'lock': rel + '/' + p.name, 'object': (rel + '/' + target) if target else None,
                              'role': labels.get(target, '实时目录内其他Office文件')})
    return found


def check_locks(root, record=None):
    locks = lock_report(root, record)
    if locks:
        listed = '；'.join(f"{x['lock']}（疑似占用{x['role']}" + (f"：{x['object']}" if x['object'] else '') + '）'
                          for x in locks)
        raise ValueError('检测到 Office 临时锁文件，请保存并关闭对应文档后重试，不删锁、不绕过；位置 ' + listed
                         + '。受阻命令：prepare-companions、preview、verify、apply；候选加工可继续在业务根之外完成，'
                         '正式提交前再次复查。锁消失后若对象摘要已变，须按漂移报告以accept_drift精确确认再继续')


def scan_live(root, scope=()):
    """Registered-scope companion files; the optional standalone Word is only scanned when in ``scope``."""
    fm = _fm(); found = {}
    wanted = [word_rel(), sheet_rel()] + ([standalone_rel()] if standalone_rel() in set(scope) else [])
    for rel in wanted:
        p = fm.safe(root, rel)
        if p.exists():
            if not p.is_file():
                raise ValueError('配套成果位置不是文件：' + rel)
            found[rel] = fm.digest(p)
    folder = fm.safe(root, template_root())
    kind = fm.shape(folder)
    if kind not in ('missing', 'dir'):
        raise ValueError('文件模板位置被不明对象占用（' + kind + '），不读取其目标：' + template_root())
    if kind == 'dir':
        for p in sorted(folder.iterdir()):
            rel = template_root() + '/' + p.name; fm.safe(root, rel)
            if fm.shape(p) in ('link', 'other'):
                raise ValueError('文件模板目录含链接、联接或特殊对象，拒绝：' + rel)
            if not p.is_file():
                raise ValueError('文件模板目录不得包含子目录：' + rel)
            fm.reject_office_owner_file(p)
            found[rel] = fm.digest(p)
    return found


def inventory(root, ledger=None):
    """Quick read-only count of companion outputs; None when neither enabled nor present."""
    fm = _fm()
    record = (ledger or {}).get('compilation_companions')
    enabled = bool((ledger or {}).get('compilation_companions_required'))
    present = {rel: fm.safe(root, rel).is_file() for rel in (word_rel(), sheet_rel())}
    folder = fm.safe(root, template_root())
    names = sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []
    standalone_present = fm.safe(root, standalone_rel()).is_file()
    if not enabled and not record and not any(present.values()) and not folder.exists():
        return None
    result = {'enabled': enabled, 'registered': bool(record), 'word': present[word_rel()],
              'sheet': present[sheet_rel()], 'template_dir': folder.is_dir(),
              'template_files': len(names),
              'numbered_templates': sorted({m.group(1) for n in names for m in [FILE_CODE.match(n)] if m}),
              'locks': [n for n in names if n.startswith('~$')]}
    if standalone_present or (record or {}).get('standalone'):
        result['standalone'] = {'present': standalone_present, 'registered': bool((record or {}).get('standalone'))}
    if record:
        result['drift'] = drift_report(root, record)
        registered = {i['code']: i['file'] if 'file' in i else posixpath.basename(i['path'])
                      for i in record['templates']['items']}
        files = {posixpath.basename(i['path']) for i in record['templates']['items']}
        result.update(
            registered_templates=len(registered),
            missing_templates=sorted(c for c, f in registered.items() if f not in names),
            extra_template_files=sorted(n for n in names if n not in files),
            missing_outputs=[posixpath.basename(r) for r, ok in present.items() if not ok],
            source_codes=len(((record['sheet'].get('source_index') or {}).get('codes') or {})))
    return result


def _roles(record):
    roles = {record['word']['path']: '完整Word', record['sheet']['path']: '流程表'}
    if record.get('standalone'):
        roles[record['standalone']['path']] = '独立简版Word'
    for item in record['templates']['items']:
        roles[item['path']] = '编号模板'
    return roles


def drift_report(root, record):
    """Read-only: registered vs live digests per object, with part-level index for the standalone Word."""
    fm = _fm(); roles = _roles(record); registered = record_files(record); out = []
    for rel, sha in registered.items():
        path = fm.safe(root, rel)
        if not path.is_file():
            out.append({'path': rel, 'role': roles[rel], 'state': '缺失', 'registered_sha256': sha, 'live_sha256': None})
            continue
        live = fm.digest(path)
        if live == sha:
            continue
        item = {'path': rel, 'role': roles[rel], 'state': '被修改', 'registered_sha256': sha, 'live_sha256': live}
        if rel == (record.get('standalone') or {}).get('path'):
            item['changed_parts'] = part_diff(path, record['standalone'].get('parts'))
        if rel == record['sheet']['path']:
            try:
                same = managed_digest(read_xlsx(path), record['sheet']['config'].get('manual_columns')) \
                    == record['sheet']['managed_sha256']
                item['state'] = '仅手工列变化（受管内容未变）' if same else '受管内容被修改'
            except (ValueError, KeyError, OSError):
                item['state'] = '无法解析'
        out.append(item)
    folder = fm.safe(root, template_root())
    if folder.is_dir():
        for p in sorted(folder.iterdir()):
            rel = template_root() + '/' + p.name
            if p.is_file() and rel not in registered and not p.name.startswith('~$'):
                out.append({'path': rel, 'role': '编号模板', 'state': '出现未登记文件', 'registered_sha256': None,
                            'live_sha256': fm.digest(p)})
    legacy = fm.safe(root, standalone_rel())
    if not record.get('standalone') and legacy.is_file():
        out.append({'path': standalone_rel(), 'role': '独立简版Word', 'state': '未登记旧版本（仅提示，不强制补登）',
                    'registered_sha256': None, 'live_sha256': fm.digest(legacy)})
    return out


def mirror_check(root, mirror, ledger):
    """Read-only comparison with the delayed sync mirror: lag is pending, an unknown digest is a conflict."""
    fm = _fm(); mirror = Path(mirror)
    record = ledger.get('compilation_companions')
    if not record:
        raise ValueError('台账未登记配套成果，无需核对同步副本')
    previous = {}; prior_ledger = None
    transaction = root / ledger['transaction'] / 'transaction.json'
    if transaction.is_file():
        data = fm.load(transaction)
        previous = data.get('companions_before') or {}
        prior_ledger = (data.get('records') or {}).get(fm.RECORDS[0])
    wanted = dict(record_files(record)); wanted[fm.RECORDS[0]] = fm.digest(root / fm.RECORDS[0])
    old = dict(previous); old[fm.RECORDS[0]] = prior_ledger
    matched, pending, conflict = 0, [], []
    for rel, sha in sorted(wanted.items()):
        path = mirror.joinpath(*rel.split('/'))
        if not path.is_file():
            pending.append({'path': rel, 'reason': '同步副本尚无此文件'}); continue
        live = fm.digest(path)
        if live == sha:
            matched += 1
        elif old.get(rel) is not None and live == old[rel]:
            pending.append({'path': rel, 'reason': '同步副本仍为上一版，等待同步'})
        else:
            conflict.append({'path': rel, 'mirror_sha256': live, 'expected_sha256': sha})
    if conflict:
        raise ValueError('同步副本出现既非新版也非上一版的内容，保留现场并核对冲突：'
                         + '；'.join(c['path'] for c in conflict[:6]))
    return {'complete': not pending, 'checked': len(wanted), 'matched': matched, 'pending': pending}


def template_sources(item):
    """Primary source first, then additional_sources; old single-source items stay valid."""
    return ([item['source']] if item.get('source') else []) + list(item.get('additional_sources') or [])


def _source_state(manifest, source):
    """'stale' when the source member left the ledger, became void/replaced or left the live compilation."""
    fm = _fm()
    doc = next((d for d in manifest['documents'] if d['id'] == source.get('doc_id')), None)
    member = next((m for m in (doc or {}).get('members', []) if m['sha256'] == source.get('member_sha256')), None)
    if (doc is None or member is None or doc['status'] in fm.VOID_STATUSES
            or (source.get('in_compilation') and not (doc['included'] and member.get('in_compilation')))):
        return 'stale'
    return 'ok'


def record_files(record):
    if not record:
        return {}
    files = {record['word']['path']: record['word']['sha256'], record['sheet']['path']: record['sheet']['sha256']}
    if record.get('standalone'):
        files[record['standalone']['path']] = record['standalone']['sha256']
    for item in record['templates']['items']:
        files[item['path']] = item['sha256']
    return files


def _source_file(root, value, label):
    fm = _fm()
    path = Path(value)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError(label + '候选文件不存在或不是绝对路径：' + str(value))
    if path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError(label + '候选文件须位于业务根之外的本批临时目录')
    fm.reject_office_owner_file(path)
    return path


def _templates(root, spec, previous, manifest, live, revision):
    fm = _fm()
    docs = {d['id']: d for d in manifest['documents']}
    prev = (previous or {}).get('templates', {'items': [], 'retired': []})
    retired = copy.deepcopy(prev.get('retired', []))
    retired_codes = {r['code'] for r in retired}
    if not spec.get('source_dir'):
        if not previous:
            raise ValueError('首次登记必须提供文件模板候选目录')
        if spec.get('retired') or spec.get('items'):
            raise ValueError('沿用模板时不得同时修改模板条目')
        items = copy.deepcopy(prev['items'])
        for item in items:
            path = fm.safe(root, item['path'])
            if not path.is_file():
                raise ValueError('已登记模板缺失：' + item['path'])
            item['_file'] = str(path)
        return items, retired, {}, 'reuse'
    folder = Path(spec['source_dir'])
    if not folder.is_absolute() or not folder.is_dir() or folder.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError('文件模板候选目录须为业务根之外的绝对路径')
    present = {}
    for p in sorted(folder.iterdir()):
        if not p.is_file() or p.is_symlink():
            raise ValueError('文件模板候选目录只能平铺普通文件：' + p.name)
        fm.reject_office_owner_file(p)
        present[p.name] = p
    items, codes, names, sources = [], set(), set(), {}
    for raw in spec.get('items', []):
        item = {k: raw.get(k) for k in ('code', 'file', 'title', 'kind', 'issuer', 'source', 'evidence')}
        if raw.get('additional_sources') is not None:
            item['additional_sources'] = raw['additional_sources']
        code, filename = item['code'], item['file']
        match = FILE_CODE.match(filename or '')
        if not re.fullmatch(r'T\d{3}', code or '') or not match or match.group(1) != code:
            raise ValueError('模板编号须为T加三位数字并作为文件名前缀：' + str(code))
        if code in codes or filename.casefold() in names:
            raise ValueError('模板编号或文件名重复：' + code)
        if code in retired_codes:
            raise ValueError('已停用模板编号不得复用：' + code)
        if fm.name(filename) != filename or len(filename.encode('utf-8')) > 255 \
                or Path(filename).suffix.lower() not in TEMPLATE_SUFFIXES:
            raise ValueError('模板文件名或格式不符合要求：' + filename)
        if filename not in present:
            raise ValueError('模板候选文件缺失：' + filename)
        if not str(item.get('title') or '').strip() or item.get('kind') not in KINDS \
                or not str(item.get('evidence') or '').strip():
            raise ValueError('模板必须写明名称、类型（' + '/'.join(KINDS) + '）及依据：' + code)
        if item['kind'] == '外部出具' and not str(item.get('issuer') or '').strip():
            raise ValueError('外部出具模板必须写明出具方：' + code)
        source = item.get('source')
        if item['kind'] in SOURCE_KINDS and not source:
            raise ValueError('原附件或原表抽取模板必须登记来源文书成员：' + code)
        def bind(entry):
            if not isinstance(entry, dict):
                raise ValueError('模板来源格式错误：' + code)
            doc = docs.get(entry.get('doc_id'))
            member = next((m for m in (doc or {}).get('members', []) if m['sha256'] == entry.get('member_sha256')), None)
            if member is None or not str(entry.get('locator') or '').strip():
                raise ValueError('模板来源不是台账中的真实成员或缺少定位：' + code + ' ' + str(entry.get('doc_id')))
            return {'doc_id': doc['id'], 'member_sha256': member['sha256'], 'locator': entry['locator'],
                    'in_compilation': bool(doc['included'] and member.get('in_compilation'))}
        if source:
            item['source'] = bind(source)
        if 'additional_sources' in item:
            extra = item.pop('additional_sources')
            if not isinstance(extra, list):
                raise ValueError('additional_sources须为列表：' + code)
            bound = [bind(entry) for entry in extra]
            seen = set()
            for entry in ([item['source']] if item.get('source') else []) + bound:
                key = (entry['doc_id'], entry['member_sha256'])
                if key in seen:
                    raise ValueError('模板来源重复：' + code + ' ' + entry['doc_id'])
                seen.add(key)
            if bound:
                item['additional_sources'] = bound
        codes.add(code); names.add(filename.casefold())
        item['path'] = template_root() + '/' + filename
        item['sha256'] = fm.digest(present[filename]); item['_file'] = str(present[filename])
        sources[item['path']] = str(present[filename])
        items.append(item)
    extra = sorted(set(present) - {i['file'] for i in items})
    if extra:
        raise ValueError('模板候选目录含未登记文件：' + '、'.join(extra))
    internal_bytes = {i['sha256']: i['code'] for i in items if i['kind'] != '外部出具'}
    for item in items:
        if item['kind'] == '外部出具' and item['sha256'] in internal_bytes:
            raise ValueError('外部出具模板不得与内部文件字节相同（只换标签不构成外部出具）：' + item['code']
                             + ' 与 ' + internal_bytes[item['sha256']])
    changes = {c.get('code'): c for c in spec.get('kind_changes') or []}
    for old in prev['items']:
        now = next((i for i in items if i['code'] == old['code']), None)
        if now is None or now['kind'] == old['kind'] or '外部出具' not in (now['kind'], old['kind']):
            continue
        if not str((changes.pop(old['code'], None) or {}).get('reason', '')).strip():
            raise ValueError('模板类型由「' + old['kind'] + '」改为「' + now['kind'] + '」须在kind_changes写明原因：' + old['code'])
        if now['sha256'] == old['sha256']:
            raise ValueError('只更换类型标签而文件字节未变，不予接受：' + old['code'])
    if changes:
        raise ValueError('kind_changes仅用于内部/外部出具互转，含未登记或不适用的编号：' + '、'.join(sorted(map(str, changes))))
    requested = {}
    for r in spec.get('retired', []):
        if not str(r.get('reason', '')).strip():
            raise ValueError('停用模板必须说明原因：' + str(r.get('code')))
        requested[r['code']] = r['reason']
    for old in prev['items']:
        if old['code'] in codes:
            requested.pop(old['code'], None); continue
        if old['code'] not in requested:
            raise ValueError('已登记模板不得无说明删除，请在retired写明原因：' + old['code'])
        retired.append({'code': old['code'], 'title': old['title'], 'last_path': old['path'],
                        'last_sha256': old['sha256'], 'reason': requested.pop(old['code']), 'revision': revision})
    if requested:
        raise ValueError('停用清单含未登记或仍在使用的编号：' + '、'.join(sorted(requested)))
    clean = [{k: v for k, v in i.items() if not k.startswith('_')} for i in items]
    action = 'create' if not previous else ('reuse' if clean == prev['items'] and not spec.get('retired') else 'update')
    return items, retired, sources, action


def _drift(root, previous, live, accepted):
    """Return accepted drift; reject unknown or modified files except sheet manual-only edits (checked later)."""
    registered = record_files(previous)
    accepted_out = []
    for rel in sorted(set(live) | set(registered)):
        if live.get(rel) == registered.get(rel):
            continue
        if previous and rel == previous['sheet']['path'] and rel in live:
            continue
        entry = accepted.get(rel)
        if entry is not None and entry.get('sha256') == live.get(rel) and str(entry.get('reason', '')).strip():
            accepted_out.append({'path': rel, 'sha256': live.get(rel), 'registered_sha256': registered.get(rel),
                                 'reason': entry['reason']})
            continue
        state = '缺失' if rel not in live else ('未登记同名文件' if rel not in registered else '被修改')
        raise ValueError('正式配套成果' + state + '，须核对后以accept_drift确认（路径、sha256现物与原因缺一不可，确认后再变须重新确认）：'
                         + rel + '；现物摘要 ' + str(live.get(rel))[:16] + '，登记摘要 ' + str(registered.get(rel))[:16])
    return accepted_out


def prepare_record(root, manifest, old, spec):
    """Validate candidate Word/sheet/templates against the laid-out candidate ledger."""
    fm = _fm()
    if not manifest.get('compilation_companions_required'):
        raise ValueError('候选台账未启用compilation_companions_required')
    previous = (old or {}).get('compilation_companions')
    if (old or {}).get('compilation_companions_required') and not previous:
        raise ValueError('正式台账已启用配套成果但缺少登记，停止核对')
    check_locks(root)
    st_spec = spec.get('standalone')
    prev_st = (previous or {}).get('standalone')
    live = scan_live(root, [standalone_rel()] if (st_spec or prev_st) else [])
    accepted = {}
    for entry in spec.get('accept_drift', []):
        fm.safe(root, entry['path']); accepted[entry['path']] = entry
    accepted_drift = _drift(root, previous, live, accepted)
    revision = datetime.now(CST)
    total, detail = basis(manifest)
    effect = impact(manifest, previous)
    review = copy.deepcopy(spec.get('review') or {})

    items, retired, sources, template_action = _templates(
        root, spec.get('templates') or {}, previous, manifest, live, revision.isoformat(timespec='seconds'))
    layout = target_index(manifest, [i['path'] for i in items])
    if previous:
        reviewed = {r['code']: r.get('conclusion', '') for r in review.get('templates', [])}
        identity = lambda i: (i['sha256'], [(x['doc_id'], x['member_sha256']) for x in template_sources(i)])
        before = {p['code']: identity(p) for p in previous['templates']['items']}
        changed = {i['code'] for i in items if before.get(i['code']) != identity(i)}
        for code in effect['templates']['stale'] + effect['templates']['review']:
            if code in {i['code'] for i in items} and code not in changed and not str(reviewed.get(code, '')).strip():
                raise ValueError('来源文书变化，模板须更新、停用或写复核结论：' + code)

    s = spec.get('sheet') or {}
    if s.get('source'):
        sheet_path = _source_file(root, s['source'], '流程表')
        config = {k: copy.deepcopy(s.get(k)) for k in ('business_sheets', 'index_sheet', 'reference_columns',
                                                         'row_rules', 'manual_columns', 'row_key_columns')}
        if s.get('source_index'):
            config['source_index'] = copy.deepcopy(s['source_index'])
        if not config['business_sheets'] or not config['index_sheet']:
            raise ValueError('流程表必须声明business_sheets与index_sheet')
    else:
        if not previous:
            raise ValueError('首次登记必须提供流程表候选')
        sheet_path = fm.safe(root, previous['sheet']['path'])
        config = copy.deepcopy(previous['sheet']['config'])
        if s.get('retired_source_codes'):
            raise ValueError('沿用流程表时不得停用文件编号')
    book = read_xlsx(sheet_path)
    sheet_info = validate_sheet(book, config, layout, items)
    source_index = validate_source_index(
        book, config.get('source_index'), layout, manifest, (previous or {}).get('sheet', {}).get('source_index'),
        s.get('retired_source_codes'), revision.isoformat(timespec='seconds'))
    managed = managed_digest(book, config.get('manual_columns'))
    per_sheet = sheet_digests(book, config.get('manual_columns'))
    sheet_sha = fm.digest(sheet_path)
    manual_count, manual_edits = 0, False
    rel = sheet_rel()
    if s.get('source'):
        if rel in live:
            if s.get('base_sha256') != live[rel]:
                raise ValueError('流程表候选必须基于当前正式表（base_sha256须等于其实际SHA）')
            live_book = read_xlsx(fm.safe(root, rel))
            keep = copy.deepcopy(config)
            if previous:
                keep['manual_columns'] = previous['sheet']['config'].get('manual_columns') or {}
            manual_count = check_manual_preserved(live_book, book, keep, s.get('manual_overrides'))
        sheet_action = 'create' if not previous else ('reuse' if previous['sheet']['sha256'] == sheet_sha else 'update')
        if sheet_action != 'reuse':
            sources[rel] = str(sheet_path)
    else:
        if live.get(rel) != previous['sheet']['sha256']:
            if managed != previous['sheet']['managed_sha256']:
                raise ValueError('正式流程表受管内容（含材料列或链接）被修改，须核对后提供新候选')
            manual_edits = True
        old_links = {(l['cell'], l['target']): (l['doc_id'], l['member_sha256']) for l in previous['sheet']['source_links']}
        for link in sheet_info['source_links']:
            key = (link['cell'], link['target'])
            if key in old_links and old_links[key] != (link['doc_id'], link['member_sha256']):
                raise ValueError('流程表源文件链接指向了不同文书，须重新生成：' + link['cell'])
        if effect['sheet']['regenerate']:
            raise ValueError('流程表引用的文书已作废、替代、移出或链接失效，须提供新候选：'
                             + '；'.join(effect['sheet']['stale_links'][:4] + effect['sheet']['stale_refs'][:4]))
        reviewed = set((review.get('sheet') or {}).get('doc_ids', []))
        missing = sorted(set(effect['sheet']['review_docs']) - reviewed)
        if missing or (effect['sheet']['review_docs'] and not str((review.get('sheet') or {}).get('conclusion', '')).strip()):
            raise ValueError('台账变化须复核流程表，在review.sheet列出并写结论：' + '、'.join(missing))
        sheet_action = 'review' if effect['sheet']['review_docs'] else 'reuse'
        sheet_sha = previous['sheet']['sha256'] if not manual_edits else live[rel]

    w = spec.get('word') or {}
    outside = []
    if w.get('source'):
        word_path = _source_file(root, w['source'], '完整Word')
        if w.get('built_from_sheet_sha256') != fm.digest(sheet_path):
            raise ValueError('完整Word须基于最终流程表制作（built_from_sheet_sha256不一致）')
        coverage, sections = w.get('coverage') or [], w.get('sections') or []
        consumed = word_sheets(book, w.get('sheets'))
    else:
        if not previous:
            raise ValueError('首次登记必须提供完整Word候选')
        consumed = previous['word'].get('sheets')
        if 'sheets' in w and w['sheets'] != consumed:
            raise ValueError('改变完整Word收录的工作表须提供新Word候选')
        consumed = word_sheets(book, consumed) if consumed is not None else None
        word_managed = managed_digest(book, config.get('manual_columns'), consumed)
        if previous['word']['basis'] != total or previous['word']['sheet_managed_sha256'] != word_managed:
            old_sheets = previous['sheet'].get('managed_sheets') or {}
            changed_sheets = [n for n, d in per_sheet.items()
                              if old_sheets and old_sheets.get(n) != d and (consumed is None or n in consumed)]
            raise ValueError('入编文书、成员、排序或完整Word收录的流程表工作表受管内容变化，完整Word须重新制作：'
                             + '、'.join((effect.get('word', {}).get('documents', []) + changed_sheets)[:8]))
        word_path = fm.safe(root, previous['word']['path'])
        coverage, sections = previous['word']['coverage'], previous['word'].get('sections', [])
        if consumed is not None and previous['sheet'].get('managed_sheets'):
            outside = sorted(n for n, d in per_sheet.items()
                             if n not in consumed and previous['sheet']['managed_sheets'].get(n) != d)
    word_managed = managed_digest(book, config.get('manual_columns'), consumed)
    standalone, standalone_action, standalone_state = None, None, None
    if st_spec or prev_st:
        st_config = standalone_config(st_spec, prev_st)
        st_managed = managed_digest(book, config.get('manual_columns'), [st_config['sheet']])
        if st_spec and st_spec.get('source'):
            st_path = _source_file(root, st_spec['source'], '独立简版Word')
            if st_spec.get('built_from_sheet_sha256') != fm.digest(sheet_path):
                raise ValueError('独立简版Word须基于最终流程表制作（built_from_sheet_sha256不一致）')
        else:
            if prev_st['sheet_managed_sha256'] != st_managed:
                raise ValueError('软件开发节点、材料名称或链接的受管内容变化，独立简版Word须与Excel、完整Word同批重新制作（'
                                 '在spec.standalone提供新候选）')
            st_path = fm.safe(root, prev_st['path'])
        fresh = bool(st_spec and st_spec.get('source'))
        check_material_targets(st_config, layout)
        st_manual = set((config.get('manual_columns') or {}).get(st_config['sheet'], [])) & set(st_config['columns'])
        st_nodes = expected_nodes(book, st_config)
        st_summary = validate_standalone(
            st_path, st_nodes, st_config, layout, manual=st_manual, fresh=fresh,
            snapshot=None if fresh else prev_st.get('manual_snapshot'),
            templates={i['code']: i['path'] for i in items},
            sources={c: v['target'] for c, v in ((source_index or {}).get('codes') or {}).items()},
            external_paths={i['path'] for i in items if i['kind'] == '外部出具'})
        st_sha = fm.digest(st_path)
        standalone_action = 'create' if not prev_st else (
            'reuse' if prev_st['sha256'] == st_sha and live.get(standalone_rel()) == st_sha else 'update')
        if standalone_action != 'reuse' and st_spec and st_spec.get('source'):
            sources[standalone_rel()] = str(st_path)
        standalone = {'path': standalone_rel(), 'sha256': st_sha, 'config': st_config, 'sheet_managed_sha256': st_managed,
                      'built_from_sheet_sha256': (st_spec or {}).get('built_from_sheet_sha256')
                      if standalone_action != 'reuse' else prev_st.get('built_from_sheet_sha256'),
                      'parts': docx_parts(st_path), **st_summary,
                      'manual_snapshot': manual_snapshot(st_nodes, st_manual) if fresh else prev_st.get('manual_snapshot')}
        if standalone['manual_snapshot'] is None:
            del standalone['manual_snapshot']
        standalone_state = {'registered': True, 'action': standalone_action, **st_summary}
    else:
        legacy = fm.safe(root, standalone_rel())
        standalone_state = {'registered': False, 'legacy_unregistered_present': legacy.is_file(),
                            'legacy_sha256': fm.digest(legacy) if legacy.is_file() else None,
                            'note': '未登记，沿用历史行为；需要时随spec.standalone补登'}
    effect['standalone'] = dict(
        standalone_state, requested=bool(st_spec),
        sheet=(standalone or {}).get('config', {}).get('sheet'),
        rebuild_required=bool(prev_st and prev_st['sheet_managed_sha256'] != (standalone or {}).get('sheet_managed_sha256')))
    old_refs = (previous or {}).get('sheet', {}).get('template_refs') or {}
    effect['sheet_template_refs_changed'] = sorted(c for c in set(old_refs) | set(sheet_info['template_refs'])
                                                   if old_refs.get(c) != sheet_info['template_refs'].get(c)) \
        if previous else []
    info = read_docx(word_path)
    coverage, file_links, web = validate_word(info, coverage, sections, manifest, layout)
    word_sha = fm.digest(word_path)
    word_action = 'create' if not previous else ('reuse' if previous['word']['sha256'] == word_sha else 'update')
    if word_action == 'reuse' and outside:
        word_action = 'review'  # sheets the Word does not reproduce changed; Word kept after scope check
    if word_action != 'reuse' and w.get('source'):
        sources[word_rel()] = str(word_path)

    record = {
        'schema_version': 1, 'profile': PROFILE, 'revision': revision.isoformat(timespec='seconds'),
        'revision_date': revision.date().isoformat(), 'documents_basis': total, 'documents_basis_detail': detail,
        'documents_content_detail': {d['id']: doc_content(d) for d in manifest['documents']},
        'word': {'path': word_rel(), 'sha256': word_sha, 'basis': total, 'sheet_managed_sha256': word_managed,
                 'coverage': coverage, 'sections': copy.deepcopy(sections), 'bookmarks': len(info['bookmarks']),
                 'internal_links': len(info['anchors']), 'file_links': file_links, 'web_links': web,
                 'embeddings': info['embeddings'], 'media': info['media']},
        'sheet': {'path': rel, 'sha256': sheet_sha, 'managed_sha256': managed, 'managed_sheets': per_sheet,
                  'config': config,
                  'template_refs': sheet_info['template_refs'], 'source_links': sheet_info['source_links'],
                  'web_links': sheet_info['web_links'], 'reviewed_basis': total,
                  'base_sha256': s.get('base_sha256') if s.get('source') else (previous or {}).get('sheet', {}).get('base_sha256'),
                  'preserved_manual_values': manual_count},
        'templates': {'dir': template_root(), 'items': [{k: v for k, v in i.items() if not k.startswith('_')} for i in items],
                      'retired': retired},
        'review': review, 'accepted_drift': accepted_drift,
    }
    if consumed is not None:
        record['word']['sheets'] = consumed
    if source_index is not None:
        record['sheet']['source_index'] = source_index
    if standalone is not None:
        record['standalone'] = standalone
    actions = {'word': word_action, 'sheet': sheet_action, 'templates': template_action}
    if standalone is not None:
        actions['standalone'] = standalone_action
    if previous and _same(record, previous):
        record = copy.deepcopy(previous)
    return {'record': record, 'sources': sources, 'live_before': live, 'actions': actions, 'impact': effect,
            'manual_edits': manual_edits, 'standalone_state': standalone_state,
            'word_scope': {'sheets': consumed, 'outside_sheet_changes': outside}}


def _same(a, b):
    """Equal apart from revision stamps: nothing to commit."""
    strip = lambda r: {k: v for k, v in r.items() if k not in ('revision', 'revision_date', 'review')}
    return strip(a) == strip(b)


def prepare(root, manifest_path, spec_path):
    fm = _fm()
    manifest = fm.load(manifest_path); spec = fm.load(spec_path)
    out, _, _ = fm.make_plan(root, manifest)
    old = fm.load(root / fm.RECORDS[0]) if (root / fm.RECORDS[0]).exists() else None
    candidate = prepare_record(root, out, old, spec)
    manifest['compilation_companions_candidate'] = candidate
    fm.save(manifest_path, manifest)
    record = candidate['record']
    return {'prepared': True, 'actions': candidate['actions'], 'impact': candidate['impact'],
            'word_documents': len(record['word']['coverage']), 'templates': len(record['templates']['items']),
            'retired_templates': len(record['templates']['retired']),
            'sheet_template_refs': sum(len(v) for v in record['sheet']['template_refs'].values()),
            'sheet_source_links': len(record['sheet']['source_links']),
            'preserved_manual_values': record['sheet'].get('preserved_manual_values', 0),
            'word_scope': candidate['word_scope'], 'standalone': candidate['standalone_state'],
            'new_files': sorted(candidate['sources'])}


# ---------------------------------------------------------------- transaction hooks

def transition(root, manifest, old=None):
    """Read-only decision used by preview/apply; returns None when companions are not enabled."""
    fm = _fm()
    previous = (old or {}).get('compilation_companions')
    if (old or {}).get('compilation_companions_required') and not manifest.get('compilation_companions_required'):
        raise ValueError('不得取消已经启用的完整Word、流程表与文件模板维护')
    candidate = manifest.get('compilation_companions_candidate')
    if not manifest.get('compilation_companions_required'):
        if candidate:
            raise ValueError('候选含配套成果但未启用compilation_companions_required')
        return None
    total, _ = basis(manifest)
    if not candidate:
        if not previous:
            raise ValueError('启用配套成果维护前须先运行prepare-companions')
        if previous['documents_basis'] != total:
            effect = impact(manifest, previous)
            raise ValueError('入编文书变化影响完整Word、流程表或模板，须先运行prepare-companions：'
                             + json.dumps(effect, ensure_ascii=False))
        live = scan_live(root, record_files(previous))
        _drift(root, previous, live, {})
        verify_live(root, manifest, previous, live)
        reuse = {'word': 'reuse', 'sheet': 'reuse', 'templates': 'reuse'}
        if previous.get('standalone'):
            reuse['standalone'] = 'reuse'
        return {'action': 'reuse', 'record': copy.deepcopy(previous), 'before': live, 'after': live, 'sources': {},
                'actions': reuse}
    record = candidate['record']
    if record.get('profile') != PROFILE or record['documents_basis'] != total:
        raise ValueError('配套成果候选不是基于当前候选台账准备，须重新运行prepare-companions')
    check_locks(root)
    live = scan_live(root, set(candidate['live_before']) | set(record_files(record)))
    if live != candidate['live_before']:
        changed = sorted(r for r in set(live) | set(candidate['live_before']) if live.get(r) != candidate['live_before'].get(r))
        raise ValueError('准备候选后正式配套成果发生变化（精确确认后再次漂移），须重新核对：' + '、'.join(changed[:6]))
    after = record_files(record)
    for rel, source in candidate['sources'].items():
        path = Path(source)
        if rel not in after or not path.is_absolute() or path.is_symlink() or not path.is_file() \
                or fm.digest(path) != after[rel]:
            raise ValueError('配套成果候选文件缺失或内容变化：' + rel)
    for rel, sha in after.items():
        if rel not in candidate['sources'] and live.get(rel) != sha:
            raise ValueError('配套成果缺少候选来源：' + rel)
    actions = candidate['actions']
    changed = candidate['sources'] or set(live) != set(after) or record != previous
    action = 'reuse' if not changed else ('create' if not previous else 'update')
    return {'action': action, 'record': copy.deepcopy(record), 'before': live, 'after': after,
            'sources': dict(candidate['sources']), 'actions': actions}


def stage(plan, stage_dir):
    fm = _fm()
    for rel, source in plan['sources'].items():
        target = Path(stage_dir) / rel; target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if fm.digest(target) != plan['after'][rel]:
            raise ValueError('配套成果暂存校验失败：' + rel)


def backup(root, plan, backup_dir):
    fm = _fm()
    for rel, sha in plan['before'].items():
        source = fm.safe(root, rel)
        if not source.is_file() or fm.digest(source) != sha:
            raise ValueError('原配套成果已变化，停止提交：' + rel)
        target = Path(backup_dir) / rel; target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if fm.digest(target) != sha:
            raise ValueError('配套成果备份校验失败：' + rel)


def commit(root, transaction, plan):
    """Move superseded files into replaced/, then atomically rename staged files into place."""
    fm = _fm()
    before, after = plan['before'], plan['after']
    for rel, sha in before.items():
        if after.get(rel) != sha:
            retained = Path(transaction) / 'replaced' / rel; retained.parent.mkdir(parents=True, exist_ok=True)
            fm.safe(root, rel).rename(retained)
    for rel, sha in after.items():
        if before.get(rel) == sha:
            continue
        target = fm.safe(root, rel)
        if target.exists():
            raise ValueError('配套成果目标出现事务外新文件，拒绝覆盖：' + rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        (Path(transaction) / 'stage' / rel).rename(target)


def check_recoverable(root, transaction, record):
    fm = _fm()
    before, after = record.get('companions_before') or {}, record.get('companions_after') or {}
    if not before and not after:
        return
    for rel, sha in scan_live(root, set(before) | set(after)).items():
        if sha not in (before.get(rel), after.get(rel)):
            raise ValueError('发现配套成果事务之外的新改动，停止恢复：' + rel)
    for rel, sha in before.items():
        copy_path = Path(transaction) / 'before' / rel
        fm.check_backup_path(Path(transaction) / 'before', copy_path)  # 先逐级判形态，再摘要
        if fm.digest(copy_path) != sha:
            raise ValueError('配套成果恢复备份损坏：' + rel)


def restore(root, transaction, record, evidence, observed=None, taken=None, done=None, identities=None):
    """Put the registered companions back. Each file is re-checked against its observed digest when moved
    (the bytes actually moved are verified) and written back without overwriting anything new."""
    fm = _fm()
    before, after = record.get('companions_before') or {}, record.get('companions_after') or {}
    observed = scan_live(root, set(before) | set(after)) if observed is None else observed
    taken = [] if taken is None else taken; done = [] if done is None else done
    for rel in sorted(set(before) | set(after)):
        if observed.get(rel) != before.get(rel):
            fm.take_file(root, rel, observed.get(rel), Path(evidence), taken)
            if rel in before:
                fm.put_file(root, rel, Path(transaction) / 'before' / rel, Path(evidence), before[rel], Path(transaction) / 'before', identities)
        done.append(rel)
    if (before or after) and scan_live(root, set(before) | set(after)) != before:
        raise ValueError('配套成果恢复后验证失败，保留现场')


def note_line(plan):
    if not plan:
        return ''
    words = {'create': '新增', 'update': '更新', 'review': '经复核沿用', 'reuse': '沿用'}
    record = plan['record']; actions = plan['actions']
    line = (f"完整Word与流程表——完整Word{words[actions['word']]}；流程表{words[actions['sheet']]}；"
            f"文件模板{words[actions['templates']]}，现有{len(record['templates']['items'])}份")
    retired = [r for r in record['templates']['retired'] if r.get('revision') == record['revision']]
    if retired:
        line += f"，停用{len(retired)}份"
    if 'standalone' in actions:
        line += f"；独立简版Word{words[actions['standalone']]}"
    return line + '。\n'


# ---------------------------------------------------------------- verify

def verify_live(root, manifest, record, live, summary=None):
    """Re-check links, references and coverage of the registered files against the current ledger."""
    fm = _fm()
    items = record['templates']['items']
    layout = target_index(manifest, [i['path'] for i in items])
    book = read_xlsx(fm.safe(root, record['sheet']['path']))
    validate_sheet(book, record['sheet']['config'], layout, items)
    index = validate_source_index(book, record['sheet']['config'].get('source_index'), layout, manifest,
                                  record['sheet'].get('source_index'))
    if index is not None and {k: {f: v[f] for f in ('doc_id', 'member_sha256')} for k, v in index['codes'].items()} != \
            {k: {f: v[f] for f in ('doc_id', 'member_sha256')} for k, v in record['sheet']['source_index']['codes'].items()}:
        raise ValueError('正式流程表文件编号与登记映射不一致')
    manual = live.get(record['sheet']['path']) != record['sheet']['sha256']
    if manual and managed_digest(book, record['sheet']['config'].get('manual_columns')) != record['sheet']['managed_sha256']:
        raise ValueError('正式流程表受管内容（含材料列或链接）被修改')
    info = read_docx(fm.safe(root, record['word']['path']))
    validate_word(info, record['word']['coverage'], record['word'].get('sections'), manifest, layout)
    if record.get('standalone'):
        st = record['standalone']
        st_manual = set((record['sheet']['config'].get('manual_columns') or {}).get(st['config']['sheet'], [])) \
            & set(st['config']['columns'])
        verified = validate_standalone(
            fm.safe(root, st['path']), expected_nodes(book, st['config']), st['config'], layout, manual=st_manual,
            fresh=False, snapshot=st.get('manual_snapshot'),
            templates={i['code']: i['path'] for i in items},
            sources={c: v['target'] for c, v in ((record['sheet'].get('source_index') or {}).get('codes') or {}).items()},
            external_paths={i['path'] for i in items if i['kind'] == '外部出具'})
        if summary is not None:
            summary['standalone'] = verified
    return manual


def verify(root, manifest):
    if manifest.get('compilation_companions') and not manifest.get('compilation_companions_required'):
        raise ValueError('已登记配套成果不得绕过维护核验')
    if not manifest.get('compilation_companions_required'):
        return {}
    record = manifest.get('compilation_companions')
    if not record:
        raise ValueError('已启用完整Word、流程表与文件模板维护但未登记')
    total, _ = basis(manifest)
    if record['documents_basis'] != total or record['word']['basis'] != total:
        raise ValueError('完整Word、流程表或模板落后于当前台账，须prepare-companions后提交')
    check_locks(root, record)
    registered = record_files(record); live = scan_live(root, registered)
    for rel in sorted(set(live) | set(registered)):
        if live.get(rel) != registered.get(rel) and not (rel == record['sheet']['path'] and rel in live):
            state = '缺失' if rel not in live else ('出现未登记文件' if rel not in registered else '被修改')
            raise ValueError('配套成果' + state + '：' + rel + '；现物摘要 ' + str(live.get(rel))[:16]
                             + '，登记摘要 ' + str(registered.get(rel))[:16])
    detail = {}
    manual = verify_live(root, manifest, record, live, detail)
    for item in record['templates']['items']:
        for source in template_sources(item):
            doc = next((d for d in manifest['documents'] if d['id'] == source['doc_id']), None)
            if doc is None or not any(m['sha256'] == source['member_sha256'] for m in doc['members']):
                raise ValueError('模板登记来源不在台账中：' + item['code'] + ' ' + source['doc_id'])
    result = {'companions_verified': True, 'word_documents': len(record['word']['coverage']),
              'templates': len(record['templates']['items']), 'sheet_manual_edits': manual}
    if record.get('standalone'):
        result['standalone_verified'] = {'nodes': record['standalone']['nodes'], 'names': record['standalone']['names']}
        verified = detail.get('standalone') or {}
        if verified.get('link_binding') == 'uncovered-legacy' or verified.get('format') == 'legacy-unspecified':
            result['standalone_uncovered'] = {'format': verified.get('format'), 'link_binding': verified.get('link_binding'),
                                              'unbound_cell_links': verified.get('unbound_cell_links', 0)}
    return result
