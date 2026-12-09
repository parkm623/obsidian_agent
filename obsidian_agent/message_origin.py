"""Derived classification, without changing originals or asserting approval."""
import re

VERSION = 1
SUGGESTION_PREFIX = ('This is an app-generated request for a suggested next user message. '
                     'The user did not write this message.')
LABELS = {'app_suggestion': '자동 생성 · 다음 질문 추천',
          'scheduled_automation': '자동 생성 · 예약 실행'}


def _prompt_kind(text):
    text = text.strip()
    if text.startswith(SUGGESTION_PREFIX):
        return 'app_suggestion'
    if (text.startswith('<heartbeat>') and text.endswith('</heartbeat>')
            and re.search(r'<automation_id>[^<]+</automation_id>', text)
            and '<instructions>' in text and '</instructions>' in text):
        return 'scheduled_automation'
    return 'conversation'


def classify_messages(rows):
    """Text envelopes are heuristics, not authenticated origin metadata.

    Match explicit turns, otherwise the last prompt in the same delivery session.
    Standalone suggestion JSON is not classified as an automatic message.
    """
    result, turns, latest = {}, {}, {}
    for row in sorted(rows, key=lambda r: r['sequence']):
        src = row['source']
        session = (src['client'], src['session_id'])
        turn = src.get('turn_id')
        legacy_hook = (src['kind'] == 'migration' and isinstance(src.get('legacy_ref'), dict)
                       and src['event_name'] in ('SessionStart', 'UserPromptSubmit', 'Stop'))
        eligible = (src['kind'] == 'hook' or legacy_hook) and src['client'] == 'codex'
        if src['event_name'] == 'SessionStart':
            latest.pop(session, None)
            turns = {key: value for key, value in turns.items() if key[0] != session}
        if eligible and src['event_name'] == 'UserPromptSubmit':
            latest.pop(session, None)
            if turn:
                turns.pop((session, turn), None)
        for msg in src['messages']:
            kind, basis = 'conversation', 'no_app_envelope_detected;not_user_confirmation'
            if eligible and msg['role'] == 'user':
                kind = _prompt_kind(msg['text'])
                latest[session] = kind
                if turn:
                    turns[(session, turn)] = kind
                if kind != 'conversation':
                    basis = 'known_codex_text_envelope;origin_not_authenticated'
            elif eligible and msg['role'] == 'assistant':
                kind = turns.get((session, turn), 'conversation') if turn else latest.get(session, 'conversation')
                if kind != 'conversation':
                    basis = 'matching_prompt_turn' if turn else 'same_session_delivery_order'
            result[(row['record_id'], msg['message_id'])] = dict(
                kind=kind, excluded_from_context=kind != 'conversation', basis=basis, classifier_version=VERSION)
    return result
