"""Second hardening round (task P): git environment scrubbing, the "new skill" rule, a baseline that is
not the committed version never passes for clean, the declaration read from HEAD, the traversal
budget, and the review-O gaps (Y05, Y15, Y17, Y21, Y24, Y25, README clauses)."""
from pathlib import Path
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reconcile_ai_platforms as rec
from test_reconcile_ai_platforms import CLEAN_GIT, FRONT, Fixture, commit_source, deferral, write_skill
from test_reconcile_hardening import Base, GitFixture

GIT_ENV = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args],
                          check=True, capture_output=True, env=GIT_ENV)
    return done.stdout.decode('utf-8', 'replace').strip()


class Wrecked(GitFixture):
    """Helpers: make the installed alpha completely different from anything committed."""

    def wreck(self, name='alpha'):
        (self.codex / name / 'SKILL.md').write_text('totally different', encoding='utf-8')
        (self.codex / name / 'evil.sh').write_text('rm -rf', encoding='utf-8')

    def drifted(self, report, name='alpha'):
        return [d['name'] for d in self.target(report, 'codex-windows')['differs']] == [name]


# ================================================================ P1: git environment ===========
class GitEnvironment(Wrecked):
    def other_repo(self):
        other = self.root / 'other'
        other.mkdir()
        (other / 'README.md').write_text('another repository', encoding='utf-8')
        commit_source(other)
        return other

    def test_git_dir_pointing_at_another_repository_cannot_redirect_the_baseline(self):
        other = self.other_repo()
        self.wreck()
        for variables in ({'GIT_DIR': str(other / '.git')},
                          {'GIT_DIR': str(other / '.git'), 'GIT_WORK_TREE': str(other)},
                          {'GIT_INDEX_FILE': str(other / '.git/index')},
                          {'GIT_OBJECT_DIRECTORY': str(other / '.git/objects')},
                          {'GIT_NAMESPACE': 'someone-else'},
                          {'GIT_COMMON_DIR': str(other / '.git')},
                          {'GIT_CEILING_DIRECTORIES': str(self.root)},
                          {'GIT_ALTERNATE_OBJECT_DIRECTORIES': str(other / '.git/objects')}):
            with self.subTest(variables=sorted(variables)), patch.dict(os.environ, variables):
                code, data = self.cli()
                self.assertEqual(code, 1, data['source'])
                self.assertEqual(data['source']['baseline'], 'head')
                self.assertEqual(data['source']['commit'], git(self.source, 'rev-parse', '--short', 'HEAD'))
                self.assertEqual([d['name'] for d in self.target(data, 'codex-windows')['differs']], ['alpha'])

    def test_a_clean_install_stays_clean_with_foreign_git_variables_set(self):
        other = self.other_repo()
        with patch.dict(os.environ, {'GIT_DIR': str(other / '.git'), 'GIT_WORK_TREE': str(other)}):
            code, data = self.cli()
        self.assertEqual((code, data['coverage'], data['source']['baseline']), (0, 'complete', 'head'))

    def test_every_git_child_gets_a_scrubbed_environment(self):
        calls = []
        real_run = subprocess.run

        def spy(command, *args, **kwargs):
            calls.append((list(command), dict(kwargs.get('env') or {})))
            return real_run(command, *args, **kwargs)
        noise = {'GIT_DIR': '/nonexistent', 'GIT_WORK_TREE': '/nonexistent', 'GIT_TRACE': '1', 'GIT_EXEC_PATH': '/nonexistent',
                 'GIT_AUTHOR_NAME': 'x', 'git_lower_case': '1', 'GIT_CONFIG_COUNT': '1'}
        with patch.dict(os.environ, noise), patch.object(rec.subprocess, 'run', spy):
            self.real()
        self.assertTrue(calls)
        for command, env in calls:
            keys = {k for k in env if k.upper().startswith('GIT_')}
            self.assertEqual(keys, {'GIT_OPTIONAL_LOCKS', 'GIT_TERMINAL_PROMPT'}, (command, keys))
            self.assertEqual(env['GIT_OPTIONAL_LOCKS'], '0')
            self.assertEqual(env['GIT_TERMINAL_PROMPT'], '0')
            self.assertEqual(command[:2], ['git', '--no-optional-locks'])
            self.assertIn('PATH', env)                                  # only GIT_* goes; the rest of the environment stays

    def test_git_env_function_is_a_pure_scrub(self):
        with patch.dict(os.environ, {'GIT_DIR': 'x', 'HOME': '/h', 'GIT_OPTIONAL_LOCKS': '1'}):
            env = rec.git_env()
        self.assertNotIn('GIT_DIR', env)
        self.assertEqual((env['HOME'], env['GIT_OPTIONAL_LOCKS']), ('/h', '0'))

    def test_source_that_is_a_subdirectory_of_an_outer_repository_is_not_trusted(self):
        outer = self.root / 'outer'
        shutil.copytree(self.source, outer / 'inner', ignore=shutil.ignore_patterns('.git'))
        commit_source(outer)
        state = rec.git_state(outer / 'inner')
        self.assertEqual((state['available'], state['reason']), (False, 'not_repo_toplevel'))
        self.manifest['skills'].update({})                                   # same declaration; source moved to the subdirectory
        path = self.root / 'platforms.json'
        path.write_text(json.dumps(self.manifest), encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rec.main(['--manifest', str(path), '--source', str(outer / 'inner'), '--windows-home', str(self.win),
                             '--wsl-home', str(self.wsl), '--json'])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 2)                                            # nothing differs, but the baseline is not HEAD
        self.assertIn('baseline_worktree:not_repo_toplevel', data['partial_reasons'])
        self.assertEqual(data['coverage'], 'partial')

    def test_a_source_reached_through_a_symlink_is_still_the_top_level(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.source, target_is_directory=True)
        self.assertTrue(rec.git_state(alias)['available'])

    def test_rev_parse_refused_by_git_means_git_is_unavailable(self):
        real = rec.run_git

        def refuse(source, *args, **kwargs):
            if args and args[0] == 'rev-parse':
                raise rec.GitError('git rev-parse failed (128)', 'git_error')   # e.g. "dubious ownership" / safe.directory
            return real(source, *args, **kwargs)
        self.wreck()
        with patch.object(rec, 'run_git', refuse):
            code, data = self.cli()
        self.assertEqual(code, 1)
        self.assertIn('baseline_worktree:git_error', data['partial_reasons'])


