"""Reconciliation tool against fake install directories built in /tmp (never touches real ones)."""
from pathlib import Path
import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reconcile_ai_platforms as rec

# git unavailable: the tool reads the working tree and says so (only the tests of that fallback use this)
CLEAN_GIT = {'commit': None, 'dirty': None, 'available': False, 'reason': 'git_not_found'}
FRONT = '---\nname: %s\ndescription: demo\nmetadata:\n  x-custom-skill: true\n  x-source-repo: dmdmwshr/custom-skills\n---\n\n# %s\n'

MANIFEST = {
    'schema_version': 2,
    'managed_wsl_order': ['alpha', 'gamma', 'delta'],
    'skills': {
        'alpha': {'execution_platforms': ['windows', 'wsl'], 'managed_wsl': True},
        'beta': {'execution_platforms': ['windows'], 'managed_wsl': False},
        'gamma': {'execution_platforms': ['wsl'], 'managed_wsl': True},
        'delta': {'execution_platforms': ['windows', 'wsl'], 'managed_wsl': True, 'ai_platforms': ['codex']},
    },
}
# derived: alpha codex+claude+opencode, beta codex+opencode, gamma claude, delta codex only (store still has it)


def commit_source(source: Path, message: str = 'commit') -> None:
    """Make `source` a git repository (once) and commit everything currently in it."""
    env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}
    if not (source / '.git').exists():
        subprocess.run(['git', '-C', str(source), 'init', '-q', '-b', 'main'], check=True, capture_output=True, env=env)
    for args in (['add', '-A'], ['-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '--allow-empty', '-m', message]):
        subprocess.run(['git', '-C', str(source), *args], check=True, capture_output=True, env=env)


def write_skill(directory: Path, name: str, marker: bool = True, note: str = 'v1'):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'SKILL.md').write_text((FRONT % (name, name)) if marker else '---\nname: %s\n---\n' % name, encoding='utf-8')
    (directory / 'references').mkdir(exist_ok=True)
    (directory / 'references/notes.md').write_text(note, encoding='utf-8')


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='reconcile-test.')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.wsl = self.root / 'wsl-home'
        self.win = self.root / 'win-home'
        self.manifest = copy.deepcopy(MANIFEST)
        for name in MANIFEST['skills']:
            write_skill(self.source / name, name)
        store = self.wsl / '.local/share/claude-skill-store'
        links = self.wsl / '.claude/skills'
        codex = self.win / '.codex/skills'
        for path in (store, links, codex, self.win / '.codebuddy/skills', self.win / '.config/opencode/skills',
                     self.win / '.claude/skills'):
            path.mkdir(parents=True)
        for name in ('alpha', 'gamma', 'delta'):
            shutil.copytree(self.source / name, store / name)
        for name in ('alpha', 'gamma'):
            (links / name).symlink_to(store / name, target_is_directory=True)
        for name in ('alpha', 'beta', 'delta'):
            shutil.copytree(self.source / name, codex / name)
        (self.win / '.config/opencode/opencode.jsonc').write_text(
            '{\n  // borrowed directory\n  "skills": {"paths": ["%s"],},\n  "url": "http://x//y"\n}\n'
            % (str(codex).replace('\\', '/')), encoding='utf-8')
        self.store, self.links, self.codex = store, links, codex
        commit_source(self.source)            # the source is a real repository whose HEAD is what is installed

    def commit(self, message='edit'):
        commit_source(self.source, message)

    def report(self, host='wsl', git='real', platforms=None, strict=False, wsl='default', win='default'):
        roots = {'wsl': self.wsl if wsl == 'default' else wsl, 'win': self.win if win == 'default' else win}
        git = None if git == 'real' else git   # 'real': let the tool ask git about self.source
        return rec.build_report(self.manifest, self.source, host, roots, platforms, strict, git)

    def target(self, report, name):
        return next(t for t in report['targets'] if t['id'] == name)

    def snapshot(self):
        state = {}
        for base, dirs, names in os.walk(self.root, followlinks=False):
            for n in dirs + names:
                p = Path(base) / n
                state[str(p)] = (os.readlink(p) if p.is_symlink() else
                                 (p.stat().st_mtime_ns, p.stat().st_size) if p.is_file() else 'dir')
        return state


class ConsistentCase(Fixture):
    def test_clean_state_has_no_drift(self):
        report = self.report()
        self.assertEqual(report['drift_total'], 0)
        self.assertEqual(report['exit_code'], 0)
        counts = {t['id']: t['counts'] for t in report['targets']}
        self.assertEqual(counts['claude-wsl-links']['ok'], 2)       # alpha, gamma
        self.assertEqual(counts['claude-wsl-store']['ok'], 3)       # publisher scope: alpha, gamma, delta
        self.assertEqual(counts['codex-windows']['ok'], 3)          # alpha, beta, delta
        self.assertEqual(counts['opencode-borrowed']['ok'], 2)      # alpha, beta (delta is codex only)
        self.assertEqual(counts['codebuddy-windows']['expected'], 0)
        self.assertEqual(report['declared']['claude'], ['alpha', 'gamma'])

    def test_store_holds_the_excluded_skill_without_complaint(self):
        # delta is claude=false but managed: the store must hold it, ~/.claude/skills must not need it
        self.assertEqual(self.report()['drift_total'], 0)
        (self.links / 'delta').symlink_to(self.store / 'delta', target_is_directory=True)
        extra = self.target(self.report(), 'claude-wsl-links')['extra']
        self.assertEqual([(e['name'], e['kind']) for e in extra], [('delta', 'declared_but_not_for_this_platform')])

    def test_run_is_read_only(self):
        before = self.snapshot()
        self.report()
        rec.render_text(self.report())
        self.assertEqual(before, self.snapshot())

    def test_text_report_renders_every_section(self):
        text = rec.render_text(self.report())
        for fragment in ('## 总览', '## claude', '## codex', '## opencode', '## codebuddy', '没有真实漂移'):
            self.assertIn(fragment, text)


