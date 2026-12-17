"""Hardening of the reconciliation tool after the independent review (HEAD baseline, no locks,
exclusions, partial coverage, pinned deferrals, robustness) plus tests for behaviours the review
found unprotected."""
from pathlib import Path
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import host_platform
import publish_wsl_skills as publisher
import reconcile_ai_platforms as rec
from test_reconcile_ai_platforms import CLEAN_GIT, FRONT, Fixture, commit_source, deferral, write_skill

SCRIPT = Path(rec.__file__)


class Base(Fixture):
    def defer(self, *items):
        items = [dict(i) for i in (items or [deferral()])]
        for item in items:
            if item.get('installed_tree_sha256') is None:
                item['installed_tree_sha256'] = rec.tree_hash(rec.read_tree(self.codex / item['skill']))
        self.manifest['ai_platform_known_exceptions'] = items

    def stale(self, name='beta', text='older installed copy'):
        (self.codex / name / 'references/notes.md').write_text(text, encoding='utf-8')

    def cli(self, *extra, manifest=None, as_json=True):
        path = self.root / 'platforms.json'
        path.write_text(json.dumps(manifest or self.manifest), encoding='utf-8')
        argv = ['--manifest', str(path), '--source', str(self.source), '--windows-home', str(self.win),
                '--wsl-home', str(self.wsl), *extra] + (['--json'] if as_json else [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rec.main(argv)
        return code, (json.loads(out.getvalue()) if as_json else out.getvalue())


class GitFixture(Base):
    """The source is a real git repository whose HEAD equals what is installed."""

    def setUp(self):
        super().setUp()
        commit_source(self.source)

    def real(self, **kwargs):
        return self.report(git='real', **kwargs)


# ---------------------------------------------------------------- M1: HEAD is the baseline -----
class HeadBaseline(GitFixture):
    def test_installed_equal_to_head_is_clean(self):
        report = self.real()
        self.assertEqual((report['exit_code'], report['drift_total']), (0, 0))
        self.assertEqual(report['source']['baseline'], 'head')
        self.assertEqual(report['source']['dirty_skills'], [])

    def test_review_scenario_1_unrelated_untracked_file_cannot_hide_a_wrecked_install(self):
        (self.codex / 'alpha/SKILL.md').write_text('totally different', encoding='utf-8')
        (self.codex / 'alpha/evil.sh').write_text('rm -rf', encoding='utf-8')
        self.assertEqual(self.real()['exit_code'], 1)
        (self.source / 'alpha/notes.txt').write_text('unrelated, untracked', encoding='utf-8')
        report = self.real()
        self.assertEqual(report['exit_code'], 1)
        self.assertEqual([d['name'] for d in self.target(report, 'codex-windows')['differs']], ['alpha'])
        self.assertEqual(self.target(report, 'codex-windows')['pending_source_dirty'], [])

    def test_review_scenario_2_installed_stuck_on_an_old_version_stays_drift(self):
        for index in range(3):
            (self.source / 'alpha/references/notes.md').write_text('v%d' % (index + 2), encoding='utf-8')
            commit_source(self.source, 'update %d' % index)
        self.assertEqual(self.real()['exit_code'], 1)
        (self.source / 'alpha/notes.txt').write_text('unrelated, untracked', encoding='utf-8')
        report = self.real()
        self.assertEqual(report['exit_code'], 1)
        self.assertIn('同时有未提交改动', self.target(report, 'codex-windows')['differs'][0]['reason'])

    def test_installed_equal_to_head_with_a_dirty_worktree_is_clean_but_flagged(self):
        (self.source / 'alpha/references/notes.md').write_text('uncommitted edit', encoding='utf-8')
        report = self.real()
        item = self.target(report, 'codex-windows')
        self.assertEqual(report['exit_code'], 0)
        self.assertIn('alpha', item['ok'])
        self.assertEqual([(p['name'], p['kind'], p['also_ok']) for p in item['pending_source_dirty']],
                         [('alpha', 'dirty_source', True)])
        self.assertEqual(item['counts']['pending_source_dirty'], 1)
        self.assertIn('待提交发布', rec.render_text(report))

    def test_strict_counts_pending_publication_in_every_platform(self):
        (self.source / 'alpha/notes.txt').write_text('untracked', encoding='utf-8')
        report = self.real()
        flagged = {t['id'] for t in report['targets'] if t['pending_source_dirty']}
        self.assertEqual(flagged, {'codex-windows', 'claude-wsl-store', 'claude-wsl-links'})
        self.assertEqual(report['exit_code'], 0)
        strict = self.real(strict=True)
        self.assertEqual((strict['drift_total'], strict['exit_code']), (3, 1))
        for platform in ('claude', 'codex'):
            self.assertEqual(self.real(strict=True, platforms=[platform])['exit_code'], 1)
        self.assertEqual(self.real(strict=True, platforms=['codebuddy'])['exit_code'], 0)

    def test_modified_deleted_and_untracked_worktree_changes_do_not_change_the_baseline(self):
        (self.source / 'beta/references/notes.md').write_text('edit', encoding='utf-8')
        (self.source / 'beta/SKILL.md').unlink()
        (self.source / 'beta/extra.md').write_text('new', encoding='utf-8')
        self.assertEqual(self.real()['exit_code'], 0)

    def test_ignored_files_in_the_source_are_not_part_of_the_baseline(self):
        (self.source / '.gitignore').write_text('*.log\n.venv/\n', encoding='utf-8')
        commit_source(self.source)
        (self.source / 'beta/run.log').write_text('noise', encoding='utf-8')
        (self.source / 'beta/.venv').mkdir()
        for index in range(30):
            (self.source / 'beta/.venv' / ('lib%d.py' % index)).write_text('x', encoding='utf-8')
        report = self.real()
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual(self.target(report, 'codex-windows')['pending_source_dirty'], [])

    def test_tracked_cache_files_are_excluded_like_the_publisher_does(self):
        (self.source / 'beta/__pycache__').mkdir()
        (self.source / 'beta/__pycache__/m.pyc').write_bytes(b'x')
        (self.source / 'beta/stale.pyo').write_bytes(b'x')
        subprocess.run(['git', '-C', str(self.source), 'add', '-f', '-A'], check=True, capture_output=True)
        commit_source(self.source)
        self.assertEqual(self.real()['exit_code'], 0)

    def test_awkward_file_names_in_head(self):
        (self.source / 'beta/中文 目录').mkdir()
        (self.source / 'beta/中文 目录/a b.md').write_text('x', encoding='utf-8')
        commit_source(self.source)
        shutil.copytree(self.source / 'beta/中文 目录', self.codex / 'beta/中文 目录')
        self.assertEqual(self.real()['exit_code'], 0)
        (self.codex / 'beta/中文 目录/a b.md').write_text('changed', encoding='utf-8')
        self.assertEqual(self.real()['exit_code'], 1)

    def test_new_skill_not_yet_committed_is_pending_not_missing(self):
        self.manifest['skills']['zeta'] = {'execution_platforms': ['windows'], 'managed_wsl': False}
        write_skill(self.source / 'zeta', 'zeta')
        report = self.real()
        item = self.target(report, 'codex-windows')
        self.assertEqual(item['missing'], [])
        self.assertEqual([(p['name'], p['kind']) for p in item['pending_source_dirty']], [('zeta', 'new_skill_uncommitted')])
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual(self.real(strict=True)['exit_code'], 1)
        shutil.copytree(self.source / 'zeta', self.codex / 'zeta')
        self.assertEqual(self.real()['exit_code'], 0)       # installed early: still nothing to compare against

    def test_a_skill_that_exists_nowhere_is_still_reported(self):
        self.manifest['skills']['zeta'] = {'execution_platforms': ['windows'], 'managed_wsl': False}
        write_skill(self.codex / 'zeta', 'zeta')
        report = self.real()
        self.assertEqual([d['name'] for d in self.target(report, 'codex-windows')['differs']], ['zeta'])
        self.assertEqual(report['exit_code'], 1)

    def test_git_unavailable_falls_back_to_the_worktree_and_says_so(self):
        self.stale('beta')
        with patch.object(rec, 'run_git', side_effect=rec.GitError('no git')):
            report = self.real()
        self.assertEqual(report['source']['baseline'], 'worktree')
        self.assertFalse(report['source']['git_state_known'])
        self.assertEqual(report['exit_code'], 1)
        text = rec.render_text(report)
        self.assertIn('本次基线不是源仓已提交版本', text)
        self.assertIn('工作树', text)

    def test_git_failing_midway_degrades_to_the_worktree_per_skill(self):
        self.stale('beta')
        with patch.object(rec, 'head_digests', side_effect=rec.GitError('boom', 'git_timeout')):
            report = self.real()
        self.assertEqual(report['source']['baseline'], 'worktree')
        self.assertIn('beta', report['source']['baseline_fallbacks'])
        self.assertEqual(report['exit_code'], 1)

    def test_the_worktree_fallback_does_not_pretend_the_source_is_clean(self):
        # without git, a difference is a drift even though the tree might be mid-edit
        (self.source / 'alpha/notes.txt').write_text('x', encoding='utf-8')
        (self.codex / 'alpha/notes.txt').write_text('y', encoding='utf-8')
        report = self.report(git=CLEAN_GIT)
        self.assertEqual(report['exit_code'], 1)
        self.assertEqual(self.target(report, 'codex-windows')['pending_source_dirty'], [])

    def test_head_tree_reads_git_objects_only(self):
        with patch.object(rec.hashlib, 'sha256', wraps=hashlib.sha256):
            tree = rec.head_tree(self.source, 'alpha')
        self.assertEqual(set(tree), {'SKILL.md', 'references/notes.md'})
        self.assertEqual(tree['SKILL.md'], hashlib.sha256((self.source / 'alpha/SKILL.md').read_bytes()).hexdigest())
        self.assertEqual(rec.head_tree(self.source, 'no-such-skill'), {})

    def test_git_state_requires_the_top_of_a_repository_with_a_commit(self):
        sub = self.source / 'alpha'
        self.assertFalse(rec.git_state(sub)['available'])         # inside a repository but not its top
        empty = self.root / 'fresh'
        empty.mkdir()
        subprocess.run(['git', '-C', str(empty), 'init', '-q'], check=True, capture_output=True)
        self.assertFalse(rec.git_state(empty)['available'])       # no commit yet
        self.assertTrue(rec.git_state(self.source)['available'])


# ---------------------------------------------------------------- M2: never takes a lock ------
class NoLocks(GitFixture):
    def test_every_git_call_is_without_optional_locks(self):
        calls = []
        real_run = subprocess.run

        def spy(command, *args, **kwargs):
            calls.append((list(command), kwargs.get('env') or {}))
            return real_run(command, *args, **kwargs)
        (self.source / 'alpha/notes.txt').write_text('x', encoding='utf-8')
        with patch.object(rec.subprocess, 'run', spy):
            self.real()
        verbs = {c[4] for c, _ in calls if len(c) > 4}
        self.assertTrue({'rev-parse', 'status', 'ls-tree', 'cat-file'} <= verbs, verbs)
        for command, env in calls:
            self.assertEqual(command[:2], ['git', '--no-optional-locks'], command)
            self.assertEqual(env.get('GIT_OPTIONAL_LOCKS'), '0', command)

    def test_a_lock_held_by_another_session_is_left_alone_and_does_not_stop_the_run(self):
        lock = self.source / '.git/index.lock'
        lock.write_text('held by another session', encoding='utf-8')
        before = lock.stat()
        report = self.real()
        after = lock.stat()
        self.assertEqual(report['source']['baseline'], 'head')
        self.assertTrue(report['source']['git_state_known'])
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual(lock.read_text(encoding='utf-8'), 'held by another session')
        self.assertEqual((before.st_ino, before.st_mtime_ns, before.st_size), (after.st_ino, after.st_mtime_ns, after.st_size))

    def test_git_internals_are_not_touched_even_when_the_index_is_stale(self):
        (self.source / 'alpha/references/notes.md').touch()      # stat data differs from the index
        os.utime(self.source / 'alpha/SKILL.md', (1, 1))

        def snapshot():
            return {str(p): (p.stat().st_mtime_ns, p.stat().st_size) for p in (self.source / '.git').rglob('*') if p.is_file()}
        before = snapshot()
        self.real()
        self.assertEqual(before, snapshot())
        self.assertFalse((self.source / '.git/index.lock').exists())


# ---------------------------------------------------------------- hash exclusions -------------
class HashExclusions(Base):
    def test_tool_and_publisher_share_the_same_constants(self):
        self.assertIs(rec.HASH_EXCLUDED_DIRS, host_platform.HASH_EXCLUDED_DIRS)
        self.assertIs(publisher.HASH_EXCLUDED_DIRS, host_platform.HASH_EXCLUDED_DIRS)
        self.assertIs(publisher.HASH_EXCLUDED_SUFFIXES, host_platform.HASH_EXCLUDED_SUFFIXES)
        self.assertEqual(set(host_platform.HASH_EXCLUDED_DIRS), {'__pycache__', '.pytest_cache', '.git'})
        self.assertEqual(set(host_platform.HASH_EXCLUDED_SUFFIXES), {'.pyc', '.pyo'})

    def test_tree_keys_match_what_the_publisher_hashes(self):
        directory = self.root / 'probe'
        write_skill(directory, 'probe')
        for relative in ('a/b.py', '__pycache__/x.pyc', 'a/__pycache__/y.pyc', '.pytest_cache/z', '.git/config',
                         'm.pyc', 'm.pyo', 'node_modules/n.js', '.ruff_cache/r', '.mypy_cache/m', 'scripts/.env', '.hidden'):
            (directory / relative).parent.mkdir(parents=True, exist_ok=True)
            (directory / relative).write_text('x', encoding='utf-8')
        self.assertEqual(rec.read_tree(directory), publisher.files(directory))

    def test_extra_directories_in_an_installed_copy_are_differences(self):
        for name in ('node_modules', '.ruff_cache', '.mypy_cache'):
            with self.subTest(name=name):
                (self.codex / 'beta' / name).mkdir()
                (self.codex / 'beta' / name / 'payload.js').write_text('evil', encoding='utf-8')
                report = self.report()
                self.assertEqual([d['name'] for d in self.target(report, 'codex-windows')['differs']], ['beta'])
                self.assertEqual(report['exit_code'], 1)
                shutil.rmtree(self.codex / 'beta' / name)
        self.assertEqual(self.report()['exit_code'], 0)

    def test_source_side_directories_the_publisher_would_ship_are_compared(self):
        (self.source / 'beta/node_modules').mkdir()
        (self.source / 'beta/node_modules/a.js').write_text('x', encoding='utf-8')
        self.commit()
        self.assertEqual(self.report()['exit_code'], 1)

    def test_publisher_excluded_names_never_cause_a_difference(self):
        for relative in ('__pycache__/m.pyc', 'a/.pytest_cache/q', '.git/HEAD', 'x.pyc', 'x.pyo'):
            (self.codex / 'beta' / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.codex / 'beta' / relative).write_text('x', encoding='utf-8')
        self.assertEqual(self.report()['exit_code'], 0)

    def test_readme_documents_the_exclusions(self):
        readme = (Path(rec.__file__).resolve().parents[1] / 'README.md').read_text(encoding='utf-8')
        for name in sorted(host_platform.HASH_EXCLUDED_DIRS | host_platform.HASH_EXCLUDED_SUFFIXES):
            self.assertIn(name, readme)
        self.assertIn('node_modules', readme)    # explicitly: not excluded


# ---------------------------------------------------------------- premise, coverage, order ----
class PremiseAndCoverage(Base):
    def config(self):
        return self.win / '.config/opencode/opencode.jsonc'

    def test_unverified_premise_without_drift_is_exit_2_and_loud(self):
        self.config().write_text('{ garbage', encoding='utf-8')
        code, data = self.cli()
        self.assertEqual((code, data['exit_code'], data['drift_total']), (2, 2, 0))
        self.assertEqual(data['unverified'], ['opencode_premise:config_missing_or_unparseable'])
        code, text = self.cli(as_json=False)
        self.assertEqual(code, 2)
        self.assertIn('无法核实，退出码 2', text)
        self.assertNotIn('没有真实漂移', text)
        self.config().unlink()
        self.assertEqual(self.cli()[0], 2)

    def test_unverified_premise_with_real_drift_is_still_exit_1(self):
        self.config().write_text('{ garbage', encoding='utf-8')
        shutil.rmtree(self.codex / 'beta')
        code, data = self.cli()
        self.assertEqual((code, data['unverified']), (1, ['opencode_premise:config_missing_or_unparseable']))

    def test_unverified_does_not_apply_when_opencode_is_not_checked(self):
        self.config().write_text('{ garbage', encoding='utf-8')
        self.assertEqual(self.cli('--ai-platform', 'claude')[0], 0)

    def test_unverified_does_not_apply_when_opencode_expects_nothing(self):
        self.config().write_text('{ garbage', encoding='utf-8')
        for name in self.manifest['skills']:
            self.manifest['skills'][name]['ai_platforms'] = ['claude'] if name in ('alpha', 'gamma') else []
        for name in ('beta', 'delta'):
            shutil.rmtree(self.codex / name)
        shutil.rmtree(self.codex / 'alpha')
        code, data = self.cli()
        self.assertEqual(data['unverified'], [])

    def test_a_broken_premise_is_exit_1_not_2(self):
        self.config().write_text('{"skills": {"paths": ["C:/elsewhere"]}}', encoding='utf-8')
        self.assertEqual(self.cli()[0], 1)

    def test_conclusion_text_matches_the_exit_code_in_all_three_cases(self):
        code, text = self.cli(as_json=False)
        self.assertEqual(code, 0)
        self.assertIn('没有真实漂移，退出码 0', text)
        shutil.rmtree(self.codex / 'beta')
        code, text = self.cli(as_json=False)
        data = self.cli()[1]
        self.assertEqual(code, 1)
        self.assertIn('发现 %d 项真实漂移，退出码 1' % data['drift_total'], text)
        self.assertNotIn('没有真实漂移', text)
        shutil.copytree(self.source / 'beta', self.codex / 'beta')
        self.config().write_text('{ garbage', encoding='utf-8')
        code, text = self.cli(as_json=False)
        self.assertEqual(code, 2)
        self.assertIn('退出码 2', text)
        self.assertNotIn('没有真实漂移', text)

    def test_complete_coverage_by_default(self):
        code, data = self.cli()
        self.assertEqual((data['coverage'], data['partial_reasons']), ('complete', []))
        self.assertIn('覆盖范围：完整', self.cli(as_json=False)[1])

    def test_each_partial_mode_is_marked_in_json_and_on_the_first_screen(self):
        cases = [(('--no-content',), 'no_content'), (('--ai-platform', 'codex'), 'ai_platform_filter:codex')]
        for extra, reason in cases:
            with self.subTest(extra=extra):
                code, data = self.cli(*extra)
                self.assertEqual((code, data['coverage'], data['partial_reasons']), (0, 'partial', [reason]))
                text = self.cli(*extra, as_json=False)[1]
                self.assertIn('部分核对', '\n'.join(text.splitlines()[:5]))
                self.assertIn('0 不代表全部没问题', text)

    def test_windows_host_run_is_partial_because_wsl_directories_are_skipped(self):
        report = self.report(host='windows', wsl=None)
        self.assertEqual(report['coverage'], 'partial')
        self.assertEqual(report['partial_reasons'],
                         ['skipped_targets:claude-wsl-links,claude-wsl-store,codex-wsl'])
        self.assertEqual(report['exit_code'], 0)
        self.assertIn('部分核对', rec.render_text(report))

    def test_filter_still_lists_every_deferral_and_says_it_was_filtered(self):
        self.stale('beta')
        self.defer()
        report = self.report(platforms=['claude'])
        self.assertEqual([(d['name'], d['state']) for d in report['deferred']], [('beta', 'filtered_out')])
        text = rec.render_text(report)
        self.assertIn('已按平台过滤显示', text)
        self.assertIn('主人决定：先不发布', text)
        self.assertNotIn('- 无', text)
        self.assertEqual(report['exit_code'], 0)


class ManagedOrder(Base):
    def test_unknown_names_in_managed_wsl_order_are_a_declaration_failure(self):
        self.manifest['managed_wsl_order'] = ['alpha', 'zeta']
        code, data = self.cli()
        self.assertEqual(code, 2)
        self.assertIn('managed_wsl_order_unknown_skill', data['error'])
        self.manifest['managed_wsl_order'] = ['alpha', 7]
        self.assertEqual(self.cli()[0], 2)

    def test_the_real_manifest_passes(self):
        rec.load_manifest(Path(rec.__file__).resolve().parents[1] / 'platforms.json')


# ---------------------------------------------------------------- pinned deferrals ------------
class PinnedDeferral(GitFixture):
    def stale_and_pin(self):
        self.stale('beta')
        self.defer()

    def test_installed_equal_to_the_pin_keeps_the_deferral_active(self):
        self.stale_and_pin()
        report = self.real()
        entry = report['deferred'][0]
        self.assertEqual((entry['state'], report['exit_code']), ('active', 0))
        self.assertEqual(entry['current_tree_sha256'], entry['pinned_tree_sha256'])
        self.assertNotEqual(entry['head_tree_sha256'], entry['current_tree_sha256'])
        # the JSON carries the full hash of the committed source tree (not just "something different")
        self.assertEqual(entry['head_tree_sha256'], rec.tree_hash(rec.read_tree(self.source / 'beta')))
        self.assertRegex(entry['head_tree_sha256'], r'^[0-9a-f]{64}$')

    def test_installed_changed_after_the_registration_is_real_drift(self):
        self.stale_and_pin()
        self.stale('beta', 'changed again after the registration')
        report = self.real()
        item = self.target(report, 'codex-windows')
        self.assertEqual(report['deferred'][0]['state'], 'changed_since_pin')
        self.assertEqual([d['name'] for d in item['differs']], ['beta'])
        self.assertIn('延期登记之后已装目录又变了', item['differs'][0]['reason'])
        self.assertEqual(report['exit_code'], 1)
        self.assertIn('延期登记之后已装目录又变了', rec.render_text(report))

    def test_extra_file_added_after_the_registration_is_caught(self):
        self.stale_and_pin()
        (self.codex / 'beta/evil.sh').write_text('rm -rf', encoding='utf-8')
        self.assertEqual(self.real()['exit_code'], 1)

    def test_installed_equal_to_head_expires_the_registration_whatever_the_pin_says(self):
        self.stale_and_pin()
        self.manifest['ai_platform_known_exceptions'][0]['installed_tree_sha256'] = 'b' * 64
        (self.codex / 'beta/references/notes.md').write_text('v1', encoding='utf-8')   # == HEAD
        report = self.real()
        self.assertEqual((report['deferred'][0]['state'], report['exit_code']), ('expired', 0))
        self.assertEqual(report['deferred_expired'], ['codex-windows/beta'])

    def test_a_wrong_pin_is_drift_even_though_the_install_is_merely_stale(self):
        self.stale('beta')
        self.defer(deferral(installed_tree_sha256='c' * 64))
        report = self.real()
        self.assertEqual((report['deferred'][0]['state'], report['exit_code']), ('changed_since_pin', 1))

    def test_missing_or_malformed_pin_stops_the_run(self):
        self.stale_and_pin()
        for pin in (None, 'short', 'G' * 64):
            item = dict(self.manifest['ai_platform_known_exceptions'][0])
            if pin is None:
                item.pop('installed_tree_sha256')
            else:
                item['installed_tree_sha256'] = pin
            code, data = self.cli(manifest={**self.manifest, 'ai_platform_known_exceptions': [item]})
            self.assertEqual(code, 2, pin)
            self.assertIn('installed_tree_sha256_required', data['error'])

    def test_hashes_are_printed_short_in_text_and_full_in_json(self):
        self.stale_and_pin()
        code, data = self.cli()
        full = data['deferred'][0]['current_tree_sha256']
        self.assertEqual(len(full), 64)
        self.assertEqual(data['targets'][[t['id'] for t in data['targets']].index('codex-windows')]['tree_sha256']['beta'], full)
        for target in data['targets']:
            for name, value in target['tree_sha256'].items():
                self.assertRegex(value, '^[0-9a-f]{64}$')
        text = self.cli(as_json=False)[1]
        self.assertIn(full[:16], text)
        self.assertNotIn(full[:17], text)

    def test_the_hash_definition_is_the_documented_one(self):
        directory = self.codex / 'beta'
        lines = []
        for path in sorted(p for p in directory.rglob('*') if p.is_file()):
            lines.append('%s\t%s' % (path.relative_to(directory).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()))
        expected = hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()
        self.assertEqual(rec.tree_hash(rec.read_tree(directory)), expected)

    def test_differences_show_the_installed_hash(self):
        self.stale('gamma' if False else 'beta')
        report = self.real()
        self.assertEqual(self.target(report, 'codex-windows')['differs'][0]['installed_tree_sha256'],
                         rec.tree_hash(rec.read_tree(self.codex / 'beta')))


# ---------------------------------------------------------------- robustness ------------------
class Robustness(Base):
    def test_unreadable_files_on_both_sides_are_not_equal(self):
        (self.source / 'alpha/secret.txt').write_text('one', encoding='utf-8')
        (self.codex / 'alpha/secret.txt').write_text('two', encoding='utf-8')
        real_read = Path.read_bytes

        def read_bytes(path):
            if path.name == 'secret.txt':
                raise PermissionError(13, 'denied')
            return real_read(path)
        with patch.object(Path, 'read_bytes', read_bytes):
            report = self.report(git=CLEAN_GIT)         # only the working-tree fallback reads the source side from disk
        detail = self.target(report, 'codex-windows')['differs'][0]
        self.assertEqual((detail['name'], detail['unreadable_installed'], detail['unreadable_source']),
                         ('alpha', ['secret.txt'], ['secret.txt']))
        self.assertEqual(report['exit_code'], 1)
        self.assertIn('已装侧 1 个，源侧 1 个', rec.render_text(report))

    def test_an_unreadable_file_on_the_installed_side_only(self):
        (self.codex / 'alpha/secret.txt').write_text('two', encoding='utf-8')
        real_read = Path.read_bytes

        def read_bytes(path):
            if path.name == 'secret.txt':
                raise PermissionError(13, 'denied')
            return real_read(path)
        with patch.object(Path, 'read_bytes', read_bytes):
            report = self.report()
        detail = self.target(report, 'codex-windows')['differs'][0]
        self.assertEqual((detail['unreadable_installed'], detail['unreadable_source']), (['secret.txt'], []))
        self.assertEqual(report['exit_code'], 1)

    def test_incomplete_trees_have_no_hash_and_never_match_a_pin(self):
        incomplete = {'a': 'UNREADABLE'}
        self.assertIsNone(rec.tree_hash(incomplete))
        self.assertFalse(rec.trees_equal(incomplete, incomplete))
        self.assertFalse(rec.trees_equal({'!incomplete:x:y': 'INCOMPLETE'}, {'!incomplete:x:y': 'INCOMPLETE'}))
        self.assertTrue(rec.trees_equal({'a': 'x'}, {'a': 'x'}))
        self.assertFalse(rec.trees_equal(None, {'a': 'x'}))

    def test_symlink_loops_neither_hang_nor_pass(self):
        for name in ('loop1', 'loop2'):
            (self.codex / 'alpha' / name).symlink_to('.', target_is_directory=True)
        (self.codex / 'alpha/selfie').symlink_to('selfie')       # points at itself
        started = time.monotonic()
        report = self.report()
        self.assertLess(time.monotonic() - started, 10)
        detail = self.target(report, 'codex-windows')['differs'][0]
        self.assertTrue(any('symlink_cycle' in key for key in detail['incomplete_installed']))
        self.assertTrue(any('selfie' in key for key in detail['incomplete_installed']))
        self.assertEqual(report['exit_code'], 1)

    def test_a_ladder_of_shared_directories_hits_the_file_limit_instead_of_exploding(self):
        base = self.root / 'ladder'
        previous = None
        for level in range(14, -1, -1):
            directory = base / ('d%d' % level)
            directory.mkdir(parents=True)
            (directory / 'f.txt').write_text('x', encoding='utf-8')
            if previous is not None:
                for index in range(3):
                    (directory / ('l%d' % index)).symlink_to(previous, target_is_directory=True)
            previous = directory
        (self.codex / 'alpha/ladder').symlink_to(base / 'd0', target_is_directory=True)
        started = time.monotonic()
        with patch.object(rec, 'MAX_TREE_FILES', 300):
            report = self.report()
        self.assertLess(time.monotonic() - started, 10)
        detail = self.target(report, 'codex-windows')['differs'][0]
        self.assertTrue(any('file_limit' in key for key in detail['incomplete_installed']))
        self.assertEqual(report['exit_code'], 1)

    def test_excessive_depth_is_not_fully_readable(self):
        deep = self.codex / 'alpha/deep'
        for _ in range(rec.MAX_TREE_DEPTH + 3):
            deep = deep / 'd'
        deep.mkdir(parents=True)
        detail = self.target(self.report(), 'codex-windows')['differs'][0]
        self.assertTrue(any('depth_limit' in key for key in detail['incomplete_installed']))

    def test_a_fifo_is_flagged_without_blocking(self):
        os.mkfifo(self.codex / 'alpha/pipe')
        started = time.monotonic()
        detail = self.target(self.report(), 'codex-windows')['differs'][0]
        self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(any('special_file' in key for key in detail['incomplete_installed']))

    def run_script(self, *extra, manifest=None):
        path = self.root / 'platforms.json'
        path.write_text(json.dumps(manifest or self.manifest), encoding='utf-8')
        return subprocess.run([sys.executable, '-B', str(SCRIPT), '--manifest', str(path), '--source', str(self.source),
                               '--windows-home', str(self.win), '--wsl-home', str(self.wsl), *extra],
                              capture_output=True, timeout=120, env={**os.environ, 'PYTHONIOENCODING': 'ascii'})

    def test_file_names_that_are_not_valid_utf8_do_not_crash_the_output(self):
        bad = os.fsencode(self.codex) + b'/alpha/bad\xff\xfe.md'
        with open(bad, 'wb') as handle:
            handle.write(b'x')
        for extra in ((), ('--json',)):
            done = self.run_script(*extra)
            self.assertEqual(done.returncode, 1, done.stderr.decode('utf-8', 'replace'))
            self.assertEqual(done.stderr, b'')
            text = done.stdout.decode('utf-8')                    # valid UTF-8 whatever the file name was
            self.assertIn('\\udcff', text)
            if extra:
                self.assertEqual(json.loads(text)['exit_code'], 1)

    def test_an_unexpected_internal_error_is_exit_2_and_json_stays_valid(self):
        for as_json in (True, False):
            with patch.object(rec, 'build_report', side_effect=RuntimeError('boom')):
                code, data = self.cli(as_json=as_json)
            self.assertEqual(code, 2)
            if as_json:
                self.assertEqual((data['exit_code'], data['error'].startswith('internal_error:RuntimeError')), (2, True))
            else:
                self.assertIn('程序内部出错', data)
                self.assertIn('不是漂移结论', data)

    def test_a_real_unexpected_error_in_a_subprocess_is_exit_2(self):
        # a platforms.json whose skill entries are not objects makes ai_platforms_for fail inside load_manifest
        done = self.run_script('--json', manifest={'skills': {'a': 5}, 'managed_wsl_order': []})
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stdout.decode('utf-8'))['exit_code'], 2)
        self.assertNotIn(b'Traceback', done.stderr)


