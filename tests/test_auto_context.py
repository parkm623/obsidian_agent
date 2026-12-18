"""First user prompt, across original chats, with opt-in external scope."""
from unittest.mock import patch

from obsidian_agent.conversation_catalog import conversation_key
from obsidian_agent.daily_chat import flush, policy_path, read_note_context
from obsidian_agent.message_origin import SUGGESTION_PREFIX
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_io import atomic, encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.search_scope import group_read
from tests.record_helpers import RecordCase


class AutoContextTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.pid = self.reg['project_id']
        self.groups = ProjectGroups(self.vault)
        self.daily = policy_path(self.vault)
        atomic(self.daily, encoded({'sources': {}}))

    def add(self, session, text, store=None, client='codex', turn='1'):
        src = dict(self.source(turn), session_id=session, client=client)
        src['messages'][0]['text'] = text
        (store or self.store).append(encoded(src), src)
        return conversation_key(src)

    def project(self, name):
        path = self.root / name
        path.mkdir()
        reg = self.registry.register(str(path), name, ['codex', 'claude'])
        return RecordStore(self.vault, reg['project_id'])

    def prompt(self, session, text, client='codex', limit=8000, turn='1'):
        raw = encoded(dict(cwd=str(self.repo), session_id=session, turn_id=turn,
                           hook_event_name='UserPromptSubmit', prompt=text))
        result = RecordHookAdapter(self.vault, limit).handle(raw, client)
        return result.get('hookSpecificOutput', {}).get('additionalContext', '')

    def test_local_all_despite_selected_default_and_new_future_chat(self):
        chosen = self.add('a', '별자리 사자')
        self.add('b', '별자리 양', client='claude')
        group = self.groups.create('selected', [dict(project_id=self.pid, mode='selected',
                                                     source_conversation_ids=[chosen])])
        self.groups.set_default(self.pid, group['group_id'])
        self.add('c', '별자리 물병')
        text = self.prompt('new', '어떤 별자리를 고를까?')
        for name in ('사자', '양', '물병'):
            self.assertIn('별자리 ' + name, text)
        self.assertNotIn('고를까', text)
        self.assertFalse(self.prompt('new', '두 번째', turn='2'))
        with group_read(self.vault, project_id=self.pid) as scope:
            self.assertEqual([chat.entry['conversation_id'] for _, chat, _ in scope.sources()], [chosen])

    def test_relevant_hit_in_middle_of_old_record_beats_recent_chats(self):
        self.add('old', '가' * 2000 + '성운계획 결론은 청색' + '나' * 2000)
        for i in range(10):
            self.add(str(i), '최근 다른 대화입니다.' * 60)
        text = self.prompt('new', '성운계획은 어떻게 됐지?', 'claude', 512)
        self.assertIn('성운계획 결론은 청색', text)
        self.assertLessEqual(len(text), 512)

    def test_explicit_phase_finds_the_user_request_before_a_general_roadmap(self):
        self.add('work', '7차 개발에서 같은 프로젝트 전체를 참고해줘', turn='1')
        self.add('work', '7차 결과를 푸시해줘', turn='2')
        self.add('work', '17차 기본 검색 범위 다른 프로젝트 참고', turn='3')
        roadmap = dict(self.source('4'), event_name='Stop', session_id='work')
        roadmap['messages'][0].update(role='assistant', text='7차 기본 검색 범위 다른 프로젝트 참고 ' * 50)
        self.store.append(encoded(roadmap), roadmap)
        text = self.prompt('fresh', '7차 때 기본 검색 범위가 뭐였지? 다른 프로젝트 참고', limit=512)
        self.assertIn('7차 개발에서 같은 프로젝트 전체', text)
        self.assertLessEqual(len(text), 512)

    def test_version_match_is_centered_and_does_not_prefer_a_longer_version(self):
        self.add('one', '배포계획 ' + 'x' * 1500 + ' v2.1 결정은 금요일 ' + 'y' * 900)
        self.add('one', '배포계획 V2.10 일정은 월요일 ' * 60, turn='2')
        text = self.prompt('new', 'V2.1 배포계획 일정', limit=512)
        self.assertIn('v2.1 결정은 금요일', text)

    def test_match_in_question_keeps_its_answer_ahead_of_unrelated_messages(self):
        self.add('old', 'aurora 배포 요일은?')
        answer = dict(self.source(), event_name='Stop', session_id='old', turn_id='1')
        answer['messages'][0].update(text='금요일이야', role='assistant')
        self.store.append(encoded(answer), answer)
        self.add('newer', 'noise' * 150)
        text = self.prompt('new', 'Aurora 일정', limit=512)
        self.assertIn('aurora 배포 요일은?', text)
        self.assertIn('금요일이야', text)
        self.assertLess(text.index('배포'), text.index('금요일'))

    def test_latest_message_within_one_import_is_preferred_on_generic_query(self):
        source = dict(self.source(), kind='import', session_id='imported')
        source['messages'] = [dict(source['messages'][0], message_id=str(i), text=f'entry-{i} ' + 'x' * 600)
                              for i in range(4)]
        self.store.append(encoded(source), source)
        self.assertIn('entry-3', self.prompt('new', '계속해줘', limit=512))

    def test_shared_budget_keeps_a_representative_exchange_per_chat_when_possible(self):
        for i in range(13):
            session = f'session-{i}'
            src = dict(self.source(), client='claude', kind='import', session_id=session)
            src['messages'] = [dict(src['messages'][0], text=f'question-{i} ' + 'x' * 700),
                               dict(src['messages'][0], message_id='r', role='assistant',
                                    text=f'answer-{i} ' + 'y' * 700)]
            self.store.append(encoded(src), src)
        text = self.prompt('new', '이어서 진행해줘')
        self.assertLessEqual(len(text), 8000)
        for i in range(13):
            self.assertIn(f'question-{i} ', text)
            self.assertIn(f'answer-{i} ', text)

    def test_do_not_repeat_prompt_flushed_while_reading(self):
        from obsidian_agent.daily_chat import enqueue
        self.add('old', 'meteor decision')

        def save_before_read(store, source, raw):
            receipt = enqueue(store, source, raw)
            flush(self.vault, self.pid)
            return receipt

        with patch('obsidian_agent.daily_chat.enqueue', side_effect=save_before_read):
            text = self.prompt('fresh', 'meteor current question')
        self.assertIn('meteor decision', text)
        self.assertNotIn('meteor current question', text)

    def test_same_day_pending_in_memory_only_skip_self_automatic_and_retries(self):
        self.prompt('earlier', '오늘의 comet 값은 오렌지')
        self.prompt('earlier', '오늘의 comet 값은 오렌지')
        self.assertFalse(self.prompt('new', SUGGESTION_PREFIX + ' comet 비공개'))
        text = self.prompt('new', 'comet 확인해줘', 'codex', turn='2')
        self.assertEqual(text.count('comet 값은 오렌지'), 1)
        self.assertIn('저장 대기', text)
        self.assertNotIn('비공개', text)
        self.assertNotIn('확인해줘', text)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(flush(self.vault, self.pid)['processed'], 4)
        self.assertEqual(len(self.store.verified_rows()), 3)

    def test_existing_chat_uses_filtered_messages_and_keeps_memo(self):
        from obsidian_agent.conversation_access import list_conversations
        self.add('known', 'retired text')
        self.add('known', 'corrected version')
        self.add('known', SUGGESTION_PREFIX + ' automatic only', turn='2')
        flush(self.vault, self.pid)
        chat, = list_conversations(self.vault, self.pid)
        path = self.vault / chat['note_path']
        with path.open('a', encoding='utf-8') as stream:
            stream.write('\nmanual memo\n')
        before = path.read_bytes()
        text = self.prompt('known', '이어서 진행', turn='3')
        self.assertIn('manual memo', text)
        self.assertIn('corrected version', text)
        self.assertNotIn('retired text', text)
        self.assertNotIn('automatic only', text)
        self.assertEqual(path.read_bytes(), before)

    def test_saved_and_queued_auto_responses_never_reach_other_chats(self):
        self.add('old', 'snapshot visible')
        self.prompt('robot', SUGGESTION_PREFIX + ' snapshot hidden')
        response = encoded(dict(cwd=str(self.repo), session_id='robot', turn_id='1',
                                hook_event_name='Stop', last_assistant_message='snapshot automatic reply'))
        RecordHookAdapter(self.vault).handle(response, 'codex')
        for session in ('pre-flush', 'post-flush'):
            text = self.prompt(session, 'snapshot')
            self.assertIn('snapshot visible', text)
            self.assertNotIn('snapshot hidden', text)
            self.assertNotIn('snapshot automatic reply', text)
            flush(self.vault, self.pid)

    def linked(self):
        other = self.project('other')
        yes = self.add('yes', 'cobalt allowed', other)
        self.add('no', 'cobalt private', other)
        self.add('here', 'cobalt local')
        group = self.groups.create('link', [dict(project_id=self.pid, mode='all'),
                                             dict(project_id=other.project_id, mode='selected',
                                                  source_conversation_ids=[yes])])
        return other, group

    def test_external_pins_only_direct_default_no_transitive_access(self):
        other, group = self.linked()
        third = self.project('third')
        self.add('third', 'cobalt transitive', third)
        indirect = self.groups.create('other link', [dict(project_id=s.project_id, mode='all')
                                                      for s in (other, third)])
        self.groups.set_default(other.project_id, indirect['group_id'])
        before = self.prompt('before', 'cobalt 조회')
        self.assertIn('cobalt local', before)
        self.assertNotIn('allowed', before)
        self.groups.set_default(self.pid, group['group_id'])
        text = self.prompt('after', 'cobalt 조회')
        self.assertIn('cobalt allowed', text)
        self.assertNotIn('private', text)
        self.assertNotIn('transitive', text)
        reg = self.registry.get(other.project_id)
        self.registry.set_enabled(other.project_id, False, reg['revision'])
        self.assertNotIn('allowed', self.prompt('stopped', 'cobalt 조회'))

    def test_explicit_whole_project_and_removal_during_read(self):
        from obsidian_agent import search_scope
        other, _ = self.linked()
        group = self.groups.create('all', [dict(project_id=s.project_id, mode='all')
                                           for s in (self.store, other)])
        self.groups.set_default(self.pid, group['group_id'])
        first = read_note_context(self.vault, self.pid, 'first', 'claude', query='cobalt')
        self.assertIn('cobalt private', first['text'])
        original = search_scope.source_snapshot

        def remove_link(vault, pid, *args):
            if pid == other.project_id:
                self.groups.set_default(self.pid, None)
            return original(vault, pid, *args)

        with patch.object(search_scope, 'source_snapshot', side_effect=remove_link):
            text = self.prompt('new', 'cobalt')
        self.assertIn('cobalt local', text)
        self.assertNotIn('cobalt private', text)
        self.assertNotIn('cobalt allowed', text)

    def test_changed_source_identity_does_not_expand_external_selection(self):
        other, group = self.linked()
        self.groups.set_default(self.pid, group['group_id'])
        for session in ('no', 'yes'):
            src = dict(self.source('metadata'), session_id=session, messages=[],
                       conversation_url='https://example.test/merged', conversation_title='merged')
            other.append(encoded(src), src)
        text = self.prompt('new', 'cobalt')
        self.assertIn('cobalt local', text)
        self.assertNotIn('cobalt allowed', text)
        self.assertNotIn('cobalt private', text)

    def test_immediate_recording_ranks_old_matches_without_repeating_input(self):
        self.daily.unlink()
        self.add('old', 'oceanblue previous decision')
        self.add('recent', 'noise' * 350)
        text = self.prompt('fresh', 'oceanblue request', limit=800)
        self.assertIn('oceanblue previous decision', text)
        self.assertNotIn('oceanblue request', text)
        self.assertEqual(len(self.store.verified_rows()), 3)

    def test_unlink_during_formatting_discards_only_external_results(self):
        from obsidian_agent import auto_context
        other, group = self.linked()
        self.groups.set_default(self.pid, group['group_id'])
        render = auto_context._render

        def remove_default(*args):
            self.groups.set_default(self.pid, None)
            return render(*args)

        with patch.object(auto_context, '_render', side_effect=remove_default):
            text = self.prompt('new', 'cobalt')
        self.assertIn('cobalt local', text)
        self.assertNotIn('cobalt allowed', text)

    def test_context_failure_still_captures_prompt_and_can_retry(self):
        self.add('older', 'starlight prior')
        with patch.object(RecordStore, 'verified_rows', side_effect=ValueError('broken receipt')):
            self.assertFalse(self.prompt('new', 'starlight'))
        self.assertIn('starlight prior', self.prompt('new', 'starlight', turn='2'))
        self.assertEqual(flush(self.vault, self.pid)['processed'], 2)
