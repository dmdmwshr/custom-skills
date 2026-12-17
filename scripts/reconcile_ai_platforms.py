#!/usr/bin/env python3
"""Read-only reconciliation of platforms.json (declared) against the real AI-client skill directories.

Per AI platform (codex, claude, opencode, codebuddy) and per install directory it reports:
missing (declared but not installed), extra (installed but not declared; only custom skills are
counted, third-party ones are listed apart), differing content (whole-tree sha256), dangling
symlinks, deferred publications and known exceptions. Nothing is written to the source repository
or any install directory (git is always run with --no-optional-locks and GIT_OPTIONAL_LOCKS=0, so
it never creates .git/index.lock either).

The version a skill *should* have is the one committed in the source repository's HEAD (only
tracked files), and the declaration (platforms.json) is read from HEAD too; the working tree is read
only when git is unusable, and then the report says so (partial coverage, never exit 0). Exit code:
0 no drift, 1 real drift, 2 the check could not give a trustworthy answer (corrupt platforms.json,
unreadable source, OpenCode's borrowed-directory premise unverified, a baseline that is not the
committed version, or an unexpected internal error).

Runs on WSL (Windows directories are read through /mnt/c) and on Windows (WSL directories are
skipped because they are not reachable from there; the report then says its coverage is partial).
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
from host_platform import (AI_PLATFORMS, HASH_EXCLUDED_DIRS, HASH_EXCLUDED_SUFFIXES,
                           ai_platform_declaration_problems, ai_platforms_for, detect_platform)

SOURCE = Path(__file__).resolve().parents[1]
SCHEMA = 'AiPlatformReconcileV1'
USERS_ROOT = Path('/mnt/c/Users')
MAX_TREE_FILES = 100_000   # files + directories visited per tree; more (or deeper than MAX_TREE_DEPTH) is "not fully readable"
MAX_TREE_DEPTH = 40
GIT_TIMEOUT = 120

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
# it only tolerates the installed tree staying exactly as pinned (never missing or extra).
EXCEPTION_KINDS = {'extra', 'missing', 'differs', 'deferred'}
EXCEPTION_KEYS = {'target', 'skill', 'kind', 'reason'}
DEFERRED_KEYS = EXCEPTION_KEYS | {'release_when', 'installed_tree_sha256'}
EXPIRY_KEY = re.compile(r'expir|deadline|(^|_)due|until|ttl|valid_?(to|until)|not_?after')
SHA256 = re.compile(r'^[0-9a-f]{64}$')
OPENCODE_CONFIGS = ('.config/opencode/opencode.jsonc', '.config/opencode/opencode.json')


class DeclarationError(Exception):
    """platforms.json is unreadable or malformed: the reconciliation cannot run."""


class _TreeLimit(Exception):
    """Internal: the file budget of one tree ran out."""


class GitError(Exception):
    """A git call failed or git is not usable for the source repository.

    reason: git_not_found | git_timeout | git_error | not_a_repository | not_repo_toplevel | unborn_head
    """

    def __init__(self, message: str, reason: str = 'git_error'):
        super().__init__(message)
        self.reason = reason


# ---------------------------------------------------------------- declaration -----------------
def exception_problem(item, skills: dict) -> str | None:
    """Why one ai_platform_known_exceptions entry is malformed (None when fine)."""
    if not isinstance(item, dict):
        return 'not_an_object'
    if item.get('target') not in TARGET_IDS:
        return 'target_unknown'
    if item.get('kind') not in EXCEPTION_KINDS:
        return 'kind_unknown'
    if not isinstance(item.get('skill'), str):
        return 'skill_required'
    if not item.get('reason'):
        return 'reason_required'
    deferred = item['kind'] == 'deferred'
    for key in item:
        if key not in (DEFERRED_KEYS if deferred else EXCEPTION_KEYS):
            return ('expiry_key_not_allowed:' if EXPIRY_KEY.search(str(key).lower()) else 'unknown_key:') + str(key)
    if deferred:
        # A deferral names a declared skill, says why, says which event ends it (never a date) and
        # pins the installed tree it tolerates.
        if item['skill'] not in skills:
            return 'skill_not_declared'
        if not isinstance(item['reason'], str) or not item['reason'].strip():
            return 'reason_required'
        if not isinstance(item.get('release_when'), str) or not item['release_when'].strip():
            return 'release_when_required'
        if not isinstance(item.get('installed_tree_sha256'), str) or not SHA256.match(item['installed_tree_sha256']):
            return 'installed_tree_sha256_required'
    return None


def load_manifest(path: Path) -> dict:
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        raise DeclarationError('manifest_missing:' + str(path))
    except (OSError, UnicodeDecodeError) as exc:
        raise DeclarationError('manifest_unreadable:%s:%s' % (path, exc))
    return parse_manifest(text, str(path))


def parse_manifest(text: str, label: str) -> dict:
    try:
        manifest = json.loads(text)
    except ValueError as exc:
        raise DeclarationError('manifest_unreadable:%s:%s' % (label, exc))
    if not isinstance(manifest, dict) or not isinstance(manifest.get('skills'), dict) or not manifest['skills']:
        raise DeclarationError('manifest_malformed:skills_object_required')
    if not isinstance(manifest.get('managed_wsl_order'), list):
        raise DeclarationError('manifest_malformed:managed_wsl_order_list_required')
    for name in manifest['managed_wsl_order']:
        if not isinstance(name, str) or name not in manifest['skills']:
            raise DeclarationError('manifest_malformed:managed_wsl_order_unknown_skill:' + json.dumps(name, ensure_ascii=False))
    exceptions = manifest.get('ai_platform_known_exceptions', [])
    if not isinstance(exceptions, list):
        raise DeclarationError('manifest_malformed:known_exceptions_not_list')
    seen = set()
    for item in exceptions:
        problem = exception_problem(item, manifest['skills'])
        if problem is None:
            identity = (item['target'], item['skill'], item['kind'])
            problem = 'duplicate_registration' if identity in seen else None
            seen.add(identity)
        if problem:
            raise DeclarationError('manifest_malformed:%s_invalid:%s:%s' % (
                'deferred' if isinstance(item, dict) and item.get('kind') == 'deferred' else 'known_exception',
                problem, json.dumps(item, ensure_ascii=False)))
    try:
        for name, entry in manifest['skills'].items():
            ai_platforms_for(entry, name)
    except ValueError as exc:
        raise DeclarationError(str(exc))
    return manifest


def read_declaration(source: Path, explicit: str | None, git: dict) -> tuple[dict, dict]:
    """The declaration to reconcile against, and where it came from.

    Default: platforms.json as committed in the source repository's HEAD (an uncommitted edit of it
    must not be able to excuse drift); the working-tree file is read only when git is unusable or the
    file was never committed, and that is reported. --manifest <path> reads exactly that file.
    """
    if explicit:
        return load_manifest(Path(explicit)), {'source': 'explicit', 'dirty': None, 'fallback_reason': None}
    path = source / 'platforms.json'
    if git.get('available'):
        try:
            if not run_git(source, 'ls-tree', '-z', 'HEAD', '--', 'platforms.json').strip(b'\0'):
                return load_manifest(path), {'source': 'worktree', 'dirty': None, 'fallback_reason': 'manifest_untracked'}
            committed = run_git(source, 'cat-file', 'blob', 'HEAD:platforms.json')
        except GitError as exc:
            return load_manifest(path), {'source': 'worktree', 'dirty': None, 'fallback_reason': exc.reason}
        try:
            dirty = path.read_bytes() != committed
        except OSError:
            dirty = True
        try:
            text = committed.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise DeclarationError('manifest_unreadable:HEAD:platforms.json:%s' % exc)
        return parse_manifest(text, 'HEAD:platforms.json'), {'source': 'head', 'dirty': dirty, 'fallback_reason': None}
    return load_manifest(path), {'source': 'worktree', 'dirty': None, 'fallback_reason': None}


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


# ---------------------------------------------------------------- trees ------------------------
def _excluded_file(name: str) -> bool:
    return name in HASH_EXCLUDED_DIRS or Path(name).suffix in HASH_EXCLUDED_SUFFIXES


def read_tree(root: Path) -> dict[str, str]:
    """Relative path -> sha256 over a whole skill directory (symlinks followed).

    Excludes exactly what the publisher excludes (host_platform.HASH_EXCLUDED_*). A tree that cannot
    be read completely (unreadable file or directory, symlink cycle, special file, size or depth
    limit) carries marker entries: 'UNREADABLE' values and '!incomplete:<why>:<path>' keys. Such a
    tree never compares equal to anything (see trees_equal).
    """
    files: dict[str, str] = {}
    budget = [MAX_TREE_FILES]
    resolved: dict[str, str] = {}      # link target -> real path, so a "diamond" of links is not resolved again and again

    def real_of(entry, parent_real: str) -> str:
        """Real path of a sub-directory entry that lives physically in parent_real (a real, link-free path)."""
        if not entry.is_symlink():
            return os.path.join(parent_real, entry.name)
        target = os.path.join(parent_real, os.readlink(entry.path))
        if target not in resolved:
            resolved[target] = os.path.realpath(target)
        return resolved[target]

    def mark(why: str, relative: str) -> None:
        files['!incomplete:%s:%s' % (why, relative or '.')] = 'INCOMPLETE'

    def walk(directory: str, relative: str, ancestors: tuple, depth: int) -> None:
        if depth > MAX_TREE_DEPTH:
            mark('depth_limit', relative)
            return
        try:
            with os.scandir(directory) as scan:
                entries = sorted(scan, key=lambda e: e.name)
        except OSError:
            mark('unreadable_directory', relative)
            return
        for entry in entries:
            path = (relative + '/' if relative else '') + entry.name
            try:
                is_dir = entry.is_dir()
                real = real_of(entry, ancestors[-1]) if is_dir and entry.name not in HASH_EXCLUDED_DIRS else None
            except OSError:
                mark('unreadable_entry', path)
                continue
            if is_dir:
                if real is None:
                    continue
                if real in ancestors:
                    mark('symlink_cycle', path)
                    continue
                budget[0] -= 1             # a directory costs as much as a file: a "diamond" of links has no files
                if budget[0] < 0:
                    mark('directory_limit', path)
                    raise _TreeLimit
                walk(entry.path, path, ancestors + (real,), depth + 1)
                continue
            if _excluded_file(entry.name):
                continue
            budget[0] -= 1
            if budget[0] < 0:
                mark('file_limit', path)
                raise _TreeLimit
            try:
                if not entry.is_file():
                    if entry.is_symlink():          # dangling link inside the tree
                        files[path] = 'UNREADABLE'
                    else:
                        mark('special_file', path)
                    continue
                files[path] = hashlib.sha256(Path(entry.path).read_bytes()).hexdigest()
            except OSError:
                files[path] = 'UNREADABLE'

    try:
        walk(str(root), '', (os.path.realpath(root),), 0)
    except _TreeLimit:
        pass
    return files


tree = read_tree


def tree_complete(files: dict | None) -> bool:
    return files is not None and not any(k.startswith('!') or v == 'UNREADABLE' for k, v in files.items())


def trees_equal(a: dict | None, b: dict | None) -> bool:
    """Equal only when both sides were read completely; an unreadable file is never 'the same'."""
    return tree_complete(a) and tree_complete(b) and a == b


def tree_hash(files: dict | None) -> str | None:
    """Whole-tree sha256 (None for a tree that was not read completely)."""
    if not tree_complete(files):
        return None
    return hashlib.sha256('\n'.join('%s\t%s' % (k, v) for k, v in sorted(files.items())).encode('utf-8', 'surrogateescape')).hexdigest()


def diff_detail(installed: dict, source: dict) -> dict:
    keys = set(installed) & set(source)
    return {'only_installed': sorted(k for k in set(installed) - set(source) if not k.startswith('!')),
            'only_source': sorted(k for k in set(source) - set(installed) if not k.startswith('!')),
            'changed': sorted(k for k in keys if installed[k] != source[k] or installed[k] == 'UNREADABLE'),
            'unreadable_installed': sorted(k for k, v in installed.items() if v == 'UNREADABLE'),
            'unreadable_source': sorted(k for k, v in source.items() if v == 'UNREADABLE'),
            'incomplete_installed': sorted(k for k in installed if k.startswith('!')),
            'incomplete_source': sorted(k for k in source if k.startswith('!'))}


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


# ---------------------------------------------------------------- git (never takes a lock) ----
NO_GIT = {'commit': None, 'dirty': None, 'available': False, 'reason': None}


def git_env() -> dict:
    """Environment for every git child: no inherited GIT_* (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE ... would
    point git at some other repository), only the two switches that keep it read-only and non-interactive."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env['GIT_OPTIONAL_LOCKS'] = '0'
    env['GIT_TERMINAL_PROMPT'] = '0'
    return env


