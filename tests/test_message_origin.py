from tests.record_helpers import RecordCase
from obsidian_agent.record_context import build_context
from obsidian_agent.record_views import project_records, locate_message
from obsidian_agent.record_api import RecordingService
from obsidian_agent.project_notes import ProjectNotes

AUTO = ('This is an app-generated request for a suggested next user message. '
        'The user did not write this message.\n\nPredict the next message: AUTO_ONLY')


class OriginTests(RecordCase):
    def test_legacy_hook_migration_is_classified(self):
        from obsidian_agent.message_origin import classify_messages
        rows = []
        for role, text in [('user', AUTO), ('assistant', 'MIGRATED_AUTO')]:
            source = self.source(str(len(rows)))
            source.update(kind='migration', turn_id='legacy-turn', event_name='UserPromptSubmit' if role == 'user' else 'Stop',
                          legacy_ref={'event_seq': len(rows), 'raw_sha256': 'a' * 64})
            source['messages'][0].update(role=role, text=text)
            rows.append(dict(sequence=len(rows), record_id=str(len(rows)), source=source))
        self.assertTrue(all(item['excluded_from_context'] for item in classify_messages(rows).values()))

    def test_missing_prompt_and_session_start_clear_fallback(self):
        from obsidian_agent.message_origin import classify_messages
        for boundary in ('UserPromptSubmit', 'SessionStart'):
            rows = []
            for event, role, text in [('UserPromptSubmit', 'user', AUTO), (boundary, None, None),
                                      ('Stop', 'assistant', 'GENUINE_REPLY')]:
                source = self.source(str(len(rows)))
                source.update(event_name=event, turn_id=None)
                source['messages'] = [] if role is None else [dict(message_id='m', role=role, text=text)]
                rows.append(dict(sequence=len(rows), record_id=str(len(rows)), source=source))
            self.assertFalse(classify_messages(rows)[('2', 'm')]['excluded_from_context'])

    def add(self, text, role='user', session='s1', turn=None):
        source = self.source(str(len(self.store.list())))
        source.update(session_id=session, turn_id=turn, event_name='UserPromptSubmit' if role == 'user' else 'Stop')
        source['messages'][0].update(text=text, role=role)
        return self.store.append(text.encode(), source)

    def test_prediction_pair_preserved_but_excluded_from_context_and_decisions(self):
        prompt = self.add(AUTO, turn='p')
        reply = self.add('{"suggestion":"PROPOSED_ONLY"}', 'assistant', turn='p')
        real = self.add('I accept this change', turn='real')
        before = {r['record_id']: self.store.read(r['record_id'])[1] for r in self.store.list()}
        project_records(self.vault, self.reg['project_id'])
        context = build_context(self.vault, self.reg['project_id'])
        self.assertNotIn('AUTO_ONLY', context['text'])
        self.assertNotIn('PROPOSED_ONLY', context['text'])
        self.assertIn('I accept this change', context['text'])
        self.assertEqual(context['excluded_generated_messages'], 2)
        for row in (prompt, reply):
            target = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')
            text = (self.vault / target['note_path']).read_text(encoding='utf-8')
            self.assertIn('자동 생성 · 다음 질문 추천', text)
            with self.assertRaisesRegex(ValueError, 'generated'):
                ProjectNotes(self.vault, self.reg['project_id']).record_decision('not approved', [dict(record_id=row['record_id'], message_id='m1')])
        self.assertEqual(before, {r['record_id']: self.store.read(r['record_id'])[1] for r in self.store.list()})
        read = RecordingService(self.vault).read(self.reg['project_id'], prompt['record_id'])
        self.assertEqual(read['message_classification']['m1']['kind'], 'app_suggestion')

    def test_heartbeat_pair_excluded_but_real_followup_remains(self):
        self.add('<heartbeat><automation_id>job</automation_id><instructions>AUTO_JOB</instructions></heartbeat>')
        self.add('AUTOMATED_RESULT', 'assistant')
        self.add('Please change the backup time')
        self.add('Will change it', 'assistant')
        context = build_context(self.vault, self.reg['project_id'])
        self.assertNotIn('AUTO_JOB', context['text'])
        self.assertNotIn('AUTOMATED_RESULT', context['text'])
        self.assertIn('Please change the backup time', context['text'])
        self.assertIn('Will change it', context['text'])

    def test_quotes_json_and_other_sessions_are_not_blanket_filtered(self):
        self.add(AUTO, session='auto', turn='a')
        self.add('Quoted example:\n' + AUTO, session='human', turn='h')
        self.add('{"suggestion":"human supplied JSON"}', session='human', turn='json')
        self.add('Different session answer', 'assistant', session='other', turn='a')
        self.add('Unknown turn answer', 'assistant', session='auto', turn='unmatched')
        context = build_context(self.vault, self.reg['project_id'])
        self.assertIn('Quoted example', context['text'])
        self.assertIn('human supplied JSON', context['text'])
        self.assertIn('Different session answer', context['text'])
        self.assertIn('Unknown turn answer', context['text'])

    def test_interleaved_turns_follow_matching_prompt_not_latest_session_prompt(self):
        self.add(AUTO, turn='a')
        self.add('Real instruction', turn='b')
        self.add('AUTO_LATE', 'assistant', turn='a')
        self.add('HUMAN_REPLY', 'assistant', turn='b')
        context = build_context(self.vault, self.reg['project_id'])
        self.assertNotIn('AUTO_LATE', context['text'])
        self.assertIn('HUMAN_REPLY', context['text'])
