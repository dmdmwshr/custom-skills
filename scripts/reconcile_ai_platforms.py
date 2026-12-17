#!/usr/bin/env python3
"""Read-only reconciliation of platforms.json (declared) against the real AI-client skill directories.

Per AI platform (codex, claude, opencode, codebuddy) and per install directory it reports:
missing (declared but not installed), extra (installed but not declared; only custom skills are
counted, third-party ones are listed apart), differing content (whole-tree sha256), dangling
symlinks and known exceptions. Nothing is written to the source repository or any install
directory. Exit code: 0 no drift, 1 real drift, 2 the check itself could not run (for example a
corrupt platforms.json).

Runs on WSL (Windows directories are read through /mnt/c) and on Windows (WSL directories are
skipped because they are not reachable from there).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from host_platform import (AI_PLATFORMS, ai_platform_declaration_problems, ai_platforms_for,
                           detect_platform)

SOURCE = Path(__file__).resolve().parents[1]
IGNORED_DIRS = {'__pycache__', '.git', 'node_modules', '.ruff_cache', '.pytest_cache', '.mypy_cache'}
IGNORED_SUFFIXES = ('.pyc', '.pyo')
SCHEMA = 'AiPlatformReconcileV1'

# id, AI platform, which user home, directory relative to it, how the expectation is computed.
#   ai          skills whose effective ai_platforms contain the target's AI platform
#   managed_wsl the WSL publisher scope (managed_wsl_order); the store is the publisher's output,
#               so it holds every managed skill even when its claude flag is false (exposure is
#               decided separately by ~/.claude/skills)
#   none        nothing custom is distributed there; only third-party entries may exist
TARGETS = (
    {'id': 'claude-wsl-links', 'ai': 'claude', 'home': 'wsl', 'rel': '.claude/skills', 'expect': 'ai',
     'label': 'WSL ~/.claude/skills（Claude Code 读取，链接到发布库）'},
    {'id': 'claude-wsl-store', 'ai': 'claude', 'home': 'wsl', 'rel': '.local/share/claude-skill-store',
     'expect': 'managed_wsl', 'label': 'WSL claude-skill-store（受管发布库）'},
    {'id': 'claude-windows', 'ai': 'claude', 'home': 'win', 'rel': '.claude/skills', 'expect': 'none',
     'label': 'Windows ~/.claude/skills（Windows 侧 Claude，无自建分发链路）'},
    {'id': 'codex-windows', 'ai': 'codex', 'home': 'win', 'rel': '.codex/skills', 'expect': 'ai',
     'label': 'Windows Codex ~/.codex/skills'},
    {'id': 'codex-wsl', 'ai': 'codex', 'home': 'wsl', 'rel': '.codex/skills', 'expect': 'none',
     'label': 'WSL ~/.codex/skills（WSL 不安装 Codex）'},
    {'id': 'opencode-borrowed', 'ai': 'opencode', 'home': 'win', 'rel': '.codex/skills', 'expect': 'ai',
     'presence_only': True, 'label': 'OpenCode 借用 Windows Codex 目录（内容差异在 codex-windows 一节）'},
    {'id': 'opencode-own', 'ai': 'opencode', 'home': 'win', 'rel': '.config/opencode/skills', 'expect': 'none',
     'label': 'OpenCode 自有 ~/.config/opencode/skills'},
    {'id': 'codebuddy-windows', 'ai': 'codebuddy', 'home': 'win', 'rel': '.codebuddy/skills', 'expect': 'ai',
     'label': 'CodeBuddy ~/.codebuddy/skills（暂不是分发目标）'},
)
TARGET_IDS = tuple(t['id'] for t in TARGETS)
# extra/missing/differs: ordinary known exceptions. deferred: a publication postponed on purpose;
# it only tolerates *content* differing from the source repository (never missing or extra).
EXCEPTION_KINDS = {'extra', 'missing', 'differs', 'deferred'}
OPENCODE_CONFIGS = ('.config/opencode/opencode.jsonc', '.config/opencode/opencode.json')


class DeclarationError(Exception):
    """platforms.json is unreadable or malformed: the reconciliation cannot run."""


# ---------------------------------------------------------------- declaration -----------------
def load_manifest(path: Path) -> dict:
    try:
        manifest = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise DeclarationError('manifest_missing:' + str(path))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise DeclarationError('manifest_unreadable:%s:%s' % (path, exc))
    if not isinstance(manifest, dict) or not isinstance(manifest.get('skills'), dict) or not manifest['skills']:
        raise DeclarationError('manifest_malformed:skills_object_required')
    if not isinstance(manifest.get('managed_wsl_order'), list):
        raise DeclarationError('manifest_malformed:managed_wsl_order_list_required')
    exceptions = manifest.get('ai_platform_known_exceptions', [])
    if not isinstance(exceptions, list):
        raise DeclarationError('manifest_malformed:known_exceptions_not_list')
    for item in exceptions:
        if (not isinstance(item, dict) or item.get('target') not in TARGET_IDS
                or item.get('kind') not in EXCEPTION_KINDS
                or not isinstance(item.get('skill'), str) or not item.get('reason')):
            raise DeclarationError('manifest_malformed:known_exception_invalid:' + json.dumps(item, ensure_ascii=False))
        if item['kind'] == 'deferred':
            # A deferral must name a declared skill, say why, and say which event ends it (no dates).
            problem = ('skill_not_declared' if item['skill'] not in manifest['skills'] else
                       'reason_required' if not isinstance(item['reason'], str) or not item['reason'].strip() else
                       'release_when_required' if not isinstance(item.get('release_when'), str)
                       or not item['release_when'].strip() else None)
            if problem:
                raise DeclarationError('manifest_malformed:deferred_invalid:%s:%s' % (
                    problem, json.dumps(item, ensure_ascii=False)))
    try:
        for name, entry in manifest['skills'].items():
            ai_platforms_for(entry, name)
    except ValueError as exc:
        raise DeclarationError(str(exc))
    return manifest


def safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:  # e.g. Windows error 448 on a link the OS refuses to resolve
        return False


def safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


# ---------------------------------------------------------------- trees and markers -----------
def tree(root: Path) -> dict[str, str]:
    """Relative path -> sha256 over a whole skill directory (symlinks followed, caches excluded)."""
    result: dict[str, str] = {}
    root = root.resolve()
    for current, dirs, names in os.walk(root, followlinks=True):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        for name in sorted(names):
            if name.endswith(IGNORED_SUFFIXES):
                continue
            path = Path(current) / name
            relative = path.relative_to(root).as_posix()
            try:
                result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                result[relative] = 'UNREADABLE'
    return result


def is_custom_skill(skill_dir: Path) -> bool:
    """True when SKILL.md frontmatter carries metadata.x-custom-skill: true."""
    try:
        lines = (skill_dir / 'SKILL.md').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return False
    if not lines or lines[0].strip() != '---':
        return False
    parent = None
    for line in lines[1:]:
        if line.strip() == '---':
            return False
        if line and not line[0].isspace():
            parent = line.split(':', 1)[0].strip()
            continue
        match = re.match(r'^\s+x-custom-skill:\s*["\']?(true)["\']?\s*$', line)
        if match and parent == 'metadata':
            return True
    return False


def git_state(source: Path) -> dict:
    """Commit and the set of top-level directories with uncommitted changes (None when unknown)."""
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0'}
    try:
        commit = subprocess.check_output(['git', '-C', str(source), 'rev-parse', '--short', 'HEAD'], text=True,
                                         encoding='utf-8', env=env, timeout=30, stderr=subprocess.DEVNULL).strip()
        raw = subprocess.check_output(['git', '-C', str(source), 'status', '--porcelain=v1', '--untracked-files=all', '-z'],
                                      text=True, encoding='utf-8', env=env, timeout=60, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return {'commit': None, 'dirty': None}
    dirty, tokens, skip = set(), raw.split('\0'), False
    for token in tokens:
        if skip:
            skip = False
            continue
        if len(token) > 3 and token[2] == ' ':
            dirty.add(token[3:].split('/')[0])
            skip = token[0] in 'RC' or token[1] in 'RC'
    return {'commit': commit, 'dirty': dirty}


# ---------------------------------------------------------------- opencode premise ------------
def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside strings."""
    out, i, n, in_string = [], 0, len(text), False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == '\\' and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            out.append(ch)
        elif text.startswith('//', i):
            while i < n and text[i] != '\n':
                i += 1
            continue
        elif text.startswith('/*', i):
            end = text.find('*/', i + 2)
            i = n if end < 0 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    cleaned = ''.join(out)
    result, in_string, i = [], False, 0
    while i < len(cleaned):
        ch = cleaned[i]
        if in_string:
            result.append(ch)
            if ch == '\\' and i + 1 < len(cleaned):
                result.append(cleaned[i + 1])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            result.append(ch)
        elif ch == ',' and re.match(r'\s*[}\]]', cleaned[i + 1:]):
            pass
        else:
            result.append(ch)
        i += 1
    return ''.join(result)