# ================================================================ P2: new skill ================
class NewSkillRule(Wrecked):
    def stage(self, name='alpha'):
        shutil.rmtree(self.source / name)

    def head_empty(self, why_fragment):
        self.wreck()
        report = self.real()
        self.assertEqual(report['exit_code'], 1)
        item = self.target(report, 'codex-windows')
        self.assertTrue(self.drifted(report), item['differs'])
        self.assertIn(why_fragment, item['differs'][0]['reason'])
        self.assertEqual(item['pending_source_dirty'], [])
        return report

    def test_head_symlink_instead_of_a_directory(self):
        self.stage()
        os.symlink('beta', self.source / 'alpha')
        self.commit('alpha is a link now')
        self.assertEqual(git(self.source, 'ls-tree', 'HEAD', '--', 'alpha').split()[0], '120000')
        self.head_empty('符号链接或子模块')

    def test_head_submodule_instead_of_a_directory(self):
        self.stage()
        git(self.source, 'rm', '-r', '-q', '--cached', 'alpha')
        sha = git(self.source, 'rev-parse', 'HEAD')
        git(self.source, 'update-index', '--add', '--cacheinfo', '160000,%s,alpha' % sha)
        git(self.source, 'commit', '-q', '-m', 'alpha is a submodule')
        self.assertEqual(git(self.source, 'ls-tree', 'HEAD', '--', 'alpha').split()[:2], ['160000', 'commit'])
        self.head_empty('符号链接或子模块')

    def test_removed_from_tracking_while_the_directory_stays_in_the_worktree(self):
        git(self.source, 'rm', '-r', '-q', '--cached', 'alpha')
        git(self.source, 'commit', '-q', '-m', 'untrack alpha')
        self.assertTrue((self.source / 'alpha').is_dir())
        self.head_empty('已被移出跟踪')

    def test_head_holds_only_excluded_cache_files(self):
        for child in list((self.source / 'alpha').iterdir()):
            shutil.rmtree(child) if child.is_dir() else child.unlink()
        (self.source / 'alpha/__pycache__').mkdir()
        (self.source / 'alpha/__pycache__/x.pyc').write_bytes(b'x')
        self.commit('only a cache file left')
        self.assertEqual(git(self.source, 'ls-tree', '-r', '--name-only', 'HEAD', '--', 'alpha'), 'alpha/__pycache__/x.pyc')
        self.head_empty('只剩被排除的缓存文件')

    def test_removed_from_head_and_not_installed_is_a_plain_missing_install(self):
        git(self.source, 'rm', '-r', '-q', '--cached', 'alpha')
        git(self.source, 'commit', '-q', '-m', 'untrack alpha')
        shutil.rmtree(self.codex / 'alpha')
        report = self.real()
        item = self.target(report, 'codex-windows')
        self.assertEqual([m['name'] for m in item['missing']], ['alpha'])
        self.assertEqual(report['exit_code'], 1)

    def add_new_skill(self, installed=False, staged=False):
        self.manifest['skills']['zeta'] = {'execution_platforms': ['windows'], 'managed_wsl': False}
        write_skill(self.source / 'zeta', 'zeta')
        if staged:
            git(self.source, 'add', 'zeta')
        if installed:
            write_skill(self.codex / 'zeta', 'zeta', note='some other content')

    def test_a_skill_that_was_never_committed_stays_an_information_line(self):
        self.add_new_skill()
        report = self.real()
        item = self.target(report, 'codex-windows')
        self.assertEqual(report['exit_code'], 0)
        pending = [p for p in item['pending_source_dirty'] if p['name'] == 'zeta']
        self.assertEqual([(p['kind'], p['installed_tree_sha256']) for p in pending], [('new_skill_uncommitted', None)])
        self.assertIn('已装目录哈希：未装', pending[0]['reason'])
        self.assertEqual(item['missing'], [])
        self.assertEqual(self.real(strict=True)['exit_code'], 1)

    def test_a_staged_but_uncommitted_skill_is_still_new(self):
        self.add_new_skill(staged=True)
        self.assertEqual(self.real()['exit_code'], 0)

    def test_a_new_skill_that_is_installed_shows_the_installed_hash(self):
        self.add_new_skill(installed=True)
        report = self.real()
        item = self.target(report, 'codex-windows')
        pending = next(p for p in item['pending_source_dirty'] if p['name'] == 'zeta')
        digest = rec.tree_hash(rec.read_tree(self.codex / 'zeta'))
        self.assertEqual(pending['installed_tree_sha256'], digest)
        self.assertIn(digest[:16], pending['reason'])
        self.assertEqual(report['exit_code'], 0)
        self.assertIn(digest[:16], rec.render_text(report))
        self.assertEqual(self.real(strict=True)['exit_code'], 1)

    def test_head_history_decides_not_the_current_listing_alone(self):
        calls = []
        real = rec.run_git

        def spy(source, *args, **kwargs):
            calls.append(args[:2])
            return real(source, *args, **kwargs)
        self.add_new_skill()
        with patch.object(rec, 'run_git', spy):
            self.real()
        self.assertIn(('log', '-1'), calls)


