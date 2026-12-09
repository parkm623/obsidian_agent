import tempfile
import unittest
from pathlib import Path

from obsidian_agent.notes import extract_links, extract_tags, note_path, frontmatter, frontmatter_text, extract_aliases
from obsidian_agent.services import resolve_wiki_link


class LinkEdgeCases(unittest.TestCase):
    def test_created_metadata_has_status_date_and_roundtrips_special_tags(self):
        tags = ['한글', 'design: v2', '[draft]', 'a"b', "a'b", 'a,b', 'a\\b']
        content = frontmatter(tags) + '# Body\n'
        self.assertIn('status: active', frontmatter_text(content))
        self.assertRegex(frontmatter_text(content), r'updated: \d{4}-\d{2}-\d{2}')
        self.assertRegex(frontmatter_text(content), r'date: \d{4}-\d{2}-\d{2}')
        self.assertEqual(extract_tags(content), sorted(tags))

    def test_quoted_alias_commas_do_not_invent_aliases(self):
        self.assertEqual(extract_aliases('---\naliases: ["Design, v2", \'Owner\'\'s, note\']\n---\n'), ['Design, v2', "Owner's, note"])

    def test_inline_code_does_not_create_graph_edges_or_tags(self):
        content = 'Example `[[Fake]] #fake` and ``a ` [[Also fake]] #other``; [[Real]] #real'
        self.assertEqual(extract_links(content), ['Real'])
        self.assertEqual(extract_tags(content), ['real'])

    def test_unclosed_code_marker_does_not_hide_real_links(self):
        self.assertEqual(extract_links('Unclosed ` marker and [[Real]]'), ['Real'])

    def test_root_absolute_targets_do_not_resolve_suffix_matches(self):
        notes = [{'title': 'other/docs/Note', 'aliases': []}]
        result = resolve_wiki_link('/docs/Note', 'Source', notes)
        self.assertFalse(result['resolved'])
        self.assertEqual(result['candidates'], [])
        self.assertTrue(resolve_wiki_link('docs/Note', 'Source', notes)['resolved'])
        notes.append({'title': 'docs/Note', 'aliases': []})
        self.assertEqual(resolve_wiki_link('/docs/Note', 'Source', notes)['target'], 'docs/Note')

    def test_note_paths_reject_agent_and_obsidian_control_folders(self):
        with tempfile.TemporaryDirectory() as temporary:
            vault = Path(temporary).resolve()
            for title in ('.obsidian_agent/backups/snapshot', '.obsidian/config', '.OBSIDIAN_AGENT/audit'):
                with self.subTest(title=title), self.assertRaises(ValueError):
                    note_path(title, vault)
            self.assertEqual(note_path('Archive/Note', vault), vault / 'Archive/Note.md')


if __name__ == '__main__':
    unittest.main()