class MissingExtraDiffer(Fixture):
    def test_missing_install(self):
        shutil.rmtree(self.codex / 'beta')
        report = self.report()
        self.assertEqual([m['name'] for m in self.target(report, 'codex-windows')['missing']], ['beta'])
        self.assertEqual([m['name'] for m in self.target(report, 'opencode-borrowed')['missing']], ['beta'])
        self.assertEqual(report['exit_code'], 1)

    def test_missing_link_in_claude_directory(self):
        (self.links / 'gamma').unlink()
        self.assertEqual([m['name'] for m in self.target(self.report(), 'claude-wsl-links')['missing']], ['gamma'])

    def test_declared_skill_installed_where_not_declared(self):
        shutil.copytree(self.source / 'gamma', self.codex / 'gamma')
        report = self.report()
        extra = self.target(report, 'codex-windows')['extra']
        self.assertEqual([(e['name'], e['kind']) for e in extra], [('gamma', 'declared_but_not_for_this_platform')])
        self.assertEqual(report['exit_code'], 1)

    def test_custom_skill_missing_from_manifest_counts_third_party_does_not(self):
        write_skill(self.codex / 'zeta', 'zeta', marker=True)
        write_skill(self.codex / 'vendor-tool', 'vendor-tool', marker=False)
        report = self.report()
        item = self.target(report, 'codex-windows')
        self.assertEqual([(e['name'], e['kind']) for e in item['extra']], [('zeta', 'custom_not_in_manifest')])
        self.assertEqual([n['name'] for n in item['non_custom']], ['vendor-tool'])
        shutil.rmtree(self.codex / 'zeta')
        again = self.report()
        self.assertEqual(again['exit_code'], 0)
        self.assertEqual([n['name'] for n in self.target(again, 'codex-windows')['non_custom']], ['vendor-tool'])

    def test_content_difference_reports_the_files(self):
        (self.codex / 'alpha/references/notes.md').write_text('changed', encoding='utf-8')
        (self.codex / 'alpha/stale.txt').write_text('old', encoding='utf-8')
        (self.codex / 'alpha/references/notes.md').touch()
        (self.source / 'alpha/new.md').write_text('new', encoding='utf-8')
        self.commit()
        report = self.report()
        item = self.target(report, 'codex-windows')['differs'][0]
        self.assertEqual(item['name'], 'alpha')
        self.assertEqual(item['changed'], ['references/notes.md'])
        self.assertEqual(item['only_installed'], ['stale.txt'])
        self.assertEqual(item['only_source'], ['new.md'])
        self.assertEqual(report['exit_code'], 1)

    def test_difference_in_skill_md_alone_is_caught(self):
        (self.codex / 'beta/SKILL.md').write_text(FRONT % ('beta', 'beta') + 'extra', encoding='utf-8')
        self.assertEqual([d['name'] for d in self.target(self.report(), 'codex-windows')['differs']], ['beta'])

    def test_cache_files_do_not_cause_a_difference(self):
        (self.codex / 'alpha/__pycache__').mkdir()
        (self.codex / 'alpha/__pycache__/m.pyc').write_bytes(b'x')
        (self.codex / 'alpha/helper.pyc').write_bytes(b'x')
        self.assertEqual(self.report()['drift_total'], 0)

    def test_installed_directory_without_skill_md(self):
        (self.codex / 'beta/SKILL.md').unlink()
        item = self.target(self.report(), 'codex-windows')
        self.assertEqual([d['name'] for d in item['differs']], ['beta'])
        self.assertIn('SKILL.md', item['differs'][0]['reason'])

    def test_source_directory_missing_is_reported_not_crashed(self):
        shutil.rmtree(self.source / 'beta')
        self.commit('beta removed')
        item = self.target(self.report(), 'codex-windows')
        self.assertEqual([d['name'] for d in item['differs']], ['beta'])
        self.assertIn('已被移出跟踪', item['differs'][0]['reason'])

    def test_marker_must_sit_under_metadata(self):
        directory = self.codex / 'zeta'
        directory.mkdir()
        (directory / 'SKILL.md').write_text('---\nname: zeta\nx-custom-skill: true\n---\n', encoding='utf-8')
        self.assertFalse(rec.is_custom_skill(directory))
        (directory / 'SKILL.md').write_text('---\nname: zeta\nmetadata:\n  x-custom-skill: false\n---\n', encoding='utf-8')
        self.assertFalse(rec.is_custom_skill(directory))
        (directory / 'SKILL.md').write_text('---\nname: zeta\nmetadata:\n  x-custom-skill: "true"\n---\n', encoding='utf-8')
        self.assertTrue(rec.is_custom_skill(directory))
        (directory / 'SKILL.md').write_text('no frontmatter\nmetadata:\n  x-custom-skill: true\n', encoding='utf-8')
        self.assertFalse(rec.is_custom_skill(directory))
        (directory / 'SKILL.md').write_text('---\nname: zeta\n---\nmetadata:\n  x-custom-skill: true\n', encoding='utf-8')
        self.assertFalse(rec.is_custom_skill(directory))


