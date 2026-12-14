"""Lossless archive manager; optional reviewed PDF books use the bundled PDF runtime.

Live companion outputs (complete Word, process sheet, numbered templates) are
validated by companions.py (standard library) and committed in the same transaction.
"""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
from datetime import datetime

ARCHIVES = ['1、国家局信息化管理相关文件', '2、总队（省）信息化管理相关文件',
            '3、支队信息化管理相关文件', '4、市数据局和市财政局信息化相关文件', '5、其他杂项文件']
COLLECTION = '0、网络安全和信息化工作文件汇编'
LIVE = COLLECTION + '/0、文件汇编实时更新版本'
SECTIONS = ['1、消防内部文件', '2、地方相关文件', '3、其他']
MANAGED = ARCHIVES + [LIVE + '/' + p for p in SECTIONS]
LEVELS = ['国家局', '总队', '支队', '国家', '省', '市', '其他']
BUSINESS = ['综合管理及总体指导', '组织职责', '规划立项', '预算经费', '采购审计',
            '建设实施', '评审验收与档案', '运行维护', '绩效评价', '停用退出', '网络安全', '数据管理', '其他']
STATUSES = ['现行', '历史留存', '征求意见稿', '已作废', '已替代', '待核实', '临时材料']
VOID_STATUSES = {'已作废', '已替代'}
VOID_PREFIX = '【作废】'
MGMT = '归档管理'
RECORDS = [MGMT + '/文件台账.json', MGMT + '/当前目录.txt', MGMT + '/待核实事项.txt']
OFFICE_SUFFIXES = {'.doc', '.docx', '.docm', '.xls', '.xlsx', '.xlsm', '.xlsb',
                   '.ppt', '.pptx', '.pptm', '.wps', '.et', '.dps'}


def digest(p):
    with open(p, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def load(p):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'))


def save(p, value):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    temp = p.with_name(p.name + '.tmp')
    temp.write_bytes(json_bytes(value))
    os.replace(temp, p)


def txt(p, value):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(txt_bytes(value))


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def txt_bytes(value):
    return b'\xef\xbb\xbf' + value.encode('utf-8')


def sha_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def safe(root, rel):
    if not isinstance(rel, str) or not rel or '\\' in rel or ':' in rel:
        raise ValueError('路径必须为相对路径：' + str(rel))
    parts = PurePosixPath(rel).parts
    if rel.startswith('/') or '..' in parts or '.' in parts:
        raise ValueError('路径越界：' + rel)
    p = root.joinpath(*parts)
    cursor = root
    for part in parts:  # 先逐级 lstat 判链接/重解析点，再做路径解析：解析不会穿过链接去读目标
        cursor /= part
        if shape(cursor) == 'link' or cursor.is_symlink() or (hasattr(cursor, 'is_junction') and cursor.is_junction()):
            raise ValueError('拒绝重解析点：' + rel)
    if not p.resolve().is_relative_to(root.resolve()):
        raise ValueError('路径越界：' + rel)
    return p


def reject_office_owner_file(path):
    if path.name.startswith('~$') and path.suffix.lower() in OFFICE_SUFFIXES:
        raise ValueError('检测到 Office 临时锁文件，请保存并关闭对应文档后重试，位置 ' + str(path)
                         + '；受阻命令：prepare、preview、verify、apply，候选加工可在业务根外继续，不删锁、不绕过')


def walk_entries(root, folder):
    """Recovery-only traversal: the shape of every entry is judged with lstat before anything below it is opened,
    so a junction, other reparse point, symlink or special object is refused in place and its target is never
    listed or read. Returns (path, is_dir) sorted like the Path-wise order of the old rglob scan."""
    found, stack = [], [Path(folder)]
    while stack:
        current = stack.pop()
        with os.scandir(current) as entries:
            names = [entry.path for entry in entries]
        for name in names:
            kind = shape(name)
            where = Path(name).relative_to(root).as_posix()
            if kind == 'dir':
                found.append((Path(name), True)); stack.append(Path(name))
            elif kind == 'file':
                found.append((Path(name), False))
            else:
                raise ValueError('经管目录内含不支持的对象（' + kind + '：链接、联接等重解析点或特殊对象），在打开前拒绝，'
                                 '未移动任何对象、不读取其目标，受管位置：' + where)
    return sorted(found, key=lambda item: item[0])


def scan(root, prefixes, strict=False):
    """Digest every file below the prefixes. strict (recovery): judge each entry's shape before descending."""
    files = {}
    for prefix in prefixes:
        folder = safe(root, prefix)
        if strict:
            kind = shape(folder)
            if kind == 'missing':
                continue
            if kind != 'dir':
                raise ValueError('受管位置被不明对象占用（' + kind + '），未移动任何对象，该对象保持原位，须人工核定：' + prefix)
            walked = walk_entries(root, folder)
        else:
            if not folder.exists():
                continue
            walked = [(p, p.is_dir()) for p in sorted(folder.rglob('*'))]
        for p, is_dir in walked:
            rel = p.relative_to(root).as_posix()
            safe(root, rel)
            if not is_dir and p.is_file():
                reject_office_owner_file(p)
                files[rel] = digest(p)
    return files


def protected(root, strict=False):
    paths = []
    collection = safe(root, COLLECTION)
    if collection.exists():
        paths += [p.relative_to(root).as_posix() for p in collection.iterdir()
                  if (shape(p) in ('dir', 'link') if strict else p.is_dir()) and p.name != '0、文件汇编实时更新版本']
    paths += [p.relative_to(root).as_posix() for p in root.iterdir()
              if (shape(p) in ('dir', 'link') if strict else p.is_dir()) and p.name.startswith('9、')]
    return scan(root, paths, strict)


def verify_protected_history(root, recorded, current, relocations=None):
    """Accept explicitly recorded path relocations only when every old byte is preserved."""
    relocations = relocations or {}
    for old, new in relocations.items():
        safe(root, old); safe(root, new)
        if not any(p == old or p.startswith(old + '/') for p in recorded):
            raise ValueError('迁移映射没有对应历史文件：' + old)
    mapped = set()
    for old, sha in recorded.items():
        matches = [prefix for prefix in relocations if old == prefix or old.startswith(prefix + '/')]
        if len(matches) > 1:
            raise ValueError('专项迁移映射重叠：' + old)
        new = relocations[matches[0]] + old[len(matches[0]):] if matches else old
        if new in mapped:
            raise ValueError('专项迁移目标重复：' + new)
        mapped.add(new)
        if current.get(new) != sha:
            raise ValueError('既有固定文件缺失或内容变化：' + new)


def name(s):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '＿', str(s)).strip().rstrip('. ')
    if not s or s in ('.', '..'):
        raise ValueError('文件名为空')
    return s


def stem(d, use_short=True):
    if use_short and d.get('short_title'):
        return name(f"[{d['level']}][{d['topic']}] {d['short_title']}")
    title = d['title']
    suffix = d.get('number') or d.get('date')
    return name(f"[{d['level']}][{d['topic']}] {title}" + (f'（{suffix}）' if suffix else ''))


def archive_stem(d):
    return (VOID_PREFIX if d['status'] in VOID_STATUSES else '') + stem(d)


def sort_key(d):
    date = d.get('date', '')
    return (LEVELS.index(d['level']), BUSINESS.index(d['business']),
            -int(date.replace('-', '')) if date else 0, stem(d, use_short=False), d['id'])