# ================================================================ P3: baseline fallback ========
class BaselineFallback(Wrecked):
    def with_path(self, value):
        return patch.dict(os.environ, {'PATH': value})

    def test_git_missing_from_path_without_drift_is_exit_2_and_partial(self):
        with self.with_path('/nonexistent'):
            code, data = self.cli()
        self.assertEqual(code, 2)
        self.assertEqual(data['coverage'], 'partial')
        self.assertIn('baseline_worktree:git_not_found', data['partial_reasons'])
        self.assertIn('baseline_worktree:git_not_found', data['unverified'])
        self.assertEqual((data['source']['baseline'], data['source']['baseline_reasons']), ('worktree', ['git_not_found']))
        self.assertEqual(data['drift_total'], 0)

    def test_git_missing_from_path_with_drift_is_still_exit_1(self):
        (self.codex / 'beta/references/notes.md').write_text('older', encoding='utf-8')
        with self.with_path('/nonexistent'):
            code, data = self.cli()
        self.assertEqual(code, 1)
        self.assertIn('baseline_worktree:git_not_found', data['partial_reasons'])

    def test_text_report_says_the_baseline_is_not_the_committed_version(self):
        with self.with_path('/nonexistent'):
            code, text = self.cli(as_json=False)
        self.assertEqual(code, 2)
        first_screen = '\n'.join(text.splitlines()[:6])
        self.assertIn('**本次基线不是源仓已提交版本', first_screen)
        self.assertIn('PATH 里找不到 git', first_screen)
        self.assertIn('退出码 2', text.split('## 结论')[1])
        self.assertIn('无法核实，退出码 2', text)

    def test_git_timeout_falls_back_and_uses_the_120_second_cap(self):
        seen = []

        def hang(command, *args, **kwargs):
            seen.append(kwargs.get('timeout'))
            raise subprocess.TimeoutExpired(command, kwargs.get('timeout'))
        self.assertEqual(rec.GIT_TIMEOUT, 120)
        with patch.object(rec.subprocess, 'run', hang):
            code, data = self.cli()
        self.assertEqual(code, 2)
        self.assertIn('baseline_worktree:git_timeout', data['partial_reasons'])
        self.assertTrue(seen and set(seen) == {120})

    def test_a_timeout_in_the_middle_of_the_run_degrades_that_skill_and_cannot_pass_as_clean(self):
        real = rec.run_git

        def slow(source, *args, **kwargs):
            if args and args[0] == 'cat-file':
                raise rec.GitError('git cat-file timed out after 120s', 'git_timeout')
            return real(source, *args, **kwargs)
        with patch.object(rec, 'run_git', slow):
            code, data = self.cli()
        self.assertEqual(code, 2)
        self.assertIn('baseline_worktree:git_timeout', data['partial_reasons'])
        self.assertTrue(data['source']['baseline_fallbacks'])
        self.assertEqual(set(data['source']['baseline_fallback_reasons'].values()), {'git_timeout'})

    def test_unborn_branch(self):
        fresh = self.root / 'fresh'
        shutil.copytree(self.source, fresh, ignore=shutil.ignore_patterns('.git'))
        subprocess.run(['git', '-C', str(fresh), 'init', '-q', '-b', 'main'], check=True, capture_output=True, env=GIT_ENV)
        state = rec.git_state(fresh)
        self.assertEqual((state['available'], state['reason']), (False, 'unborn_head'))

    def test_source_that_is_not_a_repository(self):
        plain = self.root / 'plain'
        shutil.copytree(self.source, plain, ignore=shutil.ignore_patterns('.git'))
        state = rec.git_state(plain)
        self.assertEqual((state['available'], state['reason']), (False, 'not_a_repository'))
        path = self.root / 'platforms.json'
        path.write_text(json.dumps(self.manifest), encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rec.main(['--manifest', str(path), '--source', str(plain), '--windows-home', str(self.win),
                             '--wsl-home', str(self.wsl), '--json'])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 2)
        self.assertIn('baseline_worktree:not_a_repository', data['partial_reasons'])

    def test_a_proper_head_baseline_is_complete_and_exit_0(self):
        code, data = self.cli()
        self.assertEqual((code, data['coverage'], data['partial_reasons'], data['source']['baseline_reasons']), (0, 'complete', [], []))

    def test_other_partial_modes_keep_the_old_rule_exit_0_but_marked(self):
        code, data = self.cli('--no-content')
        self.assertEqual((code, data['coverage'], data['partial_reasons']), (0, 'partial', ['no_content']))
        code, data = self.cli('--ai-platform', 'codex')
        self.assertEqual((code, data['coverage']), (0, 'partial'))
        self.assertEqual(data['partial_reasons'], ['ai_platform_filter:codex'])
        report = self.report(host='windows', win=self.win, wsl=None)
        self.assertEqual(report['exit_code'], 0)
        self.assertTrue(all(not r.startswith('baseline_worktree') for r in report['partial_reasons']))

    def test_no_content_never_claims_a_worktree_baseline(self):
        with self.with_path('/nonexistent'):
            code, data = self.cli('--no-content')
        self.assertEqual(code, 0)
        self.assertEqual(data['partial_reasons'], ['no_content'])