class DanglingAndMissingDirectories(Fixture):
    def test_dangling_link_on_a_declared_skill_is_drift(self):
        (self.links / 'gamma').unlink()
        (self.links / 'gamma').symlink_to(self.root / 'nowhere', target_is_directory=True)
        report = self.report()
        item = self.target(report, 'claude-wsl-links')
        self.assertEqual([(d['name'], d['declared'], d['expected_here']) for d in item['dangling']], [('gamma', True, True)])
        self.assertEqual(item['missing'], [])  # reported once, as dangling
        self.assertEqual(report['exit_code'], 1)

    def test_dangling_link_on_an_undeclared_name_is_listed_not_drift(self):
        (self.links / 'ego-browser').symlink_to(self.root / 'unmounted-c-drive/ego', target_is_directory=True)
        report = self.report()
        item = self.target(report, 'claude-wsl-links')
        self.assertEqual([(d['name'], d['declared']) for d in item['dangling']], [('ego-browser', False)])
        self.assertEqual(report['exit_code'], 0)
        self.assertIn('悬空链接：ego-browser', rec.render_text(report))

    def test_link_into_an_unmounted_drive_is_dangling_in_the_other_directions_too(self):
        (self.win / '.codebuddy/skills/firecrawl').symlink_to(self.root / 'gone', target_is_directory=True)
        self.assertEqual(self.target(self.report(), 'codebuddy-windows')['counts']['dangling'], 1)

    def test_link_the_os_refuses_to_resolve_does_not_crash_the_run(self):
        # Windows reports error 448 for some Linux-style link targets; simulate it for one entry.
        (self.links / 'ego-browser').symlink_to(self.root / 'x', target_is_directory=True)
        (self.links / 'gamma').unlink()
        (self.links / 'gamma').symlink_to(self.store / 'gamma', target_is_directory=True)
        real_exists = Path.exists

        def exists(path, *args, **kwargs):
            if path.name in {'ego-browser', 'gamma'} and path.parent == self.links:
                raise OSError(448, 'untrusted mount point')
            return real_exists(path, *args, **kwargs)
        from unittest.mock import patch
        with patch.object(Path, 'exists', exists):
            report = self.report()
        item = self.target(report, 'claude-wsl-links')
        by_name = {d['name']: d for d in item['dangling']}
        self.assertEqual(set(by_name), {'ego-browser', 'gamma'})
        self.assertIn('untrusted mount point', by_name['ego-browser']['error'])
        self.assertEqual(report['exit_code'], 1)          # gamma is a declared skill
        self.assertIn('系统拒绝解析', rec.render_text(report))

    def test_unreadable_directory_entry_is_reported(self):
        from unittest.mock import patch
        real_is_dir = Path.is_dir

        def is_dir(path, *args, **kwargs):
            if path.name == 'beta' and path.parent == self.codex:
                raise OSError(5, 'io error')
            return real_is_dir(path, *args, **kwargs)
        with patch.object(Path, 'is_dir', is_dir):
            report = self.report()
        item = self.target(report, 'codex-windows')
        self.assertEqual([(u['name'], u['declared']) for u in item['unreadable']], [('beta', True)])
        self.assertEqual(item['missing'], [])  # reported once, as unreadable
        self.assertEqual(report['exit_code'], 1)

    def test_unreadable_target_directory_is_drift_when_skills_are_expected(self):
        from unittest.mock import patch
        real_iterdir = Path.iterdir

        def iterdir(path):
            if path == self.codex:
                raise PermissionError(13, 'denied')
            return real_iterdir(path)
        with patch.object(Path, 'iterdir', iterdir):
            report = self.report()
        item = self.target(report, 'codex-windows')
        self.assertEqual((item['status'], item['directory_missing_is_drift']), ('directory_unreadable', True))
        self.assertEqual(report['exit_code'], 1)

    def test_missing_directory_with_expected_skills_is_drift(self):
        shutil.rmtree(self.codex)
        report = self.report()
        item = self.target(report, 'codex-windows')
        self.assertEqual(item['status'], 'directory_missing')
        self.assertTrue(item['directory_missing_is_drift'])
        self.assertEqual(report['exit_code'], 1)
        self.assertIn('目录不存在', rec.render_text(report))

    def test_missing_directory_with_nothing_expected_is_only_information(self):
        report = self.report()
        item = self.target(report, 'codex-wsl')
        self.assertEqual(item['status'], 'directory_missing')
        self.assertFalse(item['directory_missing_is_drift'])
        self.assertEqual(report['exit_code'], 0)

    def test_windows_home_not_found_cannot_be_called_clean(self):
        report = self.report(win=None)
        self.assertEqual(self.target(report, 'codex-windows')['status'], 'directory_missing')
        self.assertEqual(report['exit_code'], 1)
        self.assertEqual(self.target(report, 'opencode-borrowed')['premise']['status'], 'unverified')

    def test_windows_host_skips_wsl_directories(self):
        report = self.report(host='windows', wsl=None)
        skipped = [t['id'] for t in report['targets'] if t['status'] == 'skipped']
        self.assertEqual(skipped, ['claude-wsl-links', 'claude-wsl-store', 'codex-wsl'])
        self.assertEqual(report['exit_code'], 0)

    def test_wsl_home_missing_on_a_wsl_host_is_not_silently_skipped(self):
        report = self.report(wsl=self.root / 'no-such-home')
        self.assertEqual(self.target(report, 'claude-wsl-links')['status'], 'directory_missing')
        self.assertEqual(report['exit_code'], 1)