def validate(root, manifest):
    if manifest.get('schema_version') != 1:
        raise ValueError('不支持的台账版本')
    ids = set(); hashes = set()
    for d in manifest['documents']:
        if not d.get('id') or d['id'] in ids:
            raise ValueError('文书 id 缺失或重复')
        ids.add(d['id'])
        if 'short_title' in d and (not isinstance(d['short_title'], str) or not d['short_title'].strip()):
            raise ValueError('短名必须为非空文字：' + d['id'])
        if (d['level'] not in LEVELS or d['business'] not in BUSINESS
                or d['status'] not in STATUSES or d['archive_category'] not in range(1, 6)
                or d['section'] not in range(1, 4)):
            raise ValueError('分类或状态无效：' + d['id'])
        category = {'国家局': 1, '总队': 2, '省': 2, '支队': 3, '市': 4, '国家': 5, '其他': 5}
        if category[d['level']] != d['archive_category']:
            raise ValueError('层级与分类不一致：' + d['id'])
        if d.get('date'):
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', d['date']):
                raise ValueError('日期格式错误：' + d['id'])
            datetime.strptime(d['date'], '%Y-%m-%d')
        if not any(m['role'] == 'main' for m in d['members']):
            raise ValueError('缺少主文：' + d['id'])
        if d['included'] and not any(m['role'] == 'main' and m['in_compilation'] for m in d['members']):
            raise ValueError('汇编缺少主文：' + d['id'])
        if d['included'] and d['status'] in ('已作废', '已替代'):
            raise ValueError('已作废或替代文件不得留在实时汇编：' + d['id'])
        if d['status'] in VOID_STATUSES and not d.get('evidence', '').strip():
            raise ValueError('标记作废必须记录明确依据：' + d['id'])
        if d['status'] == '已替代' and not d.get('replaced_by'):
            raise ValueError('标记已替代必须关联新版本：' + d['id'])
        seen_members = set()
        for m in d['members']:
            if m['role'] not in ('main', 'attachment'):
                raise ValueError('成员类型错误')
            p = safe(root, m['source'])
            reject_office_owner_file(p)
            if not p.is_file() or digest(p) != m['sha256']:
                raise ValueError('输入文件缺失或内容变化：' + m['source'])
            member_key = (m['sha256'], m['role'], m.get('name', '') if m['role'] == 'attachment' else '')
            if member_key in seen_members:
                raise ValueError('同一文书重复成员：' + d['id'])
            seen_members.add(member_key); hashes.add(m['sha256'])
    for d in manifest['documents']:
        if any(i not in ids or i == d['id'] for i in d.get('replaced_by', [])):
            raise ValueError('替代目标错误：' + d['id'])
    for entry in manifest.get('coverage_sources', []):
        safe(root, entry['path'])
        if entry['sha256'] not in hashes:
            raise ValueError('遗漏原始材料：' + entry['path'])
    old_path = root / RECORDS[0]
    if old_path.exists():
        old = load(old_path)
        by_id = {d['id']: d for d in manifest['documents']}
        for d in old['documents']:
            if d['id'] not in ids or not {m['sha256'] for m in d['members']}.issubset(
                    {m['sha256'] for m in by_id[d['id']]['members']}):
                raise ValueError('不得删除既有文书或历史成员：' + d['id'])


def layout(root, manifest):
    result = copy.deepcopy(manifest); files = {}; folded = {}
    numbers = {}
    for sec in range(1, 4):
        docs = sorted((d for d in result['documents'] if d['included'] and d['section'] == sec), key=sort_key)
        for i, d in enumerate(docs, 1):
            numbers[d['id']] = i
    def put(rel, m):
        k = rel.casefold()
        if k in folded:
            raise ValueError('目标路径碰撞：' + rel)
        folded[k] = rel; files[rel] = {'source': m['source'], 'sha256': m['sha256']}
    for d in result['documents']:
        s = stem(d); multi = len(d['members']) > 1
        live_members = [m for m in d['members'] if m['in_compilation']]
        live_multi = len(live_members) > 1
        d['sequence'] = numbers.get(d['id']); d['canonical_name'] = s
        for is_live in (False, True):
            if is_live and not d['included']:
                for m in d['members']: m['compilation_path'] = None
                continue
            selected = live_members if is_live else d['members']
            prefix = f"{numbers[d['id']]}、{s}" if is_live else archive_stem(d)
            base = LIVE + '/' + SECTIONS[d['section'] - 1] if is_live else ARCHIVES[d['archive_category'] - 1]
            folder = live_multi if is_live else multi
            desired = {}
            for idx, m in enumerate(selected):
                ext = Path(m['source']).suffix.lower()
                filename = prefix + ext if m['role'] == 'main' else name(m['name'])
                desired.setdefault(filename.casefold(), []).append((idx, filename, m))
            for entries in desired.values():
                for idx, filename, m in entries:
                    if len(entries) > 1:
                        p = Path(filename); filename = p.stem + '（版本-' + m['sha256'][:12] + '）' + p.suffix
                    rel = base + '/' + (prefix + '/' if folder else '') + filename
                    safe(root, rel); put(rel, m)
                    m['compilation_path' if is_live else 'archive_path'] = rel
            if is_live:
                for m in d['members']:
                    if not m['in_compilation']: m['compilation_path'] = None
    return result, files


def make_plan(root, manifest):
    for folder in MANAGED:
        if not safe(root, folder).is_dir():
            raise ValueError('受管目录不存在：' + folder)
    validate(root, manifest)
    out, files = layout(root, manifest)
    before = scan(root, MANAGED); after = {p: v['sha256'] for p, v in files.items()}
    relocations = manifest.get('snapshot_relocations', {})
    validate_snapshot_relocations(root, before, relocations)
    for rel, sha in before.items():
        destination = relocated(rel, relocations)
        if destination != rel and after.get(destination) != sha:
            raise ValueError('备份短名映射必须对应内容相同的新布局：' + rel)
    archive_after = {h for p, h in after.items() if p.split('/')[0] in ARCHIVES}
    if not set(before.values()).issubset(archive_after):
        raise ValueError('新布局遗漏旧档案或实时版内容，禁止执行；先将原件纳入分类留档')
    removed = {p: h for p, h in before.items() if after.get(p) != h}
    added = {p: h for p, h in after.items() if before.get(p) != h}
    return out, files, {'before': before, 'after': after, 'removed': removed, 'added': added}


def directory(manifest):
    lines = ['最新文件目录', '']
    for sec, label in enumerate(SECTIONS, 1):
        lines += ['第' + '一二三'[sec - 1] + '部分  ' + label.split('、', 1)[1]]
        for d in sorted((d for d in manifest['documents'] if d['included'] and d['section'] == sec), key=sort_key):
            lines += [f"{d['sequence']}、{d['canonical_name']}"]
        lines += ['']
    return '\n'.join(lines) + '\n'


def readable_issues(manifest):
    titles = {d['id']: stem(d) for d in manifest['documents']}
    pattern = '|'.join(re.escape(k) for k in sorted(titles, key=len, reverse=True))
    return [re.sub(r'(?:' + pattern + r')(?=$|[：；、，。\s])',
                   lambda match: titles[match.group()], line)
            for line in manifest.get('issues', [])] if pattern else manifest.get('issues', [])