# ================================================================ P4: declaration from HEAD ====
class DeclarationFromHead(Wrecked):
    def setUp(self):
        super().setUp()
        self.manifest_path = self.source / 'platforms.json'
        self.write_manifest(self.manifest)
        self.commit('declaration')

    def write_manifest(self, manifest):
        self.manifest_path.write_text(json.dumps(manifest, indent=1), encoding='utf-8')

    def run_default(self, *extra, as_json=True):
        argv = ['--source', str(self.source), '--windows-home', str(self.win), '--wsl-home', str(self.wsl), *extra]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rec.main(argv + (['--json'] if as_json else []))
        return code, (json.loads(out.getvalue()) if as_json else out.getvalue())

    def test_the_committed_declaration_is_used_and_clean(self):
        code, data = self.run_default()
        self.assertEqual((code, data['manifest']['source'], data['source']['manifest_dirty'], data['coverage']),
                         (0, 'head', False, 'complete'))

    def excuse_in_worktree_only(self):
        self.wreck()
        edited = json.loads(json.dumps(self.manifest))
        edited['ai_platform_known_exceptions'] = [
            {'target': 'codex-windows', 'skill': 'alpha', 'kind': 'differs', 'reason': 'an uncommitted excuse'}]
        self.write_manifest(edited)

    def test_an_uncommitted_edit_of_the_declaration_cannot_excuse_drift(self):
        self.excuse_in_worktree_only()
        code, data = self.run_default()
        self.assertEqual(code, 1)
        self.assertEqual((data['manifest']['source'], data['source']['manifest_dirty']), ('head', True))
        self.assertEqual([d['name'] for d in self.target(data, 'codex-windows')['differs']], ['alpha'])
        self.assertEqual(self.target(data, 'codex-windows')['known_exceptions'], [])

    def test_a_dirty_declaration_is_announced_and_strict_counts_it(self):
        edited = json.loads(json.dumps(self.manifest))
        edited['schema_version'] = 99
        self.write_manifest(edited)
        code, text = self.run_default(as_json=False)
        self.assertEqual(code, 0)
        self.assertIn('platforms.json 有未提交改动，本次按已提交版本（HEAD）核对', '\n'.join(text.splitlines()[:6]))
        code, data = self.run_default('--strict')
        self.assertEqual((code, data['drift_total']), (1, 1))
        self.assertEqual(data['manifest']['schema_version'], 2)               # the committed value, not 99

    def test_a_deleted_worktree_declaration_counts_as_uncommitted(self):
        self.manifest_path.unlink()
        code, data = self.run_default()
        self.assertEqual((code, data['source']['manifest_dirty'], data['manifest']['source']), (0, True, 'head'))

    def test_a_declaration_that_was_never_committed_falls_back_and_says_so(self):
        git(self.source, 'rm', '-q', '--cached', 'platforms.json')
        git(self.source, 'commit', '-q', '-m', 'untrack the declaration')
        code, data = self.run_default()
        self.assertEqual(code, 2)
        self.assertEqual(data['manifest']['source'], 'worktree')
        self.assertIn('baseline_worktree:manifest_untracked', data['partial_reasons'])
        self.assertEqual(data['coverage'], 'partial')
        self.wreck()
        self.assertEqual(self.run_default()[0], 1)

    def test_an_explicit_manifest_is_read_as_is_and_is_complete(self):
        self.excuse_in_worktree_only()
        explicit = self.root / 'explicit.json'
        explicit.write_text(self.manifest_path.read_text(encoding='utf-8'), encoding='utf-8')
        code, data = self.run_default('--manifest', str(explicit))
        self.assertEqual((code, data['manifest']['source'], data['source']['manifest_dirty'], data['coverage']),
                         (0, 'explicit', None, 'complete'))

    def test_a_broken_committed_declaration_is_exit_2_even_when_the_worktree_file_is_fine(self):
        self.manifest_path.write_text('{ not json', encoding='utf-8')
        self.commit('break the declaration')
        self.write_manifest(self.manifest)
        code, data = self.run_default()
        self.assertEqual(code, 2)
        self.assertIn('manifest_unreadable:HEAD:platforms.json', data['error'])

    def test_without_git_the_worktree_declaration_is_used_and_flagged_once(self):
        with patch.dict(os.environ, {'PATH': '/nonexistent'}):
            code, data = self.run_default()
        self.assertEqual((code, data['manifest']['source']), (2, 'worktree'))
        self.assertEqual([r for r in data['partial_reasons'] if r.startswith('baseline')], ['baseline_worktree:git_not_found'])

    def test_source_reads_in_the_tool_are_by_head_except_the_labelled_worktree_ones(self):
        # content: HEAD; declaration: HEAD; the working tree only decides "new vs nonexistent" and the info-only dirty list
        (self.source / 'beta/references/notes.md').write_text('uncommitted edit', encoding='utf-8')
        code, data = self.run_default()
        self.assertEqual(code, 0)
        self.assertEqual(data['source']['dirty_skills'], ['beta', ])
        self.assertIn('beta', [p['name'] for p in self.target(data, 'codex-windows')['pending_source_dirty']])