class ExceptionsDirtySource(Fixture):
    def test_known_exception_is_reported_but_not_drift(self):
        shutil.copytree(self.source / 'gamma', self.codex / 'gamma')
        self.manifest['ai_platform_known_exceptions'] = [
            {'target': 'codex-windows', 'skill': 'gamma', 'kind': 'extra', 'reason': 'kept on purpose'}]
        report = self.report()
        item = self.target(report, 'codex-windows')
        self.assertEqual(item['extra'], [])
        self.assertEqual([(k['name'], k['reason']) for k in item['known_exceptions']], [('gamma', 'kept on purpose')])
        self.assertEqual(report['exit_code'], 0)
        self.assertIn('kept on purpose', rec.render_text(report))

    def test_exception_is_scoped_to_target_skill_and_kind(self):
        shutil.copytree(self.source / 'gamma', self.codex / 'gamma')
        for wrong in ({'target': 'codebuddy-windows', 'skill': 'gamma', 'kind': 'extra'},
                      {'target': 'codex-windows', 'skill': 'beta', 'kind': 'extra'},
                      {'target': 'codex-windows', 'skill': 'gamma', 'kind': 'missing'}):
            self.manifest['ai_platform_known_exceptions'] = [{**wrong, 'reason': 'x'}]
            self.assertEqual(self.report()['exit_code'], 1, wrong)

    def test_unused_exception_is_noted_not_failed(self):
        self.manifest['ai_platform_known_exceptions'] = [
            {'target': 'codex-windows', 'skill': 'gamma', 'kind': 'extra', 'reason': 'x'}]
        report = self.report()
        self.assertEqual(report['exit_code'], 0)
        self.assertTrue(any('已知例外未触发' in n for n in self.target(report, 'codex-windows')['notes']))

    def test_missing_and_differs_exceptions_work(self):
        shutil.rmtree(self.codex / 'beta')
        (self.codex / 'alpha/references/notes.md').write_text('zz', encoding='utf-8')
        self.manifest['ai_platform_known_exceptions'] = [
            {'target': 'codex-windows', 'skill': 'beta', 'kind': 'missing', 'reason': 'm'},
            {'target': 'codex-windows', 'skill': 'alpha', 'kind': 'differs', 'reason': 'd'}]
        item = self.target(self.report(), 'codex-windows')
        self.assertEqual((item['missing'], item['differs']), ([], []))
        self.assertEqual(len(item['known_exceptions']), 2)

    def test_unknown_git_state_does_not_hide_differences(self):
        (self.codex / 'beta/references/notes.md').write_text('installed older', encoding='utf-8')
        report = self.report(git={'commit': None, 'dirty': None, 'available': False})
        self.assertEqual(report['exit_code'], 1)
        self.assertFalse(report['source']['git_state_known'])
        self.assertIn('未知（git 不可用）', rec.render_text(report))

    def test_real_git_repository_dirty_detection(self):
        env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}

        def git(*args):
            subprocess.run(['git', '-C', str(self.source), *args], check=True, capture_output=True, env=env)
        self.assertEqual(rec.git_state(self.source)['dirty'], set())
        (self.source / 'beta/references/notes.md').write_text('edit', encoding='utf-8')
        (self.source / 'gamma/new.md').write_text('new', encoding='utf-8')
        git('mv', 'delta/references/notes.md', 'delta/references/renamed.md')
        state = rec.git_state(self.source)
        self.assertEqual(state['dirty'], {'beta', 'gamma', 'delta'})
        self.assertRegex(state['commit'], '^[0-9a-f]{7,}$')

    def test_not_a_git_repository(self):
        self.assertEqual(rec.git_state(self.root / 'wsl-home'),
                         {'commit': None, 'dirty': None, 'available': False, 'reason': 'not_a_repository'})


class OpenCodePremise(Fixture):
    def config(self):
        return self.win / '.config/opencode/opencode.jsonc'

    def test_premise_holds_with_comments_and_trailing_commas(self):
        premise = self.target(self.report(), 'opencode-borrowed')['premise']
        self.assertEqual(premise['status'], 'ok')

    def test_premise_broken_is_drift(self):
        self.config().write_text('{"skills": {"paths": ["C:/elsewhere/skills"]}}', encoding='utf-8')
        report = self.report()
        self.assertEqual(self.target(report, 'opencode-borrowed')['premise']['status'], 'broken')
        self.assertEqual(report['exit_code'], 1)

    def test_premise_with_no_skills_key_is_broken(self):
        self.config().write_text('{"model": "x"}', encoding='utf-8')
        self.assertEqual(self.report()['exit_code'], 1)

    def test_unparseable_or_missing_config_is_unverified_exit_2(self):
        self.config().write_text('{ not json', encoding='utf-8')
        report = self.report()
        self.assertEqual(self.target(report, 'opencode-borrowed')['premise']['status'], 'unverified')
        self.assertEqual(report['exit_code'], 2)          # 52 skills without a basis are not "clean"
        self.config().unlink()
        self.assertEqual(self.target(self.report(), 'opencode-borrowed')['premise']['status'], 'unverified')

    def test_path_spellings_compare_equal(self):
        self.assertEqual(rec.normalize_win_path('C:\\Users\\Me\\.codex\\skills\\'), rec.normalize_win_path('/mnt/c/Users/me/.codex/skills'))
        self.assertNotEqual(rec.normalize_win_path('C:/a'), rec.normalize_win_path('D:/a'))

    def test_jsonc_stripping_keeps_strings(self):
        text = '{"a": "x // not a comment /* nor this */", /* c */ "b": [1, 2,], // end\n}'
        self.assertEqual(json.loads(rec.strip_jsonc(text)), {'a': 'x // not a comment /* nor this */', 'b': [1, 2]})
        self.assertEqual(json.loads(rec.strip_jsonc('{"q": "a\\"//b"}')), {'q': 'a"//b'})