def normalize_win_path(value: str | Path) -> str:
    """Compare Windows paths whether written C:/x, C:\\x or /mnt/c/x."""
    text = str(value).replace('\\', '/').rstrip('/')
    match = re.match(r'^/mnt/([a-zA-Z])(/.*)?$', text)
    if match:
        text = match.group(1) + ':' + (match.group(2) or '')
    return text.lower()


def opencode_premise(windows_home: Path | None, codex_dir: Path | None) -> dict:
    """Check that OpenCode's skills.paths still includes the Windows Codex directory."""
    if windows_home is None or codex_dir is None:
        return {'status': 'unverified', 'detail': 'windows_home_not_located', 'paths': []}
    paths, parsed, seen = [], 0, []
    for relative in OPENCODE_CONFIGS:
        config = windows_home / relative
        if not safe_is_file(config):
            continue
        seen.append(str(config))
        try:
            data = json.loads(strip_jsonc(config.read_text(encoding='utf-8')))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        parsed += 1
        skills = data.get('skills') if isinstance(data, dict) else None
        listed = skills.get('paths') if isinstance(skills, dict) else None
        if isinstance(listed, list):
            paths.extend(str(p) for p in listed)
    if not parsed:
        return {'status': 'unverified', 'detail': 'config_missing_or_unparseable', 'paths': [], 'configs': seen}
    wanted = normalize_win_path(codex_dir)
    ok = any(normalize_win_path(p) == wanted for p in paths)
    return {'status': 'ok' if ok else 'broken',
            'detail': 'skills.paths_includes_codex_dir' if ok else 'skills.paths_lacks_codex_dir',
            'paths': paths, 'configs': seen}