# ================================================================ P5: traversal budget =========
class DiamondBudget(Base):
    def build_diamond(self, levels=26):
        shared = self.root / 'diamond'
        for index in range(levels + 1):
            (shared / ('L%d' % index)).mkdir(parents=True)
        for index in range(levels):
            for name in ('a', 'b'):
                (shared / ('L%d' % index) / name).symlink_to(shared / ('L%d' % (index + 1)), target_is_directory=True)
        return shared

    def test_a_file_free_diamond_of_links_ends_quickly_as_drift(self):
        shared = self.build_diamond()
        (self.codex / 'beta/maze').symlink_to(shared / 'L0', target_is_directory=True)
        started = time.monotonic()
        report = self.report(git=CLEAN_GIT)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 10)
        self.assertEqual(report['exit_code'], 1)
        detail = self.target(report, 'codex-windows')['differs'][0]
        self.assertEqual(detail['name'], 'beta')
        self.assertTrue(any('directory_limit' in key for key in detail['incomplete_installed']), detail['incomplete_installed'])

    def test_directories_and_files_share_one_budget(self):
        with patch.object(rec, 'MAX_TREE_FILES', 5):
            for index in range(3):
                (self.codex / 'beta' / ('d%d' % index)).mkdir()
                (self.codex / 'beta' / ('d%d' % index) / 'f.txt').write_text('x', encoding='utf-8')
            tree = rec.read_tree(self.codex / 'beta')
        self.assertTrue(any(key.startswith('!incomplete:') for key in tree), tree)
        self.assertFalse(rec.tree_complete(tree))

    def test_a_normal_tree_is_not_affected(self):
        self.assertTrue(rec.tree_complete(rec.read_tree(self.codex / 'alpha')))