class CorruptDeclaration(Fixture):
    def write(self, text):
        path = self.root / 'platforms.json'
        path.write_text(text, encoding='utf-8')
        return path

    def test_loader_rejects_bad_files(self):
        cases = ['{ not json', '[]', '{"skills": {}}', '{"skills": {"a": {}}}',
                 '{"skills": {"a": {"ai_platforms": "codex"}}, "managed_wsl_order": []}',
                 '{"skills": {"a": {"ai_platforms": ["nope"]}}, "managed_wsl_order": []}',
                 '{"skills": {"a": {}}, "managed_wsl_order": [], "ai_platform_known_exceptions": "x"}',
                 '{"skills": {"a": {}}, "managed_wsl_order": [], "ai_platform_known_exceptions": [{"target": "nope", "skill": "a", "kind": "extra", "reason": "r"}]}',
                 '{"skills": {"a": {}}, "managed_wsl_order": [], "ai_platform_known_exceptions": [{"target": "codex-windows", "skill": "a", "kind": "extra"}]}']
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaises(rec.DeclarationError):
                    rec.load_manifest(self.write(text))

    def test_missing_file_and_binary_garbage(self):
        with self.assertRaises(rec.DeclarationError):
            rec.load_manifest(self.root / 'absent.json')
        path = self.root / 'bad.json'
        path.write_bytes(b'\xff\xfe\x00bad')
        with self.assertRaises(rec.DeclarationError):
            rec.load_manifest(path)

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rec.main(list(argv))
        return code, out.getvalue()

    def test_main_exits_2_for_a_corrupt_file_in_both_output_modes(self):
        path = self.write('{ "skills": ')
        code, text = self.run_main('--manifest', str(path), '--source', str(self.source))
        self.assertEqual(code, 2)
        self.assertIn('无法对账', text)
        code, text = self.run_main('--manifest', str(path), '--json')
        self.assertEqual((code, json.loads(text)['exit_code']), (2, 2))
        self.assertIn('manifest_unreadable', json.loads(text)['error'])

    def test_main_end_to_end_json_and_filters(self):
        path = self.write(json.dumps(self.manifest))
        args = ['--manifest', str(path), '--source', str(self.source), '--windows-home', str(self.win),
                '--wsl-home', str(self.wsl), '--json']
        code, text = self.run_main(*args)
        data = json.loads(text)
        self.assertEqual((code, data['exit_code'], data['schema']), (0, 0, 'AiPlatformReconcileV1'))
        self.assertEqual(len(data['targets']), 8)
        code, text = self.run_main(*args, '--ai-platform', 'codebuddy')
        self.assertEqual([t['id'] for t in json.loads(text)['targets']], ['codebuddy-windows'])
        shutil.rmtree(self.codex / 'beta')
        code, text = self.run_main(*args, '--ai-platform', 'codex')
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(text)['targets'][0]['missing'][0]['name'], 'beta')

    def test_main_reports_manifest_declaration_lint_as_drift(self):
        self.manifest['skills']['beta']['ai_platforms'] = ['claude']
        path = self.write(json.dumps(self.manifest))
        code, text = self.run_main('--manifest', str(path), '--source', str(self.source),
                                   '--windows-home', str(self.win), '--wsl-home', str(self.wsl))
        self.assertEqual(code, 1)
        self.assertIn('claude_requires_managed_wsl:beta', text)


    def test_unreadable_source_stops_the_run_unless_content_is_waived(self):
        path = self.write(json.dumps(self.manifest))
        args = ['--manifest', str(path), '--source', str(self.root / 'no-source'), '--windows-home', str(self.win),
                '--wsl-home', str(self.wsl), '--json']
        code, text = self.run_main(*args)
        self.assertEqual((code, json.loads(text)['error'][:17]), (2, 'source_unreadable'))
        code, text = self.run_main(*args, '--no-content')
        data = json.loads(text)
        self.assertEqual((code, data['content_compared']), (0, False))
        shutil.rmtree(self.codex / 'beta')
        self.assertEqual(self.run_main(*args, '--no-content')[0], 1)

    def test_no_content_mode_ignores_content_but_not_presence_or_dangling(self):
        (self.codex / 'alpha/references/notes.md').write_text('changed', encoding='utf-8')
        roots = {'wsl': self.wsl, 'win': self.win}
        report = rec.build_report(self.manifest, self.root / 'no-source', 'wsl', roots, compare_content=False)
        self.assertEqual((report['drift_total'], report['content_compared']), (0, False))
        self.assertIn('未比对内容', rec.render_text(report))
        (self.links / 'gamma').unlink()
        (self.links / 'gamma').symlink_to(self.root / 'nowhere', target_is_directory=True)
        self.assertEqual(rec.build_report(self.manifest, self.root / 'no-source', 'wsl', roots,
                                          compare_content=False)['exit_code'], 1)

    def test_windows_home_resolution_order(self):
        self.assertEqual(rec.locate_windows_home(str(self.win), 'wsl'), self.win)
        old = os.environ.get('WINDOWS_HOME')
        os.environ['WINDOWS_HOME'] = str(self.root / 'from-env')
        try:
            self.assertEqual(rec.locate_windows_home(None, 'wsl'), self.root / 'from-env')
            self.assertEqual(rec.locate_windows_home(str(self.win), 'wsl'), self.win)
        finally:
            if old is None:
                os.environ.pop('WINDOWS_HOME')
            else:
                os.environ['WINDOWS_HOME'] = old
        self.assertEqual(rec.resolve_roots('windows', None, str(self.win))['wsl'], None)

    def test_declaration_lint_alone_makes_the_run_fail(self):
        self.manifest['ai_platform_defaults'] = {'platforms': ['codex']}
        report = self.report()
        self.assertEqual(report['declaration_problems'], ['ai_platform_defaults.platforms_mismatch'])
        self.assertEqual(sum(drift for drift in (rec.drift_count(t, False) for t in report['targets'])), 0)
        self.assertEqual((report['drift_total'], report['exit_code']), (1, 1))


