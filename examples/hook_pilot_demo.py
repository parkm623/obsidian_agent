"""Synthetic hook events only; does not install hooks or open real transcripts/vaults."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from obsidian_agent.shared_work import WorkStore
from obsidian_agent.workflows import create_project_workspace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    output = Path(args.output_dir).resolve()
    if output.exists():
        parser.error('Use a new nonexistent output directory')
    output.mkdir(parents=True)
    project = output / 'synthetic-project'
    project.mkdir()
    vault = output / 'synthetic-vault'
    vault.mkdir()
    create_project_workspace(vault, 'obsidian-agent-pilot')
    WorkStore(vault).initialize('obsidian-agent-pilot', '가상 이벤트로 프로젝트 맥락 이어가기',
                                '합성 데모; 실제 회사 업무 없음', ['사용자가 활성화 범위 검토'])
    config = output / 'synthetic-config.json'
    config.write_text(json.dumps({'schema': 1, 'enabled': True, 'project_root': str(project),
                                  'vault_root': str(vault), 'project_name': 'obsidian-agent-pilot',
                                  'clients': {'codex': True, 'claude': True}}), encoding='utf-8')
    events = [
        ('codex', {'hook_event_name': 'SessionStart', 'source': 'startup'}),
        ('codex', {'hook_event_name': 'UserPromptSubmit', 'turn_id': 'synthetic-turn', 'prompt': '가상 캐시 아이디어를 비교해 줘.'}),
        ('codex', {'hook_event_name': 'Stop', 'turn_id': 'synthetic-turn', 'stop_hook_active': False,
                   'last_assistant_message': '가상 제안: 캐시 실험을 해 볼 수 있습니다. 아직 실행하지 않았습니다.'}),
        ('claude', {'hook_event_name': 'SessionStart', 'source': 'startup'}),
        ('claude', {'hook_event_name': 'UserPromptSubmit', 'prompt': '가상 이전 맥락을 보고 이어서 생각해 줘.'}),
        ('claude', {'hook_event_name': 'Stop', 'stop_hook_active': False,
                    'last_assistant_message': '가상 검토 의견: 테스트를 먼저 준비하자는 제안입니다. 성과는 미검증입니다.'}),
        ('codex', {'hook_event_name': 'UserPromptSubmit', 'turn_id': 'synthetic-next', 'prompt': '다른 AI의 가상 의견을 이어 받아 줘.'})
    ]
    deliveries = []
    script = Path(__file__).resolve().parents[1] / 'pilot_hook.py'
    for index, (client, fields) in enumerate(events):
        payload = {'session_id': 'synthetic-' + client, 'cwd': str(project),
                   'transcript_path': 'DO-NOT-OPEN: no transcript exists', **fields}
        raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        (output / f'event-{index:02d}-{client}.json').write_bytes(raw)
        result = subprocess.run([sys.executable, '-B', str(script), '--config', str(config), '--client', client],
                                input=raw, capture_output=True, cwd=project, timeout=10)
        if result.returncode or result.stderr:
            raise RuntimeError('Synthetic hook process failed')
        response = json.loads(result.stdout)
        if response.get('systemMessage'):
            raise RuntimeError('Synthetic hook reported incomplete capture')
        deliveries.append({'client': client, 'event': fields['hook_event_name'], 'raw_sha256': hashlib.sha256(raw).hexdigest(),
                           'output': response})
    assert '가상 검토 의견' in deliveries[-1]['output']['hookSpecificOutput']['additionalContext']
    canonical = WorkStore(vault).context('obsidian-agent-pilot')
    assert 'verified_facts' not in canonical
    with closing(sqlite3.connect(vault / 'projects/obsidian-agent-pilot/.obsidian_agent/hook-pilot/events.sqlite3')) as db:
        count = db.execute('SELECT COUNT(*) FROM events').fetchone()[0]
        progress = db.execute('SELECT COUNT(*) FROM progress').fetchone()[0]
    report = {'synthetic_only': True, 'persistent_hooks_installed': False, 'transcripts_opened': 0,
              'events': count, 'unverified_progress_records': progress, 'canonical_facts_promoted': False,
              'cross_client_refresh_verified': True}
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'deliveries.json').write_text(json.dumps(deliveries, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'latest-injected-context.md').write_text(deliveries[-1]['output']['hookSpecificOutput']['additionalContext'], encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
