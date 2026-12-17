#!/usr/bin/env python3
"""Mutation check for the AI-platform reconciliation tool and its tests.

Copies scripts/, platforms.json and README.md into a temporary directory, applies ONE small
"break the protection" patch at a time, runs the tests and reports whether they noticed
(a mutant that makes the tests fail is "killed"; one that does not is a "survivor"). Nothing in the
repository is modified. Re-run any time the tool or its tests change:

    python3 -B scripts/mutation_check_reconcile_ai_platforms.py            # all groups
    python3 -B scripts/mutation_check_reconcile_ai_platforms.py --group new --json
    python3 -B scripts/mutation_check_reconcile_ai_platforms.py --only W07 --verbose

Groups: review (the 14 mutants the independent reviewer found surviving in the first version,
rewritten), new (protections added in the hardening round), kl (the mutants listed in the earlier
K and L reports, ported to the current code where they still make sense). Every patch must match
exactly once; a patch that no longer matches is reported as PATTERN_ERROR (and fails the run), so
the list cannot silently rot. Exit code: 0 all non-equivalent mutants killed, 1 some survived,
2 baseline red or pattern errors.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
TEST_MODULES = ['tests.test_ai_platforms', 'tests.test_reconcile_ai_platforms', 'tests.test_reconcile_hardening']
R, H, S = 'reconcile_ai_platforms.py', 'host_platform.py', 'skill_platforms.py'

# (id, group, file, old text (must occur exactly once), new text, equivalent?, what it breaks)
MUTANTS = [
    # ---- review: survivors found by the independent reviewer in the first version ------------------
    ('N02', 'review', R, "            if _excluded_file(entry.name):\n                continue\n",
     "            if _excluded_file(entry.name) or entry.name.startswith('.'):\n                continue\n", False, '点开头的文件不参与哈希'),
    ('N36', 'review', R, "        installed = read_tree(directory / name)\n",
     "        installed = {k: v for k, v in read_tree(directory / name).items() if not any(p.startswith('.') for p in k.split('/'))}\n", False, '比对前滤掉已装隐藏文件'),
    ('N03', 'review', R, "                if entry.name in HASH_EXCLUDED_DIRS:\n                    continue\n                real =",
     "                if entry.name in HASH_EXCLUDED_DIRS or entry.name == 'scripts':\n                    continue\n                real =", False, '不看 scripts/ 目录'),
    ('N05', 'review', R, "            except OSError:\n                files[path] = 'UNREADABLE'\n",
     "            except OSError:\n                continue\n", False, '读不到的文件直接跳过'),
    ('N07', 'review', R, "                is_dir = entry.is_dir()\n", "                is_dir = entry.is_dir(follow_symlinks=False)\n", False, '不跟随符号链接'),
    ('N15', 'review', R, "    return found[0] if len(found) == 1 else None", "    return found[0] if found else None", False, '多个 Windows 用户时取第一个'),
    ('N18', 'review', R, "            custom = declared or is_custom_skill(directory / name)\n", "            custom = is_custom_skill(directory / name)\n", False, '多装只认出处标记，不认声明'),
    ('N25', 'review', R, "'deferred': sum(1 for d in item['deferred'] if d['state'] == 'active'),",
     "'deferred': sum(1 for d in item['deferred'] if d['state'] in ('active', 'expired')),", False, '总览延期列把已过期的也算上'),
    ('N26', 'review', R, "        used.add((name, kind))\n", "        pass\n", False, '已知例外“未触发可清理”提示丢失'),
    ('N30', 'review', S, "'derived_from_defaults': [n for n in names if 'ai_platforms' not in manifest['skills'][n]],",
     "'derived_from_defaults': [n for n in names if 'ai_platforms' in manifest['skills'][n]],", False, '--ai-platform 输出的 derived/explicit 对调'),
    ('N52', 'review', R, "    if report['exit_code'] == 1:\n        verdict =", "    if False:\n        verdict =", False, '人读结论句与退出码不一致'),
    ('N64', 'review', R, "        total += len(item['pending_source_dirty'])\n",
     "        total += len(item['pending_source_dirty']) if item['ai_platform'] == 'codex' else 0\n", False, '--strict 只对 codex 生效'),
    ('N67', 'review', R, "        if reference['mode'] == 'missing':\n            result['differs'].append({'name': name, 'reason': '源仓里没有该目录，无法比对', 'link': info['link']})\n            continue\n",
     "        if reference['mode'] == 'missing':\n            if not known(name, 'differs'):\n                result['differs'].append({'name': name, 'reason': '源仓里没有该目录，无法比对', 'link': info['link']})\n            continue\n", False, '普通已知例外吞掉“源仓没有该目录”'),
    ('N65', 'review', R, "                dangling.append({'name': child.name, 'link': os.readlink(child)})\n                continue\n",
     "                dangling.append({'name': child.name, 'link': os.readlink(child)})\n", True, '悬空链接后不 continue（后面 is_dir 为假仍会跳过，等价）'),
    # ---- new: protections added in this hardening round -------------------------------------------
    ('W01', 'new', R, "        if self.git.get('available'):\n            try:", "        if False:\n            try:", False, 'HEAD 口径退回工作树口径'),
    ('W02', 'new', R, "        detail = {'name': name, 'link': info['link'], 'installed_tree_sha256': installed_hash,",
     "        if reference['dirty']:\n            result['pending_source_dirty'].append({'name': name, 'link': info['link'], 'reason': 'dirty'})\n            continue\n        detail = {'name': name, 'link': info['link'], 'installed_tree_sha256': installed_hash,", False, '源仓一脏就吞掉差异'),
    ('W03', 'new', R, "['git', '--no-optional-locks', '-C', str(source), *args]", "['git', '-C', str(source), *args]", False, 'git 调用不带 --no-optional-locks'),
    ('W04', 'new', R, "{**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0'}", "{**os.environ, 'GIT_TERMINAL_PROMPT': '0'}", False, '环境里不设 GIT_OPTIONAL_LOCKS=0'),
    ('W05', 'new', H, "HASH_EXCLUDED_DIRS = frozenset({'__pycache__', '.pytest_cache', '.git'})", "HASH_EXCLUDED_DIRS = frozenset({'__pycache__', '.pytest_cache', '.git', 'node_modules'})", False, '共用排除集多排一个目录'),
    ('W06', 'new', R, "                if entry.name in HASH_EXCLUDED_DIRS:\n                    continue\n                real =",
     "                if entry.name in HASH_EXCLUDED_DIRS or entry.name in {'node_modules', '.ruff_cache'}:\n                    continue\n                real =", False, '工具自己多排 node_modules 等目录'),
    ('W07', 'new', R, "            if installed_hash is not None and installed_hash == deferred[name]['pinned_tree_sha256']:", "            if True:", False, '延期不比对钉住的哈希'),
    ('W08', 'new', R, "                deferred[name]['state'] = 'expired'", "                deferred[name]['state'] = 'active'", False, '已一致的延期不提示过期'),
    ('W09', 'new', R, "'coverage': 'partial' if partial else 'complete'", "'coverage': 'complete'", False, 'coverage 恒为 complete'),
    ('W10', 'new', R, "    if platforms:\n        partial.append(", "    if False:\n        partial.append(", False, '--ai-platform 过滤不标部分核对'),
    ('W11', 'new', R, "                if real in ancestors:", "                if False:", False, '遍历不做成环检测'),
    ('W12', 'new', R, "        if depth > MAX_TREE_DEPTH:", "        if False:", False, '遍历没有深度上限'),
    ('W13', 'new', R, "            if budget[0] < 0:", "            if False:", False, '遍历没有文件数上限'),
    ('W14', 'new', R, "    return files is not None and not any(k.startswith('!') or v == 'UNREADABLE' for k, v in files.items())",
     "    return files is not None", False, '读不到的文件两侧都记 UNREADABLE 就判相等'),
    ('W15', 'new', R, "stream.reconfigure(encoding='utf-8', errors='backslashreplace')", "stream.reconfigure(encoding='utf-8', errors='strict')", False, '非法 UTF-8 文件名不做转义'),
    ('W16', 'new', R, "    except Exception as exc:      # an unexpected failure", "    except ZeroDivisionError as exc:      # an unexpected failure", False, '顶层不兜底意外异常'),
    ('W17', 'new', R, "exit_code = 1 if drift else (2 if unverified else 0)", "exit_code = 1 if drift else 0", False, 'OpenCode 前提未核实也退出 0'),
    ('W18', 'new', R, "    if skipped:\n        partial.append(", "    if False:\n        partial.append(", False, 'Windows 本机跳过 WSL 目录不标部分核对'),
    ('W19', 'new', R, "        if not isinstance(name, str) or name not in manifest['skills']:", "        if False:", False, 'managed_wsl_order 里的未声明名不报'),
    ('W20', 'new', R, "        if key not in (DEFERRED_KEYS if deferred else EXCEPTION_KEYS):", "        if False:", False, '登记里的到期日键/未知键不拒绝'),
    ('W21', 'new', R, " or not SHA256.match(item['installed_tree_sha256'])", "", False, '钉住的哈希不校验格式'),
    ('W22', 'new', R, "            problem = 'duplicate_registration' if identity in seen else None", "            problem = None", False, '重复登记不报错'),
    ('W23', 'new', R, "        if name not in entries and view.new_uncommitted(name):", "        if False:", False, '新手册未提交也报缺装'),
    ('W24', 'new', R, "            if reference['dirty']:\n                result['pending_source_dirty'].append({", "            if False:\n                result['pending_source_dirty'].append({", False, '已装==HEAD 且源仓脏时不标待提交发布'),
    ('W25', 'new', R, "                result['differs'].append(detail)\n        elif not known(name, 'differs', {'detail': detail}):", "                pass\n        elif not known(name, 'differs', {'detail': detail}):", False, '延期之后又变了不算漂移'),
    ('W26', 'new', R, "        if any(part in HASH_EXCLUDED_DIRS for part in relative.split('/')) or Path(relative).suffix in HASH_EXCLUDED_SUFFIXES:\n            continue\n",
     "        if False:\n            continue\n", False, 'HEAD 侧不排除缓存文件'),
    ('W27', 'new', R, "        if run_git(source, 'rev-parse', '--show-prefix').strip():", "        if False:", False, '源仓是别的仓库的子目录也当作可用'),
    ('W28', 'new', R, "        deferred.append({'target': item['target'], **entry})", "        if entry['state'] != 'filtered_out':\n            deferred.append({'target': item['target'], **entry})", False, '平台过滤时丢掉未核对的延期登记'),
    ('W29', 'new', R, "已按平台过滤显示：本次只核对", "按平台过滤：本次只核对", False, '过滤时不注明“已按平台过滤显示”'),
    ('W30', 'new', R, "    return value[:16] if value else '无法完整读取'", "    return value[:17] if value else '无法完整读取'", False, '人读哈希不是前 16 位'),
    ('W31', 'new', R, "            deferred[name]['current_tree_sha256'] = installed_hash\n", "            pass\n", False, 'JSON 不给当前已装哈希'),
    ('W32', 'new', R, " and premise['status'] == 'unverified' and t['expected']]", " and premise['status'] == 'unverified']", False, '借用目录无应装手册时也报未核实'),
    ('W33', 'new', R, "            deferred[name]['head_tree_sha256'] = head_hash\n", "            pass\n", False, 'JSON 不给源仓 HEAD 哈希'),
    # ---- kl: mutants listed in the K and L reports, ported to the current code ----------------------
    ('K01', 'kl', R, "        if name not in entries:\n            if not known(name, 'missing'):", "        if False:\n            if not known(name, 'missing'):", False, '缺装检测关闭'),
    ('K02', 'kl', R, "            custom = declared or is_custom_skill(directory / name)\n", "            custom = True\n", False, '非自建也算多装'),
    ('K03', 'kl', R, "    try:\n        lines = (skill_dir / 'SKILL.md')", "    return False\n    try:\n        lines = (skill_dir / 'SKILL.md')", False, '自建出处标记识别恒假'),
    ('K04', 'kl', R, "        if trees_equal(installed, reference['tree']):", "        if True:", False, '内容比对恒相等'),
    ('K05', 'kl', R, "    total += sum(1 for d in item['dangling'] if d['declared'])\n", "    total += 0\n", False, '悬空声明项不算漂移'),
    ('K06', 'kl', R, "        result['status'] = 'directory_missing'\n        result['directory_missing_is_drift'] = bool(expected)", "        result['status'] = 'directory_missing'\n        result['directory_missing_is_drift'] = False", False, '目录不存在不算漂移'),
    ('K07', 'kl', R, "        if item['target'] == target['id'] and item['kind'] != 'deferred':", "        if item['kind'] != 'deferred':", False, '已知例外不分目标'),
    ('K09', 'kl', R, "        total += len(item['pending_source_dirty'])\n", "        total += 0\n", False, '--strict 不生效'),
    ('K10', 'kl', R, "exit_code = 1 if drift else (2 if unverified else 0)", "exit_code = 0", False, '退出码恒 0'),
    ('K11', 'kl', H, "'claude': bool(entry.get('managed_wsl'))", "'claude': on_windows", False, 'claude 缺省改为跟随 windows'),
    ('K12', 'kl', H, "        if len(set(explicit)) != len(explicit):\n            raise ValueError('ai_platforms_invalid:%s:duplicate' % label)\n", "", False, '显式列表去重检查删除'),
    ('K13', 'kl', R, "state = 'skipped_by_host' if target['home'] == 'wsl' and host == 'windows' else 'not_located'", "state = 'not_located'", False, 'Windows 主机不跳过 WSL 目录'),
    ('K14', 'kl', R, "    drift += sum(1 for t in targets if t.get('premise_is_drift'))\n", "    drift += 0\n", False, 'OpenCode 前提破坏不算漂移'),
    ('K15', 'kl', R, "    drift = sum(drift_count(t, strict) for t in targets) + len(problems)\n", "    drift = sum(drift_count(t, strict) for t in targets)\n", False, '声明自检不计入'),
    ('K16', 'kl', R, "    return name in HASH_EXCLUDED_DIRS or Path(name).suffix in HASH_EXCLUDED_SUFFIXES", "    return False", False, '缓存文件不排除'),
    ('K17', 'kl', R, "    if not item.get('reason'):\n        return 'reason_required'\n    deferred", "    deferred", False, '已知例外不要求 reason'),
    ('K18', 'kl', R, "    if target['expect'] == 'managed_wsl':\n        return [n for n in manifest['managed_wsl_order'] if n in manifest['skills']]\n", "", False, '受管库按 claude 标志算应装'),
    ('K19', 'kl', R, "    entries, dangling, unreadable = {}, [], []\n    for child", "    entries, dangling, unreadable = {}, [], []\n    (directory / '.touched').write_text('x')\n    for child", False, '对账往目录里写文件'),
    ('K20', 'kl', H, "'codebuddy': False}", "'codebuddy': True}", False, '缺省 codebuddy 为真'),
    ('K21', 'kl', R, "        elif text.startswith('//', i):", "        elif False:", False, 'JSONC 注释不剥离'),
    ('K22', 'kl', R, "        item = by_kind.get((name, kind))", "        item = next((v for (n, k), v in by_kind.items() if n == name), None)", False, '已知例外不分类型'),
    ('K23', 'kl', H, "if not isinstance(item, str) or item not in AI_PLATFORMS:", "if not isinstance(item, str):", False, '明确列表不校验未知平台'),
    ('K24', 'kl', R, "    unknown = {'commit': None, 'dirty': None, 'available': False}", "    unknown = {'commit': None, 'dirty': set(), 'available': False}", False, 'git 状态未知时当作干净'),
    ('K25', 'kl', R, "    except (OSError, UnicodeDecodeError, ValueError) as exc:\n        raise DeclarationError('manifest_unreadable:%s:%s' % (path, exc))",
     "    except (OSError, UnicodeDecodeError, ValueError) as exc:\n        return {'skills': {}, 'managed_wsl_order': []}", False, '声明文件损坏当作空声明'),
    ('K26', 'kl', S, "names = skills_for_ai_platform(manifest, args.ai_platform)", "names = list(manifest['skills'])", False, '--ai-platform 过滤失效'),
    ('K27', 'kl', R, "    total += sum(1 for u in item['unreadable'] if u['declared'])\n", "", False, '无法读取的声明项不算漂移'),
    ('K28', 'kl', R, "        except OSError as exc:\n            if link:", "        except ZeroDivisionError as exc:\n            if link:", False, '系统拒绝解析的链接让程序崩溃'),
    ('K29', 'kl', R, "compare_content=not args.no_content)", "compare_content=True)", False, '--no-content 被忽略'),
    ('K30', 'kl', R, "        if not args.no_content and not safe_is_dir(source):", "        if False:", False, '读不到源仓也放行'),
    ('K31', 'kl', R, "        result['status'] = 'directory_unreadable'\n        result['directory_missing_is_drift'] = bool(expected)", "        result['status'] = 'directory_unreadable'\n        result['directory_missing_is_drift'] = False", False, '目录读取失败不算漂移'),
    ('K32', 'kl', R, "        if name in dangling_names or name in unreadable_names:", "        if False:", False, '悬空时仍重复算缺装'),
    ('K33', 'kl', R, "'rel': '.config/opencode/skills', 'expect': 'none'", "'rel': '.config/opencode/skills', 'expect': 'ai'", False, 'OpenCode 自有目录也按 ai 期望'),
    ('L01', 'kl', R, "            if not known(name, 'missing'):", "            if not known(name, 'missing') and name not in deferred:", False, '延期也抑制缺装'),
    ('L02', 'kl', R, "for d in exceptions if d['target'] == target['id'] and d['kind'] == 'deferred'", "for d in exceptions if d['kind'] == 'deferred'", False, '延期不分目标目录'),
    ('L03', 'kl', R, "                deferred[name]['state'] = 'expired'", "                deferred[name]['state'] = 'active'", False, '延期过期不标记'),
    ('L04', 'kl', R, "    if report['deferred']:\n        for d in report['deferred']:", "    if False:\n        for d in report['deferred']:", False, '延期项不打印'),
    ('L05', 'kl', R, "    if deferred:\n        # A deferral names", "    if False:\n        # A deferral names", False, '延期格式不校验'),
    ('L06', 'kl', R, "    total += sum(1 for u in item['unreadable'] if u['declared'])\n", "    total += sum(1 for u in item['unreadable'] if u['declared'])\n    total += sum(1 for d in item['deferred'] if d['state'] == 'active')\n", False, '延期算作漂移'),
    ('L07', 'kl', R, "                if not known(name, 'extra'):", "                if not known(name, 'extra') and name not in deferred:", False, '延期也抑制多装'),
    ('L08', 'kl', R, "        if name in deferred:\n            if installed_hash is not None", "        if deferred:\n            name = next(iter(deferred))\n            if installed_hash is not None", False, '延期不分手册名'),
    ('L09', 'kl', R, "            if not known(name, 'differs'):\n                result['differs'].append({'name': name, 'reason': '目录存在但没有 SKILL.md'", "            if not known(name, 'differs') and name not in deferred:\n                result['differs'].append({'name': name, 'reason': '目录存在但没有 SKILL.md'", False, '延期也吞掉“没有 SKILL.md”'),
    ('L10', 'kl', R, "            'deferred': deferred,\n", "            'deferred': [],\n", False, 'JSON 丢掉延期字段'),
    ('L12', 'kl', R, "        if not isinstance(item.get('release_when'), str) or not item['release_when'].strip():\n            return 'release_when_required'\n", "", False, '不要求 release_when'),
    ('L13', 'kl', R, "        if item['skill'] not in skills:\n            return 'skill_not_declared'\n", "", False, '不核对手册已声明'),
    ('L14', 'kl', R, "        if not isinstance(item['reason'], str) or not item['reason'].strip():", "        if not isinstance(item['reason'], str):", False, '不要求 reason 非空白'),
    ('L15', 'kl', R, "'已与源仓已提交版本一致：这条延期登记已过期，可以删除'", "'已与源仓已提交版本一致'", False, '过期提示文字丢失'),
    ('L16', 'kl', R, "'deferred_expired': [d['target'] + '/' + d['name'] for d in deferred if d['state'] == 'expired'],", "'deferred_expired': [],", False, '过期名单不进 JSON'),
    ('L17', 'kl', R, "'  - 原因：' + str(d['reason']), '  - 解除条件：' + str(d['release_when']),", "", False, 'reason 与解除条件不打印'),
    ('L18', 'kl', R, "            deferred[name]['state'] = 'not_installed'  # a deferral never hides a missing install", "            pass", False, '延期时缺装状态不标记'),
    ('L19', 'kl', R, "EXCEPTION_KINDS = {'extra', 'missing', 'differs', 'deferred'}", "EXCEPTION_KINDS = {'extra', 'missing', 'differs'}", False, '种类集合漏 deferred'),
    ('L20', 'kl', R, "        if trees_equal(installed, reference['tree']):", "        if trees_equal(installed, reference['tree']) or name in deferred:", False, '延期时当作一致不比内容'),
]
# Mutants from the K/L reports that cannot be reproduced on the current code (their behaviour was redesigned).
NOT_REPRODUCIBLE = [
    ('K08', '“未提交改动不分流”：旧版把差异分流成待提交发布；新口径改为以 HEAD 为基线，该分支不存在，对应的坏法由 N 组/W02 覆盖'),
    ('L11', '“未提交改动压过延期”：新口径下延期与未提交改动不再互相分流，对应保护由 W02 与钉住哈希测试覆盖'),
]
GROUP_NAMES = {'review': '复核者幸存组', 'new': '新设组', 'kl': 'K/L 旧组'}


def run_mutant(work: Path, mutant: tuple, timeout: int) -> dict:
    mutant_id, group, filename, old, new, equivalent, what = mutant
    directory = Path(tempfile.mkdtemp(prefix='mutant-%s-' % mutant_id, dir=work))
    shutil.copytree(ROOT / 'scripts', directory / 'scripts', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name in ('platforms.json', 'README.md'):
        shutil.copy(ROOT / name, directory / name)
    path = directory / 'scripts' / filename
    text = path.read_text(encoding='utf-8')
    if text.count(old) != 1:
        return {'id': mutant_id, 'group': group, 'what': what, 'status': 'PATTERN_ERROR', 'matches': text.count(old)}
    path.write_text(text.replace(old, new), encoding='utf-8')
    return {'id': mutant_id, 'group': group, 'what': what, 'equivalent': equivalent, **run_tests(directory, timeout)}


def run_tests(directory: Path, timeout: int) -> dict:
    try:
        done = subprocess.run([sys.executable, '-B', '-m', 'unittest', *TEST_MODULES], cwd=directory / 'scripts',
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {'status': 'KILLED', 'by': ['timeout']}
    failed = sorted({line.split(' ')[1] for line in done.stderr.splitlines() if line.startswith(('FAIL:', 'ERROR:'))})
    return {'status': 'KILLED' if done.returncode else 'SURVIVED', 'by': failed[:3], 'failed_tests': len(failed)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--group', choices=sorted(GROUP_NAMES), action='append')
    parser.add_argument('--only', action='append', help='run only these mutant ids')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--verbose', action='store_true')
    parser.add_argument('--jobs', type=int, default=6)
    parser.add_argument('--timeout', type=int, default=180)
    args = parser.parse_args()
    chosen = [m for m in MUTANTS if (not args.group or m[1] in args.group) and (not args.only or m[0] in args.only)]
    ids = [m[0] for m in MUTANTS]
    if len(set(ids)) != len(ids):
        print('duplicate mutant ids', file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix='reconcile-mutation.') as scratch:
        work = Path(scratch)
        baseline = work / 'baseline'
        baseline.mkdir()
        shutil.copytree(ROOT / 'scripts', baseline / 'scripts', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('platforms.json', 'README.md'):
            shutil.copy(ROOT / name, baseline / name)
        base = run_tests(baseline, args.timeout)
        if base['status'] != 'SURVIVED':          # "survived" here means: the unmodified tests pass
            print('基线测试没有全过，先修测试再做变异检查：', base.get('by'), file=sys.stderr)
            return 2
        with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            results = list(pool.map(lambda m: run_mutant(work, m, args.timeout), chosen))
    summary = {}
    for group in GROUP_NAMES:
        rows = [r for r in results if r['group'] == group]
        if not rows:
            continue
        survivors = [r for r in rows if r['status'] == 'SURVIVED']
        summary[group] = {'name': GROUP_NAMES[group], 'total': len(rows),
                          'killed': sum(1 for r in rows if r['status'] == 'KILLED'),
                          'survived': [r['id'] for r in survivors],
                          'survived_equivalent': [r['id'] for r in survivors if r['equivalent']],
                          'survived_non_equivalent': [r['id'] for r in survivors if not r['equivalent']],
                          'pattern_errors': [r['id'] for r in rows if r['status'] == 'PATTERN_ERROR']}
    bad = [r for r in results if r['status'] == 'PATTERN_ERROR' or (r['status'] == 'SURVIVED' and not r['equivalent'])]
    if args.json:
        print(json.dumps({'total': len(results), 'summary': summary, 'results': results,
                          'not_reproducible': [{'id': i, 'why': w} for i, w in NOT_REPRODUCIBLE]}, ensure_ascii=False, indent=2))
    else:
        for r in results:
            if args.verbose or r['status'] != 'KILLED':
                print('%-5s %-8s %s（%s）%s' % (r['id'], r['status'], r['what'], r['group'],
                                              '' if r['status'] != 'KILLED' else ' 被 ' + ', '.join(r['by'])))
        print()
        for group, item in summary.items():
            print('%s：%d 种，抓住 %d，幸存 %d%s%s' % (
                item['name'], item['total'], item['killed'], len(item['survived']),
                '（' + '、'.join(item['survived']) + '；其中等价 ' + (', '.join(item['survived_equivalent']) or '无') + '）' if item['survived'] else '',
                '；模式失配 ' + ', '.join(item['pattern_errors']) if item['pattern_errors'] else ''))
        print('合计 %d 种；无法在现行代码复现、未计入的旧变异：%s' % (len(results), '、'.join(i for i, _ in NOT_REPRODUCIBLE)))
    return 1 if bad and any(r['status'] != 'PATTERN_ERROR' for r in bad) else (2 if bad else 0)


if __name__ == '__main__':
    sys.exit(main())