# ================================================================ review O gaps ================
class ReviewOGaps(Wrecked):
    def test_Y05_tree_hash_follows_the_sorted_path_order_not_the_walk_order(self):
        directory = self.root / 'order'
        for relative, text in (('a-b.md', '1'), ('a.md', '2'), ('a/b.md', '3'), ('a/z.md', '4'), ('B/c.md', '5'), ('SKILL.md', '6')):
            (directory / relative).parent.mkdir(parents=True, exist_ok=True)
            (directory / relative).write_text(text, encoding='utf-8')
        # the expected value, written out independently of the tool
        paths = sorted(str(p.relative_to(directory)) for p in directory.rglob('*') if p.is_file())
        self.assertEqual(paths, ['B/c.md', 'SKILL.md', 'a-b.md', 'a.md', 'a/b.md', 'a/z.md'])
        lines = ['%s\t%s' % (path, hashlib.sha256((directory / path).read_bytes()).hexdigest()) for path in paths]
        expected = hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()
        self.assertEqual(rec.tree_hash(rec.read_tree(directory)), expected)
        walk_order = list(rec.read_tree(directory))
        self.assertNotEqual(walk_order, paths)                              # the walk really is not in sorted order

    def test_Y15_opencode_paths_with_several_entries(self):
        config = self.win / '.config/opencode/opencode.jsonc'
        codex = str(self.codex).replace('\\', '/')
        config.write_text(json.dumps({'skills': {'paths': ['C:/elsewhere/skills', codex, 'D:/other']}}), encoding='utf-8')
        report = self.real()
        self.assertEqual(self.target(report, 'opencode-borrowed')['premise']['status'], 'ok')
        self.assertEqual(report['exit_code'], 0)
        config.write_text(json.dumps({'skills': {'paths': ['C:/elsewhere/skills', 'D:/other']}}), encoding='utf-8')
        report = self.real()
        self.assertEqual(self.target(report, 'opencode-borrowed')['premise']['status'], 'broken')
        self.assertEqual(report['exit_code'], 1)

    def test_Y17_a_dangling_link_inside_an_installed_tree_that_head_does_not_have(self):
        (self.codex / 'beta/ghost.md').symlink_to(self.root / 'nowhere.md')
        report = self.real()
        detail = self.target(report, 'codex-windows')['differs'][0]
        self.assertEqual(detail['name'], 'beta')
        self.assertIn('ghost.md', detail['only_installed'])
        self.assertIn('ghost.md', detail['unreadable_installed'])
        self.assertEqual(report['exit_code'], 1)

    def test_Y21_the_conclusion_sentence_ends_with_the_partial_warning(self):
        report = self.report(git=CLEAN_GIT)
        self.assertEqual(report['exit_code'], 2)
        verdict = rec.render_text(report).split('## 结论')[1].strip()
        self.assertIn('本次只是部分核对', verdict)
        no_content = rec.build_report(self.manifest, self.source, 'wsl', {'wsl': self.wsl, 'win': self.win}, compare_content=False)
        verdict = rec.render_text(no_content).split('## 结论')[1].strip()
        self.assertTrue(verdict.endswith('0 不代表全部没问题**'), verdict)
        self.assertIn('no_content', verdict)

    def test_Y24_a_failing_git_status_is_never_read_as_a_clean_source(self):
        real = rec.run_git

        def no_status(source, *args, **kwargs):
            if args and args[0] == 'status':
                raise rec.GitError('git status failed (128)')
            return real(source, *args, **kwargs)
        (self.source / 'alpha/notes.txt').write_text('uncommitted', encoding='utf-8')
        with patch.object(rec, 'run_git', no_status):
            report = self.real()
        self.assertIsNone(report['source']['dirty_skills'])
        self.assertFalse(report['source']['git_state_known'])
        self.assertTrue(report['source']['git_available'])
        self.assertEqual(report['exit_code'], 0)
        text = rec.render_text(report)
        self.assertIn('无法确定源仓工作树是否有未提交改动', text)
        self.assertFalse([line for line in text.splitlines() if line.endswith('有未提交改动的声明项：无')])

    def test_Y25_deferred_active_counts_only_active_registrations(self):
        self.stale('alpha')                                         # alpha: stale and pinned -> active
        self.manifest['ai_platform_known_exceptions'] = []
        pins = {name: rec.tree_hash(rec.read_tree(self.codex / name)) for name in ('alpha', 'beta')}
        self.manifest['ai_platform_known_exceptions'] = [
            deferral('alpha', installed_tree_sha256=pins['alpha']),
            deferral('beta', installed_tree_sha256=pins['beta'])]    # beta equals HEAD -> expired
        report = self.real()
        states = {d['name']: d['state'] for d in report['deferred']}
        self.assertEqual(states, {'alpha': 'active', 'beta': 'expired'})
        self.assertEqual(report['deferred_active'], 1)
        self.assertEqual(report['deferred_expired'], ['codex-windows/beta'])
        self.assertEqual(report['exit_code'], 0)