def run_git(source: Path, *args: str, stdin: bytes | None = None, timeout: int = GIT_TIMEOUT) -> bytes:
    """The only way this tool runs git: read-only, no optional locks (so no .git/index.lock)."""
    command = ['git', '--no-optional-locks', '-C', str(source), *args]
    try:
        done = subprocess.run(command, input=stdin, capture_output=True, env=git_env(), timeout=timeout)
    except FileNotFoundError as exc:
        raise GitError(str(exc), 'git_not_found')
    except subprocess.TimeoutExpired as exc:
        raise GitError('git %s timed out after %ss' % (args[0], timeout), 'git_timeout')
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(str(exc), 'git_error')
    if done.returncode != 0:
        refused = b'not a git repository' in done.stderr
        raise GitError('git %s failed (%d)' % (args[0], done.returncode), 'not_a_repository' if refused else 'git_error')
    return done.stdout


def same_path(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def git_state(source: Path) -> dict:
    """HEAD commit and the top-level directories with uncommitted work (None when unknown).

    'available' is false (with a 'reason') unless git runs, the source IS the top level of its
    repository (checked by realpath, not by trusting what the environment says) and HEAD has a commit;
    the tool then falls back to the working tree and says its baseline is not the committed version.
    """
    unknown = {'commit': None, 'dirty': None, 'available': False}
    try:
        top = run_git(source, 'rev-parse', '--show-toplevel').decode('utf-8', 'surrogateescape').strip()
        if not top or not same_path(top, source):
            return {**unknown, 'reason': 'not_repo_toplevel'}
        try:
            commit = run_git(source, 'rev-parse', '--verify', '--short', 'HEAD').decode('utf-8', 'replace').strip()
        except GitError as exc:
            return {**unknown, 'reason': 'unborn_head' if exc.reason == 'git_error' else exc.reason}
    except GitError as exc:
        return {**unknown, 'reason': exc.reason}
    try:
        raw = run_git(source, 'status', '--porcelain=v1', '--untracked-files=all', '-z').decode('utf-8', 'surrogateescape')
    except GitError:
        return {'commit': commit, 'dirty': None, 'available': True, 'reason': None}
    dirty, skip = set(), False
    for token in raw.split('\0'):
        if skip:
            skip = False
            continue
        if len(token) > 3 and token[2] == ' ':
            dirty.add(token[3:].split('/')[0])
            skip = token[0] in 'RC' or token[1] in 'RC'
    return {'commit': commit, 'dirty': dirty, 'available': True, 'reason': None}


def head_entries(source: Path, name: str) -> tuple[dict[str, str], int, int]:
    """Tracked files of one skill directory at HEAD -> blob sha, how many HEAD entries sit at that path, how
    many of them are plain files under it (before the cache exclusions).

    The counts tell "nothing at all" (a new skill, or one that was removed) from "something that is
    not a plain directory of files" (a symlink, a submodule) and from "only excluded cache files".
    """
    listing = run_git(source, 'ls-tree', '-r', '-z', 'HEAD', '--', name).split(b'\0')
    prefix, blobs, seen, plain = name + '/', {}, 0, 0
    for record in listing:
        if not record:
            continue
        seen += 1
        meta, _, raw_path = record.partition(b'\t')
        mode, kind, sha = meta.decode('ascii', 'replace').split(' ')
        path = raw_path.decode('utf-8', 'surrogateescape')
        if kind != 'blob' or not path.startswith(prefix):
            continue                      # symlinks, submodules and anything outside the skill directory
        plain += 1
        relative = path[len(prefix):]
        if any(part in HASH_EXCLUDED_DIRS for part in relative.split('/')) or Path(relative).suffix in HASH_EXCLUDED_SUFFIXES:
            continue
        blobs[relative] = sha
    return blobs, seen, plain


def head_digests(source: Path, blobs: dict[str, str]) -> dict[str, str]:
    """relative path -> sha256 of the blob content, read from git objects (nothing on disk)."""
    if not blobs:
        return {}
    unique = sorted(set(blobs.values()))
    out = run_git(source, 'cat-file', '--batch', stdin=('\n'.join(unique) + '\n').encode('ascii'))
    digests, position = {}, 0
    for sha in unique:
        end = out.index(b'\n', position)
        header = out[position:end].split(b' ')
        if len(header) != 3 or header[1] != b'blob':
            raise GitError('cat-file returned no blob for ' + sha)
        size = int(header[2])
        digests[sha] = hashlib.sha256(out[end + 1:end + 1 + size]).hexdigest()
        position = end + 1 + size + 1
    return {relative: digests[sha] for relative, sha in blobs.items()}


def head_tree(source: Path, name: str) -> dict[str, str]:
    """Tracked files of one skill directory at HEAD -> sha256 (kept for callers that only want the tree)."""
    return head_digests(source, head_entries(source, name)[0])


HEAD_EMPTY_WHY = {
    'removed': 'HEAD 里该手册已被移出跟踪（曾提交过，现在 HEAD 里没有）',
    'not_plain': 'HEAD 里该手册不是普通文件目录（符号链接或子模块）',
    'only_excluded': 'HEAD 里该手册只剩被排除的缓存文件，没有可比对的内容',
}


class SourceView:
    """What each skill *should* look like: HEAD's tracked files when git works, else the working tree."""

    def __init__(self, source: Path, git: dict):
        self.source, self.git = source, git
        self.cache: dict[str, dict] = {}
        self.fallbacks: dict[str, str] = {}      # skill -> why this one was read from the working tree

    def lookup(self, name: str) -> dict:
        if name in self.cache:
            return self.cache[name]
        info = self._lookup(name)
        self.cache[name] = info
        return info

    def new_uncommitted(self, name: str) -> bool:
        """A skill that has never been committed (git mode only): HEAD has nothing at that path and never had."""
        return self.git.get('available') and name not in self.fallbacks and self.lookup(name)['mode'] == 'new_uncommitted'

    def _lookup(self, name: str) -> dict:
        directory = self.source / name
        if self.git.get('available'):
            try:
                blobs, seen, plain = head_entries(self.source, name)
                if blobs:
                    tracked = head_digests(self.source, blobs)
                else:
                    tracked = {}
                    # HEAD has no usable file here: it is a new skill only if the path never appeared in HEAD's history
                    ever = bool(run_git(self.source, 'log', '-1', '--format=%H', 'HEAD', '--', name).strip())
            except (GitError, ValueError) as exc:
                self.fallbacks[name] = exc.reason if isinstance(exc, GitError) else 'git_error'
            else:
                dirty = self.git['dirty']
                if tracked:
                    return {'mode': 'head', 'tree': tracked, 'dirty': None if dirty is None else name in dirty}
                if seen == 0 and not ever:
                    if safe_is_dir(directory):
                        return {'mode': 'new_uncommitted', 'tree': None, 'dirty': True}
                    return {'mode': 'missing', 'tree': None, 'dirty': None}
                why = 'removed' if seen == 0 else ('only_excluded' if plain else 'not_plain')
                return {'mode': 'head_empty', 'tree': {}, 'why': why, 'dirty': None if dirty is None else name in dirty}
        if safe_is_dir(directory):
            return {'mode': 'worktree', 'tree': read_tree(directory), 'dirty': None}
        return {'mode': 'missing', 'tree': None, 'dirty': None}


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
    if not safe_is_dir(USERS_ROOT):
        return None
    markers = ('.codex', '.codebuddy', '.config/opencode', '.claude')
    try:
        found = [d for d in sorted(USERS_ROOT.iterdir())
                 if safe_is_dir(d) and not d.name.startswith('.') and any((d / m).exists() for m in markers)]
    except OSError:
        return None
    return found[0] if len(found) == 1 else None   # several candidates: do not guess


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


def short(value: str | None) -> str:
    return value[:16] if value else '无法完整读取'


def evaluate_target(target: dict, directory: Path | None, home_state: str, manifest: dict, view: SourceView,
                    exceptions: list, compare_content: bool = True) -> dict:
    expected = expected_names(manifest, target)
    result = {'id': target['id'], 'ai_platform': target['ai'], 'label': target['label'],
              'path': str(directory) if directory else None, 'home_state': home_state,
              'status': 'checked', 'expected': expected, 'ok': [], 'missing': [], 'extra': [],
              'differs': [], 'pending_source_dirty': [], 'dangling': [], 'unreadable': [], 'known_exceptions': [],
              'deferred': [{'name': d['skill'], 'reason': d['reason'], 'release_when': d.get('release_when'),
                            'pinned_tree_sha256': d.get('installed_tree_sha256'),
                            'current_tree_sha256': None, 'head_tree_sha256': None, 'state': 'unchecked'}
                           for d in exceptions if d['target'] == target['id'] and d['kind'] == 'deferred'],
              'tree_sha256': {}, 'non_custom': [], 'notes': []}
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
        if name in deferred and name not in entries:
            deferred[name]['state'] = 'not_installed'  # a deferral never hides a missing install
        if name not in entries and view.new_uncommitted(name):
            result['pending_source_dirty'].append({'name': name, 'link': None, 'kind': 'new_skill_uncommitted',
                                                   'installed_tree_sha256': None,
                                                   'reason': '新手册：源仓里还没有提交，不要求已装（--strict 才算漂移）；已装目录哈希：未装'})
            continue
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
        installed = read_tree(directory / name)
        installed_hash = tree_hash(installed)
        result['tree_sha256'][name] = installed_hash
        if name in deferred:
            deferred[name]['current_tree_sha256'] = installed_hash
        reference = view.lookup(name)
        if reference['mode'] == 'missing':
            result['differs'].append({'name': name, 'reason': '源仓里没有该目录，无法比对', 'link': info['link']})
            continue
        if reference['mode'] == 'new_uncommitted':
            result['pending_source_dirty'].append({
                'name': name, 'link': info['link'], 'kind': 'new_skill_uncommitted', 'installed_tree_sha256': installed_hash,
                'reason': '新手册：源仓里还没有提交，没有可对比的已提交版本；已装目录哈希（前 16 位）：%s' % short(installed_hash)})
            continue
        head_hash = tree_hash(reference['tree'])
        if name in deferred:
            deferred[name]['head_tree_sha256'] = head_hash
        if trees_equal(installed, reference['tree']):
            result['ok'].append(name)
            if name in deferred:
                deferred[name]['state'] = 'expired'
            if reference['dirty']:
                result['pending_source_dirty'].append({
                    'name': name, 'link': info['link'], 'kind': 'dirty_source', 'also_ok': True,
                    'reason': '已装与源仓已提交版本一致，但源仓工作树有未提交改动（待提交发布，信息行）'})
            continue
        detail = {'name': name, 'link': info['link'], 'installed_tree_sha256': installed_hash,
                  'reason': '整目录树哈希与源仓%s不同' % ('已提交版本（HEAD）' if reference['mode'] in ('head', 'head_empty')
                                                          else '工作树（基线不是已提交版本）'),
                  **diff_detail(installed, reference['tree'])}
        if reference['mode'] == 'head_empty':
            detail['reason'] += '；' + HEAD_EMPTY_WHY[reference['why']]
        if reference['dirty']:
            detail['reason'] += '；源仓该手册同时有未提交改动（仅提示，不改变判定）'
        if name in deferred:
            if installed_hash is not None and installed_hash == deferred[name]['pinned_tree_sha256']:
                deferred[name]['state'] = 'active'
                deferred[name]['detail'] = diff_detail(installed, reference['tree'])
            else:
                deferred[name]['state'] = 'changed_since_pin'
                detail['reason'] = '延期登记之后已装目录又变了（与登记钉住的哈希不符，也不等于源仓版本）；' + detail['reason']
                result['differs'].append(detail)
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
                 strict: bool = False, git: dict | None = None, compare_content: bool = True,
                 manifest_info: dict | None = None) -> dict:
    if git is None:
        git = git_state(source) if compare_content else NO_GIT
    manifest_info = manifest_info or {'source': 'explicit', 'dirty': None, 'fallback_reason': None}
    view = SourceView(source, git)
    exceptions = manifest.get('ai_platform_known_exceptions', [])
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
        item = evaluate_target(target, directory, state, manifest, view, exceptions, compare_content)
        if target['id'] == 'opencode-borrowed':
            item['premise'] = premise
            if premise['status'] == 'broken':
                item['premise_is_drift'] = True
        targets.append(item)
    problems = ai_platform_declaration_problems(manifest)
    drift = sum(drift_count(t, strict) for t in targets) + len(problems)
    drift += sum(1 for t in targets if t.get('premise_is_drift'))
    if strict and manifest_info['dirty']:
        drift += 1                    # --strict: an uncommitted platforms.json is work not yet published
    # An OpenCode premise that could not be read leaves its 52 skills without any basis: not clean.
    unverified = ['opencode_premise:' + premise['detail'] for t in targets
                  if t['id'] == 'opencode-borrowed' and premise['status'] == 'unverified' and t['expected']]
    evaluated = {t['id']: {d['name']: d for d in t['deferred']} for t in targets}
    deferred = []
    for item in exceptions:           # every registration, in manifest order, even when its target was not checked
        if item['kind'] != 'deferred':
            continue
        entry = evaluated.get(item['target'], {}).get(item['skill'])
        if entry is None:
            entry = {'name': item['skill'], 'reason': item['reason'], 'release_when': item['release_when'],
                     'pinned_tree_sha256': item['installed_tree_sha256'], 'current_tree_sha256': None,
                     'head_tree_sha256': None, 'state': 'filtered_out'}
        deferred.append({'target': item['target'], **entry})
    # The baseline is "not the committed version" whenever a skill (or the declaration) was read from the working tree.
    baseline_reasons = []
    if compare_content:
        if not git.get('available'):
            baseline_reasons.append(git.get('reason') or 'git_unavailable')
        baseline_reasons += sorted(set(view.fallbacks.values()))
        if manifest_info['fallback_reason']:
            baseline_reasons.append(manifest_info['fallback_reason'])
        baseline_reasons = list(dict.fromkeys(baseline_reasons))
    unverified += ['baseline_worktree:' + r for r in baseline_reasons]
    partial = []
    if not compare_content:
        partial.append('no_content')
    skipped = [t['id'] for t in targets if t['status'] == 'skipped']
    if skipped:
        partial.append('skipped_targets:' + ','.join(skipped))
    if platforms:
        partial.append('ai_platform_filter:' + ','.join(platforms))
    partial += ['baseline_worktree:' + r for r in baseline_reasons]
    exit_code = 1 if drift else (2 if unverified else 0)
    return {'schema': SCHEMA, 'host': host, 'strict': strict, 'content_compared': compare_content,
            'coverage': 'partial' if partial else 'complete', 'partial_reasons': partial,
            'source': {'path': str(source), 'commit': git['commit'],
                       'baseline': 'head' if git.get('available') and not view.fallbacks else 'worktree',
                       'baseline_reasons': baseline_reasons,
                       'baseline_fallbacks': sorted(view.fallbacks),
                       'baseline_fallback_reasons': dict(sorted(view.fallbacks.items())),
                       'git_available': bool(git.get('available')),
                       'dirty_skills': None if git['dirty'] is None else sorted(n for n in git['dirty'] if n in manifest['skills']),
                       'git_state_known': git['dirty'] is not None,
                       'manifest_dirty': manifest_info['dirty']},
            'manifest': {'schema_version': manifest.get('schema_version'), 'skills': len(manifest['skills']),
                         'managed_wsl': len(manifest['managed_wsl_order']), 'source': manifest_info['source']},
            'declared': {p: [n for n, e in manifest['skills'].items() if p in ai_platforms_for(e, n)]
                         for p in AI_PLATFORMS},
            'declaration_problems': problems,
            'unverified': unverified,
            'deferred': deferred,
            'deferred_active': sum(1 for d in deferred if d['state'] == 'active'),
            'deferred_expired': [d['target'] + '/' + d['name'] for d in deferred if d['state'] == 'expired'],
            'targets': [{**t, 'counts': counts(t)} for t in targets],
            'drift_total': drift, 'exit_code': exit_code}


