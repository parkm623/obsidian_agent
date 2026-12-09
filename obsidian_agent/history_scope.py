"""Conservative format check for historical imports; not a semantic classifier."""
import re
from html import unescape


def internal_marker(text):
    return bool(re.search(r'<\s*/?\s*(?:system[-_]reminder|system[-_]instructions?|thinking|antThinking|'
                          r'analysis|tool_use|tool_result|function_calls)(?=[\s>])',
                          unescape(text), re.IGNORECASE))


def scope_review_required(row):
    return (row['source']['kind'] == 'history_import' and
            any(internal_marker(m['text']) for m in row['source']['messages']))


def withheld_summary(row):
    return dict(record_id=row['record_id'], sequence=row['sequence'], received_at=row['received_at'],
                scope_review_required=True, content_withheld=True,
                reason='Historical capture contains known internal block markers; original retained locally')
