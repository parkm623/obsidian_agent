import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from obsidian_agent import index, notes, services


class GraphSearchRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name)
        self.connect = lambda: index.connect(self.vault / '.obsidian_agent/index.sqlite3')

    def write(self, path, content):
        target = self.vault / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')
        return target

    def sync(self):
        result = services.sync_index(self.connect, index.ensure_schema, self.vault, {'.obsidian_agent'})
        self.assertTrue(result.startswith('OK:'), result)

    def test_extension_is_not_duplicated_and_collisions_never_reuse_existing_file(self):
        self.assertEqual(notes.note_path('nested/한글.md', self.vault), self.vault / 'nested/한글.md')
        first = self.write('same.md', 'first')
        second = notes.unique_path(first)
        second.write_text('second', encoding='utf-8')
        self.assertNotIn(notes.unique_path(first), {first, second})

    def test_korean_tags_and_fenced_examples(self):
        content = '#한글/태그 #valid\n```md\n#가짜 [[Fake]]\n```\n~~~\n[[AlsoFake]]\n~~~\n[[Real]]'
        self.assertEqual(notes.extract_tags(content), ['valid', '한글/태그'])
        self.assertEqual(notes.extract_links(content), ['Real'])

    def test_short_alias_relative_and_ambiguous_graph_targets(self):
        for path, text in {
            'P/source.md': '[[Unique]] [[../Q/Unique.md]] [[Shared]] [[별칭]] [[./Local]]',
            'Q/Unique.md': '---\naliases: [별칭]\n---\n',
            'P/Local.md': '', 'P/Shared.md': '', 'Q/Shared.md': '',
        }.items():
            self.write(path, text)
        self.sync()
        rows = services.get_indexed_note_rows(self.connect, index.ensure_schema)
        edges = services.build_note_graph(rows)['edges']
        self.assertEqual(sum(e['target'] == 'Q/Unique' and e['resolved'] for e in edges), 3)
        self.assertTrue(any(e['target'] == 'P/Local' and e['resolved'] for e in edges))
        ambiguous = next(e for e in edges if e['target'] == 'Shared')
        self.assertFalse(ambiguous['resolved'])
        self.assertEqual(ambiguous['candidates'], ['P/Shared', 'Q/Shared'])

    def test_ignore_rules_agree_and_korean_substring_is_searchable(self):
        self.write('visible.md', '프로젝트정리방법')
        self.write('.obsidian_agent/backups/hidden.md', '프로젝트정리방법')
        self.write('archive/hidden.md', '프로젝트정리방법')
        self.assertEqual(services.list_notes_in_vault(self.vault, {'archive'}), ['visible'])
        self.assertEqual(services.search_notes_in_vault('정리', self.vault, {'archive'}), ['visible'])
        self.sync()
        result = services.search_indexed_note_rows(self.connect, index.ensure_schema, '정리')
        self.assertIn({'title': 'visible', 'path': 'visible.md'}, result)

    def test_sync_preserves_legacy_relation_data(self):
        target = self.write('gone.md', 'content')
        self.sync()
        with closing(self.connect()) as conn:
            conn.execute("CREATE TABLE note_entities (note_path, note_title, entity_name, relation, created_at)")
            conn.execute("INSERT INTO note_entities VALUES ('gone.md', 'gone', 'entity', 'about', 'today')")
            conn.commit()
        target.unlink()
        self.sync()
        with closing(self.connect()) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM note_entities').fetchone()[0], 1)

    def test_database_failure_is_not_an_empty_success(self):
        def broken():
            raise sqlite3.OperationalError('unavailable')
        with self.assertRaises(sqlite3.OperationalError):
            services.get_indexed_note_rows(broken, index.ensure_schema)
        with self.assertRaises(sqlite3.OperationalError):
            services.search_indexed_note_rows(broken, index.ensure_schema, 'test')

    def test_resolver_reports_alias_collisions_and_does_not_escape_vault(self):
        rows = [
            {'title': 'P/One', 'aliases': ['shared']},
            {'title': 'Q/One', 'aliases': ['shared']},
            {'title': 'Q/Two', 'aliases': ['unique']},
        ]
        for target in ['One', 'shared']:
            result = services.resolve_wiki_link(target, 'P/Source', rows)
            self.assertTrue(result['ambiguous'])
            self.assertEqual(result['candidates'], ['P/One', 'Q/One'])
        self.assertEqual(services.resolve_wiki_link('../Q/Two.md#Part|label', 'P/Source', rows)['target'], 'Q/Two')
        self.assertFalse(services.resolve_wiki_link('../../Q/Two', 'P/Source', rows)['resolved'])
        self.assertFalse(services.resolve_wiki_link('./Two', 'P/Source', rows)['resolved'])

    def test_fences_require_matching_character_and_length_to_close(self):
        text = '````md\n```\n[[hidden]] #hidden\n~~~~\n````\n[[visible]] #한글'
        self.assertEqual(notes.extract_links(text), ['visible'])
        self.assertEqual(notes.extract_tags(text), ['한글'])

    def test_literal_search_handles_quotes_and_fts_errors_without_hiding_data(self):
        self.write('literal.md', 'literal " quote and 한국어검색')
        self.sync()
        self.assertEqual(services.search_indexed_note_rows(self.connect, index.ensure_schema, '"'),
                         [{'title': 'literal', 'path': 'literal.md'}])

    def test_rebuild_carries_aliases_and_preserves_legacy_relations(self):
        target = self.write('before.md', '---\naliases:\n  - 별명\n  - other\n---\n')
        self.sync()
        rows = services.get_indexed_note_rows(self.connect, index.ensure_schema)
        self.assertEqual(rows[0]['aliases'], ['other', '별명'])
        with closing(self.connect()) as conn:
            conn.execute("CREATE TABLE note_entities (note_path, note_title, entity_name, relation, created_at)")
            conn.execute("INSERT INTO note_entities VALUES ('before.md', 'before', 'entity', 'about', 'today')")
            conn.commit()
        target.rename(self.vault / 'after.md')
        self.assertTrue(services.rebuild_index(self.connect, index.ensure_schema, self.vault, set()).startswith('OK:'))
        with closing(self.connect()) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM note_entities').fetchone()[0], 1)

    def test_sync_refreshes_parsed_metadata_even_with_unchanged_content_hash(self):
        self.write('same.md', '---\naliases: [별칭]\n---\n#한글\n```\n[[example]]\n```')
        self.sync()
        with closing(self.connect()) as conn:
            conn.execute("UPDATE notes SET aliases = '[]', tags = '[]', links = '[\"example\"]'")
            conn.commit()
        self.sync()
        row = services.get_indexed_note_rows(self.connect, index.ensure_schema)[0]
        self.assertEqual(row['aliases'], ['별칭'])
        self.assertEqual(row['tags'], ['한글'])
        self.assertEqual(row['links'], [])


if __name__ == '__main__':
    unittest.main()