def report(manifest, plan, version, previous, prior=None):
    """Reader-facing brief notes and book-style TOC; audit detail stays in the ledger."""
    titles = {d['id']: stem(d) for d in manifest['documents']}
    if prior:
        previously_included = {d['id'] for d in prior['documents'] if d['included']}
    else:
        live_hashes = {h for p, h in plan['before'].items() if p.startswith(LIVE + '/')}
        previously_included = {d['id'] for d in manifest['documents']
                               if any(m['sha256'] in live_hashes and m['role'] == 'main' for m in d['members'])}
    now_included = {d['id'] for d in manifest['documents'] if d['included']}
    notes = list(manifest.get('changes') or [])
    if not notes:
        old_docs = {d['id']: d for d in prior['documents']} if prior else {}
        for d in sorted(manifest['documents'], key=lambda d: (d['section'], sort_key(d))):
            prefix = '第' + '一二三'[d['section'] - 1] + '部分——'
            if d['id'] in now_included - previously_included:
                notes.append(prefix + '新增——' + titles[d['id']])
            elif d['id'] in previously_included - now_included:
                reason = '文件已作废' if d['status'] == '已作废' else '移出汇编'
                if d.get('replaced_by'):
                    reason += '；已由' + '、'.join(titles[i] for i in d['replaced_by']) + '替代'
                notes.append(prefix + titles[d['id']] + '——' + reason + '，旧件留档。')
            elif d['id'] in now_included & previously_included and d['id'] in old_docs:
                before = old_docs[d['id']]
                old_members = {m['sha256'] for m in before['members'] if m.get('compilation_path')}
                new_members = {m['sha256'] for m in d['members'] if m.get('compilation_path')}
                if old_members != new_members:
                    notes.append(prefix + titles[d['id']] + '——更新主文或附件。')
                elif (before.get('sequence'), before['section'], stem(before)) != (d.get('sequence'), d['section'], stem(d)):
                    notes.append(prefix + titles[d['id']] + f"——现列第{d['sequence']}项。")
        if not notes:
            notes = ['本次完成分类归档或目录整理，最新目录见下。']
    heading = '文件更新说明'
    if re.match(r'^\d{8}', version):
        heading += f'（{version[:4]}年{int(version[4:6])}月{int(version[6:8])}日）'
    lines = [heading, ''] + notes + ['', directory(manifest).rstrip()]
    return '\n'.join(lines) + '\n'


def record_snapshot(root):
    return {p: digest(root / p) if (root / p).exists() else None for p in RECORDS}


def relocated(rel, relocations):
    matches = [p for p in relocations if rel == p or rel.startswith(p + '/')]
    prefix = max(matches, key=len) if matches else None
    return relocations[prefix] + rel[len(prefix):] if prefix else rel


def validate_snapshot_relocations(root, before, relocations):
    if not isinstance(relocations, dict) or len(set(relocations.values())) != len(relocations):
        raise ValueError('备份路径映射无效或目标重复')
    reverse = {new: old for old, new in relocations.items()}
    for old, new in relocations.items():
        safe(root, old); safe(root, new)
        if old == new or not any(p == old or p.startswith(old + '/') for p in before):
            raise ValueError('备份映射没有对应原件：' + old)
        if not any(old.startswith(p + '/') and new.startswith(p + '/') for p in MANAGED):
            raise ValueError('备份映射不得跨受管目录：' + old)
        if relocated(str(PurePosixPath(old).parent), relocations) != str(PurePosixPath(new).parent):
            raise ValueError('备份映射必须明确保留父子关系：' + old)
        if any(len(part.encode('utf-8')) > 255 for part in PurePosixPath(new).parts):
            raise ValueError('备份映射目标名称仍然过长：' + new)
    folded = set()
    for rel in before:
        new = relocated(rel, relocations)
        if new.casefold() in folded or relocated(new, reverse) != rel:
            raise ValueError('备份映射碰撞或不可逆：' + rel)
        folded.add(new.casefold())


def copy_snapshot(source, target, relocations=None):
    relocations = relocations or {}
    for prefix in MANAGED:
        folder = safe(source, prefix)
        for p in [folder] + sorted(folder.rglob('*')):
            rel = p.relative_to(source).as_posix(); safe(source, rel)
            destination = safe(target, relocated(rel, relocations))
            if p.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, destination)


def scan_snapshot(snapshot, relocations=None, strict=False):
    reverse = {new: old for old, new in (relocations or {}).items()}
    logical = {}
    for physical, sha in scan(snapshot, MANAGED, strict).items():
        rel = relocated(physical, reverse)
        if rel in logical:
            raise ValueError('备份逻辑路径重复：' + rel)
        logical[rel] = sha
    return logical


def rename_snapshot(snapshot, relocations):
    steps = []
    for old, new in sorted(relocations.items(), key=lambda item: len(PurePosixPath(item[0]).parts), reverse=True):
        source = safe(snapshot, old)
        destination = source.with_name(PurePosixPath(new).name)
        if not source.exists() or destination.exists():
            raise ValueError('备份改名源缺失或目标已存在：' + old)
        steps.append((source, destination))
    for source, destination in steps:
        source.rename(destination)


def migrate_storage(root, rel, relocations):
    """Rename committed snapshot storage while retaining logical history and recovery."""
    transaction = safe(root, rel)
    if not transaction.is_relative_to(safe(root, MGMT + '/事务')):
        raise ValueError('不是本业务事务目录')
    lock = safe(root, MGMT + '/.执行锁')
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.close(fd)
    try:
        record_path = transaction / 'transaction.json'; record = load(record_path)
        if record['phase'] != 'committed':
            raise ValueError('只允许整理已完成事务，不触碰失败断点')
        current = record.get('snapshot_relocations', {})
        validate_snapshot_relocations(root, record['before'], relocations)
        for part in ('before', 'replaced'):
            if scan_snapshot(transaction / part, current) != record['before']:
                raise ValueError('历史事务快照缺失或内容变化：' + part)
        for path, sha in record['records'].items():
            if sha and digest(transaction / 'before' / path) != sha:
                raise ValueError('历史管理记录内容变化：' + path)
        if current:
            if current != relocations:
                raise ValueError('历史事务已有不同存储映射，停止覆盖')
            return {'changed': False, 'transaction': rel, 'verified': True}
        version = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        prior = 'transaction_before_storage_migration_' + version + '.json'
        shutil.copy2(record_path, transaction / prior)
        receipt_path = transaction / ('storage_migration_' + version + '.json')
        receipt = {'phase': 'preparing', 'logical_version': record['version'],
                   'original_record': prior, 'original_record_sha256': digest(record_path),
                   'relocations': relocations, 'completed_parts': []}
        save(receipt_path, receipt)
        try:
            for part in ('before', 'replaced'):
                rename_snapshot(transaction / part, relocations)
                if scan_snapshot(transaction / part, relocations) != record['before']:
                    raise ValueError('历史事务改名后校验失败：' + part)
                receipt['completed_parts'].append(part); save(receipt_path, receipt)
            record['snapshot_relocations'] = relocations
            record.setdefault('storage_migrations', []).append(receipt_path.name)
            save(record_path, record)
            receipt['phase'] = 'committed'; save(receipt_path, receipt)
            return {'changed': True, 'transaction': rel, 'snapshots': 2, 'verified': True}
        except Exception as exc:
            receipt.update(phase='failed', error=str(exc)); save(receipt_path, receipt)
            raise RuntimeError('存储整理失败，保留现场：' + str(receipt_path)) from exc
    finally:
        lock.unlink()