class RealManifestAndPrerequisites(unittest.TestCase):
    def test_real_manifest_loads_and_every_exception_is_valid(self):
        manifest = rec.load_manifest(Path(__file__).resolve().parents[2] / 'platforms.json')
        for item in manifest['ai_platform_known_exceptions']:
            self.assertIn(item['target'], rec.TARGET_IDS)
            self.assertIn(item['skill'], manifest['skills'])
            self.assertTrue(item['reason'])
        kinds = {(i['skill'], i['kind']) for i in manifest['ai_platform_known_exceptions']}
        self.assertEqual(kinds, {('linux-computer-control', 'extra'), ('research-data-ops', 'extra'),
                                 ('xfrhtx-cli', 'deferred'), ('xf-report-filler', 'deferred')})
        for item in manifest['ai_platform_known_exceptions']:
            if item['kind'] == 'deferred':
                self.assertEqual(item['target'], 'codex-windows')
                self.assertTrue(item['release_when'].strip())
                self.assertNotRegex(json.dumps(item, ensure_ascii=False), r'\d{4}-\d{2}-\d{2}.*到期|expires|deadline')

    def test_target_table_is_well_formed(self):
        self.assertEqual(len(set(rec.TARGET_IDS)), len(rec.TARGETS))
        self.assertEqual({t['ai'] for t in rec.TARGETS}, set(rec.AI_PLATFORMS))
        for target in rec.TARGETS:
            self.assertIn(target['home'], {'wsl', 'win'})
            self.assertIn(target['expect'], {'ai', 'managed_wsl', 'none'})


def deferral(skill='beta', target='codex-windows', **overrides):
    item = {'target': target, 'skill': skill, 'kind': 'deferred', 'reason': '主人决定：先不发布',
            'release_when': '某事件发生后一并发布', 'installed_tree_sha256': None}   # None: filled from the live install
    item.update(overrides)
    return item


