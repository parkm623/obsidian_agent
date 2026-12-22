"""Publish one explicitly requested capture report outside project data."""
from datetime import datetime

from obsidian_agent.conversation_catalog import readable_name
from obsidian_agent.daily_chat import KST
from obsidian_agent.group_notes import _safe_label
from obsidian_agent.project_identity import auto_save_enabled
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import checked, digest, encoded, guarded_atomic, recording_lock
from obsidian_agent.shared_work import _project_name


_END = '<!-- obsidian-agent:capture:end -->'
_STATUS = {'attention': '점검 필요', 'pending': '반영 대기', 'unverified': '대조 전', 'saved': '수신분 저장',
           'empty': '수신 발화 없음'}
_NOTE = {'current': '반영됨', 'pending': '반영 대기', 'conflict': '편집 충돌',
         'missing': '파일 없음', 'unavailable': '확인 전'}


def _time(stamp):
    return datetime.fromisoformat(stamp).astimezone(KST).strftime('%Y-%m-%d %H:%M:%S') if stamp else '—'


def _body(report):
    chats = report['chats']
    if auto_save_enabled(report):
        mode = '기록 중 · ' + ('일괄 저장' if report['daily_mode'] else '즉시 저장')
    else:
        mode = '자동 저장 꺼짐' if report['enabled'] else '기록 중지'
    lines = ['# 저장 상태 · ' + _safe_label(report['project_name']), '',
             f"**{_STATUS[report['status']]}** · {mode} · {_time(report['checked_at'])} KST", '']
    if report['integrity'] == 'error':
        lines.append('> [!warning] 원문 무결성 검사 실패')
        lines.append('> 수신 기록과 백업을 먼저 대조하세요. 일부 채팅이 표시되지 않을 수 있습니다.')
    else:
        lines.append(f"수신 기록 {report['record_count']}건의 무결성을 확인했습니다.")
    if 'projection_error' in report['errors']:
        lines.append('> 노트 반영 상태를 확인할 수 없습니다. 대화 노트와 저장 기록의 연결을 점검하세요.')
    if report['invalid_queue_count']:
        lines.append(f"> 읽을 수 없는 대기 파일 {report['invalid_queue_count']}개를 확인하세요.")
    if report.get('pending_count') is not None:
        lines.extend(['', f"프로젝트 전체 저장 대기 {report['pending_count']}건 · 재처리 {report['retry_count']}건 · "
                      f"중복 대기 파일 {report['duplicate_queue_count']}개"])
    lines.extend(['', '수신된 기록과 대기 파일을 기준으로 표시합니다. 전체 대화와 첨부 원본은 검증 범위에서 제외됩니다.', ''])
    if chats:
        lines.extend(['| 채팅 | 상태 | 마지막 저장 (KST) | 노트 |', '|---|---|---|---|'])
        details = ['## 항목별 건수', '',
                   '| 채팅 | 저장 발화 | 저장 대기 | 재처리 | 대조 전 문답 | 본문 미수신 | 첨부 전용 |',
                   '|---|---:|---:|---:|---:|---:|---:|']
        actions = {}
        for chat in chats:
            p, c = report['project_number'], chat['chat_number']
            label = f'{p}-{c}' if p and c else chat['source_conversation_id'][:10]
            title = chat['title'] if chat['title_origin'] == '원래 제목' else '제목 미수집'
            name = f"{label} · {_safe_label(chat['service'])} · {_safe_label(title)}"
            state = _STATUS[chat['status']]
            if chat.get('reviewed_message_count'):
                state += f" · 원본 대조 {chat['reviewed_message_count']}건"
            if chat.get('reviewed_empty_finals'):
                state += f" · 빈 답변 확인 {chat['reviewed_empty_finals']}건"
            summary = [name, state, _time(chat['last_saved_at']), _NOTE[chat['note_state']]]
            lines.append('| ' + ' | '.join(summary) + ' |')
            counts = [label, chat['message_count'], chat['pending_count'], chat['retry_count'],
                      chat['pending_pair_count'], chat['missing_bodies'], chat['attachment_only_count']]
            details.append('| ' + ' | '.join(map(str, counts)) + ' |')
            for action in chat['actions']:
                actions.setdefault(action, []).append(label)
            if chat['missing_image_count']:
                actions.setdefault(f"이미지 미수집 {chat['missing_image_count']}건", []).append(label)
        lines.append('')
        if actions:
            lines.extend(['## 확인할 항목', ''])
            for action, labels in actions.items():
                lines.append(f"- {', '.join(labels)} · {_safe_label(action)}")
            lines.append('')
        lines.extend(details)
        lines.extend(['', '- 저장 대기는 새 이벤트 수입니다. 재처리는 이미 저장됐지만 대기열에 남은 이벤트 수입니다.',
                      '- 대조 전 문답은 발췌로 보존한 쌍입니다. 첨부 전용 발화는 본문 미수신에서 제외합니다.',
                      '- 본문을 받지 못한 경우 실제 유실 여부는 원본 채팅과 대조해야 알 수 있습니다.', ''])
    return '\n'.join(lines)


def _header(pid, body):
    checksum = digest(encoded([pid, body]))
    return f'<!-- obsidian-agent:capture v1 {checksum} -->'


def _publish(vault, report):
    registry = ProjectRegistry(vault)
    vault = registry.vault
    pid = report['project_id']
    name = _project_name(report['project_name'])
    # Nested registered names and normalized file names must not share a target.
    stem = readable_name(name)
    if stem != name:
        stem += '-' + digest(pid.encode())[:12]
    body = _body(report)
    with recording_lock(vault):
        path = checked(vault, vault / '저장 상태' / (stem + '.md'))
        reg = registry.get(pid)
        if (reg['project_name'] != name or reg['enabled'] != report['enabled']
                or auto_save_enabled(reg) != auto_save_enabled(report)):
            raise ValueError('Project registration changed. Refresh capture status')
        previous = path.read_bytes() if path.exists() else None
        memo = '\n\n## 내 메모\n\n'
        if previous is not None:
            header, _, rest = previous.decode('utf-8-sig').partition('\n')
            old_body, end, memo = rest.partition(_END)
            if not end or header.rstrip('\r') != _header(pid, old_body.replace('\r\n', '\n')):
                raise ValueError('Preserve the edited or unrelated note before refreshing capture status')
        managed = _header(pid, body) + '\n' + body + _END
        if previous and previous.partition(b'\n')[0].endswith(b'\r'):
            managed = managed.replace('\n', '\r\n')
        bom = b'\xef\xbb\xbf' if previous and previous.startswith(b'\xef\xbb\xbf') else b''
        raw = bom + (managed + memo).encode()
        if raw != previous:
            backups = checked(vault, vault / '.obsidian_agent/capture-note-backups')
            guarded_atomic(path, raw, previous, backups)
    return dict(project_id=pid, note_path=path.relative_to(vault).as_posix(), changed=previous != raw,
                checked_at=report['checked_at'], chat_count=len(report['chats']))


def refresh_capture_note(vault, project_id):
    """Refresh a status snapshot on request, leaving queues and project records untouched."""
    from obsidian_agent.capture_status import get_capture_status
    return _publish(vault, get_capture_status(vault, project_id))