# ---------------------------------------------------------------- output ----------------------
DEFERRED_STATES = {
    'active': '已装目录仍是登记钉住的版本，落后于源仓，按登记延期，不算漂移',
    'expired': '已与源仓已提交版本一致：这条延期登记已过期，可以删除',
    'changed_since_pin': '延期登记之后已装目录又变了：算真实漂移',
    'unchecked': '本次未能核对内容（目录不可读、被跳过、--no-content 或无法比对）',
    'not_installed': '没装：缺装照常算漂移，延期不掩盖',
    'broken_install': '目录没有 SKILL.md：不是内容差异，照常算漂移',
    'not_expected': '该目录本不应装这本，登记无效，可以删除',
    'filtered_out': '本次按平台过滤，未核对这条',
}
PARTIAL_TEXT = {'no_content': '--no-content：未比对内容',
                'skipped_targets': '本机读不到而跳过的目录：',
                'ai_platform_filter': '--ai-platform 过滤，只核对：',
                'baseline_worktree': '基线不是已提交版本，原因：'}
BASELINE_REASON_TEXT = {
    'git_not_found': 'PATH 里找不到 git', 'git_timeout': 'git 超时', 'git_error': 'git 报错（含属主不符/safe.directory 被拒）',
    'not_a_repository': '源仓不是 git 仓库', 'not_repo_toplevel': '源仓不是所在 git 仓库的顶层目录',
    'unborn_head': '源仓还没有任何提交（HEAD 未出生）', 'manifest_untracked': 'platforms.json 从未提交过，只能读工作树文件',
    'git_unavailable': 'git 不可用'}


