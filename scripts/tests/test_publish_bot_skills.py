"""Bot-skill publisher: classification, install/verify round trip and the release gate, on isolated real git repos."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import publish_bot_skills as pub

GIT_ENV = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t',
           'GIT_TERMINAL_PROMPT': '0'}


def git(cwd, *args):
    return subprocess.check_output(['git', '-C', str(cwd), *args], text=True, env=GIT_ENV).strip()


def write_skill(root: Path, slug: str, name: str, body: str = 'hello'):
    d = root / 'bot-skills' / slug / name
    d.mkdir(parents=True, exist_ok=True)
    (d / 'SKILL.md').write_text('---\nname: %s\ndescription: d\n---\n%s\n' % (name, body), encoding='utf-8')
    return d


class Fixture:
    """A source repo with a bare origin, a bot skills folder and a records folder."""

    def __init__(self, tmp: Path):
        self.origin = tmp / 'origin.git'
        self.src = tmp / 'src'
        self.target = tmp / 'bot' / 'skills'
        self.records = tmp / 'records'
        subprocess.check_call(['git', 'init', '-q', '--bare', '-b', 'main', str(self.origin)])
        subprocess.check_call(['git', 'init', '-q', '-b', 'main', str(self.src)])
        git(self.src, 'remote', 'add', 'origin', str(self.origin))
        self.target.mkdir(parents=True)
        write_skill(self.src, 'dispatch', 'alpha')
        write_skill(self.src, 'dispatch', 'beta')
        self.commit_and_push('init')

    def commit_and_push(self, message):
        git(self.src, 'add', '-A')
        git(self.src, 'commit', '-q', '-m', message)
        git(self.src, 'push', '-q', '-u', 'origin', 'main')


class ClassifyTests(unittest.TestCase):
    def test_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src = write_skill(tmp / 's', 'x', 'foo')
            tree = pub.files(src)
            self.assertEqual(pub.classify(tree, tmp / 'absent', None), 'new')
            installed = tmp / 'inst'
            installed.mkdir()
            (installed / 'SKILL.md').write_bytes((src / 'SKILL.md').read_bytes())
            self.assertEqual(pub.classify(tree, installed, {'files': tree}), 'same')
            self.assertEqual(pub.classify(tree, installed, None), 'same_unrecorded')
            (installed / 'SKILL.md').write_text('edited by hand', encoding='utf-8')
            self.assertEqual(pub.classify(tree, installed, None), 'blocked:installed_copy_unmanaged')
            old = {'files': {'SKILL.md': 'deadbeef'}}
            self.assertEqual(pub.classify(tree, installed, old), 'blocked:installed_copy_modified_keep_existing')
            self.assertEqual(pub.classify(tree, installed, {'files': pub.files(installed)}), 'changed')

    def test_symlink_installed_copy_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            tree = pub.files(write_skill(tmp / 's', 'x', 'foo'))
            real = tmp / 'real'
            real.mkdir()
            (tmp / 'link').symlink_to(real, target_is_directory=True)
            self.assertEqual(pub.classify(tree, tmp / 'link', None), 'blocked:installed_symlink_rejected')


class SourceTests(unittest.TestCase):
    def test_names_and_entrypoint_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            write_skill(tmp, 'x', 'Bad_Name')
            with self.assertRaisesRegex(ValueError, 'skill_name_invalid'):
                pub.source_skills('x', tmp)
            with self.assertRaisesRegex(ValueError, 'bot_skill_source_missing'):
                pub.source_skills('absent', tmp)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'bot-skills' / 'x' / 'foo').mkdir(parents=True)
            (Path(tmp) / 'bot-skills' / 'x' / 'foo' / 'notes.md').write_text('x', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'skill_entrypoint_required'):
                pub.source_skills('x', Path(tmp))

    def test_target_path_follows_platform(self):
        entry = {'wsl_path': '/mnt/c/w', 'windows_path': 'C:\\w'}
        self.assertEqual(pub.target_path(entry, 'wsl'), Path('/mnt/c/w'))
        self.assertEqual(pub.target_path(entry, 'windows'), Path('C:\\w'))
        with self.assertRaises(ValueError):
            pub.target_path(entry, 'unsupported')


class RoundTripTests(unittest.TestCase):
    def publish(self, fx, names=None):
        trees = pub.source_skills('dispatch', fx.src)
        with patch.object(pub, 'REMOTES', {str(fx.origin)}):
            revision = pub.require_published_paths(fx.src, 'dispatch', trees)
        fx.records.mkdir(parents=True, exist_ok=True)
        run = fx.records / 'run'
        run.mkdir(exist_ok=True)
        statuses = pub.plan('dispatch', fx.target, fx.records, fx.src)
        done = []
        for name, tree in trees.items():
            if statuses[name] in {'new', 'changed', 'same_unrecorded'} and (names is None or name in names):
                pub.install('dispatch', name, tree, fx.src, fx.target, fx.records, run, revision, 'wsl', '总调度')
                done.append(name)
        return done

    def test_install_verify_and_unrelated_dirs_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            keep = fx.target / 'my-own-skill'
            keep.mkdir()
            (keep / 'SKILL.md').write_text('mine', encoding='utf-8')
            self.assertEqual(self.publish(fx), ['alpha', 'beta'])
            self.assertEqual(pub.verify('dispatch', fx.target, fx.records, fx.src)['skills'], ['alpha', 'beta'])
            self.assertEqual((keep / 'SKILL.md').read_text(encoding='utf-8'), 'mine')
            self.assertEqual(pub.plan('dispatch', fx.target, fx.records, fx.src), {'alpha': 'same', 'beta': 'same'})
            self.assertEqual(self.publish(fx), [])

    def test_source_change_is_published_and_old_copy_kept_for_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            self.publish(fx)
            write_skill(fx.src, 'dispatch', 'alpha', body='second version')
            fx.commit_and_push('update alpha')
            self.assertEqual(pub.plan('dispatch', fx.target, fx.records, fx.src)['alpha'], 'changed')
            self.assertEqual(self.publish(fx), ['alpha'])
            self.assertIn('second version', (fx.target / 'alpha' / 'SKILL.md').read_text(encoding='utf-8'))
            self.assertIn('hello', (fx.records / 'run' / 'alpha' / 'SKILL.md').read_text(encoding='utf-8'))
            pub.verify('dispatch', fx.target, fx.records, fx.src)

    def test_unrelated_commits_do_not_break_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            self.publish(fx)
            (fx.src / 'other.txt').write_text('x', encoding='utf-8')
            fx.commit_and_push('unrelated')
            pub.verify('dispatch', fx.target, fx.records, fx.src)

    def test_hand_edited_installed_copy_is_blocked_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            self.publish(fx)
            (fx.target / 'alpha' / 'SKILL.md').write_text('hand edit', encoding='utf-8')
            write_skill(fx.src, 'dispatch', 'alpha', body='next')
            fx.commit_and_push('update alpha')
            self.assertEqual(pub.plan('dispatch', fx.target, fx.records, fx.src)['alpha'],
                             'blocked:installed_copy_modified_keep_existing')
            with self.assertRaisesRegex(ValueError, 'installed_skill_differs_from_source'):
                pub.verify('dispatch', fx.target, fx.records, fx.src)
            self.assertEqual((fx.target / 'alpha' / 'SKILL.md').read_text(encoding='utf-8'), 'hand edit')


class GateTests(unittest.TestCase):
    def gate(self, fx):
        trees = pub.source_skills('dispatch', fx.src)
        with patch.object(pub, 'REMOTES', {str(fx.origin)}):
            return pub.require_published_paths(fx.src, 'dispatch', trees)

    def test_clean_pushed_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            self.assertEqual(self.gate(fx), git(fx.src, 'rev-parse', 'HEAD'))

    def test_dirty_bot_path_is_refused_but_unrelated_dirt_is_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            (fx.src / 'unrelated.txt').write_text('dirty elsewhere', encoding='utf-8')
            self.gate(fx)
            (fx.src / 'bot-skills' / 'dispatch' / 'alpha' / 'SKILL.md').write_text('local edit', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'bot_skill_paths_dirty'):
                self.gate(fx)

    def test_untracked_payload_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            (fx.src / 'bot-skills' / 'dispatch' / 'alpha' / 'extra.md').write_text('new', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'bot_skill_paths_dirty'):
                self.gate(fx)

    def test_unpushed_commit_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            write_skill(fx.src, 'dispatch', 'alpha', body='local only')
            git(fx.src, 'add', '-A')
            git(fx.src, 'commit', '-q', '-m', 'local')
            with self.assertRaisesRegex(ValueError, 'source_not_equal_to_live_remote_commit'):
                self.gate(fx)

    def test_wrong_repository_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp))
            trees = pub.source_skills('dispatch', fx.src)
            with self.assertRaisesRegex(ValueError, 'source_repository_mismatch'):
                pub.require_published_paths(fx.src, 'dispatch', trees)


if __name__ == '__main__':
    unittest.main()
