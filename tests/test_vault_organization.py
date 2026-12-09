from pathlib import Path
from tests.record_helpers import RecordCase
from obsidian_agent.record_io import encoded, read_json
from obsidian_agent.record_views import project_records, locate_message, message_key


class VaultOrganizationTests(RecordCase):
    def organize(self):
        import obsidian_agent.vault_organization as module
        return module.organize_vault(self.vault, [self.reg['project_id']])

    def fixture(self):
        row = self.store.append(b'original', self.source())
        project_records(self.vault, self.reg['project_id'])
        m = read_json(self.store.root / 'views.json')
        old = self.store.area / '대화/2020-01-01.md'
        m['messages'][message_key(row['record_id'], 'm1')] = dict(note_path=old.relative_to(self.vault).as_posix(), heading='message-old')
        (self.store.root / 'views.json').write_bytes(encoded(m))
        project_records(self.vault, self.reg['project_id'])
        with old.open('a', encoding='utf8') as f: f.write('직접 메모 🧪\n')
        topic = self.store.area / '주제/참고.md'
        topic.parent.mkdir()
        address = old.relative_to(self.vault).with_suffix('').as_posix()
        topic.write_text('직접 쓴 내용\n[[' + address + '#message-old|출처]]\n`[[' + address + ']]`\n```\n[[' + address + ']]\n```\n', encoding='utf8')
        other = self.vault / '다른 메모.md'
        other.write_text('[[' + topic.relative_to(self.vault).with_suffix('').as_posix() + ']]\n', encoding='utf8')
        return row, old, topic, other

    def test_archives_obsolete_notes_preserves_sources_and_survives_next_projection(self):
        row, old, topic, other = self.fixture()
        original = self.store.read(row['record_id'])
        result = self.organize()
        archived = self.store.area / '이전 자료/이전 대화 주소/2020-01-01.md'
        archived_topic = self.store.area / '이전 자료/주제/참고.md'
        self.assertFalse(old.exists())
        self.assertFalse(topic.exists())
        self.assertIn('직접 메모 🧪', archived.read_text(encoding='utf8'))
        body = archived_topic.read_text(encoding='utf8')
        self.assertIn('직접 쓴 내용', body)
        self.assertIn('이전 자료/이전 대화 주소/2020-01-01#message-old', body)
        self.assertIn('`[[projects/demo/대화/2020-01-01]]`', body)
        self.assertIn('```\n[[projects/demo/대화/2020-01-01]]\n```', body)
        self.assertIn('이전 자료/주제/참고', other.read_text(encoding='utf8'))
        self.assertEqual(original, self.store.read(row['record_id']))
        self.store.append(b'next', self.source('t2'))
        self.assertFalse(project_records(self.vault, self.reg['project_id'])['conflicts'])
        self.assertFalse(old.exists())
        self.assertEqual(len(list((self.store.area / '대화').glob('*.md'))), 1)
        locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')
        self.assertEqual(self.organize()['moved'], {})
        self.assertTrue(result['snapshot'])

    def test_destination_collision_stops_before_retiring_any_note(self):
        _, old, topic, _ = self.fixture()
        target = self.store.area / '이전 자료/주제/참고.md'
        target.parent.mkdir(parents=True)
        target.write_text('다른 메모', encoding='utf8')
        with self.assertRaisesRegex(ValueError, 'collision'):
            self.organize()
        self.assertTrue(old.exists())
        self.assertTrue(topic.exists())
        self.assertEqual(target.read_text(encoding='utf8'), '다른 메모')

    def test_relative_markdown_and_wikilink_extensions_follow_moved_notes(self):
        _, old, topic, other = self.fixture()
        other.write_text('[참고](projects/demo/주제/참고.md)\n[[projects/demo/주제/참고.md]]\n', encoding='utf8')
        topic.write_text('[대화](../대화/2020-01-01.md#message-old)\n[[../대화/2020-01-01.md#message-old]]\n[home](../프로젝트.md)\n', encoding='utf8')
        self.organize()
        from urllib.parse import unquote
        external = unquote(other.read_text(encoding='utf8'))
        self.assertIn('(projects/demo/이전 자료/주제/참고.md)', external)
        self.assertIn('[[projects/demo/이전 자료/주제/참고.md]]', external)
        archived = self.store.area / '이전 자료/주제/참고.md'
        body = unquote(archived.read_text(encoding='utf8'))
        self.assertIn('(../이전 대화 주소/2020-01-01.md#message-old)', body)
        self.assertIn('[[projects/demo/이전 자료/이전 대화 주소/2020-01-01.md#message-old]]', body)
        self.assertIn('[home](../../프로젝트.md)', body)

    def test_hidden_topic_is_left_in_place_without_partial_migration(self):
        _, old, topic, _ = self.fixture()
        hidden = topic.with_name('.hidden.md')
        hidden.write_text('private untouched', encoding='utf8')
        self.organize()
        self.assertEqual(hidden.read_text(encoding='utf8'), 'private untouched')
        self.assertFalse(old.exists())
        self.assertFalse(topic.exists())

    def test_unselected_generated_conversation_is_not_rewritten(self):
        _, _, topic, _ = self.fixture()
        repo2 = self.root / 'repo2'; repo2.mkdir()
        reg2 = self.registry.register(str(repo2), 'other', ['codex'])
        from obsidian_agent.record_store import RecordStore
        other = RecordStore(self.vault, reg2['project_id'])
        source = self.source('other')
        source['messages'][0]['text'] = '[literal](projects/demo/주제/참고.md)'
        r = other.append(b'literal', source)
        project_records(self.vault, reg2['project_id'])
        location = locate_message(self.vault, reg2['project_id'], r['record_id'], 'm1')
        path = self.vault / location['note_path']; before = path.read_bytes()
        manifest = read_json(other.root / 'views.json')
        home = other.area / '프로젝트.md'
        key = home.relative_to(self.vault).as_posix()
        entry = manifest['files'][key]
        addition = '\n[[projects/demo/주제/참고]]\n'
        body = home.read_text(encoding='utf8')
        updated = entry['generated'].replace('<!-- end-record-view -->', addition + '<!-- end-record-view -->')
        home.write_text(body.replace(entry['generated'], updated), encoding='utf8')
        entry['generated'] = updated
        (other.root / 'views.json').write_bytes(encoded(manifest))
        home_before = home.read_bytes()
        self.organize()
        self.assertEqual(before, path.read_bytes())
        self.assertEqual(home_before, home.read_bytes())
        self.assertFalse(project_records(self.vault, reg2['project_id'])['conflicts'])

    def test_indented_code_links_are_literal(self):
        from obsidian_agent.vault_organization import retarget
        text = '    [[projects/demo/주제/참고]]\n\t[example](projects/demo/주제/참고.md)\n'
        self.assertEqual(retarget(text, {'projects/demo/주제/참고':'projects/demo/이전 자료/주제/참고'}), text)

    def test_table_wikilink_escaped_alias_separator_is_retargeted(self):
        from obsidian_agent.vault_organization import retarget
        self.assertEqual(retarget('| [[projects/demo/주제/참고\\|참고]] |',
                                  {'projects/demo/주제/참고':'projects/demo/이전 자료/주제/참고'}),
                         '| [[projects/demo/이전 자료/주제/참고\\|참고]] |')

    def test_manual_edit_inside_generated_region_is_not_overwritten(self):
        _, old, _, _ = self.fixture()
        old.write_text(old.read_text(encoding='utf8').replace('채팅별', '사람이 수정한'), encoding='utf8')
        with self.assertRaises(ValueError): self.organize()
        self.assertIn('사람이 수정한', old.read_text(encoding='utf8'))