# ---------------------------------------------------------------- roots -----------------------
def locate_windows_home(explicit: str | None, host: str) -> Path | None:
    if explicit:
        return Path(explicit)
    if os.environ.get('WINDOWS_HOME'):
        return Path(os.environ['WINDOWS_HOME'])
    if host == 'windows':
        return Path.home()
    users = Path('/mnt/c/Users')
    if not safe_is_dir(users):
        return None
    markers = ('.codex', '.codebuddy', '.config/opencode', '.claude')
    try:
        found = [d for d in sorted(users.iterdir())
                 if safe_is_dir(d) and not d.name.startswith('.') and any((d / m).exists() for m in markers)]
    except OSError:
        return None
    return found[0] if len(found) == 1 else None


def resolve_roots(host: str, wsl_home: str | None, windows_home: str | None) -> dict:
    wsl = Path(wsl_home) if wsl_home else (Path.home() if host in {'wsl', 'linux'} else None)
    return {'wsl': wsl, 'win': locate_windows_home(windows_home, host)}


# ---------------------------------------------------------------- evaluation ------------------
def expected_names(manifest: dict, target: dict) -> list[str]:
    if target['expect'] == 'none':
        return []
    if target['expect'] == 'managed_wsl':
        return [n for n in manifest['managed_wsl_order'] if n in manifest['skills']]
    return [n for n, e in manifest['skills'].items() if target['ai'] in ai_platforms_for(e, n)]


def diff_detail(installed: dict, source: dict) -> dict:
    return {'only_installed': sorted(set(installed) - set(source)),
            'only_source': sorted(set(source) - set(installed)),
            'changed': sorted(k for k in set(installed) & set(source) if installed[k] != source[k])}


def scan_directory(directory: Path) -> tuple[dict, list, list]:
    """Entries of one install directory: name -> info; dangling symlinks; entries that cannot be read.

    A link whose target the OS refuses to resolve (for example Windows error 448, untrusted mount
    point, on a Linux-style target) counts as dangling instead of crashing the run.
    """
    entries, dangling, unreadable = {}, [], []
    for child in sorted(directory.iterdir(), key=lambda p: p.name):
        if child.name.startswith('.'):
            continue
        link = child.is_symlink()
        try:
            if link and not child.exists():
                dangling.append({'name': child.name, 'link': os.readlink(child)})
                continue
            if not child.is_dir():
                continue
            entries[child.name] = {'link': os.readlink(child) if link else None,
                                   'has_skill_md': (child / 'SKILL.md').is_file()}
        except OSError as exc:
            if link:
                dangling.append({'name': child.name, 'link': os.readlink(child), 'error': str(exc)[:120]})
            else:
                unreadable.append({'name': child.name, 'error': str(exc)[:120]})
    return entries, dangling, unreadable