# ---------------------------------------------------------------- gaps found by the review ----
class ReviewGaps(Base):
    def test_hidden_file_content_differences_are_caught(self):
        (self.source / 'beta/.hidden').write_text('one', encoding='utf-8')
        (self.codex / 'beta/.hidden').write_text('one', encoding='utf-8')
        self.commit()
        self.assertEqual(self.report()['exit_code'], 0)
        (self.codex / 'beta/.hidden').write_text('two', encoding='utf-8')
        self.assertEqual(self.report()['exit_code'], 1)
        (self.codex / 'beta/.hidden').write_text('one', encoding='utf-8')
        (self.codex / 'beta/references/.env').write_text('SECRET=1', encoding='utf-8')
        self.assertEqual(self.report()['exit_code'], 1)

    def test_files_in_scripts_are_part_of_the_comparison(self):
        for base in (self.source, self.codex):
            (base / 'beta/scripts').mkdir()
            (base / 'beta/scripts/run.py').write_text('print(1)', encoding='utf-8')
        self.commit()
        self.assertEqual(self.report()['exit_code'], 0)
        (self.codex / 'beta/scripts/run.py').write_text('print(2)', encoding='utf-8')
        report = self.report()
        self.assertEqual(self.target(report, 'codex-windows')['differs'][0]['changed'], ['scripts/run.py'])
        self.assertEqual(report['exit_code'], 1)

    def test_an_unreadable_extra_file_is_not_skipped(self):
        (self.codex / 'alpha/locked.bin').write_text('x', encoding='utf-8')
        real_read = Path.read_bytes

        def read_bytes(path):
            if path.name == 'locked.bin':
                raise PermissionError(13, 'denied')
            return real_read(path)
        with patch.object(Path, 'read_bytes', read_bytes):
            report = self.report()
        self.assertEqual(report['exit_code'], 1)
        self.assertEqual(self.target(report, 'codex-windows')['differs'][0]['unreadable_installed'], ['locked.bin'])

    def test_nested_symlinks_are_followed_when_hashing(self):
        outside = self.root / 'shared'
        outside.mkdir()
        (outside / 'data.txt').write_text('A', encoding='utf-8')
        (self.source / 'beta/linked').mkdir()
        (self.source / 'beta/linked/data.txt').write_text('A', encoding='utf-8')
        (self.codex / 'beta/linked').symlink_to(outside, target_is_directory=True)
        self.commit()
        self.assertEqual(self.report()['exit_code'], 0)            # same content seen through the link
        (outside / 'data.txt').write_text('B', encoding='utf-8')
        report = self.report()
        self.assertEqual(self.target(report, 'codex-windows')['differs'][0]['changed'], ['linked/data.txt'])

    def test_several_windows_user_candidates_are_not_guessed(self):
        users = self.root / 'Users'
        for name in ('alice', 'bob'):
            (users / name / '.codex').mkdir(parents=True)
        (users / 'Public').mkdir()
        with patch.object(rec, 'USERS_ROOT', users), patch.dict(os.environ, {}, clear=False):
            os.environ.pop('WINDOWS_HOME', None)
            self.assertIsNone(rec.locate_windows_home(None, 'wsl'))
            shutil.rmtree(users / 'bob')
            self.assertEqual(rec.locate_windows_home(None, 'wsl'), users / 'alice')
            shutil.rmtree(users / 'alice')
            self.assertIsNone(rec.locate_windows_home(None, 'wsl'))
        with patch.object(rec, 'USERS_ROOT', self.root / 'no-users-dir'):
            os.environ.pop('WINDOWS_HOME', None)
            self.assertIsNone(rec.locate_windows_home(None, 'wsl'))

    def test_expired_deferrals_are_not_counted_in_the_overview_column(self):
        self.defer()                                 # beta is identical to the source: expired
        report = self.report()
        counts = self.target(report, 'codex-windows')['counts']
        self.assertEqual((counts['deferred'], counts['deferred_expired']), (0, 1))
        row = [line for line in rec.render_text(report).splitlines() if line.startswith('| codex | codex-windows')][0]
        self.assertEqual(row.split('|')[9].strip(), '0')           # the "延期发布" column

    def test_an_unused_known_exception_is_noted_and_a_used_one_is_not(self):
        self.manifest['ai_platform_known_exceptions'] = [
            {'target': 'codex-windows', 'skill': 'gamma', 'kind': 'extra', 'reason': 'kept'}]
        notes = self.target(self.report(), 'codex-windows')['notes']
        self.assertIn('已知例外未触发（可清理）：gamma/extra', notes)
        shutil.copytree(self.source / 'gamma', self.codex / 'gamma')
        notes = self.target(self.report(), 'codex-windows')['notes']
        self.assertFalse([n for n in notes if '已知例外未触发' in n])

    def test_strict_applies_to_every_platform(self):
        commit_source(self.source)
        (self.source / 'alpha/notes.txt').write_text('x', encoding='utf-8')
        report = self.report(git='real', strict=True)
        self.assertEqual(report['drift_total'], 3)

    def test_a_plain_known_exception_never_swallows_a_missing_source_directory(self):
        self.manifest['skills']['zeta'] = {'execution_platforms': ['windows'], 'managed_wsl': False}   # never committed anywhere
        write_skill(self.codex / 'zeta', 'zeta')
        self.manifest['ai_platform_known_exceptions'] = [
            {'target': 'codex-windows', 'skill': 'zeta', 'kind': 'differs', 'reason': 'x'}]
        report = self.report()
        item = self.target(report, 'codex-windows')
        self.assertEqual([d['name'] for d in item['differs']], ['zeta'])
        self.assertIn('源仓里没有该目录', item['differs'][0]['reason'])
        self.assertEqual(report['exit_code'], 1)

    def test_a_declared_skill_without_the_provenance_marker_is_still_an_extra_install(self):
        write_skill(self.codex / 'gamma', 'gamma', marker=False)
        extra = self.target(self.report(), 'codex-windows')['extra']
        self.assertEqual([(e['name'], e['kind']) for e in extra], [('gamma', 'declared_but_not_for_this_platform')])

    def test_expectations_and_deferral_never_use_the_parent_scripts_directory_name(self):
        # sanity: the tool resolves its own sibling module, not whatever is on the working directory
        self.assertEqual(Path(rec.__file__).resolve().parent.name, 'scripts')


if __name__ == '__main__':
    unittest.main()
