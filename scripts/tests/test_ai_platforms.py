"""AI-platform dimension of platforms.json: derivation, explicit values, bad input, real manifest."""
from pathlib import Path
import copy
import json
import subprocess
import sys
import unittest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from host_platform import (AI_PLATFORMS, ai_platform_declaration_problems, ai_platforms_for,
                           require_skill_platform, skills_for_ai_platform)

REAL = json.loads((SCRIPTS.parent / 'platforms.json').read_text(encoding='utf-8'))


def entry(platforms, managed=False, **extra):
    return {'category': 'x', 'execution_platforms': platforms, 'managed_wsl': managed, **extra}


class DerivationTable(unittest.TestCase):
    def test_default_derivation_for_every_shape(self):
        table = [
            (entry(['windows']), ['codex', 'opencode']),
            (entry(['windows', 'wsl'], True), ['codex', 'claude', 'opencode']),
            (entry(['windows', 'wsl', 'linux'], True), ['codex', 'claude', 'opencode']),
            (entry(['wsl'], True), ['claude']),
            (entry(['wsl', 'linux'], True), ['claude']),
            (entry(['linux', 'wsl'], True), ['claude']),
            (entry(['linux']), []),
            (entry([]), []),
        ]
        for item, expected in table:
            with self.subTest(item=item):
                self.assertEqual(ai_platforms_for(item), expected)

    def test_codebuddy_is_never_derived(self):
        for item in (entry(['windows'], True), entry(['windows', 'wsl'], True)):
            self.assertNotIn('codebuddy', ai_platforms_for(item))

    def test_missing_optional_keys_do_not_crash(self):
        self.assertEqual(ai_platforms_for({}), [])
        self.assertEqual(ai_platforms_for({'execution_platforms': ['windows']}), ['codex', 'opencode'])

    def test_explicit_list_is_the_whole_answer_not_an_addition(self):
        item = entry(['windows', 'wsl'], True, ai_platforms=['codex'])
        self.assertEqual(ai_platforms_for(item), ['codex'])
        item = entry(['windows'], False, ai_platforms=['codebuddy'])
        self.assertEqual(ai_platforms_for(item), ['codebuddy'])

    def test_explicit_result_uses_canonical_order(self):
        item = entry(['windows'], ai_platforms=['codebuddy', 'claude', 'codex'])
        self.assertEqual(ai_platforms_for(item), ['codex', 'claude', 'codebuddy'])

    def test_explicit_empty_list_means_nowhere(self):
        self.assertEqual(ai_platforms_for(entry(['windows', 'wsl'], True, ai_platforms=[])), [])

    def test_result_is_a_copy(self):
        item = entry(['windows'], ai_platforms=['codex'])
        ai_platforms_for(item).append('claude')
        self.assertEqual(item['ai_platforms'], ['codex'])


class BadInput(unittest.TestCase):
    def assertInvalid(self, item, fragment):
        with self.assertRaisesRegex(ValueError, 'ai_platforms_invalid'):
            try:
                ai_platforms_for(item, 'demo')
            except ValueError as exc:
                self.assertIn(fragment, str(exc))
                self.assertIn('demo', str(exc))
                raise

    def test_string_instead_of_list(self):
        self.assertInvalid(entry(['windows'], ai_platforms='codex'), 'not_a_list')

    def test_object_form_is_rejected(self):
        self.assertInvalid(entry(['windows'], ai_platforms={'codex': True}), 'not_a_list')

    def test_unknown_platform(self):
        self.assertInvalid(entry(['windows'], ai_platforms=['codex', 'cursor']), 'unknown_platform:cursor')

    def test_non_string_item(self):
        self.assertInvalid(entry(['windows'], ai_platforms=[1]), 'unknown_platform')

    def test_wrong_case_is_unknown(self):
        self.assertInvalid(entry(['windows'], ai_platforms=['Codex']), 'unknown_platform')

    def test_duplicate(self):
        self.assertInvalid(entry(['windows'], ai_platforms=['codex', 'codex']), 'duplicate')

    def test_null(self):
        self.assertInvalid(entry(['windows'], ai_platforms=None), 'not_a_list')

    def test_entry_not_an_object(self):
        self.assertInvalid(['windows'], 'entry_not_object')

    def test_execution_platforms_string_would_substring_match(self):
        self.assertInvalid({'execution_platforms': 'windows'}, 'execution_platforms_not_list')

    def test_unknown_ai_platform_filter(self):
        with self.assertRaisesRegex(ValueError, 'ai_platform_unknown'):
            skills_for_ai_platform(REAL, 'cursor')