def evaluate_target(target: dict, directory: Path | None, home_state: str, manifest: dict, source: Path,
                    git: dict, source_trees: dict, exceptions: list, compare_content: bool = True) -> dict:
    expected = expected_names(manifest, target)
    result = {'id': target['id'], 'ai_platform': target['ai'], 'label': target['label'],
              'path': str(directory) if directory else None, 'home_state': home_state,
              'status': 'checked', 'expected': expected, 'ok': [], 'missing': [], 'extra': [],
              'differs': [], 'pending_source_dirty': [], 'dangling': [], 'unreadable': [], 'known_exceptions': [],
              'deferred': [{'name': d['skill'], 'reason': d['reason'], 'release_when': d.get('release_when'),
                            'state': 'unchecked'}
                           for d in exceptions if d['target'] == target['id'] and d['kind'] == 'deferred'],
              'non_custom': [], 'notes': []}
    deferred = {d['name']: d for d in result['deferred']}
    if target.get('presence_only'):
        result['notes'].append('只核对是否在场；内容差异见 codex-windows 一节，不重复计数')
    if not compare_content:
        result['notes'].append('--no-content：只核对在场、悬空与出处标记，未比对内容')
    if home_state == 'skipped_by_host':
        result['status'] = 'skipped'
        result['notes'].append('本机无法直接读取该目录，已跳过（换到能读取它的系统运行）')
        return result
    if directory is None or not safe_is_dir(directory):
        result['status'] = 'directory_missing'
        result['directory_missing_is_drift'] = bool(expected)
        result['notes'].append('目录不存在' + ('，应装手册无法核对' if expected else '，且本平台无应装手册'))
        return result
    try:
        entries, dangling, unreadable = scan_directory(directory)
    except OSError as exc:
        result['status'] = 'directory_unreadable'
        result['directory_missing_is_drift'] = bool(expected)
        result['notes'].append('目录读取失败：%s' % str(exc)[:120])
        return result
    result['unreadable'] = [{**u, 'declared': u['name'] in manifest['skills']} for u in unreadable]
    by_kind = {}
    for item in exceptions:
        if item['target'] == target['id'] and item['kind'] != 'deferred':
            by_kind[(item['skill'], item['kind'])] = item
    used = set()

    def known(name: str, kind: str, extra: dict | None = None) -> bool:
        item = by_kind.get((name, kind))
        if item is None:
            return False
        used.add((name, kind))
        result['known_exceptions'].append({'name': name, 'kind': kind, 'reason': item['reason'], **(extra or {})})
        return True

    dangling_names = {d['name'] for d in dangling}
    for item in dangling:
        declared = item['name'] in manifest['skills']
        result['dangling'].append({**item, 'declared': declared,
                                   'expected_here': item['name'] in expected})
    unreadable_names = {u['name'] for u in unreadable}
    for name in expected:
        if name in dangling_names or name in unreadable_names:
            continue
        if name in deferred and name in expected and name not in entries:
            deferred[name]['state'] = 'not_installed'  # a deferral never hides a missing install
        if name not in entries:
            if not known(name, 'missing'):
                result['missing'].append({'name': name, 'reason': '声明应装但没装'})
            continue
        if target.get('presence_only'):
            result['ok'].append(name)
            continue
        info = entries[name]
        if not compare_content and info['has_skill_md']:
            result['ok'].append(name)  # present with an entry point; content deliberately not compared
            continue
        if not info['has_skill_md']:
            if name in deferred:
                deferred[name]['state'] = 'broken_install'  # no SKILL.md: not a content difference
            if not known(name, 'differs'):
                result['differs'].append({'name': name, 'reason': '目录存在但没有 SKILL.md', 'link': info['link']})
            continue
        installed = tree(directory / name)
        if name not in source_trees:
            source_trees[name] = tree(source / name) if safe_is_dir(source / name) else None
        reference = source_trees[name]
        if reference is None:
            result['differs'].append({'name': name, 'reason': '源仓里没有该目录，无法比对', 'link': info['link']})
        elif installed == reference:
            result['ok'].append(name)
            if name in deferred:
                deferred[name]['state'] = 'expired'
        elif name in deferred:
            deferred[name]['state'] = 'active'
            deferred[name]['detail'] = diff_detail(installed, reference)
        else:
            detail = {'name': name, 'reason': '整目录树哈希与源仓工作树不同', 'link': info['link'],
                      **diff_detail(installed, reference)}
            if git['dirty'] is not None and name in git['dirty']:
                detail['reason'] += '；源仓该技能有未提交改动，视为待提交发布'
                result['pending_source_dirty'].append(detail)
            elif not known(name, 'differs', {'detail': detail}):
                result['differs'].append(detail)
    if not target.get('presence_only'):
        for name, info in entries.items():
            if name in expected:
                continue
            declared = name in manifest['skills']
            custom = declared or is_custom_skill(directory / name)
            if custom:
                kind = 'declared_but_not_for_this_platform' if declared else 'custom_not_in_manifest'
                if not known(name, 'extra'):
                    result['extra'].append({'name': name, 'kind': kind, 'link': info['link'],
                                            'reason': '源仓声明里没有该平台' if declared else '带自建出处标记却不在 platforms.json'})
            else:
                result['non_custom'].append({'name': name, 'link': info['link']})
    for key, item in by_kind.items():
        if key not in used:
            result['notes'].append('已知例外未触发（可清理）：%s/%s' % key)
    for name, item in deferred.items():
        if name not in expected:
            item['state'] = 'not_expected'  # registered for a skill this directory is not meant to hold
    return result


