import hashlib
import json
import tempfile
import unittest
import multiprocessing
from pathlib import Path

from obsidian_agent.conversations import ConversationArchive


def chat(text='Synthetic question', extra=None):
    return [{'id': 'demo-chat', 'title': 'Synthetic work', 'current_node': 'b',
             'mapping': {'a': {'parent': None, 'children': ['b', 'c'], 'message': {
                 'id': 'm1', 'author': {'role': 'user'}, 'content': {'parts': [text]}}},
                         'b': {'parent': 'a', 'children': [], 'message': {
                             'id': 'm2', 'author': {'role': 'assistant'},
                             'content': {'parts': ['Proposal only', {'asset_pointer': 'not-included'}]}}},
                         'c': {'parent': 'a', 'children': [], 'message': {
                             'id': 'm3', 'author': {'role': 'assistant'}, 'content': {'parts': ['Other branch']}}}},
             'future_field': extra}]


def import_worker(vault, source, ready, start, results):
    ready.put(True)
    start.wait(10)
    results.put(ConversationArchive(vault).import_file(source, 'chatgpt')['conversations'][0]['status'])


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.vault = self.root / 'vault'
        self.vault.mkdir()
        self.archive = ConversationArchive(self.vault)
        self.source = self.root / 'conversations.json'

    def tearDown(self):
        self.temp.cleanup()

    def write(self, data):
        self.source.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return self.source.read_bytes()

    def test_lossless_branch_provenance_and_no_duplicate(self):
        original = self.write(chat(extra={'unknown': [1, 2]}))
        result = self.archive.import_file(str(self.source), 'chatgpt')
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual((self.vault / result['raw_path']).read_bytes(), original)
        self.assertEqual(result['input_sha256'], hashlib.sha256(original).hexdigest())
        note = self.vault / result['conversations'][0]['markdown_path']
        rendered = note.read_text(encoding='utf-8')
        for value in ('m1', 'm2', 'm3', 'Other branch', '/0/mapping/c/message', 'current_node', '검증'):
            self.assertIn(value, rendered)
        self.assertTrue(result['conversations'][0]['warnings'])
        note.write_text(rendered + '\nMANUAL EDIT', encoding='utf-8')
        again = self.archive.import_file(str(self.source), 'chatgpt')
        self.assertEqual(again['conversations'][0]['status'], 'unchanged')
        self.assertEqual(len(self.archive.list_conversations()), 1)
        self.assertIn('MANUAL EDIT', note.read_text(encoding='utf-8'))

    def test_changed_revision_keeps_previous_and_manual_edits(self):
        original = self.write(chat())
        first = self.archive.import_file(str(self.source), 'chatgpt')
        old = self.vault / first['conversations'][0]['markdown_path']
        old.write_text('manual', encoding='utf-8')
        self.write(chat('New synthetic question'))
        second = self.archive.import_file(str(self.source), 'chatgpt')
        self.assertNotEqual(first['conversations'][0]['markdown_path'], second['conversations'][0]['markdown_path'])
        self.assertEqual(old.read_text(encoding='utf-8'), 'manual')
        self.assertEqual((self.vault / first['raw_path']).read_bytes(), original)
        self.assertEqual(len(self.archive.list_conversations()[0]['revisions']), 2)

    def test_claude_unknown_blocks_preserved_and_service_identity(self):
        raw = self.write([{'uuid': 'demo-chat', 'name': 'Synthetic Claude', 'chat_messages': [
            {'uuid': 'cm1', 'sender': 'human', 'text': 'Synthetic only', 'attachments': [{'name': 'demo.txt'}],
             'content': [{'type': 'text', 'text': 'Synthetic only'}, {'type': 'tool_use', 'input': {'x': 1}}]}]}])
        result = self.archive.import_file(str(self.source), 'claude')
        self.assertEqual((self.vault / result['raw_path']).read_bytes(), raw)
        self.assertTrue(result['conversations'][0]['warnings'])
        self.write(chat())
        self.archive.import_file(str(self.source), 'chatgpt')
        self.assertEqual(len(self.archive.list_conversations()), 2)

    def test_invalid_or_zip_input_has_no_archive_side_effects(self):
        self.write([{'id': 'no-mapping'}])
        with self.assertRaises(ValueError):
            self.archive.import_file(str(self.source), 'chatgpt')
        self.source = self.root / 'export.zip'
        self.source.write_bytes(b'PK')
        with self.assertRaises(ValueError):
            self.archive.import_file(str(self.source), 'chatgpt')
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_traversal_id_never_becomes_a_path(self):
        data = chat()
        data[0]['id'] = '../../escape'
        self.write(data)
        result = self.archive.import_file(str(self.source), 'chatgpt')
        self.assertTrue((self.vault / result['raw_path']).resolve().is_relative_to(self.vault))
        self.assertTrue((self.vault / result['conversations'][0]['markdown_path']).resolve().is_relative_to(self.vault))

    def test_reordered_export_retains_new_raw_origin_without_new_revision(self):
        data = chat()
        other = chat('Other conversation')[0]
        other['id'] = 'other'
        self.write(data + [other])
        first = self.archive.import_file(str(self.source), 'chatgpt')
        self.write([other] + data)
        second = self.archive.import_file(str(self.source), 'chatgpt')
        self.assertNotEqual(first['raw_path'], second['raw_path'])
        self.assertTrue(all(item['status'] == 'unchanged' for item in second['conversations']))
        entry = next(item for item in self.archive.list_conversations() if item['conversation_id'] == 'demo-chat')
        self.assertEqual(len(entry['revisions']), 1)
        self.assertEqual({item['pointer'] for item in entry['revisions'][0]['origins']}, {'/0', '/1'})

    def test_raw_archive_corruption_is_not_overwritten(self):
        self.write(chat())
        result = self.archive.import_file(str(self.source), 'chatgpt')
        raw_path = self.vault / result['raw_path']
        raw_path.write_bytes(b'corrupted')
        with self.assertRaises(ValueError):
            self.archive.import_file(str(self.source), 'chatgpt')
        self.assertEqual(raw_path.read_bytes(), b'corrupted')

    def test_two_processes_import_one_revision(self):
        self.write(chat())
        mp = multiprocessing.get_context('spawn')
        ready, results, start = mp.Queue(), mp.Queue(), mp.Event()
        processes = [mp.Process(target=import_worker, args=(str(self.vault), str(self.source), ready, start, results)) for _ in range(2)]
        try:
            for process in processes:
                process.start()
            for _ in processes:
                ready.get(timeout=15)
            start.set()
            self.assertEqual(sorted(results.get(timeout=15) for _ in processes), ['created', 'unchanged'])
            for process in processes:
                process.join(15)
                self.assertEqual(process.exitcode, 0)
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join()
            ready.close()
            results.close()
        self.assertEqual(len(self.archive.list_conversations()[0]['revisions']), 1)

    def test_duplicate_json_keys_and_duplicate_conversations_rejected(self):
        self.source.write_text('[{"id":"x","id":"y","mapping":{}}]', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.archive.import_file(str(self.source), 'chatgpt')
        self.write(chat() + chat())
        with self.assertRaises(ValueError):
            self.archive.import_file(str(self.source), 'chatgpt')

    def test_imported_markdown_images_html_and_fences_are_inert(self):
        payload = '```\n![tracking](https://example.invalid/pixel)\n<img src="https://example.invalid/other">\n```'
        data = chat(payload)
        data[0]['title'] = '![title](https://example.invalid/title)'
        self.write(data)
        result = self.archive.import_file(str(self.source), 'chatgpt')
        text = (self.vault / result['conversations'][0]['markdown_path']).read_text(encoding='utf-8')
        self.assertIn('````\n' + payload + '\n````', text)
        in_fence = 0
        for line in text.splitlines():
            if line and set(line) == {'`'}:
                if not in_fence:
                    in_fence = len(line)
                elif len(line) >= in_fence:
                    in_fence = 0
            if 'https://' in line:
                self.assertTrue(in_fence, 'Remote content must only occur inside inert code fences')
    def test_high_precision_json_numbers_produce_distinct_revisions(self):
        template = json.dumps(chat(extra={'score': 'NUMBER'}))
        self.source.write_text(template.replace('"NUMBER"', '9007199254740992.0'), encoding='utf-8')
        first = self.archive.import_file(str(self.source), 'chatgpt')
        self.source.write_text(template.replace('"NUMBER"', '9007199254740993.0'), encoding='utf-8')
        second = self.archive.import_file(str(self.source), 'chatgpt')
        self.assertNotEqual(first['conversations'][0]['revision'], second['conversations'][0]['revision'])
        self.assertEqual(second['conversations'][0]['status'], 'created')

    def test_numeric_ids_rejected_and_numeric_parts_are_not_text(self):
        self.source.write_text(json.dumps(chat()).replace('"id": "demo-chat"', '"id": 1.0'), encoding='utf-8')
        with self.assertRaises(ValueError):
            self.archive.import_file(str(self.source), 'chatgpt')
        data = chat()
        data[0]['mapping']['a']['message']['content']['parts'] = [12.34]
        self.write(data)
        result = self.archive.import_file(str(self.source), 'chatgpt')
        rendered = (self.vault / result['conversations'][0]['markdown_path']).read_text(encoding='utf-8')
        self.assertNotIn('12.34', rendered)
        self.assertTrue(any('a' in warning and '비텍스트' in warning for warning in result['conversations'][0]['warnings']))
