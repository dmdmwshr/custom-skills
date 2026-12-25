"""orca-operations-diagnostics probe: offline comparison and the optional online check (opener injected, no network)."""
from pathlib import Path
import importlib.util
import json
import sys
import unittest

sys.dont_write_bytecode = True
SPEC = importlib.util.spec_from_file_location(
    'orca_probe', Path(__file__).resolve().parents[2] / 'orca-operations-diagnostics' / 'scripts' / 'probe.py')
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)

INDEX = """# Orca
- [Settings reference](https://orca.dev/docs/settings): x ([raw markdown](https://orca.dev/docs/raw/settings))
- [Hot-swap](https://orca.dev/docs/agents/codex-hot-swap): y
- [Other site](https://example.invalid/docs/x): z
"""


class Resp:
    def __init__(self, text): self.text = text
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return self.text.encode()


def opener_for(mapping, seen=None):
    def opener(req, timeout=0):
        if seen is not None:
            seen.append((req.full_url, dict(req.headers)))
        value = mapping.get(req.full_url)
        if value is None:
            raise OSError('down')
        return Resp(value)
    return opener


class Online(unittest.TestCase):
    def test_counts_official_pages_only_and_reads_latest_tag(self):
        seen = []
        out = probe.online(opener_for({probe.DOCS_INDEX: INDEX, probe.LATEST_RELEASE: json.dumps({'tag_name': 'v1.4.311'})}, seen))
        self.assertEqual((out['docs_pages'], out['latest_release']), (2, 'v1.4.311'))   # settings、hot-swap；raw 页和站外链接不计
        self.assertEqual(len(out['docs_index_sha']), 12)
        for _, headers in seen:
            self.assertNotIn('Authorization', headers)
            self.assertEqual(headers.get('User-agent'), 'orca-doc-check/1.0')

    def test_excludes_raw_root_and_unknown_index(self):
        links = "[root](https://orca.dev/docs) [raw](https://orca.dev/docs/raw) [other](https://orca.dev/docsx)"
        self.assertEqual(probe.online(opener_for({probe.DOCS_INDEX: links}))["docs_pages"], 1)
        self.assertIsNone(probe.online(opener_for({probe.DOCS_INDEX: "invalid"}))["docs_pages"])

    def test_failures_are_unknown_not_zero(self):
        out = probe.online(opener_for({}))
        self.assertEqual(out, {'docs_pages': None, 'docs_index_sha': None, 'latest_release': None})
        out = probe.online(opener_for({probe.DOCS_INDEX: INDEX, probe.LATEST_RELEASE: 'not json'}))
        self.assertEqual((out['docs_pages'], out['latest_release']), (2, None))

    def test_index_hash_changes_when_a_page_is_added(self):
        a = probe.online(opener_for({probe.DOCS_INDEX: INDEX, probe.LATEST_RELEASE: '{}'}))
        b = probe.online(opener_for({probe.DOCS_INDEX: INDEX + '- [New](https://orca.dev/docs/new): n\n', probe.LATEST_RELEASE: '{}'}))
        self.assertNotEqual(a['docs_index_sha'], b['docs_index_sha'])
        self.assertEqual(b['docs_pages'], 3)


    def test_md_raw_links_are_not_counted_as_pages(self):
        index = ('- [Home](https://orca.dev/docs): h ([raw markdown](https://orca.dev/docs/index.md))\n'
                 '- [CLI](https://orca.dev/docs/cli/overview): c ([raw markdown](https://orca.dev/docs/cli/overview.md))\n')
        out = probe.online(opener_for({probe.DOCS_INDEX: index, probe.LATEST_RELEASE: '{}'}))
        self.assertEqual(out['docs_pages'], 2)


class Compare(unittest.TestCase):
    def test_reports_added_removed_and_online_changes(self):
        old = dict(commands=['a', 'b'], cli='1.4.310', docs_pages=74, latest_release='v1.4.310')
        new = dict(commands=['b', 'c'], cli='1.4.311', docs_pages=75, latest_release='v1.4.311')
        got = probe.compare(old, new)
        self.assertEqual((got['added'], got['removed']), (['c'], ['a']))
        self.assertEqual(got['changes'], {'cli': ['1.4.310', '1.4.311'], 'docs_pages': [74, 75], 'latest_release': ['v1.4.310', 'v1.4.311']})


if __name__ == '__main__':
    unittest.main()