def counts(item: dict) -> dict:
    return {'expected': len(item['expected']), 'ok': len(item['ok']), 'missing': len(item['missing']),
            'extra': len(item['extra']), 'differs': len(item['differs']),
            'pending_source_dirty': len(item['pending_source_dirty']),
            'dangling': len(item['dangling']), 'unreadable': len(item['unreadable']), 'known_exceptions': len(item['known_exceptions']),
            'deferred': sum(1 for d in item['deferred'] if d['state'] == 'active'),
            'deferred_expired': sum(1 for d in item['deferred'] if d['state'] == 'expired'),
            'non_custom': len(item['non_custom'])}


def drift_count(item: dict, strict: bool) -> int:
    total = len(item['missing']) + len(item['extra']) + len(item['differs'])
    total += sum(1 for d in item['dangling'] if d['declared'])
    total += sum(1 for u in item['unreadable'] if u['declared'])
    if item.get('directory_missing_is_drift'):
        total += 1
    if strict:
        total += len(item['pending_source_dirty'])
    return total


def build_report(manifest: dict, source: Path, host: str, roots: dict, platforms: list[str] | None = None,
                 strict: bool = False, git: dict | None = None, compare_content: bool = True) -> dict:
    if git is None:
        git = git_state(source) if compare_content else {'commit': None, 'dirty': None}
    exceptions = manifest.get('ai_platform_known_exceptions', [])
    source_trees: dict = {}
    codex_dir = roots['win'] / '.codex/skills' if roots['win'] else None
    premise = opencode_premise(roots['win'], codex_dir)
    targets = []
    for target in TARGETS:
        if platforms and target['ai'] not in platforms:
            continue
        home = roots[target['home']]
        if home is None:
            state = 'skipped_by_host' if target['home'] == 'wsl' and host == 'windows' else 'not_located'
            directory = None
        else:
            state, directory = 'ok', home / target['rel']
        item = evaluate_target(target, directory, state, manifest, source, git, source_trees, exceptions, compare_content)
        if target['id'] == 'opencode-borrowed':
            item['premise'] = premise
            if premise['status'] == 'broken':
                item['premise_is_drift'] = True
        targets.append(item)
    problems = ai_platform_declaration_problems(manifest)
    drift = sum(drift_count(t, strict) for t in targets) + len(problems)
    drift += sum(1 for t in targets if t.get('premise_is_drift'))
    deferred = [{'target': t['id'], **d} for t in targets for d in t['deferred']]
    return {'schema': SCHEMA, 'host': host, 'strict': strict, 'content_compared': compare_content,
            'source': {'path': str(source), 'commit': git['commit'],
                       'dirty_skills': None if git['dirty'] is None else sorted(n for n in git['dirty'] if n in manifest['skills']),
                       'git_state_known': git['dirty'] is not None},
            'manifest': {'schema_version': manifest.get('schema_version'), 'skills': len(manifest['skills']),
                         'managed_wsl': len(manifest['managed_wsl_order'])},
            'declared': {p: [n for n, e in manifest['skills'].items() if p in ai_platforms_for(e, n)]
                         for p in AI_PLATFORMS},
            'declaration_problems': problems,
            'deferred': deferred,
            'deferred_active': sum(1 for d in deferred if d['state'] == 'active'),
            'deferred_expired': [d['target'] + '/' + d['name'] for d in deferred if d['state'] == 'expired'],
            'targets': [{**t, 'counts': counts(t)} for t in targets],
            'drift_total': drift, 'exit_code': 1 if drift else 0}