def render_text(report: dict) -> str:
    out = ['# AI 平台声明对实际对账（只读）', '']
    src = report['source']
    if src['git_state_known']:
        dirty = ', '.join(src['dirty_skills']) or '无'
    elif src['git_available']:
        dirty = '无法确定源仓工作树是否有未提交改动（git status 失败；不影响退出码）'
    else:
        dirty = '未知（git 不可用）'
    baseline = ('源仓 HEAD 已提交版本（只含被 git 跟踪的文件）' if src['baseline'] == 'head' else
                '源仓工作树（**不是已提交版本**；差异仍按真实漂移算）')
    other = [r for r in report['partial_reasons'] if not r.startswith('baseline_worktree:')]
    if other:
        out += ['**本次是部分核对，退出码 0 不代表全部没问题：** ' + '；'.join(
            PARTIAL_TEXT[r.split(':')[0]] + (r.split(':', 1)[1] if ':' in r else '') for r in other), '']
    if src['baseline_reasons']:
        out += ['**本次基线不是源仓已提交版本（原因：%s）：有漂移仍是退出码 1，没有漂移也只能退出码 2（无法证明一致），不会是 0。**' % '；'.join(
            BASELINE_REASON_TEXT.get(r, r) for r in src['baseline_reasons']), '']
    if src['manifest_dirty']:
        out += ['**platforms.json 有未提交改动，本次按已提交版本（HEAD）核对**%s' % (
            '；--strict：这一条也算漂移' if report['strict'] else '（--strict 才算漂移）'), '']
    out += ['- 覆盖范围：%s' % ('完整' if report['coverage'] == 'complete' else '部分'),
            '- 声明：platforms.json（%s）schema_version %s，%d 本，受管 WSL %d 本' % (
        {'head': '源仓 HEAD 已提交版本', 'worktree': '工作树文件', 'explicit': '--manifest 指定文件'}[report['manifest']['source']],
        report['manifest']['schema_version'], report['manifest']['skills'], report['manifest']['managed_wsl']),
        '- 源仓：%s @ %s；有未提交改动的声明项：%s' % (src['path'], src['commit'] or '未知', dirty),
        '- 运行主机：%s；口径：%s' % (report['host'], '整目录树 sha256（跟随链接；排除目录 %s、文件后缀 %s，与发布器一致），以%s为准' % (
            '/'.join(sorted(HASH_EXCLUDED_DIRS)), '/'.join(sorted(HASH_EXCLUDED_SUFFIXES)), baseline)
                                  if report['content_compared'] else '--no-content，只核对在场/悬空/出处标记，**未比对内容**'),
        '- 各平台声明数：' + '，'.join('%s %d' % (p, len(v)) for p, v in report['declared'].items()), '']
    if report['declaration_problems']:
        out += ['## 声明自检失败（算漂移）', ''] + ['- ' + p for p in report['declaration_problems']] + ['']
    if report['unverified']:
        out += ['## 无法核实（退出码 2）', ''] + ['- ' + u for u in report['unverified']] + ['']
    out += ['## 总览', '', '“一致”已包含“待提交发布”里已装与 HEAD 相同的那些。', '',
            '| 平台 | 目录 | 应装 | 一致 | 缺装 | 多装 | 不一致 | 待提交发布 | 延期发布 | 悬空 | 已知例外 | 非自建 |',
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
    out += ['## 延期发布（已登记的有意延期；每次都列出）' + ('（已按平台过滤显示：本次只核对 %s，下面仍列出全部登记）' % ','.join(
        r.split(':', 1)[1] for r in report['partial_reasons'] if r.startswith('ai_platform_filter')) if any(
            r.startswith('ai_platform_filter') for r in report['partial_reasons']) else ''), '']
    if report['deferred']:
        for d in report['deferred']:
            out += ['- %s / %s：%s' % (d['target'], d['name'], DEFERRED_STATES[d['state']]),
                    '  - 原因：' + str(d['reason']), '  - 解除条件：' + str(d['release_when']),
                    '  - 哈希（前 16 位）：登记钉住 %s；当前已装 %s；源仓 HEAD %s' % (
                        short(d['pinned_tree_sha256']), short(d['current_tree_sha256']) if d['current_tree_sha256'] else '未取得',
                        short(d['head_tree_sha256']) if d['head_tree_sha256'] else '未取得')]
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
                    more = '（源仓独有 %d、已装独有 %d、内容不同 %d：%s；已装哈希 %s）' % (
                        len(i['only_source']), len(i['only_installed']), len(i['changed']),
                        ', '.join((i['changed'] + i['only_source'] + i['only_installed'] + i['incomplete_installed'])[:5]),
                        short(i.get('installed_tree_sha256')))
                    if i['unreadable_installed'] or i['unreadable_source']:
                        more += '（读不到的文件：已装侧 %d 个，源侧 %d 个）' % (len(i['unreadable_installed']), len(i['unreadable_source']))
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
                    {'ok': '成立', 'broken': '不成立，算漂移', 'unverified': '未核实，退出码 2'}[p['status']], p['detail'],
                    ('；paths=' + ', '.join(p['paths'])) if p['paths'] else ''))
            out.append('')
    if report['exit_code'] == 1:
        verdict = '发现 %d 项真实漂移，退出码 1' % report['drift_total']
    elif report['exit_code'] == 2:
        verdict = '**无法核实，退出码 2**：' + '；'.join(report['unverified']) + '（没有别的漂移，但这些部分没有依据，不能说是干净）'
    else:
        verdict = '没有真实漂移，退出码 0'
    tail = ('（--strict：待提交发布与未提交的 platforms.json 也算）' if report['strict'] else
            '；已知例外、延期发布、非自建项、待提交发布、非声明项悬空链接不计入')
    if report['coverage'] == 'partial':
        tail += '；**本次只是部分核对（%s），0 不代表全部没问题**' % '、'.join(report['partial_reasons'])
    out += ['## 结论', '', verdict + tail, '']
    return '\n'.join(out)


