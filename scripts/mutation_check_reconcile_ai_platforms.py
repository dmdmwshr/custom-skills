#!/usr/bin/env python3
"""Mutation check for the AI-platform reconciliation tool and its tests.

Copies scripts/, platforms.json and README.md into a temporary directory, applies ONE small
"break the protection" patch at a time, runs the tests and reports whether they noticed
(a mutant that makes the tests fail is "killed"; one that does not is a "survivor"). Nothing in the
repository is modified. Re-run any time the tool or its tests change:

    python3 -B scripts/mutation_check_reconcile_ai_platforms.py            # all groups
    python3 -B scripts/mutation_check_reconcile_ai_platforms.py --group new --json
    python3 -B scripts/mutation_check_reconcile_ai_platforms.py --only W07 --verbose

Groups: review (the 14 mutants reviewer M found surviving in the first version, rewritten), reviewO
(the 8 mutants reviewer O found surviving in 605a4c8, rewritten), new (protections added in the
first hardening round, task N), kl (the mutants of the earlier K and L reports, ported to the
current code where they still make sense), p (protections added in task P). Every patch must match
exactly once; a patch that no longer matches is reported as PATTERN_ERROR (and fails the run), so
the list cannot silently rot. Exit code: 0 all non-equivalent mutants killed, 1 some survived,
2 baseline red or pattern errors.

Leaves nothing behind: every test child runs with TMPDIR inside this script's own scratch directory
(tests that build temporary worlds therefore cannot write to /tmp directly), and the scratch
directory is removed as a whole at the end, also on an exception, Ctrl-C or SIGTERM, and also when a
mutant makes a test hang until it is killed.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
TEST_MODULES = ['tests.test_ai_platforms', 'tests.test_reconcile_ai_platforms', 'tests.test_reconcile_hardening',
                'tests.test_reconcile_baseline']
R, H, S, M, D = ('reconcile_ai_platforms.py', 'host_platform.py', 'skill_platforms.py',
                 'mutation_check_reconcile_ai_platforms.py', 'README.md')

# (id, group, file, old text (must occur exactly once), new text, equivalent?, what it breaks)
MUTANTS = [
    # ---- review: survivors found by the independent reviewer in the first version ------------------
    ('N02', 'review', R, "            if _excluded_file(entry.name):\n                continue\n",
     "            if _excluded_file(entry.name) or entry.name.startswith('.'):\n                continue\n", False, '点开头的文件不参与哈希'),
    ('N36', 'review', R, "        installed = read_tree(directory / name)\n",
     "        installed = {k: v for k, v in read_tree(directory / name).items() if not any(p.startswith('.') for p in k.split('/'))}\n", False, '比对前滤掉已装隐藏文件'),
    ('N03', 'review', R, "                if real is None:\n                    continue\n", "                if real is None or entry.name == 'scripts':\n                    continue\n", False, '不看 scripts/ 目录'),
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
    ('W04', 'new', R, "    env['GIT_OPTIONAL_LOCKS'] = '0'\n", "", False, '环境里不设 GIT_OPTIONAL_LOCKS=0'),
    ('W05', 'new', H, "HASH_EXCLUDED_DIRS = frozenset({'__pycache__', '.pytest_cache', '.git'})", "HASH_EXCLUDED_DIRS = frozenset({'__pycache__', '.pytest_cache', '.git', 'node_modules'})", False, '共用排除集多排一个目录'),
    ('W06', 'new', R, "                if real is None:\n                    continue\n", "                if real is None or entry.name in {'node_modules', '.ruff_cache'}:\n                    continue\n", False, '工具自己多排 node_modules 等目录'),
    ('W07', 'new', R, "            if installed_hash is not None and installed_hash == deferred[name]['pinned_tree_sha256']:", "            if True:", False, '延期不比对钉住的哈希'),
    ('W08', 'new', R, "                deferred[name]['state'] = 'expired'", "                deferred[name]['state'] = 'active'", False, '已一致的延期不提示过期'),
    ('W09', 'new', R, "'coverage': 'partial' if partial else 'complete'", "'coverage': 'complete'", False, 'coverage 恒为 complete'),
    ('W10', 'new', R, "    if platforms:\n        partial.append(", "    if False:\n        partial.append(", False, '--ai-platform 过滤不标部分核对'),
    ('W11', 'new', R, "                if real in ancestors:", "                if False:", False, '遍历不做成环检测'),
    ('W12', 'new', R, "        if depth > MAX_TREE_DEPTH:", "        if False:", False, '遍历没有深度上限'),
    ('W13', 'new', R, "\n            if budget[0] < 0:", "\n            if False:", False, '遍历没有文件数上限'),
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
    ('W27', 'new', R, "        if not top or not same_path(top, source):", "        if False:", False, '源仓是别的仓库的子目录也当作可用'),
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
    ('K25', 'kl', R, "    except ValueError as exc:\n        raise DeclarationError('manifest_unreadable:%s:%s' % (label, exc))", "    except ValueError as exc:\n        return {'skills': {}, 'managed_wsl_order': []}", False, '声明文件损坏当作空声明'),
    ('K26', 'kl', S, "names = skills_for_ai_platform(manifest, args.ai_platform)", "names = list(manifest['skills'])", False, '--ai-platform 过滤失效'),
    ('K27', 'kl', R, "    total += sum(1 for u in item['unreadable'] if u['declared'])\n", "", False, '无法读取的声明项不算漂移'),
    ('K28', 'kl', R, "        except OSError as exc:\n            if link:", "        except ZeroDivisionError as exc:\n            if link:", False, '系统拒绝解析的链接让程序崩溃'),
    ('K29', 'kl', R, "        compare = not args.no_content\n", "        compare = True\n", False, '--no-content 被忽略'),
    ('K30', 'kl', R, "        if compare and not safe_is_dir(source):", "        if False:", False, '读不到源仓也放行'),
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
    # ---- reviewO: survivors reviewer O found in 605a4c8, rewritten --------------------------------
    ('Y05', 'reviewO', R, "sorted(files.items())).encode('utf-8', 'surrogateescape')", "files.items()).encode('utf-8', 'surrogateescape')", False, '树哈希不按排序后的路径算'),
    ('Y15', 'reviewO', R, "    ok = any(normalize_win_path(p) == wanted for p in paths)", "    ok = bool(paths) and all(normalize_win_path(p) == wanted for p in paths)", False, 'OpenCode paths 要求全部等于而非包含'),
    ('Y17', 'reviewO', R, "                        files[path] = 'UNREADABLE'\n                    else:\n                        mark('special_file', path)", "                        pass\n                    else:\n                        mark('special_file', path)", False, '已装树里的悬空符号链接被忽略'),
    ('Y21', 'reviewO', R, "    if report['coverage'] == 'partial':\n        tail +=", "    if False:\n        tail +=", False, '结论句末尾的部分核对提示缺失'),
    ('Y24', 'reviewO', R, "        return {'commit': commit, 'dirty': None, 'available': True, 'reason': None}", "        return {'commit': commit, 'dirty': set(), 'available': True, 'reason': None}", False, 'git status 失败当作源仓干净'),
    ('Y25', 'reviewO', R, "'deferred_active': sum(1 for d in deferred if d['state'] == 'active'),", "'deferred_active': sum(1 for d in deferred),", False, 'deferred_active 计全部登记'),
    ('D01', 'reviewO', D, "**不设到期日**", "**设到期日**", False, 'README 去掉“不设到期日”'),
    ('D02', 'reviewO', D, "未提交的 `platforms.json`。同时有漂移和未核实时报 1 |", "未提交的 `platforms.json`。同时有漂移和未核实时报 2 |", False, 'README 退出码表把“同时有漂移和未核实报 1”写反'),
    # ---- p: protections added in task P --------------------------------------------------------------
    ('P01', 'p', R, "    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}", "    env = dict(os.environ)", False, 'git 子进程不删继承来的 GIT_*（GIT_DIR 泄入）'),
    ('P02', 'p', R, "if not k.upper().startswith('GIT_')}", "if k.upper() not in ('GIT_DIR', 'GIT_WORK_TREE')}", False, '只删 GIT_DIR 和 GIT_WORK_TREE，少删别的 GIT_*'),
    ('P03', 'p', R, "    env['GIT_TERMINAL_PROMPT'] = '0'\n", "", False, '环境里不设 GIT_TERMINAL_PROMPT=0'),
    ('P04', 'p', R, "        if not top or not same_path(top, source):\n            return {**unknown, 'reason': 'not_repo_toplevel'}", "        if not top:\n            return {**unknown, 'reason': 'not_repo_toplevel'}", False, '不核对 show-toplevel 的真实路径'),
    ('P05', 'p', R, "    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))", "    return str(a) == str(b)", False, 'toplevel 比较不取 realpath'),
    ('P06', 'p', R, "                if seen == 0 and not ever:", "                if seen == 0:", False, '新手册判定只看 ls-tree 无输出，不看历史'),
    ('P07', 'p', R, "                if seen == 0 and not ever:", "                if True:", False, 'HEAD 呈空一律当新手册（旧口径）'),
    ('P08', 'p', R, "'reason': '新手册：源仓里还没有提交，没有可对比的已提交版本；已装目录哈希（前 16 位）：%s' % short(installed_hash)})", "'reason': '新手册：源仓里还没有提交，没有可对比的已提交版本'})", False, '新手册信息行不写已装哈希'),
    ('P09', 'p', R, "    partial += ['baseline_worktree:' + r for r in baseline_reasons]\n", "    partial += []\n", False, '基线回退时 coverage 仍是 complete'),
    ('P10', 'p', R, "    unverified += ['baseline_worktree:' + r for r in baseline_reasons]\n", "    unverified += []\n", False, '基线回退且无漂移时退出 0'),
    ('P11', 'p', R, "    path = source / 'platforms.json'\n    if git.get('available'):", "    path = source / 'platforms.json'\n    if False:", False, '声明读工作树，不读 HEAD'),
    ('P12', 'p', R, "            dirty = path.read_bytes() != committed", "            dirty = False", False, 'manifest_dirty 不标注'),
    ('P13', 'p', R, "    if strict and manifest_info['dirty']:", "    if False:", False, '--strict 不把未提交的声明文件算漂移'),
    ('P14', 'p', R, "                budget[0] -= 1             # a directory costs as much as a file: a \"diamond\" of links has no files\n", "                pass\n", False, '遍历预算不计目录（菱形链接挂住）'),
    ('P15', 'p', M, "\n    return {**os.environ, 'TMPDIR': str(tmp), 'PYTHONDONTWRITEBYTECODE': '1'}", "\n    return {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}", False, '变异脚本不隔离 TMPDIR'),
    ('P16', 'p', R, "{'source': 'worktree', 'dirty': None, 'fallback_reason': 'manifest_untracked'}", "{'source': 'worktree', 'dirty': None, 'fallback_reason': None}", False, '声明从未提交时不标回退'),
    ('P17', 'p', R, "    if src['baseline_reasons']:\n", "    if False:\n", False, '首屏不写“基线不是已提交版本”'),
    ('P18', 'p', R, "raise GitError('git %s timed out after %ss' % (args[0], timeout), 'git_timeout')", "raise GitError('git %s timed out after %ss' % (args[0], timeout), 'git_error')", False, '超时原因记成 git_error'),
    ('P19', 'p', R, "raise GitError(str(exc), 'git_not_found')", "raise GitError(str(exc), 'git_error')", False, 'PATH 里没有 git 记成 git_error'),
    ('P20', 'p', R, "            return {**unknown, 'reason': 'unborn_head' if exc.reason == 'git_error' else exc.reason}", "            return {**unknown, 'reason': exc.reason}", False, '未出生分支的原因丢失'),
    ('P21', 'p', R, "            if not run_git(source, 'ls-tree', '-z', 'HEAD', '--', 'platforms.json').strip(b'\\0'):", "            if False:", False, '声明文件从未提交时不识别'),
    ('P22', 'p', R, "        seen += 1\n", "", False, 'HEAD 条目计数丢失（符号链接当成已移出）'),
    ('P23', 'p', R, "        plain += 1\n", "", False, '“只剩缓存文件”识别丢失'),
    ('P24', 'p', R, "        if not entry.is_symlink():\n            return os.path.join(parent_real, entry.name)", "        if True:\n            return os.path.join(parent_real, entry.name)", False, '链接目录也当成普通子目录（成环不识别）'),
]
# Mutants from the K/L reports that cannot be reproduced on the current code (their behaviour was redesigned).
NOT_REPRODUCIBLE = [
    ('K08', '“未提交改动不分流”：旧版把差异分流成待提交发布；新口径改为以 HEAD 为基线，该分支不存在，对应的坏法由 N 组/W02 覆盖'),
    ('L11', '“未提交改动压过延期”：新口径下延期与未提交改动不再互相分流，对应保护由 W02 与钉住哈希测试覆盖'),
]
GROUP_NAMES = {'review': '复核者 M 幸存组', 'reviewO': '复核者 O 幸存组', 'new': 'N 新设组', 'kl': 'K/L 旧组', 'p': 'P 新设组'}


LIVE: set = set()                      # process groups of the test children that are running right now


def child_env(tmp: Path) -> dict:
    """Environment of a test child: TMPDIR inside our scratch, so nothing it creates can outlive us."""
    tmp.mkdir(parents=True, exist_ok=True)
    return {**os.environ, 'TMPDIR': str(tmp), 'PYTHONDONTWRITEBYTECODE': '1'}


def kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run_tests(directory: Path, timeout: int, tmp: Path) -> dict:
    proc = subprocess.Popen([sys.executable, '-B', '-m', 'unittest', *TEST_MODULES], cwd=directory / 'scripts',
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=child_env(tmp),
                            start_new_session=True)
    LIVE.add(proc.pid)
    try:
        try:
            _, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_group(proc.pid)               # a mutant that removes a safety limit may hang a test: stop the whole group
            proc.communicate()
            return {'status': 'KILLED', 'by': ['timeout']}
    finally:
        LIVE.discard(proc.pid)
    failed = sorted({line.split(' ')[1] for line in stderr.splitlines() if line.startswith(('FAIL:', 'ERROR:'))})
    return {'status': 'KILLED' if proc.returncode else 'SURVIVED', 'by': failed[:3], 'failed_tests': len(failed)}


def make_copy(work: Path, label: str) -> Path:
    directory = Path(tempfile.mkdtemp(prefix='mutant-%s-' % label, dir=work))
    shutil.copytree(ROOT / 'scripts', directory / 'scripts', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name in ('platforms.json', 'README.md'):
        shutil.copy(ROOT / name, directory / name)
    return directory


def run_mutant(work: Path, mutant: tuple, timeout: int) -> dict:
    mutant_id, group, filename, old, new, equivalent, what = mutant
    directory = make_copy(work, mutant_id)
    path = directory / (filename if filename == D else 'scripts/' + filename)
    text = path.read_text(encoding='utf-8')
    if text.count(old) != 1:
        return {'id': mutant_id, 'group': group, 'what': what, 'status': 'PATTERN_ERROR', 'matches': text.count(old)}
    path.write_text(text.replace(old, new), encoding='utf-8')
    return {'id': mutant_id, 'group': group, 'what': what, 'equivalent': equivalent,
            **run_tests(directory, timeout, directory / 'tmp')}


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
    scratch = Path(tempfile.mkdtemp(prefix='reconcile-mutation.'))
    previous = signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))   # SIGTERM cleans up like Ctrl-C does
    pool = ThreadPoolExecutor(max_workers=max(1, args.jobs))
    try:
        baseline = make_copy(scratch, 'baseline')
        base = run_tests(baseline, args.timeout, baseline / 'tmp')
        if base['status'] != 'SURVIVED':          # "survived" here means: the unmodified tests pass
            print('基线测试没有全过，先修测试再做变异检查：', base.get('by'), file=sys.stderr)
            return 2
        results = list(pool.map(lambda m: run_mutant(scratch, m, args.timeout), chosen))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        for pid in list(LIVE):
            kill_group(pid)
        signal.signal(signal.SIGTERM, previous)
        shutil.rmtree(scratch, ignore_errors=True)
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
    if any(r['status'] == 'SURVIVED' and not r['equivalent'] for r in bad):
        return 1
    return 2 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