# ---------------------------------------------------------------- output ----------------------
def render_text(report: dict) -> str:
    out = ['# AI 平台声明对实际对账（只读）', '']
    src = report['source']
    dirty = '未知（git 不可用）' if not src['git_state_known'] else (', '.join(src['dirty_skills']) or '无')
    out += ['- 声明：platforms.json schema_version %s，%d 本，受管 WSL %d 本' % (
        report['manifest']['schema_version'], report['manifest']['skills'], report['manifest']['managed_wsl']),
        '- 源仓：%s @ %s；有未提交改动的声明项：%s' % (src['path'], src['commit'] or '未知', dirty),
        '- 运行主机：%s；口径：%s' % (report['host'], '整目录树 sha256（跟随链接，排除缓存目录与 *.pyc），以源仓工作树为准'
                                  if report['content_compared'] else '--no-content，只核对在场/悬空/出处标记，**未比对内容**'),
        '- 各平台声明数：' + '，'.join('%s %d' % (p, len(v)) for p, v in report['declared'].items()), '']
    if report['declaration_problems']:
        out += ['## 声明自检失败（算漂移）', ''] + ['- ' + p for p in report['declaration_problems']] + ['']
    out += ['## 总览', '', '| 平台 | 目录 | 应装 | 一致 | 缺装 | 多装 | 不一致 | 待提交发布 | 延期发布 | 悬空 | 已知例外 | 非自建 |',
            '|---|---|---|---|---|---|---|---|---|---|---|---|']
    for t in report['targets']:
        if t['status'] == 'checked':
            c = t['counts']
            row = [c['expected'], c['ok'], c['missing'], c['extra'], c['differs'], c['pending_source_dirty'],
                   c['deferred'], c['dangling'], c['known_exceptions'], c['non_custom']]
        else:
            tag = {'skipped': '已跳过', 'directory_unreadable': '目录读取失败'}.get(t['status'], '目录不存在')
            row = [len(t['expected']), tag] + ['-'] * 8
        out.append('| %s | %s | ' % (t['ai_platform'], t['id']) + ' | '.join(map(str, row)) + ' |')
    out.append('')
    states = {'active': '内容与源仓不同，按登记延期，不算漂移',
              'expired': '已与源仓一致：这条延期登记已过期，可以删除',
              'unchecked': '本次未能核对内容（目录不可读、被跳过、--no-content 或无法比对）',
              'not_installed': '没装：缺装照常算漂移，延期不掩盖',
              'broken_install': '目录没有 SKILL.md：不是内容差异，照常算漂移',
              'not_expected': '该目录本不应装这本，登记无效，可以删除'}
    out += ['## 延期发布（已登记的有意延期；每次都列出）', '']
    if report['deferred']:
        for d in report['deferred']:
            out += ['- %s / %s：%s' % (d['target'], d['name'], states[d['state']]),
                    '  - 原因：' + str(d['reason']), '  - 解除条件：' + str(d['release_when'])]
    else:
        out.append('- 无')
    out.append('')
    by_platform: dict = {}
    for t in report['targets']:
        by_platform.setdefault(t['ai_platform'], []).append(t)
    for platform, items in by_platform.items():
        out += ['## ' + platform, '']
        for t in items:
            out += ['### %s（%s）' % (t['label'], t['id']), '', '目录：`%s`' % (t['path'] or '未定位'), '']
            if t['status'] != 'checked':
                out += ['- ' + n for n in t['notes']] + ['']
                continue
            out += ['- 应装 %d，一致 %d' % (len(t['expected']), len(t['ok']))]
            out += ['- ' + n for n in t['notes']]
            out += ['- 缺装：%s：%s' % (i['name'], i['reason']) for i in t['missing']]
            out += ['- 多装（%s）：%s%s' % (i['kind'], i['name'], '' if not i['link'] else ' →' + i['link']) for i in t['extra']]
            for i in t['differs'] + t['pending_source_dirty']:
                tag = '待提交发布' if i in t['pending_source_dirty'] else '不一致'
                more = ''
                if 'changed' in i:
                    more = '（源仓独有 %d、已装独有 %d、内容不同 %d：%s）' % (
                        len(i['only_source']), len(i['only_installed']), len(i['changed']),
                        ', '.join((i['changed'] + i['only_source'] + i['only_installed'])[:5]))
                out.append('- %s：%s：%s%s' % (tag, i['name'], i['reason'], more))
            for i in t['dangling']:
                scope = '声明项，算漂移' if i['declared'] else '非自建，不算漂移'
                out.append('- 悬空链接：%s →%s（%s）%s' % (i['name'], i['link'], scope,
                                                        '' if 'error' not in i else '；系统拒绝解析：' + i['error']))
            for i in t['unreadable']:
                out.append('- 无法读取：%s（%s）：%s' % (i['name'], '声明项，算漂移' if i['declared'] else '非声明项，不算漂移', i['error']))
            out += ['- 已知例外：%s（%s）：%s' % (i['name'], i['kind'], i['reason']) for i in t['known_exceptions']]
            if t['non_custom']:
                out.append('- 非自建项（只列出）：' + ', '.join(i['name'] for i in t['non_custom']))
            if 'premise' in t:
                p = t['premise']
                out.append('- OpenCode 前提（skills.paths 含 Windows Codex 目录）：%s（%s）%s' % (
                    {'ok': '成立', 'broken': '不成立，算漂移', 'unverified': '未核实'}[p['status']], p['detail'],
                    ('；paths=' + ', '.join(p['paths'])) if p['paths'] else ''))
            out.append('')
    verdict = '发现 %d 项真实漂移，退出码 1' % report['drift_total'] if report['drift_total'] else '没有真实漂移，退出码 0'
    out += ['## 结论', '', verdict + ('（--strict：待提交发布也算）' if report['strict'] else
                                       '；已知例外、延期发布、非自建项、待提交发布、非声明项悬空链接不计入'), '']
    return '\n'.join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--json', action='store_true', help='print machine-readable JSON instead of the table')
    parser.add_argument('--ai-platform', action='append', choices=AI_PLATFORMS,
                        help='limit to one AI platform; repeat to select several')
    parser.add_argument('--no-content', action='store_true',
                        help='presence-only mode for hosts that cannot read the source repository (no content comparison)')
    parser.add_argument('--strict', action='store_true', help='count skills pending commit/publish as drift too')
    parser.add_argument('--source', default=str(SOURCE), help='source repository (default: this repository)')
    parser.add_argument('--manifest', help='platforms.json to read (default: <source>/platforms.json)')
    parser.add_argument('--windows-home', help='Windows user profile (default: auto-detect under /mnt/c/Users)')
    parser.add_argument('--wsl-home', help='WSL user home (default: this user on WSL; unavailable on Windows)')
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    source = Path(args.source)
    host = detect_platform()
    try:
        manifest = load_manifest(Path(args.manifest) if args.manifest else source / 'platforms.json')
    except DeclarationError as exc:
        message = {'schema': SCHEMA, 'error': str(exc), 'exit_code': 2}
        print(json.dumps(message, ensure_ascii=False, indent=2) if args.json else '无法对账：声明文件有问题：' + str(exc))
        return 2
    if not args.no_content and not safe_is_dir(source):
        message = {'schema': SCHEMA, 'error': 'source_unreadable:' + str(source), 'exit_code': 2}
        print(json.dumps(message, ensure_ascii=False, indent=2) if args.json else
              '无法对账：读不到源仓 %s（只想核对在场情况请加 --no-content）' % source)
        return 2
    report = build_report(manifest, source, host, resolve_roots(host, args.wsl_home, args.windows_home),
                          args.ai_platform, args.strict, compare_content=not args.no_content)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render_text(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
