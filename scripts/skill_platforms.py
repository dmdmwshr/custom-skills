#!/usr/bin/env python3
"""Read-only platform preflight; does not impersonate a target operating system."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import platform
import sys

sys.dont_write_bytecode = True
from host_platform import AI_PLATFORMS, ai_platforms_for, detect_platform, host_paths, require_skill_platform, skills_for_ai_platform

SOURCE = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--skill', action='append', default=[])
    parser.add_argument('--ai-platform', choices=AI_PLATFORMS,
                        help='read-only: list the skills declared for one AI platform (codex, claude, ...)')
    args = parser.parse_args()
    if args.ai_platform and args.skill:
        parser.error('--ai-platform and --skill are separate modes')
    manifest = json.loads((SOURCE / 'platforms.json').read_text(encoding='utf-8'))
    if args.ai_platform:
        names = skills_for_ai_platform(manifest, args.ai_platform)
        print(json.dumps({'ai_platform': args.ai_platform, 'count': len(names), 'skills': names,
                          'derived_from_defaults': [n for n in names if 'ai_platforms' not in manifest['skills'][n]],
                          'explicit': [n for n in names if 'ai_platforms' in manifest['skills'][n]]},
                         ensure_ascii=False, indent=2))
        return
    actual = detect_platform()
    for name in args.skill:
        require_skill_platform(name, manifest, actual)
    identity = {'user': getpass.getuser()}
    if hasattr(os, 'getuid'):
        import pwd
        identity = {'user': pwd.getpwuid(os.getuid()).pw_name, 'uid': os.getuid(), 'gid': os.getgid()}
    print(json.dumps({'execution_platform': actual, 'system': platform.system(),
                      **identity,
                      'home': str(Path.home()),
                      'codex_home': str(Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex').resolve()),
                      'paths': {k: str(v) for k,v in host_paths().items()},
                      'skills_checked': args.skill,
                      'business_dependencies_verified': False}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