def emit(text: str) -> None:
    """Print without ever dying on odd file names (lone surrogates become \\udcXX escapes)."""
    sys.stdout.write(text + '\n')
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--json', action='store_true', help='print machine-readable JSON instead of the table')
    parser.add_argument('--ai-platform', action='append', choices=AI_PLATFORMS,
                        help='limit to one AI platform (partial coverage); repeat to select several')
    parser.add_argument('--no-content', action='store_true',
                        help='presence-only mode (partial coverage) for hosts that cannot read the source repository')
    parser.add_argument('--strict', action='store_true', help='count skills pending commit/publish as drift too')
    parser.add_argument('--source', default=str(SOURCE), help='source repository (default: this repository)')
    parser.add_argument('--manifest', help='platforms.json to read (default: the version committed in <source>\'s HEAD)')
    parser.add_argument('--windows-home', help='Windows user profile (default: auto-detect under /mnt/c/Users)')
    parser.add_argument('--wsl-home', help='WSL user home (default: this user on WSL; unavailable on Windows)')
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')

    def fail(error: str, human: str) -> int:
        emit(json.dumps({'schema': SCHEMA, 'error': error, 'exit_code': 2}, ensure_ascii=False, indent=2)
             if args.json else human)
        return 2
    try:
        source = Path(args.source)
        host = detect_platform()
        compare = not args.no_content
        git = git_state(source) if compare and safe_is_dir(source) else NO_GIT
        try:
            manifest, manifest_info = read_declaration(source, args.manifest, git)
        except DeclarationError as exc:
            return fail(str(exc), '无法对账：声明文件有问题：' + str(exc))
        if compare and not safe_is_dir(source):
            return fail('source_unreadable:' + str(source),
                        '无法对账：读不到源仓 %s（只想核对在场情况请加 --no-content）' % source)
        report = build_report(manifest, source, host, resolve_roots(host, args.wsl_home, args.windows_home),
                              args.ai_platform, args.strict, git=git, compare_content=compare, manifest_info=manifest_info)
        emit(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render_text(report))
        return report['exit_code']
    except Exception as exc:      # an unexpected failure must not look like "drift" (exit 1)
        return fail('internal_error:%s:%s' % (type(exc).__name__, str(exc)[:200]),
                    '无法对账：程序内部出错（%s: %s），退出码 2；不是漂移结论' % (type(exc).__name__, str(exc)[:200]))


if __name__ == '__main__':
    sys.exit(main())