def check(root, manifest, frozen=None):
    validate(root, manifest)
    recalculated, layout_files = layout(root, manifest)
    expected = {}
    for d in manifest['documents']:
        for m in d['members']:
            for k in ('archive_path', 'compilation_path'):
                if m.get(k): expected[m[k]] = m['sha256']
    if expected != {p: v['sha256'] for p, v in layout_files.items()}:
        raise ValueError('台账路径与命名排序规则不一致')
    for old_doc, new_doc in zip(manifest['documents'], recalculated['documents']):
        if old_doc.get('sequence') != new_doc.get('sequence'):
            raise ValueError('台账序号不一致：' + old_doc['id'])
    actual = scan(root, MANAGED)
    if actual != expected:
        diff = [p for p in set(actual) | set(expected) if actual.get(p) != expected.get(p)]
        raise ValueError('目录或内容不一致：' + '; '.join(sorted(diff)[:8]))
    for entry in manifest.get('coverage_sources', []):
        if entry['sha256'] not in {m['sha256'] for d in manifest['documents'] for m in d['members']}:
            raise ValueError('历史原始材料未覆盖：' + entry['path'])
    if frozen is not None and protected(root) != frozen:
        raise ValueError('固定专项或流程目录变化')
    import compilation_pdf as book
    import companions
    pdf_result = book.verify(root, manifest)
    companion_result = companions.verify(root, manifest)
    return {'documents': len(manifest['documents']), 'included': sum(d['included'] for d in manifest['documents']),
            'archive_files': sum(p.split('/')[0] in ARCHIVES for p in actual),
            'compilation_files': sum(p.startswith(LIVE + '/') for p in actual), 'verified': True, **pdf_result,
            **companion_result}


def semantic(manifest):
    value = copy.deepcopy(manifest)
    for k in ('version', 'previous_version', 'transaction', 'protected_files', 'snapshot_relocations',
              'compilation_pdf_candidate', 'compilation_pdf', 'compilation_companions_candidate',
              'compilation_companions'): value.pop(k, None)
    value.pop('changes', None)
    for d in value['documents']:
        for m in d['members']:
            m.pop('source', None); m.pop('sources', None)
    return value


def apply(root, manifest):
    mgmt = safe(root, MGMT); mgmt.mkdir(exist_ok=True)
    lock = mgmt / '.执行锁'
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise ValueError('存在执行锁，请先核对未完成事务')
    os.close(fd)
    try:
        out, files, plan = make_plan(root, manifest)
        old = load(root / RECORDS[0]) if (root / RECORDS[0]).exists() else None
        import compilation_pdf as book
        book_plan = book.transition(root, out, old)
        import companions
        companion_plan = companions.transition(root, out, old)
        if (not plan['added'] and not plan['removed'] and old and semantic(out) == semantic(old)
                and (not book_plan or book_plan['action'] == 'reuse')
                and (not companion_plan or companion_plan['action'] == 'reuse')):
            return {'changed': False, **check(root, old, old.get('protected_files'))}
        frozen = protected(root)
        if old:
            old_frozen = old.get('protected_files', {})
            verify_protected_history(root, old_frozen, frozen, manifest.get('protected_relocations'))
        version = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        transaction = safe(root, MGMT + '/事务/' + version); transaction.mkdir(parents=True)
        record = {'version': version, 'phase': 'preparing', 'before': plan['before'],
                  'after': plan['after'], 'protected_files': frozen, 'records': record_snapshot(root),
                  'protected_relocations': manifest.get('protected_relocations', {}),
                  'snapshot_relocations': manifest.get('snapshot_relocations', {}),
                  'version_note': LIVE + '/版本变更说明/' + version + '_更新说明.txt'}
        previous_book = (old or {}).get('compilation_pdf')
        record['book_before'] = {previous_book['path']: previous_book['sha256']} if previous_book else {}
        record['book_after'] = {book_plan['record']['path']: book_plan['record']['sha256']} if book_plan else {}
        record['companions_before'] = companion_plan['before'] if companion_plan else {}
        record['companions_after'] = companion_plan['after'] if companion_plan else {}
        save(transaction / 'transaction.json', record)
        try:
            stage = transaction / 'stage'; backup = transaction / 'before'
            for prefix in MANAGED: (stage / prefix).mkdir(parents=True, exist_ok=True)
            for rel, info in files.items():
                target = stage / rel; target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(safe(root, info['source']), target)
                if digest(target) != info['sha256']: raise ValueError('暂存校验失败：' + rel)
            if book_plan:
                out['compilation_pdf'] = book_plan['record']
                if book_plan['action'] != 'reuse':
                    target = stage / book_plan['record']['path']; target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(book_plan['source'], target)
                    if digest(target) != book_plan['record']['sha256']:
                        raise ValueError('候选PDF暂存校验失败')
            out.pop('compilation_pdf_candidate', None)
            if companion_plan:
                companions.stage(companion_plan, stage)
                out['compilation_companions'] = companion_plan['record']
            out.pop('compilation_companions_candidate', None)
            copy_snapshot(root, backup, record['snapshot_relocations'])
            if companion_plan:
                companions.backup(root, companion_plan, backup)
            for rel, sha in record['book_before'].items():
                original = safe(root, rel)
                if not original.is_file() or digest(original) != sha:
                    raise ValueError('原PDF已变化，停止提交')
                target = backup / rel; target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(original, target)
            for rel, sha in record['records'].items():
                if sha:
                    p = backup / rel; p.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(root / rel, p)
            if scan_snapshot(backup, record['snapshot_relocations']) != plan['before']:
                raise ValueError('备份校验失败')
            if scan(root, MANAGED) != plan['before'] or protected(root) != frozen or record_snapshot(root) != record['records']:
                raise ValueError('执行前文件被其他进程修改')
            for rel, sha in record['book_before'].items():
                if not safe(root, rel).is_file() or digest(safe(root, rel)) != sha:
                    raise ValueError('执行前PDF被其他进程修改')
            if companion_plan:
                companions.check_locks(root)
                if companions.scan_live(root, set(record['companions_before']) | set(record['companions_after'])) \
                        != record['companions_before']:
                    raise ValueError('执行前完整Word、流程表或模板被其他进程修改')
            record['phase'] = 'applying'; save(transaction / 'transaction.json', record)
            for prefix in MANAGED:
                target = safe(root, prefix); retained = transaction / 'replaced' / prefix
                retained.parent.mkdir(parents=True, exist_ok=True)
                target.rename(retained)
                (stage / prefix).rename(target)
            if record['snapshot_relocations']:
                rename_snapshot(transaction / 'replaced', record['snapshot_relocations'])
                if scan_snapshot(transaction / 'replaced', record['snapshot_relocations']) != plan['before']:
                    raise ValueError('保留现场存储映射校验失败')
            if book_plan and book_plan['action'] != 'reuse':
                for rel in record['book_before']:
                    retained = transaction / 'replaced' / rel; retained.parent.mkdir(parents=True, exist_ok=True)
                    safe(root, rel).rename(retained)
                target = safe(root, book_plan['record']['path'])
                if target.exists(): raise ValueError('PDF提交目标出现新文件，拒绝覆盖')
                (stage / book_plan['record']['path']).rename(target)
            if companion_plan and companion_plan['action'] != 'reuse':
                companions.commit(root, transaction, companion_plan)
            for d in out['documents']:
                for m in d['members']:
                    m['sources'] = sorted(set(m.get('sources', []) + [m['source']]))
                    m['source'] = m['archive_path']
            out.update(version=version, previous_version=old.get('version') if old else None,
                       transaction=transaction.relative_to(root).as_posix(), protected_files=frozen)
            out.pop('protected_relocations', None)
            out.pop('snapshot_relocations', None)
            result = check(root, out, frozen)
            issues_text = '\n'.join(readable_issues(out) or ['无']) + '\n'
            note = report(out, plan, version, out['previous_version'], old)
            if book_plan:
                action = {'create': '新增', 'update': '更新', 'reuse': '正文未变，沿用'}[book_plan['action']]
                line = f"实时PDF——{action}——{Path(book_plan['record']['path']).name}（{book_plan['record']['document_count']}件文书；保留制度正文及主体标准表格，排除配套附件）。\n\n"
                note = note.replace('最新文件目录', line + '最新文件目录', 1)
            if companion_plan:
                line = companions.note_line(companion_plan) + '\n'
                note = note.replace('最新文件目录', line + '最新文件目录', 1)
            # 先把将要写入的记录后值登记进事务，恢复时才能证明现值属于本事务
            record['records_after'] = {RECORDS[0]: sha_bytes(json_bytes(out)),
                                       RECORDS[1]: sha_bytes(txt_bytes(directory(out))),
                                       RECORDS[2]: sha_bytes(txt_bytes(issues_text)),
                                       record['version_note']: sha_bytes(txt_bytes(note))}
            save(transaction / 'transaction.json', record)
            save(root / RECORDS[0], out)
            txt(root / RECORDS[1], directory(out))
            txt(root / RECORDS[2], issues_text)
            txt(root / record['version_note'], note)
            save(transaction / '版本台账.json', out)
            record.update(phase='committed', result=result); save(transaction / 'transaction.json', record)
            return {'changed': True, 'version': version, 'report': record['version_note'], **result}
        except Exception as exc:
            record.update(failed_phase=record['phase'], phase='failed', error=str(exc))
            save(transaction / 'transaction.json', record)
            raise RuntimeError('执行失败，保留现场：' + str(transaction) + '；' + str(exc)) from exc
    finally:
        lock.unlink()


