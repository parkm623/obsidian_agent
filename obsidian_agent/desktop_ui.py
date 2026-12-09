"""Classify captured Korean Claude accessibility trees without controlling the UI.

This is an observation aid, not an archive source or a background collector.
Flattened accessibility text can be stale, incomplete, or format-normalized.
No observation from this module authorizes a write to the transcript store.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
from uuid import UUID


def _identity(url, kind):
    match = re.fullmatch(r'https://claude\.ai/' + kind + r'/([0-9a-f-]{36})', url)
    if not match:
        return None
    try:
        return str(UUID(match[1]))
    except ValueError:
        return None


def _children(nodes, index):
    end = index + 1
    while end < len(nodes) and nodes[end][0] > nodes[index][0]:
        end += 1
    return nodes[index + 1:end]


def _classify(tree, allowed):
    result = dict(state='unknown', conversation_id=None, project_id=None,
                  message_count=None, display_revision=None,
                  original_text_available=False, freshness_verified=False,
                  safe_to_auto_archive=False)
    # The helper may append a second, flattened document representation.
    tree = tree.split('\nDocument text:')[0]
    nodes = []
    for line in tree.splitlines():
        match = re.fullmatch(r'(\s*)\d+ (.*)', line)
        if match:
            nodes.append((len(match[1].expandtabs(4)), match[2]))
    feeds = [i for i, (_, label) in enumerate(nodes) if label == '피드 채팅 메시지']
    if len(feeds) != 1:
        return dict(result, reason='missing_or_ambiguous_feed')
    feed_index = feeds[0]
    roots, projects = [], []
    for _, label in nodes[:feed_index]:
        root = re.fullmatch(r'문서 .*?Value: (https?://\S+) ID: RootWebArea', label)
        project = re.fullmatch(r'링크 .*? Value: (https://claude\.ai/project/\S+)', label)
        if root:
            roots.append(_identity(root[1], 'chat'))
        if project:
            projects.append(_identity(project[1], 'project'))
    if len(roots) != 1 or not roots[0] or len(projects) != 1 or not projects[0]:
        return dict(result, reason='missing_or_ambiguous_identity')
    result.update(conversation_id=roots[0], project_id=projects[0])
    if projects[0] not in allowed:
        return dict(result, state='out_of_scope', reason='project_not_selected')
    feed = _children(nodes, feed_index)
    docs = [(i, depth, label) for i, (depth, label) in enumerate(feed)
            if label.startswith('문서 ')]
    if not docs or len({depth for _, depth, _ in docs}) != 1:
        return dict(result, reason='unsupported_message_structure')
    positions, counts, body = [], [], []
    streaming = False
    for index, _, label in docs:
        if label == '문서 현재 스트리밍 중인 메시지':
            streaming = True
        else:
            match = re.fullmatch(r'문서 (\d+)개 메시지 중 (\d+)번째', label)
            if not match:
                return dict(result, reason='unsupported_message_label')
            counts.append(int(match[1]))
            positions.append(int(match[2]))
        # Fingerprint only displayed message content, never synthesize raw text
        # or a service message UUID from UI indexes or message ordinals.
        message_nodes = _children(feed, index)
        skip_depth = None
        message_body = []
        for depth, child_label in message_nodes:
            if skip_depth is not None and depth <= skip_depth:
                skip_depth = None
            if skip_depth is not None:
                continue
            if child_label.startswith('도구 모음 ') or child_label == 'time':
                skip_depth = depth
            elif child_label.startswith(('텍스트 ', '그룹 ')):
                message_body.append(child_label)
        body.append(message_body)
    if len(set(counts)) != 1 or positions != list(range(1, len(positions) + 1)):
        return dict(result, reason='inconsistent_message_positions')
    total = counts[0]
    if total != len(docs) or total <= 0:
        return dict(result, reason='incomplete_message_list')
    result['message_count'] = total
    if streaming:
        # Only a trailing single streaming message is supported.
        if docs[-1][2] != '문서 현재 스트리밍 중인 메시지' or len(positions) != total - 1:
            return dict(result, reason='inconsistent_streaming_state')
        result['state'] = 'streaming_observed'
    else:
        last_labels = [label for _, label in _children(feed, docs[-1][0])]
        if ('단추 소리 내어 읽기' not in last_labels or '단추 재시도' not in last_labels
                or any(label.startswith('제목 입력 내용:') for label in last_labels)):
            return dict(result, reason='no_terminal_assistant_controls')
        result['state'] = 'settled_observed'
    result['display_revision'] = hashlib.sha256(
        json.dumps([roots[0], projects[0], body], ensure_ascii=False).encode('utf-8')
    ).hexdigest()
    return dict(result, reason='ui_observation_only')


class DesktopUiObserver:
    """Compare observations in supplied order; cannot prove snapshot freshness."""
    def __init__(self, allowed_project_ids):
        self.allowed = frozenset(str(UUID(value)) for value in allowed_project_ids)
        self.previous = None

    def observe(self, tree, *, expected_conversation_id=None):
        # Caller must obtain this independently (for example a known navigation
        # target), never copy it from the observation being checked.
        expected = str(UUID(expected_conversation_id)) if expected_conversation_id is not None else None
        result = _classify(tree, self.allowed)
        if expected is not None and result['conversation_id'] != expected:
            self.previous = None
            return dict(result, state='unknown', reason='navigation_target_mismatch', event='none')
        if result['state'] not in ('streaming_observed', 'settled_observed'):
            self.previous = None
            return dict(result, event='none')
        previous = self.previous
        identity = (result['project_id'], result['conversation_id'])
        if not previous or identity != (previous['project_id'], previous['conversation_id']):
            event = 'conversation_observed'
        elif previous['state'] == 'streaming_observed' and result['state'] == 'settled_observed':
            event = 'streaming_to_settled'
        elif previous['state'] != result['state']:
            event = 'generation_observed'
        elif previous['display_revision'] != result['display_revision']:
            event = 'display_changed'
        else:
            event = 'unchanged'
        self.previous = dict(result)
        return dict(result, event=event)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-id', action='append', required=True)
    parser.add_argument('--expected-conversation-id')
    parser.add_argument('snapshots', nargs='+', type=Path)
    args = parser.parse_args()
    observer = DesktopUiObserver(args.project_id)
    for path in args.snapshots:
        print(json.dumps(observer.observe(path.read_text(encoding='utf-8'),
                                         expected_conversation_id=args.expected_conversation_id),
                         ensure_ascii=True))


if __name__ == '__main__':
    main()
