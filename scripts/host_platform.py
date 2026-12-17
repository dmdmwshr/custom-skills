"""Read actual execution-platform facts and optional machine-maintained paths."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform

HOST_CONFIG = Path('/etc/codex-dev/paths.json')

# What counts as part of a skill's content when trees are hashed. The publisher and the
# reconciliation tool both import these, so the two cannot drift apart.
HASH_EXCLUDED_DIRS = frozenset({'__pycache__', '.pytest_cache', '.git'})
HASH_EXCLUDED_SUFFIXES = frozenset({'.pyc', '.pyo'})


def detect_platform(system: str | None = None, release: str | None = None) -> str:
    system = platform.system() if system is None else system
    release = platform.release() if release is None else release
    if system == 'Windows':
        return 'windows'
    if system == 'Linux':
        return 'wsl' if 'microsoft' in release.lower() else 'linux'
    return 'unsupported'


def host_paths(config_file: Path | None = None) -> dict[str, Path]:
    """Explicit per-process paths win; a missing host config has portable defaults."""
    config_file = HOST_CONFIG if config_file is None else config_file
    config = json.loads(config_file.read_text(encoding='utf-8')) if config_file.is_file() else {}
    defaults = {'project_root': Path.home() / 'workspaces',
                'work_root': Path.home() / 'Documents/work'}
    variables = {'project_root': 'CODEX_PROJECTS_ROOT', 'work_root': 'CODEX_WORK_ROOT'}
    result = {}
    for key, fallback in defaults.items():
        path = Path(os.environ.get(variables[key]) or config.get(key) or fallback).expanduser()
        if not path.is_absolute():
            raise ValueError('host_path_must_be_absolute:' + key)
        result[key] = path.resolve()
    return result


def require_skill_platform(name: str, manifest: dict, actual: str | None = None) -> dict:
    actual = detect_platform() if actual is None else actual
    entry = manifest['skills'].get(name)
    if entry is None:
        raise ValueError('skill_missing_platform_declaration:' + name)
    if actual not in entry['execution_platforms']:
        raise ValueError('skill_platform_unsupported:' + name + ':' + actual)
    return entry


# --- AI platform dimension (platforms.json schema_version 2) ---------------------------------
# `execution_platforms` answers "on which operating system does the skill run"; `ai_platforms`
# answers "which AI client should have it installed". The second is derived from the first when
# absent, so an entry only needs an explicit value where the derivation is wrong.
AI_PLATFORMS = ('codex', 'claude', 'opencode', 'codebuddy')


def ai_platforms_for(entry: dict, name: str | None = None) -> list[str]:
    """Return the AI platforms that should have this skill, in canonical order.

    Explicit ``ai_platforms`` (a list of known names) wins and is the complete answer. Otherwise:
    codex = runs on windows (Windows Codex is the only live Codex; WSL no longer installs it);
    claude = managed_wsl (published to the WSL Claude store); opencode = same as the codex default
    (it borrows the Windows Codex directory); codebuddy = never by default.
    """
    label = name or '?'
    if not isinstance(entry, dict):
        raise ValueError('ai_platforms_invalid:%s:entry_not_object' % label)
    platforms = entry.get('execution_platforms', [])
    if not isinstance(platforms, list):
        raise ValueError('ai_platforms_invalid:%s:execution_platforms_not_list' % label)
    if 'ai_platforms' in entry:
        explicit = entry['ai_platforms']
        if not isinstance(explicit, list):
            raise ValueError('ai_platforms_invalid:%s:not_a_list' % label)
        for item in explicit:
            if not isinstance(item, str) or item not in AI_PLATFORMS:
                raise ValueError('ai_platforms_invalid:%s:unknown_platform:%s' % (label, item))
        if len(set(explicit)) != len(explicit):
            raise ValueError('ai_platforms_invalid:%s:duplicate' % label)
        return [p for p in AI_PLATFORMS if p in explicit]
    on_windows = 'windows' in platforms
    chosen = {'codex': on_windows, 'claude': bool(entry.get('managed_wsl')),
              'opencode': on_windows, 'codebuddy': False}
    return [p for p in AI_PLATFORMS if chosen[p]]


def skills_for_ai_platform(manifest: dict, ai_platform: str) -> list[str]:
    """Names (manifest order) that should be installed for one AI platform."""
    if ai_platform not in AI_PLATFORMS:
        raise ValueError('ai_platform_unknown:' + str(ai_platform))
    return [name for name, entry in manifest['skills'].items()
            if ai_platform in ai_platforms_for(entry, name)]


def ai_platform_declaration_problems(manifest: dict) -> list[str]:
    """Self-consistency of the AI declarations; empty means consistent.

    Distribution is only possible where a channel exists: claude links come from the WSL store
    (managed_wsl); codex and opencode read the Windows Codex directory (needs windows).
    """
    problems = []
    defaults = manifest.get('ai_platform_defaults')
    if defaults is not None:
        listed = defaults.get('platforms') if isinstance(defaults, dict) else None
        if listed != list(AI_PLATFORMS):
            problems.append('ai_platform_defaults.platforms_mismatch')
    for name, entry in manifest['skills'].items():
        effective = ai_platforms_for(entry, name)
        if 'claude' in effective and not entry.get('managed_wsl'):
            problems.append('claude_requires_managed_wsl:' + name)
        for target in ('codex', 'opencode'):
            if target in effective and 'windows' not in entry.get('execution_platforms', []):
                problems.append('%s_requires_windows:%s' % (target, name))
    return problems
