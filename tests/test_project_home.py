from tests.record_helpers import RecordCase
from obsidian_agent.record_api import RecordingService
from obsidian_agent.record_views import project_records, locate_message
from obsidian_agent.record_context import build_context
from obsidian_agent.shared_work import WorkStore
from obsidian_agent.record_layout import merge_project_home
from obsidian_agent.project_notes import ProjectNotes
from obsidian_agent.record_io import atomic


class ProjectHomeTests(RecordCase):
    def test_merge_keeps_scope_annotations_sources_and_rewrites_navigation(self):
        self.store.area.mkdir(parents=True)
        brief = self.store.area / 'brief.md'
        brief.write_text('# 목적\n\n선택 프로젝트만 보존.\n', encoding='utf-8')
        row = self.store.append(b'{}', self.source())
        project_records(self.vault, self.reg['project_id'])
        old = self.store.area / '개요.md'
        old.write_text(old.read_text(encoding='utf-8') + '\n사람의 메모\n', encoding='utf-8')
        topic = ProjectNotes(self.vault, self.reg['project_id']).create_topic('원문')
        atomic(self.vault/'README.md', b'[[projects/demo/brief|start]]')
        result = merge_project_home(self.vault, self.reg['project_id'], navigation_paths=['README.md'])
        home = self.store.area / '프로젝트.md'
        self.assertIn('선택 프로젝트만 보존.', home.read_text(encoding='utf-8'))
        self.assertIn('사람의 메모', home.read_text(encoding='utf-8'))
        self.assertIn('projects/demo/프로젝트', (self.vault/topic['path']).read_text(encoding='utf-8'))
        self.assertIn('projects/demo/프로젝트', (self.vault/'README.md').read_text(encoding='utf-8'))
        self.assertFalse(brief.exists())
        self.assertFalse(old.exists())
        self.assertTrue(result['snapshot'])
        self.assertEqual(self.store.read(row['record_id'])[1], b'{}')
        self.assertFalse(project_records(self.vault, self.reg['project_id'])['conflicts'])
        self.assertEqual(merge_project_home(self.vault, self.reg['project_id'])['moved'], [])

    def test_merge_refuses_manually_changed_generated_navigation(self):
        self.store.area.mkdir(parents=True)
        brief = self.store.area / 'brief.md'
        brief.write_text('# 목적\n', encoding='utf-8')
        project_records(self.vault, self.reg['project_id'])
        old = self.store.area / '개요.md'
        old.write_text('사람이 완전히 고친 내용', encoding='utf-8')
        with self.assertRaises(ValueError):
            merge_project_home(self.vault, self.reg['project_id'])
        self.assertTrue(brief.exists())
        self.assertEqual(old.read_text(encoding='utf-8'), '사람이 완전히 고친 내용')
        self.assertFalse((self.store.area/'프로젝트.md').exists())

    def test_unclaimed_source_remap_rejects_before_creating_home(self):
        self.store.area.mkdir(parents=True)
        brief = self.store.area / 'brief.md'
        brief.write_text('# 목적\n', encoding='utf-8')
        project_records(self.vault, self.reg['project_id'])
        state = WorkStore(self.vault).initialize('demo', '원문 보존', '대기', [], ['projects/demo/brief.md'])
        with self.assertRaises(ValueError):
            merge_project_home(self.vault, self.reg['project_id'], work_hash=state['content_hash'])
        self.assertFalse((self.store.area/'프로젝트.md').exists())
        self.assertTrue(brief.exists())

    def test_single_home_preserves_human_scope_and_restores_work(self):
        RecordingService(self.vault).register(str(self.repo), 'demo', ['codex', 'claude'])
        home = self.store.area / '프로젝트.md'
        self.assertTrue(home.exists())
        home.write_text('# 목표\n\n수집 범위는 사용자가 선택한 프로젝트.\n', encoding='utf-8')
        work = WorkStore(self.vault)
        work.initialize('demo', '원문 보존', '연결 검증 대기', ['실수신 확인'])
        row = self.store.append(b'{}', self.source())
        first = project_records(self.vault, self.reg['project_id'])
        self.assertFalse(first['conflicts'])
        home.write_text(home.read_text(encoding='utf-8').replace('수집 범위는', '첨부 제외. 수집 범위는') + '\n수동 메모\n', encoding='utf-8')
        source = self.source('tomorrow')
        source['messages'][0]['source_time'] = '2026-10-09T01:00:00Z'
        self.store.append(b'next', source)
        self.assertFalse(project_records(self.vault, self.reg['project_id'])['conflicts'])
        text = home.read_text(encoding='utf-8')
        self.assertIn('첨부 제외. 수집 범위는', text)
        self.assertIn('수동 메모', text)
        self.assertIn('hello', text)
        self.assertNotIn('연결 검증 대기', build_context(self.vault, self.reg['project_id'])['text'])
        self.assertEqual(work.context('demo')['current_status'], '연결 검증 대기')
        self.assertFalse((self.store.area / 'brief.md').exists())
        self.assertFalse((self.store.area / '개요.md').exists())
        target = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')
        self.assertTrue((self.vault / target['note_path']).exists())

    def test_renamed_project_home_keeps_work_context_and_new_links(self):
        RecordingService(self.vault).register(str(self.repo), 'demo', ['codex', 'claude'])
        work = WorkStore(self.vault)
        work.initialize('demo', '원문 보존', '연결 검증 대기', [])
        row = self.store.append(b'{}', self.source())
        project_records(self.vault, self.reg['project_id'])
        (self.store.area/'프로젝트.md').rename(self.store.area/'내 프로젝트.md')
        self.assertNotIn('연결 검증 대기', build_context(self.vault, self.reg['project_id'])['text'])
        self.assertFalse(project_records(self.vault, self.reg['project_id'])['conflicts'])
        self.assertNotIn('연결 검증 대기', build_context(self.vault, self.reg['project_id'])['text'])
        self.assertTrue(work.context('demo')['initialized'])
        topic = ProjectNotes(self.vault, self.reg['project_id']).create_topic('복원')
        self.assertIn('projects/demo/내 프로젝트|', (self.vault/topic['path']).read_text(encoding='utf-8'))
        daily = locate_message(self.vault, self.reg['project_id'], row['record_id'], 'm1')['note_path']
        project_records(self.vault, self.reg['project_id'])
        self.assertIn('projects/demo/내 프로젝트|', (self.vault/daily).read_text(encoding='utf-8'))
        RecordingService(self.vault).register(str(self.repo), 'demo', ['codex', 'claude'])
        self.assertFalse((self.store.area/'프로젝트.md').exists())