def shape(path):
    """missing / dir / file / link / other. Links and reparse points (Windows junctions included) are judged
    first and never followed: lstat only."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return 'missing'
    except OSError:
        return 'other'
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        return 'link'
    if stat.S_ISDIR(info.st_mode):
        return 'dir'
    if stat.S_ISREG(info.st_mode):
        return 'file'
    return 'other'


def tree_anomalies(path):
    """Entries inside a managed directory that are links, reparse points or special files (not followed)."""
    found, stack = [], [Path(path)]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    kind = shape(entry.path)
                    if kind == 'dir':
                        stack.append(Path(entry.path))
                    elif kind in ('link', 'other'):
                        found.append(entry.path)
        except OSError:
            found.append(str(folder))
    return sorted(found)


def prefix_shapes(root):
    return {prefix: shape(safe(root, prefix)) for prefix in MANAGED}


def check_prefix_shapes(root, shapes=None):
    """Managed directory positions must be missing or a real directory (an empty one is legitimate)."""
    bad = {prefix: kind for prefix, kind in (shapes or prefix_shapes(root)).items() if kind not in ('missing', 'dir')}
    if bad:
        raise ValueError('经管目录位置被不明对象占用（' + '；'.join(f'{k}={v}' for k, v in bad.items())
                         + '），未移动任何对象，该对象保持原位，须人工核定后再恢复')
    for prefix in MANAGED:
        found = tree_anomalies(safe(root, prefix)) if shape(safe(root, prefix)) == 'dir' else []
        if found:
            raise ValueError('经管目录内含链接、重解析点或特殊对象，未移动任何对象，须人工核定：' + '；'.join(found[:5]))


def _present(root, rel):
    path = safe(root, rel)
    kind = shape(path)
    if kind == 'missing':
        return None
    if kind != 'file':
        raise ValueError('记录位置不是普通文件（' + kind + '），停止恢复：' + rel)
    return digest(path)


def preflight_recover(root, transaction, record, tolerate_absent=()):
    """Prove every record/note about to be moved belongs to this transaction before touching anything."""
    after = record.get('records_after')
    legacy = None
    saved = transaction / '版本台账.json'
    if after is None and shape(saved) == 'file':
        legacy = digest(saved)  # 旧事务无后值：仅在完整成功保存过版本台账时能证明台账归属
    bad, records = [], {}
    for rel, before in record['records'].items():
        now = _present(root, rel); records[rel] = now
        allowed = {before}
        if after is not None:
            allowed.add(after.get(rel))
        elif rel == RECORDS[0] and legacy:
            allowed.add(legacy)
        if now is None and rel in tolerate_absent:
            allowed.add(None)  # 上次部分恢复已取走、尚未写回的记录
        if now not in allowed:
            bad.append(rel)
    note = _present(root, record['version_note'])
    allowed = {None} | ({after.get(record['version_note'])} if after is not None else set())
    if note not in allowed:
        bad.append(record['version_note'])
    if bad:
        raise ValueError('现有记录不能证明属于本事务（' + ('旧事务缺少后值证据，保守拒绝' if after is None else '含事务之外的改动')
                         + '），未移动任何对象，现存文件保持原位：' + '；'.join(bad))
    check_prefix_shapes(root)
    return observe(root, record) | {'records': records, 'note': note}


def observe(root, record):
    import companions
    observed = {'records': {rel: _present(root, rel) for rel in record['records']},
                'note': _present(root, record['version_note']), 'managed': scan(root, MANAGED, True),
                'shapes': prefix_shapes(root),
                'book': {rel: _present(root, rel) for rel in set(record.get('book_before', {})) | set(record.get('book_after', {}))}}
    scope = set(record.get('companions_before') or {}) | set(record.get('companions_after') or {})
    observed['companions'] = companions.scan_live(root, scope) if scope else {}
    return observed


def take_file(root, rel, expected, evidence, taken):
    """Move one file into evidence, then prove the bytes actually moved are the observed ones.

    rename is not a compare-and-swap, so the check happens on the moved bytes; an unknown value goes back
    without overwriting anything (os.link fails when a concurrent file already sits there: keep both)."""
    src = safe(root, rel)
    if expected is None:
        if src.exists() or src.is_symlink():
            raise ValueError('观察时不存在的对象出现了新内容，停止恢复，新内容仍在原位置：' + rel)
        return
    kind = shape(src)
    if kind not in ('file', 'missing'):
        raise ValueError('恢复途中对象形态已变（' + kind + '），未移动，保持原位：' + rel)
    hold = evidence / rel; hold.parent.mkdir(parents=True, exist_ok=True)
    if hold.exists():
        raise ValueError('证据位置已被占用，停止恢复：' + rel)
    try:
        os.rename(src, hold)
    except FileNotFoundError:
        raise ValueError('恢复途中对象消失，停止恢复（此前已办对象见恢复断点）：' + rel) from None
    if shape(hold) != 'file' or digest(hold) != expected:
        try:
            if shape(hold) != 'file':  # 原位置被同期换成目录、链接或特殊对象：形态不对，整体无覆盖地驻回
                if shape(src) != 'missing':
                    raise FileExistsError
                os.rename(hold, src)
            else:
                os.link(hold, src); hold.unlink()
            where = '已原样驻回原位置'
        except FileExistsError:
            where = '原位置已出现同期文件，两份均保留（被移走的一份在 ' + hold.relative_to(root).as_posix() + '）'
        except OSError:
            where = '驻回失败，被移走的一份保留在 ' + hold.relative_to(root).as_posix()
        raise ValueError('恢复途中对象内容与观察值不符，停止恢复，' + where + '：' + rel)
    taken.append(rel)


def take_tree(root, prefix, expected, evidence, taken):
    src = safe(root, prefix)
    kind = shape(src)
    if kind == 'missing':
        if expected:
            raise ValueError('恢复途中经管目录消失，停止恢复：' + prefix)
        return
    if kind != 'dir':
        raise ValueError('经管目录位置被不明对象占用（' + kind + '），未移动，该对象保持原位：' + prefix)
    hold = evidence / prefix; hold.parent.mkdir(parents=True, exist_ok=True)
    if hold.exists():
        raise ValueError('证据位置已被占用，停止恢复：' + prefix)
    try:
        os.rename(src, hold)
    except FileNotFoundError:
        raise ValueError('恢复途中经管目录消失，停止恢复：' + prefix) from None
    if shape(hold) != 'dir' or tree_anomalies(hold) or scan(evidence, [prefix], True) != expected:
        try:
            if shape(src) != 'missing': raise FileExistsError
            os.rename(hold, src); where = '已原样驻回原位置'
        except OSError:
            where = '原位置已出现同期对象或驻回失败，被移走的一份保留在 ' + hold.relative_to(root).as_posix()
        raise ValueError('恢复途中经管目录形态或内容与观察值不符，停止恢复，' + where + '：' + prefix)
    taken.append(prefix)


def check_backup_path(base, path, kind='file'):
    """Judge every level from the trusted base down to path with lstat before anything is opened, listed,
    digested or copied. Links, junctions and other reparse points are never followed."""
    base, path = Path(base), Path(path)
    if shape(base) != 'dir':
        raise ValueError('事务备份根不是普通目录（' + shape(base) + '），未读取、未移动任何对象：' + base.name)
    current, parts = base, path.relative_to(base).parts
    if not parts or '..' in parts or '.' in parts:
        raise ValueError('事务备份路径不规范，未读取、未移动任何对象：' + str(path))
    for index, part in enumerate(parts):
        current = current / part
        want = kind if index == len(parts) - 1 else 'dir'
        found = shape(current)
        if found != want:
            raise ValueError('事务备份路径形态不符（' + found + '，应为' + want + '），未读取、未移动任何对象，不跟随链接：'
                             + '/'.join(parts[:index + 1]))
    return path


def _identity_key(path):
    return os.path.normcase(os.fspath(path))


def open_source(path):
    """Open a backup source once and judge the object that was actually opened.

    Returns (fd, (volume, file id)). The form (regular file) and the identity come from the open handle itself and
    must equal what lstat says about the path at that moment, so the path cannot have been swapped between the
    form check and the open. A platform or file system that cannot supply a file id cannot prove the source
    identity: refuse conservatively. The caller owns the descriptor."""
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    handle = os.open(path, flags)
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('备份来源打开后不是普通文件，无法确认身份：' + str(path))
        if not info.st_ino:
            raise ValueError('本平台或文件系统不能提供文件标识，无法证明备份来源身份，保守拒绝恢复：' + str(path))
        named = os.lstat(path)
        if (named.st_dev, named.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('备份来源在打开的瞬间被换成了另一个对象，保守拒绝：' + str(path))
    except BaseException:
        os.close(handle)
        raise
    return handle, (info.st_dev, info.st_ino)


def bind_source(path, expected):
    """Pre-check binding: the digest and the identity come from the same opened object, never from two path looks."""
    handle, identity = open_source(path)
    with os.fdopen(handle, 'rb') as reader:
        found = hashlib.file_digest(reader, 'sha256').hexdigest()
    if found != expected:
        raise ValueError('备份来源在预检读取时与登记摘要不符，未移动任何对象：' + str(path))
    return identity


def capture_identities(backup_root, record, relocations=None):
    """Bind every backup source recover may read, before anything moves: one handle per source yields its registered
    digest check and its (volume, file id). This is the only pre-check result recover later relies on; the earlier
    path-based digests and scans are quick screens that bind nothing."""
    found = {}
    backup_root = Path(backup_root); relocations = relocations or {}
    def add(path, sha):
        found[_identity_key(path)] = bind_source(path, sha)
    for rel, sha in record['records'].items():
        if sha:
            add(backup_root / rel, sha)
    for rel, sha in record.get('book_before', {}).items():
        add(backup_root / rel, sha)
    for rel, sha in (record.get('companions_before') or {}).items():
        add(backup_root / rel, sha)
    for prefix in MANAGED:
        folder = safe(backup_root, prefix)
        if shape(folder) == 'dir':
            for p, is_dir in walk_entries(backup_root, folder):
                if not is_dir:
                    logical = relocated(p.relative_to(backup_root).as_posix(), relocations)
                    sha = record['before'].get(logical)
                    if not sha:
                        raise ValueError('快照条目不在事务清单内，未移动任何对象：' + logical)
                    add(p, sha)
    return found


def _create_staging(temp):
    """Create the staging file exclusively and keep it protected until it is published or discarded.

    Windows: the handle is opened with share mode FILE_SHARE_READ only, so while it is held no other process can
    open the file for writing, rename it or delete it (the system refuses with a sharing violation). Other
    platforms: created exclusively with owner-only permission; same-user writers are not blocked there."""
    if os.name != 'nt':
        return os.fdopen(os.open(temp, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600), 'r+b')
    import ctypes, msvcrt
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    GENERIC_READ, GENERIC_WRITE, FILE_SHARE_READ, CREATE_NEW, NORMAL = 0x80000000, 0x40000000, 0x1, 1, 0x80
    raw = kernel.CreateFileW(os.fspath(temp), GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ, None, CREATE_NEW, NORMAL, None)
    if raw in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(raw, os.O_RDWR | os.O_BINARY), 'r+b')


def put_file(root, rel, source, evidence, expected=None, base=None, identities=None):
    """Write back without overwriting an object that appeared in the gap.

    Source: opened once; the opened object's form and identity must equal the pre-check binding, and its bytes are
    read from that handle into staging. Staging: created exclusively and held open (on Windows with a share mode
    that refuses other writers, renames and deletes) from creation through digest check, hard-link publication and
    discard, and the digest is taken from that same held handle, so the verified bytes are the published object.
    Protection covers this operation only; after success the file is an ordinary file."""
    target = safe(root, rel)
    parent = target.parent
    while parent != Path(root) and Path(root) in parent.parents:
        if shape(parent) not in ('dir', 'missing'):
            raise ValueError('恢复写回的上级路径已不是普通目录，停止，现场保持原位：' + rel)
        parent = parent.parent
    target.parent.mkdir(parents=True, exist_ok=True)
    if shape(target) != 'missing':
        raise ValueError('恢复写回位置出现了新对象，拒绝覆盖，新对象保持原位：' + rel)
    temp = evidence / '.写回暂存' / (hashlib.sha256(rel.encode('utf-8')).hexdigest()[:16])
    temp.parent.mkdir(parents=True, exist_ok=True)
    if base is not None:
        check_backup_path(base, source)  # 消费快照前逐级重核形态
    if shape(temp) != 'missing':  # 上次失败遗留的暂存件：清掉后再独占创建，被占用则明确失败
        try:
            temp.unlink()
        except OSError:
            raise ValueError('恢复暂存位置被占用，无法独占创建，未写回，现场保持原位：' + rel) from None
    try:
        stage = _create_staging(temp)
    except FileExistsError:
        raise ValueError('恢复暂存位置被占用，无法独占创建，未写回，现场保持原位：' + rel) from None
    keep = False
    try:
        handle, identity = open_source(source)
        try:
            info = os.fstat(handle)
            if identities is not None:
                want = identities.get(_identity_key(source))
                if want is None or want != identity:
                    raise ValueError('备份来源实际打开的对象与预检时确认的身份不一致（即使摘要相同也不接受），未写回，'
                                     '现场保持原位：' + rel)
            with os.fdopen(handle, 'rb') as reader:
                handle = None
                shutil.copyfileobj(reader, stage)
        finally:
            if handle is not None:
                os.close(handle)
        stage.flush()
        stage.seek(0)
        if expected and hashlib.file_digest(stage, 'sha256').hexdigest() != expected:
            raise ValueError('事务备份内容在读取时与登记摘要不符，未写回，现场保持原位：' + rel)
        try:
            os.link(temp, target)
        except FileExistsError:
            raise ValueError('恢复写回位置出现了新对象，拒绝覆盖，新对象保持原位：' + rel) from None
        except OSError as exc:
            if os.name == 'nt':
                raise ValueError('本文件系统不能不覆盖发布暂存文件，未写回，现场保持原位：' + rel + '（' + str(exc) + '）') from None
            if target.exists():
                raise ValueError('恢复写回位置出现了新对象，拒绝覆盖，新对象保持原位：' + rel) from None
            stage.close(); os.rename(temp, target); keep = True
        else:
            try:
                os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
            except OSError:
                pass
    finally:
        stage.close()
        if not keep and temp.exists():
            try: temp.unlink()
            except OSError: pass


def restore_tree(source, root, evidence, relocations=None, written=None, pending=None, expected=None, identities=None):
    """Recovery-only write-back of the managed snapshot: one entry at a time, never overwriting.

    Directories merge only into real directories; every file is created exclusively, so a same-named object that
    appeared after the earlier existence check stays in place and the run stops with the written/pending lists."""
    relocations = relocations or {}
    entries = []
    for prefix in MANAGED:
        folder = safe(source, prefix)
        for p in [folder] + [item for item, _ in walk_entries(source, folder)]:
            rel = p.relative_to(source).as_posix(); safe(source, rel)
            entries.append((p, relocated(rel, relocations), shape(p) == 'dir'))
    written = [] if written is None else written
    if pending is not None:
        pending[:] = [dest for _, dest, is_dir in entries if not is_dir]
    for p, dest, is_dir in entries:
        target = safe(root, dest)
        if is_dir:
            if shape(target) not in ('dir', 'missing'):
                raise ValueError('经管目录写回位置形态已变（不是普通目录），拒绝覆盖，现有对象保持原位：' + dest)
            target.mkdir(parents=True, exist_ok=True)
            if shape(target) != 'dir':
                raise ValueError('经管目录写回后位置不是普通目录，停止，现有对象保持原位：' + dest)
        else:
            sha = None
            if expected is not None:
                sha = expected.get(dest)
                if not sha:
                    raise ValueError('快照条目不在事务清单内，未写回，现场保持原位：' + dest)
            put_file(root, dest, p, evidence, sha, source, identities)
            written.append(dest)
            if pending is not None and dest in pending:
                pending.remove(dest)


def recover(root, rel):
    transaction = safe(root, rel)
    if not transaction.is_relative_to(safe(root, MGMT + '/事务')):
        raise ValueError('不是本业务事务目录')
    if shape(transaction) != 'dir':
        raise ValueError('事务目录不是普通目录，未读取任何对象')
    check_backup_path(transaction, transaction / 'transaction.json')
    record = load(transaction / 'transaction.json')
    if record['phase'] != 'failed' or record.get('failed_phase') != 'applying':
        raise ValueError('仅支持恢复已进入写入阶段的失败事务')
    if protected(root, True) != record['protected_files']:
        raise ValueError('固定目录已变化，停止恢复并核对')
    backup_root = transaction / 'before'
    if shape(backup_root) != 'dir':
        raise ValueError('事务备份目录不是普通目录（' + shape(backup_root) + '），备份损坏，未移动任何对象')
    if scan_snapshot(backup_root, record.get('snapshot_relocations'), True) != record['before']:
        raise ValueError('备份损坏，停止恢复')
    current = scan(root, MANAGED, True)
    for p, h in current.items():
        if h not in (record['before'].get(p), record['after'].get(p)):
            raise ValueError('发现事务之外的新改动，停止恢复：' + p)
    for rel in set(record.get('book_before', {})) | set(record.get('book_after', {})):
        path = safe(root, rel)
        if path.exists() and digest(path) not in (record.get('book_before', {}).get(rel), record.get('book_after', {}).get(rel)):
            raise ValueError('发现PDF事务之外的新改动，停止恢复：' + rel)
    for rel, sha in record.get('book_before', {}).items():
        check_backup_path(backup_root, backup_root / rel)
        if digest(backup_root / rel) != sha:
            raise ValueError('PDF恢复备份损坏')
    for rel, sha in record['records'].items():  # 台账、当前目录、待核实事项的备份来源：任何移动之前先逐级判形态并核摘要
        if sha:
            check_backup_path(backup_root, backup_root / rel)
            if digest(backup_root / rel) != sha:
                raise ValueError('记录恢复备份损坏，未移动任何对象：' + rel)
    import companions
    companions.check_recoverable(root, transaction, record)
    identities = capture_identities(backup_root, record, {new: old for old, new in record.get('snapshot_relocations', {}).items()})  # 预检：摘要与身份取自同一句柄
    prior = record.get('recovery') or {}
    observed = preflight_recover(root, transaction, record, set(prior.get('taken', [])))
    evidence = transaction / ('failed-live-' + datetime.now().strftime('%H%M%S_%f'))
    if observe(root, record) != observed:
        raise ValueError('预检之后现场对象又发生变化，停止恢复且未移动任何对象')
    taken, done, tree_written, tree_pending = [], [], [], []
    books = sorted(set(record.get('book_before', {})) | set(record.get('book_after', {})))
    companion_scope = sorted(set(record.get('companions_before') or {}) | set(record.get('companions_after') or {}))
    pending = (['经管目录'] + books + companion_scope + list(record['records']) + [record['version_note']])
    try:
        # 每个对象都在实际移走前后各核一次：移走前核存在性，移走后核实际字节；写回只创建、不覆盖
        if observed['managed'] != record['before']:
            for prefix in MANAGED:
                take_tree(root, prefix, {k: v for k, v in observed['managed'].items() if k.startswith(prefix + '/')},
                          evidence, taken)
            for prefix in MANAGED:
                if safe(root, prefix).exists():
                    raise ValueError('经管目录写回位置出现了新对象，拒绝覆盖：' + prefix)
            reverse = {new: old for old, new in record.get('snapshot_relocations', {}).items()}
            restore_tree(transaction / 'before', root, evidence, reverse, tree_written, tree_pending,
                         record['before'], identities)
        done.append('经管目录')
        for rel in books:
            sha = record.get('book_before', {}).get(rel)
            if observed['book'][rel] != sha:
                take_file(root, rel, observed['book'][rel], evidence, taken)
                if sha: put_file(root, rel, transaction / 'before' / rel, evidence, sha, transaction / 'before', identities)
            done.append(rel)
        companions.restore(root, transaction, record, evidence, observed['companions'], taken, done, identities)
        for rel, sha in record['records'].items():
            if observed['records'][rel] != sha:
                take_file(root, rel, observed['records'][rel], evidence, taken)
                if sha: put_file(root, rel, transaction / 'before' / rel, evidence, sha, transaction / 'before', identities)
            done.append(rel)
        note = record['version_note']
        take_file(root, note, observed['note'], evidence / '说明', taken)
        done.append(note)
        if scan(root, MANAGED, True) != record['before'] or record_snapshot(root) != record['records']:
            raise ValueError('恢复后验证失败，保留现场')
        bad_shape = {k: v for k, v in prefix_shapes(root).items() if v not in ('dir', 'missing')}
        if bad_shape:
            raise ValueError('恢复后经管目录位置不是普通目录，保留现场：' + str(bad_shape))
        if any(digest(safe(root, rel)) != sha for rel, sha in record.get('book_before', {}).items()):
            raise ValueError('恢复后PDF验证失败，保留现场')
    except Exception as exc:
        # 未完全恢复：保留断点、已办对象和余项，退出非零，绝不写 recovered
        record['recovery'] = {'status': 'partial', 'evidence': evidence.relative_to(root).as_posix(),
                              'done': done, 'pending': [x for x in pending if x not in done],
                              'taken': sorted(set(prior.get('taken', [])) | set(taken)),
                              'tree': {'written': tree_written, 'pending': tree_pending},
                              'observed': observed, 'error': str(exc),
                              'at': datetime.now().isoformat(timespec='seconds')}
        save(transaction / 'transaction.json', record)
        raise RuntimeError('恢复未完成，事务仍为 failed（未写 recovered）；已办 ' + str(len(done)) + ' 项，余项 '
                           + '、'.join(record['recovery']['pending'][:6]) + '；证据与断点：'
                           + record['recovery']['evidence'] + '；原因：' + str(exc)) from exc
    record.pop('recovery', None)
    record['phase'] = 'recovered'; save(transaction / 'transaction.json', record)
    return {'recovered': True, 'transaction': transaction.relative_to(root).as_posix()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('inventory'); sub.add_parser('verify')
    for command in ('preview', 'apply'):
        sub.add_parser(command).add_argument('--manifest', required=True)
    book_parser = sub.add_parser('prepare-book')
    book_parser.add_argument('--manifest', required=True)
    book_parser.add_argument('--workdir', required=True)
    book_parser.add_argument('--soffice', default='D:/Program_Files/LibreOffice/program/soffice.com')
    companion_parser = sub.add_parser('prepare-companions')
    companion_parser.add_argument('--manifest', required=True)
    companion_parser.add_argument('--spec', required=True)
    sub.add_parser('impact').add_argument('--manifest', required=True)
    sub.add_parser('recover').add_argument('--transaction', required=True)
    sub.add_parser('mirror-check').add_argument('--mirror', required=True)
    storage = sub.add_parser('migrate-storage')
    storage.add_argument('--transaction', required=True)
    storage.add_argument('--relocations', required=True)
    args = parser.parse_args(); root = Path(args.root).resolve()
    if not root.is_dir(): raise ValueError('业务根目录不存在')
    if args.command == 'inventory':
        result = {prefix: len(scan(root, [prefix])) for prefix in MANAGED}
        import companions
        ledger = load(root / RECORDS[0]) if (root / RECORDS[0]).exists() else None
        companion_inventory = companions.inventory(root, ledger)
        if companion_inventory is not None:
            result['companions'] = companion_inventory
    elif args.command == 'verify':
        manifest = load(root / RECORDS[0]); result = check(root, manifest, manifest.get('protected_files'))
    elif args.command == 'recover':
        result = recover(root, args.transaction)
    elif args.command == 'mirror-check':
        import companions
        result = companions.mirror_check(root, Path(args.mirror), load(root / RECORDS[0]))
    elif args.command == 'migrate-storage':
        result = migrate_storage(root, args.transaction, load(args.relocations))
    elif args.command == 'prepare-book':
        import compilation_pdf as book
        result = book.prepare(root, Path(args.manifest), Path(args.workdir), Path(args.soffice))
    elif args.command == 'prepare-companions':
        import companions
        result = companions.prepare(root, Path(args.manifest), Path(args.spec))
    elif args.command == 'impact':
        import companions
        out, _, _ = make_plan(root, load(args.manifest))
        old = load(root / RECORDS[0]) if (root / RECORDS[0]).exists() else None
        result = companions.impact(out, (old or {}).get('compilation_companions'))
    elif args.command == 'preview':
        out, files, plan = make_plan(root, load(args.manifest))
        import compilation_pdf as book
        import companions
        old = load(root / RECORDS[0]) if (root / RECORDS[0]).exists() else None
        book_plan = book.transition(root, out, old)
        try:
            companion_plan = companions.transition(root, out, old)
            companion_view = companion_plan and {'action': companion_plan['action'], 'actions': companion_plan['actions'],
                                                 'write': sorted(r for r, h in companion_plan['after'].items()
                                                                 if companion_plan['before'].get(r) != h),
                                                 'replace': sorted(r for r, h in companion_plan['before'].items()
                                                                   if companion_plan['after'].get(r) != h)}
        except ValueError as exc:
            companion_view = {'blocked': str(exc),
                              'impact': companions.impact(out, (old or {}).get('compilation_companions'))}
        result = {'documents': len(out['documents']), 'included': sum(d['included'] for d in out['documents']),
                  'add': list(plan['added']), 'remove_or_rename': list(plan['removed']),
                  'issues': out.get('issues', []), 'directory': directory(out),
                  'pdf': {'action': book_plan['action'], 'path': book_plan['record']['path']} if book_plan else None,
                  'companions': companion_view}
        if (old or {}).get('compilation_companions'):
            result['companions_drift'] = companions.drift_report(root, old['compilation_companions'])
        try:
            protected(root)
        except ValueError as exc:
            result['protected_history_blocked'] = str(exc)  # 受保护历史（含Excel）锁：preview明示阻断，仓外候选准备不受影响
    else:
        result = apply(root, load(args.manifest))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try: main()
    except Exception as exc:
        print(str(exc), file=sys.stderr); sys.exit(1)