class DeclarationLint(unittest.TestCase):
    def manifest(self, **skills):
        return {'skills': skills}

    def test_claude_needs_the_wsl_publisher(self):
        m = self.manifest(a=entry(['windows'], False, ai_platforms=['claude']))
        self.assertEqual(ai_platform_declaration_problems(m), ['claude_requires_managed_wsl:a'])

    def test_codex_and_opencode_need_windows(self):
        m = self.manifest(a=entry(['wsl'], True, ai_platforms=['codex', 'opencode']))
        self.assertEqual(ai_platform_declaration_problems(m),
                         ['codex_requires_windows:a', 'opencode_requires_windows:a'])

    def test_clean_manifest(self):
        m = self.manifest(a=entry(['windows', 'wsl'], True), b=entry(['windows']))
        self.assertEqual(ai_platform_declaration_problems(m), [])

    def test_defaults_block_must_list_the_same_platforms(self):
        m = {'skills': {}, 'ai_platform_defaults': {'platforms': ['codex']}}
        self.assertEqual(ai_platform_declaration_problems(m), ['ai_platform_defaults.platforms_mismatch'])
        m['ai_platform_defaults'] = 'text'
        self.assertEqual(ai_platform_declaration_problems(m), ['ai_platform_defaults.platforms_mismatch'])


class RealManifest(unittest.TestCase):
    def test_version_and_defaults_block(self):
        self.assertEqual(REAL['schema_version'], 2)
        self.assertEqual(REAL['ai_platform_defaults']['platforms'], list(AI_PLATFORMS))
        for platform in AI_PLATFORMS:
            self.assertTrue(REAL['ai_platform_defaults']['rules'][platform])

    def test_every_entry_resolves_and_is_consistent(self):
        for name, item in REAL['skills'].items():
            ai_platforms_for(item, name)
        self.assertEqual(ai_platform_declaration_problems(REAL), [])

    def test_playwright_browser_control_is_codex_only(self):
        item = REAL['skills']['playwright-browser-control']
        self.assertEqual(item['ai_platforms'], ['codex'])
        self.assertEqual(ai_platforms_for(item), ['codex'])
        self.assertTrue(item['managed_wsl'])  # publisher scope is unchanged

    def test_explicit_values_only_where_the_derivation_differs(self):
        for name, item in REAL['skills'].items():
            if 'ai_platforms' in item:
                derived = ai_platforms_for({k: v for k, v in item.items() if k != 'ai_platforms'}, name)
                self.assertNotEqual(derived, ai_platforms_for(item, name), name + ' has a redundant explicit value')

    def test_claude_is_the_managed_set_minus_the_excluded_one(self):
        claude = set(skills_for_ai_platform(REAL, 'claude'))
        self.assertEqual(claude, set(REAL['managed_wsl_order']) - {'playwright-browser-control'})

    def test_codex_matches_windows_declarations_and_codebuddy_is_empty(self):
        windows = {n for n, e in REAL['skills'].items() if 'windows' in e['execution_platforms']}
        self.assertEqual(set(skills_for_ai_platform(REAL, 'codex')), windows)
        self.assertEqual(skills_for_ai_platform(REAL, 'codebuddy'), [])

    def test_publisher_scope_keys_are_untouched(self):
        self.assertEqual(len(REAL['managed_wsl_order']), 18)
        managed = {n for n, e in REAL['skills'].items() if e['managed_wsl']}
        self.assertEqual(managed, set(REAL['managed_wsl_order']))

    def test_old_readers_still_work_with_version_two(self):
        item = require_skill_platform('playwright-browser-control', REAL, 'wsl')
        self.assertEqual(item['ai_platforms'], ['codex'])
        with self.assertRaisesRegex(ValueError, 'skill_platform_unsupported'):
            require_skill_platform('wsl-backup-audit', REAL, 'wsl')


class ListingCli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(SCRIPTS / 'skill_platforms.py'), *args],
                              capture_output=True, text=True, encoding='utf-8')

    def test_lists_declared_skills_for_one_platform(self):
        done = self.run_cli('--ai-platform', 'claude')
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout)
        self.assertEqual(data['ai_platform'], 'claude')
        self.assertEqual(data['skills'], skills_for_ai_platform(REAL, 'claude'))
        self.assertEqual(data['count'], len(data['skills']))
        self.assertNotIn('playwright-browser-control', data['skills'])

    def test_codex_listing_marks_explicit_entries(self):
        data = json.loads(self.run_cli('--ai-platform', 'codex').stdout)
        self.assertIn('playwright-browser-control', data['explicit'])

    def test_derived_and_explicit_lists_are_not_swapped(self):
        codex = json.loads(self.run_cli('--ai-platform', 'codex').stdout)
        self.assertEqual(codex['explicit'], ['playwright-browser-control'])
        self.assertNotIn('playwright-browser-control', codex['derived_from_defaults'])
        self.assertEqual(sorted(codex['explicit'] + codex['derived_from_defaults']), sorted(codex['skills']))
        claude = json.loads(self.run_cli('--ai-platform', 'claude').stdout)
        self.assertEqual(claude['explicit'], [])
        self.assertEqual(claude['derived_from_defaults'], claude['skills'])

    def test_unknown_platform_and_mixed_modes_fail(self):
        self.assertNotEqual(self.run_cli('--ai-platform', 'cursor').returncode, 0)
        self.assertNotEqual(self.run_cli('--ai-platform', 'codex', '--skill', 'github-flow').returncode, 0)

    def test_existing_preflight_output_is_unchanged(self):
        done = self.run_cli('--skill', 'github-flow')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)['skills_checked'], ['github-flow'])


if __name__ == '__main__':
    unittest.main()
