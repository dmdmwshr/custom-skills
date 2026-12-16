#!/usr/bin/env python3
"""Publish reviewed bot-skill trees (bot-skills/<slug>/<skill>/) into an Orca bot's own skills folder.

Orca links <bot home>/.claude/skills and .agents/skills to <bot home>/skills, so that folder must hold real
skill directories. The source of truth stays in this repository; installed copies are never edited by hand.
Preview by default; --apply installs; --verify reads everything back.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from host_platform import detect_platform, host_paths

SOURCE = Path(__file__).resolve().parents[1]
TARGETS_FILE = SOURCE / 'bot-skills' / 'targets.json'
NAME_RE = re.compile(r'^[a-z0-9][a-z0-9-]*$')
REMOTES = {'https://github.com/dmdmwshr/custom-skills.git', 'git@github.com:dmdmwshr/custom-skills.git'}


def records_dir(config_file: Path | None = None) -> Path:
    return host_paths(config_file)['work_root'] / 'host-baseline/skill-releases'


def load_targets(path: Path = TARGETS_FILE) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))['bots']


def target_path(entry: dict, actual_platform: str) -> Path:
    if actual_platform in {'wsl', 'linux'}:
        return Path(entry['wsl_path'])
    if actual_platform == 'windows':
        return Path(entry['windows_path'])
    raise ValueError('publisher_platform_unsupported:' + actual_platform)


def files(path: Path) -> dict[str, str]:
    """Relative path -> sha256 for every payload file; symlinks are rejected."""
    if path.is_symlink():
        raise ValueError('skill_symlink_rejected')
    result = {}
    for entry in sorted(path.rglob('*')):
        rel = entry.relative_to(path)
        if any(part in {'__pycache__', '.pytest_cache', '.git'} for part in rel.parts) or entry.suffix in {'.pyc', '.pyo'}:
            continue
        if entry.is_symlink():
            raise ValueError('skill_symlink_rejected')
        if entry.is_file():
            result[rel.as_posix()] = hashlib.sha256(entry.read_bytes()).hexdigest()
    if 'SKILL.md' not in result:
        raise ValueError('skill_entrypoint_required')
    return result


def source_skills(slug: str, source: Path = SOURCE) -> dict[str, dict[str, str]]:
    root = source / 'bot-skills' / slug
    if not root.is_dir():
        raise ValueError('bot_skill_source_missing:' + slug)
    trees = {}
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        if not NAME_RE.match(child.name):
            raise ValueError('skill_name_invalid:' + child.name)
        trees[child.name] = files(child)
    if not trees:
        raise ValueError('bot_skill_source_empty:' + slug)
    return trees


def record_file(records: Path, slug: str, name: str) -> Path:
    return records / ('bot-%s-%s.json' % (slug, name))


def load_record(records: Path, slug: str, name: str) -> dict | None:
    path = record_file(records, slug, name)
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


def classify(tree: dict[str, str], target: Path, record: dict | None) -> str:
    """new / same / changed, or blocked:<reason> when the installed copy is not ours to replace."""
    if not target.exists() and not target.is_symlink():
        return 'new'
    if target.is_symlink():
        return 'blocked:installed_symlink_rejected'
    installed = files(target)
    if installed == tree:
        return 'same' if record is not None and record.get('files') == tree else 'same_unrecorded'
    if record is None:
        return 'blocked:installed_copy_unmanaged'
    if installed != record.get('files'):
        return 'blocked:installed_copy_modified_keep_existing'
    return 'changed'


def plan(slug: str, target_root: Path, records: Path, source: Path = SOURCE) -> dict[str, str]:
    return {name: classify(tree, target_root / name, load_record(records, slug, name))
            for name, tree in source_skills(slug, source).items()}


def links_status(target_root: Path) -> dict[str, bool]:
    """Informational: do the bot's .claude/skills and .agents/skills resolve to the skills folder?"""
    home = target_root.parent
    return {sub + '/skills': (home / sub / 'skills').exists() and (home / sub / 'skills').resolve() == target_root.resolve()
            for sub in ('.claude', '.agents')}