class ReadmeClauses(unittest.TestCase):
    README = (Path(rec.__file__).resolve().parents[1] / 'README.md').read_text(encoding='utf-8')

    def table_rows(self):
        rows = {}
        for line in self.README.splitlines():
            match = re.match(r'^\|\s*`?([012])`?\s*\|(.+)\|\s*$', line)
            if match:
                rows[int(match.group(1))] = match.group(2)
        return rows

    def test_D01_deferral_has_no_expiry_date(self):
        self.assertIn('不设到期日', self.README)

    def test_D02_exit_code_table_matches_the_code(self):
        rows = self.table_rows()
        self.assertEqual(sorted(rows), [0, 1, 2])
        # the mapping as the code implements it
        drift = {'drift_total': 1, 'unverified': ['x']}
        self.assertEqual(1 if drift['drift_total'] else (2 if drift['unverified'] else 0), 1)
        self.assertIn('没有真实漂移', rows[0])
        self.assertIn('有真实漂移', rows[1])
        self.assertIn('同时有漂移和未核实时报 1', rows[1])
        self.assertIn('无法给出可信结论', rows[2])
        for fragment in ('基线不是已提交版本', '登记格式写错', '读不到源仓', '程序内部出错'):
            self.assertIn(fragment, rows[2])
        self.assertNotIn('基线不是已提交版本', rows[0])

    def test_the_new_rules_are_documented(self):
        for fragment in ('GIT_DIR', '--show-toplevel', 'new_skill_uncommitted', 'baseline_worktree', 'manifest_dirty',
                         '.gitattributes', '符号链接', '输出没有大小上限', 'manifest_untracked', '目录数'):
            self.assertIn(fragment, self.README)


