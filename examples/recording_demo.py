"""Generate a new synthetic vault; never load the live vault configuration."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from obsidian_agent.record_api import RecordingService
from obsidian_agent.record_hooks import RecordHookAdapter
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_context import build_context
from obsidian_agent.project_notes import ProjectNotes
from obsidian_agent.record_views import project_records, locate_message
from obsidian_agent.record_io import atomic, encoded


def run(output):
    output = Path(output).absolute()
    output.mkdir(parents=True, exist_ok=False)
    vault, repo = output / 'vault', output / 'project'
    vault.mkdir()
    repo.mkdir()
    service = RecordingService(vault)
    reg = service.register(str(repo), '기록-데모', ['codex', 'claude'])
    originals = []
    for client, session, event, field, text in [
        ('codex', 'first-chat', 'UserPromptSubmit', 'prompt', 'SYNTHETIC USER: 원문과 그래프를 보존해줘.'),
        ('codex', 'first-chat', 'Stop', 'last_assistant_message', 'SYNTHETIC AI: 프로젝트 노트에 연결합니다.'),
        ('claude', 'new-chat', 'UserPromptSubmit', 'prompt', 'SYNTHETIC USER: 앞선 결정에서 이어가자.')]:
        raw = encoded(dict(cwd=str(repo), session_id=session, hook_event_name=event, turn_id=session, **{field: text}))
        originals.append(raw)
        RecordHookAdapter(vault).handle(raw, client)
    store = RecordStore(vault, reg['project_id'])
    rows = store.list()
    assert [store.read(r['record_id'])[1] for r in rows] == originals
    target = locate_message(vault, reg['project_id'], rows[0]['record_id'], 'prompt')
    notes = ProjectNotes(vault, reg['project_id'])
    topic = notes.create_topic('원문 보존')
    decision = notes.record_decision('대화를 보존하고 네이티브 그래프로 연결한다.',
                                    [{'record_id': rows[0]['record_id'], 'message_id': 'prompt'}])
    notes.update_links(topic['path'], [target['note_path'], decision['path']], topic['content_hash'])
    projection = project_records(vault, reg['project_id'])
    assert not projection['conflicts']
    context = build_context(vault, reg['project_id'])
    assert 'SYNTHETIC USER' in context['text'] and 'SYNTHETIC AI' in context['text']
    report = dict(synthetic_only=True, project_id=reg['project_id'], storage=store.verify(),
                  projection_conflicts=projection['conflicts'], context_length=len(context['text']),
                  project_note=str(store.area / '프로젝트.md'), message_target=target,
                  real_client_hooks_verified=False, obsidian_ui_verified=False,
                  separate_backup_verified=False, migration_test='covered by test_record_migration')
    atomic(output / 'report.json', encoded(report))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', required=True)
    run(parser.parse_args().output_dir)