def git_output(source: Path, *args: str) -> str:
    return subprocess.check_output(['git', '-C', str(source), *args], text=True, encoding='utf-8',
                                   env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'}, timeout=30).strip()


def path_commit(source: Path, rel: str) -> str:
    return git_output(source, 'log', '-1', '--format=%H', '--', rel)


def require_published_paths(source: Path, slug: str, trees: dict[str, dict[str, str]]) -> str:
    """Read-only gate: main, upstream origin/main, this bot's paths clean and tracked, HEAD equal to the live remote."""
    if git_output(source, 'symbolic-ref', '--quiet', '--short', 'HEAD') != 'main':
        raise ValueError('source_branch_must_be_main')
    if git_output(source, 'rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{upstream}') != 'origin/main':
        raise ValueError('source_upstream_must_be_origin_main')
    if git_output(source, 'remote', 'get-url', 'origin') not in REMOTES:
        raise ValueError('source_repository_mismatch')
    base = 'bot-skills/' + slug
    if git_output(source, 'status', '--porcelain=v1', '--untracked-files=all', '--', base):
        raise ValueError('bot_skill_paths_dirty_commit_and_push_before_install')
    tracked = {p for p in git_output(source, 'ls-files', '-z', '--', base).split('\0') if p}
    expected = {'%s/%s/%s' % (base, name, rel) for name, tree in trees.items() for rel in tree}
    if not expected <= tracked:
        raise ValueError('source_tree_contains_untracked_or_ignored_files')
    revision = git_output(source, 'rev-parse', 'HEAD')
    live = git_output(source, 'ls-remote', '--exit-code', 'origin', 'refs/heads/main').split()
    if len(live) != 2 or live[0] != revision or live[1] != 'refs/heads/main':
        raise ValueError('source_not_equal_to_live_remote_commit')
    return revision


def copy_payload(src: Path, dst: Path, tree: dict[str, str]) -> None:
    """Copy file contents only. shutil.copytree also copies metadata (chmod/utime), which Windows drives mounted
    into WSL (/mnt/c) refuse with EPERM; skill payloads are plain text and need no metadata."""
    for rel in tree:
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes((src / rel).read_bytes())


def install(slug: str, name: str, tree: dict[str, str], source: Path, target_root: Path, records: Path,
            run: Path, revision: str, actual_platform: str, bot: str) -> None:
    target = target_root / name
    with tempfile.TemporaryDirectory(prefix='.bot-skill-', dir=target_root) as temporary:
        staged = Path(temporary) / name
        copy_payload(source / 'bot-skills' / slug / name, staged, tree)
        if files(staged) != tree:
            raise ValueError('staged_tree_mismatch')
        old = None
        if target.exists():
            copy_payload(target, run / name, files(target))     # rollback copy of the previous version
            old = Path(temporary) / 'previous'
            target.rename(old)
        try:
            staged.rename(target)
        except BaseException:
            if old is not None:
                old.rename(target)
            raise
    record = {'schema': 'BotSkillReleaseV1', 'source_repository': 'dmdmwshr/custom-skills', 'bot': bot, 'slug': slug,
              'skill': name, 'source_commit': revision, 'path_commit': path_commit(source, 'bot-skills/%s/%s' % (slug, name)),
              'execution_platform': actual_platform, 'target': str(target), 'files': tree,
              'tree_sha256': hashlib.sha256(json.dumps(tree, sort_keys=True).encode('utf-8')).hexdigest()}
    encoded = json.dumps(record, ensure_ascii=False, indent=2) + '\n'
    (run / (name + '.json')).write_text(encoded, encoding='utf-8')
    pending = record_file(records, slug, name).with_suffix('.pending')
    pending.write_text(encoded, encoding='utf-8')
    os.replace(pending, record_file(records, slug, name))


def verify(slug: str, target_root: Path, records: Path, source: Path = SOURCE) -> dict:
    trees = source_skills(slug, source)
    for name, tree in trees.items():
        if files(target_root / name) != tree:
            raise ValueError('installed_skill_differs_from_source:' + name)
        record = load_record(records, slug, name)
        if record is None or record.get('files') != tree:
            raise ValueError('installed_skill_release_record_mismatch:' + name)
        if record.get('path_commit') != path_commit(source, 'bot-skills/%s/%s' % (slug, name)):
            raise ValueError('installed_skill_not_from_current_source_commit:' + name)
    return {'verified': True, 'bot': slug, 'skills': sorted(trees), 'links': links_status(target_root)}


def main(argv=None) -> None:
    targets = load_targets()
    parser = argparse.ArgumentParser()
    parser.add_argument('--bot', required=True, choices=tuple(targets))
    parser.add_argument('--skill', action='append', help='select one skill; repeat for several (default: all of the bot)')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args(argv)
    if args.apply and args.verify:
        parser.error('choose apply or verify')
    actual = detect_platform()
    entry = targets[args.bot]
    target_root = target_path(entry, actual)
    records = records_dir()
    all_trees = source_skills(args.bot)
    selected = tuple(dict.fromkeys(args.skill or all_trees))
    for name in selected:
        if name not in all_trees:
            raise ValueError('skill_not_in_bot_source:' + name)
    trees = {name: all_trees[name] for name in selected}
    if args.verify:
        print(json.dumps(verify(args.bot, target_root, records), ensure_ascii=False))
        return
    statuses = {name: classify(tree, target_root / name, load_record(records, args.bot, name)) for name, tree in trees.items()}
    if not args.apply:
        print(json.dumps({'dry_run': True, 'bot': args.bot, 'target': str(target_root), 'plan': statuses,
                          'links': links_status(target_root),
                          'apply_requires': 'main, bot-skills/%s clean and tracked, HEAD equal to live origin/main' % args.bot},
                         ensure_ascii=False))
        return
    if not target_root.is_dir():
        raise ValueError('bot_skills_folder_missing:' + str(target_root))
    blocked = {n: s for n, s in statuses.items() if s.startswith('blocked:')}
    if blocked:
        raise ValueError('blocked:' + json.dumps(blocked, ensure_ascii=False))
    revision = require_published_paths(SOURCE, args.bot, trees)
    todo = [n for n, s in statuses.items() if s in {'new', 'changed', 'same_unrecorded'}]
    records.mkdir(parents=True, exist_ok=True, mode=0o700)
    run = records / ('bot-%s-%s' % (args.bot, datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')))
    run.mkdir(mode=0o700)
    for name in todo:
        install(args.bot, name, trees[name], SOURCE, target_root, records, run, revision, actual, entry['bot'])
    print(json.dumps({'installed': todo, 'unchanged': [n for n in trees if n not in todo], 'source_commit': revision,
                      'release_record': str(run)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