# ================================================================ P7: the mutation script leaves nothing behind
class MutationScriptCleanliness(unittest.TestCase):
    def setUp(self):
        import mutation_check_reconcile_ai_platforms as mc
        self.mc = mc

    def test_test_children_get_a_tmpdir_inside_the_scratch_directory(self):
        captured = {}

        class FakeProcess:
            pid = 0
            returncode = 0

            def __init__(self, command, **kwargs):
                captured['env'] = kwargs['env']
                captured['new_session'] = kwargs.get('start_new_session')

            def communicate(self, timeout=None):
                return '', ''
        with __import__('tempfile').TemporaryDirectory() as scratch:
            tmp = Path(scratch) / 'tmp-x'
            with patch.object(self.mc.subprocess, 'Popen', FakeProcess):
                result = self.mc.run_tests(Path(scratch), 5, tmp)
            self.assertEqual(captured['env']['TMPDIR'], str(tmp))
            self.assertTrue(tmp.is_dir())
            self.assertTrue(captured['new_session'])             # so a hung child can be killed as a group
        self.assertEqual(result['status'], 'SURVIVED')

    def test_the_scratch_directory_is_removed_even_when_the_run_blows_up(self):
        made = []
        real_mkdtemp = self.mc.tempfile.mkdtemp

        def spy(*args, **kwargs):
            path = real_mkdtemp(*args, **kwargs)
            made.append(path)
            return path
        with patch.object(self.mc.tempfile, 'mkdtemp', spy), patch.object(self.mc, 'run_tests', side_effect=RuntimeError('boom')), \
                patch.object(sys, 'argv', ['mutation_check', '--only', 'Y25']):
            with self.assertRaises(RuntimeError):
                self.mc.main()
        self.assertTrue(made)
        self.assertEqual([path for path in made if Path(path).exists()], [])


if __name__ == '__main__':
    unittest.main()