class DeferredReleases(Fixture):
    def defer(self, *items):
        items = [dict(i) for i in (items or [deferral()])]
        for item in items:
            if item.get('installed_tree_sha256') is None:    # pin what is installed right now
                item['installed_tree_sha256'] = rec.tree_hash(rec.read_tree(self.codex / item['skill']))
        self.manifest['ai_platform_known_exceptions'] = items

    def stale_beta(self):
        (self.codex / 'beta/references/notes.md').write_text('older installed copy', encoding='utf-8')

    def state(self, report, target='codex-windows', name='beta'):
        return next(d for d in self.target(report, target)['deferred'] if d['name'] == name)

    def test_content_difference_is_tolerated_and_listed(self):
        self.stale_beta()
        self.defer()
        report = self.report()
        item = self.target(report, 'codex-windows')
        self.assertEqual((item['differs'], item['pending_source_dirty']), ([], []))
        deferred = self.state(report)
        self.assertEqual(deferred['state'], 'active')
        self.assertEqual(deferred['detail']['changed'], ['references/notes.md'])
        self.assertEqual((report['drift_total'], report['exit_code'], report['deferred_active']), (0, 0, 1))
        self.assertEqual(item['counts']['deferred'], 1)

    def test_without_the_registration_the_same_difference_is_drift(self):
        self.stale_beta()
        self.assertEqual(self.report()['exit_code'], 1)

    def test_deferral_does_not_hide_a_missing_install(self):
        shutil.rmtree(self.codex / 'beta')
        self.defer()
        report = self.report()
        self.assertEqual([m['name'] for m in self.target(report, 'codex-windows')['missing']], ['beta'])
        self.assertEqual(self.state(report)['state'], 'not_installed')
        self.assertEqual(report['exit_code'], 1)

    def test_deferral_does_not_hide_an_extra_install(self):
        shutil.copytree(self.source / 'gamma', self.codex / 'gamma')   # gamma is not for codex
        self.defer(deferral('gamma'))
        report = self.report()
        item = self.target(report, 'codex-windows')
        self.assertEqual([e['name'] for e in item['extra']], ['gamma'])
        self.assertEqual(self.state(report, name='gamma')['state'], 'not_expected')
        self.assertEqual(report['exit_code'], 1)

    def test_deferral_is_limited_to_the_named_directory(self):
        # alpha is stale in two directories; only the codex-windows copy is deferred
        (self.codex / 'alpha/references/notes.md').write_text('old', encoding='utf-8')
        (self.store / 'alpha/references/notes.md').write_text('old', encoding='utf-8')
        self.defer(deferral('alpha'))
        report = self.report()
        self.assertEqual(self.target(report, 'codex-windows')['differs'], [])
        self.assertEqual([d['name'] for d in self.target(report, 'claude-wsl-store')['differs']], ['alpha'])
        self.assertEqual(self.target(report, 'claude-wsl-store')['deferred'], [])
        self.assertEqual(report['exit_code'], 1)

    def test_deferral_is_limited_to_the_named_skill(self):
        self.stale_beta()
        (self.codex / 'alpha/references/notes.md').write_text('old', encoding='utf-8')
        self.defer()
        item = self.target(self.report(), 'codex-windows')
        self.assertEqual([d['name'] for d in item['differs']], ['alpha'])

    def test_expired_deferral_is_flagged_but_is_not_drift(self):
        self.defer()                                   # beta already equals the source
        report = self.report()
        self.assertEqual(self.state(report)['state'], 'expired')
        self.assertEqual((report['drift_total'], report['exit_code']), (0, 0))
        self.assertEqual(report['deferred_expired'], ['codex-windows/beta'])
        self.assertEqual(self.target(report, 'codex-windows')['counts']['deferred_expired'], 1)
        text = rec.render_text(report)
        self.assertIn('过期', text)
        self.assertIn('可以删除', text)

    def test_deferral_does_not_turn_a_missing_skill_md_into_a_content_difference(self):
        (self.codex / 'beta/SKILL.md').unlink()
        self.defer()
        report = self.report()
        self.assertEqual([d['name'] for d in self.target(report, 'codex-windows')['differs']], ['beta'])
        self.assertEqual(self.state(report)['state'], 'broken_install')
        self.assertEqual(report['exit_code'], 1)

    def test_a_pinned_deferral_stays_active_when_the_source_is_also_dirty(self):
        commit_source(self.source)
        (self.source / 'beta/new.md').write_text('uncommitted', encoding='utf-8')
        self.stale_beta()
        self.defer()
        report = self.report(git='real')
        self.assertEqual(self.target(report, 'codex-windows')['pending_source_dirty'], [])
        self.assertEqual(self.state(report)['state'], 'active')
        self.assertEqual(report['exit_code'], 0)

    def test_no_content_mode_cannot_judge_a_deferral(self):
        self.stale_beta()
        self.defer()
        report = rec.build_report(self.manifest, self.source, 'wsl', {'wsl': self.wsl, 'win': self.win},
                                  compare_content=False)
        self.assertEqual(self.state(report)['state'], 'unchecked')
        self.assertEqual(report['exit_code'], 0)

    def test_deferral_is_listed_even_when_the_directory_is_missing(self):
        shutil.rmtree(self.codex)
        self.defer()
        report = self.report()
        self.assertEqual(self.state(report)['state'], 'unchecked')
        self.assertEqual(report['exit_code'], 1)       # the directory itself is still drift

    def test_every_run_prints_reason_and_release_condition(self):
        self.stale_beta()
        self.defer()
        for variant in ('active', 'expired', 'none'):
            if variant == 'expired':
                (self.codex / 'beta/references/notes.md').write_text('v1', encoding='utf-8')
            if variant == 'none':
                self.manifest['ai_platform_known_exceptions'] = []
            text = rec.render_text(self.report())
            self.assertIn('## 延期发布', text)
            if variant == 'none':
                self.assertIn('- 无', text)
            else:
                self.assertIn('主人决定：先不发布', text)
                self.assertIn('某事件发生后一并发布', text)

    def test_json_carries_the_deferred_fields(self):
        self.stale_beta()
        self.defer()
        path = self.root / 'platforms.json'
        path.write_text(json.dumps(self.manifest), encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rec.main(['--manifest', str(path), '--source', str(self.source), '--windows-home', str(self.win),
                             '--wsl-home', str(self.wsl), '--json'])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        entry = data['deferred'][0]
        self.assertEqual({k: entry[k] for k in ('target', 'name', 'reason', 'release_when', 'state')},
                         {'target': 'codex-windows', 'name': 'beta', 'reason': '主人决定：先不发布',
                          'release_when': '某事件发生后一并发布', 'state': 'active'})
        self.assertRegex(entry['pinned_tree_sha256'], '^[0-9a-f]{64}$')
        self.assertEqual(entry['current_tree_sha256'], entry['pinned_tree_sha256'])
        self.assertEqual((data['deferred_active'], data['deferred_expired']), (1, []))
        (self.codex / 'beta/references/notes.md').write_text('v1', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rec.main(['--manifest', str(path), '--source', str(self.source), '--windows-home', str(self.win),
                      '--wsl-home', str(self.wsl), '--json'])
        self.assertEqual(json.loads(out.getvalue())['deferred_expired'], ['codex-windows/beta'])

    def test_registration_mistakes_are_declaration_failures(self):
        good = deferral(installed_tree_sha256='a' * 64)
        bad = [dict(good, reason=''), dict(good, reason='   '), {k: v for k, v in good.items() if k != 'reason'},
               dict(good, release_when=''), dict(good, release_when='  '), dict(good, release_when=7),
               {k: v for k, v in good.items() if k != 'release_when'},
               dict(good, kind='deferd'), dict(good, kind='Deferred'),
               dict(good, target='codex-windwos'), dict(good, target='nowhere'), {k: v for k, v in good.items() if k != 'target'},
               dict(good, skill='not-declared'), dict(good, skill=5), 'beta',
               {k: v for k, v in good.items() if k != 'installed_tree_sha256'}, dict(good, installed_tree_sha256=None),
               dict(good, installed_tree_sha256='abc'), dict(good, installed_tree_sha256='A' * 64),
               dict(good, installed_tree_sha256=7), dict(good, installed_tree_sha256='a' * 63 + 'g'),
               dict(good, expires='2026-12-31'), dict(good, deadline='2027-01-01'), dict(good, due_date='x'),
               dict(good, valid_until='x'), dict(good, ttl=3), dict(good, note='unknown extra key'),
               dict(deferral(installed_tree_sha256='a' * 64, reason='r'), kind='extra', release_when='x')]
        path = self.root / 'platforms.json'
        for item in bad:
            with self.subTest(item=item):
                self.manifest['ai_platform_known_exceptions'] = [item]
                path.write_text(json.dumps(self.manifest), encoding='utf-8')
                with self.assertRaises(rec.DeclarationError):
                    rec.load_manifest(path)
        self.manifest['ai_platform_known_exceptions'] = [good]
        path.write_text(json.dumps(self.manifest), encoding='utf-8')
        self.assertEqual(rec.load_manifest(path)['ai_platform_known_exceptions'], [good])
        self.manifest['ai_platform_known_exceptions'] = [good, dict(good)]    # the same registration twice
        path.write_text(json.dumps(self.manifest), encoding='utf-8')
        with self.assertRaisesRegex(rec.DeclarationError, 'duplicate_registration'):
            rec.load_manifest(path)

    def test_registration_mistake_stops_the_run_with_exit_2(self):
        self.manifest['ai_platform_known_exceptions'] = [deferral(release_when='')]
        path = self.root / 'platforms.json'
        path.write_text(json.dumps(self.manifest), encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rec.main(['--manifest', str(path), '--source', str(self.source), '--json'])
        self.assertEqual(code, 2)
        self.assertIn('release_when_required', json.loads(out.getvalue())['error'])


class RealRegistrations(unittest.TestCase):
    """The two deferrals in the real platforms.json, applied to fake directories."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='reconcile-real.')
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        real = rec.load_manifest(Path(__file__).resolve().parents[2] / 'platforms.json')
        names = ('xfrhtx-cli', 'xf-report-filler')
        self.manifest = {'schema_version': 2, 'managed_wsl_order': [],
                         'skills': {n: real['skills'][n] for n in names},
                         'ai_platform_known_exceptions': [e for e in real['ai_platform_known_exceptions']
                                                          if e['skill'] in names]}
        self.source, self.win = root / 'source', root / 'win'
        self.codex = self.win / '.codex/skills'
        for name in names:
            write_skill(self.source / name, name, note='new')
            write_skill(self.codex / name, name, note='old')
        for item in self.manifest['ai_platform_known_exceptions']:
            if item['kind'] == 'deferred':         # re-pin the real registration to this fake install
                item['installed_tree_sha256'] = rec.tree_hash(rec.read_tree(self.codex / item['skill']))
        self.roots = {'wsl': root / 'wsl', 'win': self.win}
        commit_source(self.source)          # the stale installed copies are older than HEAD

    def report(self):
        return rec.build_report(self.manifest, self.source, 'wsl', self.roots, ['codex'])

    def test_both_stale_copies_are_deferred_and_listed(self):
        report = self.report()
        self.assertEqual((report['exit_code'], report['deferred_active']), (0, 2))
        self.assertEqual(sorted(d['name'] for d in report['deferred']), ['xf-report-filler', 'xfrhtx-cli'])
        self.assertTrue(all(d['target'] == 'codex-windows' and d['release_when'] for d in report['deferred']))

    def test_if_xf_report_filler_goes_missing_the_tool_still_reports_drift(self):
        shutil.rmtree(self.codex / 'xf-report-filler')
        report = self.report()
        self.assertEqual(report['exit_code'], 1)
        missing = next(t for t in report['targets'] if t['id'] == 'codex-windows')['missing']
        self.assertEqual([m['name'] for m in missing], ['xf-report-filler'])

    def test_once_published_the_registration_is_reported_as_expired(self):
        shutil.rmtree(self.codex / 'xfrhtx-cli')
        shutil.copytree(self.source / 'xfrhtx-cli', self.codex / 'xfrhtx-cli')
        report = self.report()
        self.assertEqual((report['exit_code'], report['deferred_expired']), (0, ['codex-windows/xfrhtx-cli']))

    def test_removing_the_registrations_restores_the_drift(self):
        self.manifest['ai_platform_known_exceptions'] = []
        self.assertEqual(self.report()['exit_code'], 1)


if __name__ == '__main__':
    unittest.main()
