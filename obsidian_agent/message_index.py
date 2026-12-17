"""Disposable FTS5 accelerator for one already verified group snapshot.

Only term postings and row numbers live in memory. The index never supplies
message text, authorization, or record IDs, and never opens a vault database.
"""
import atexit
import sqlite3
from threading import Lock


class MessageIndex:
    def __init__(self):
        self._lock = Lock()
        self._db = None
        self._version = None

    def close(self):
        with self._lock:
            self._discard()

    def _discard(self):
        if self._db is not None:
            self._db.close()
            self._db = self._version = None

    def _build(self, version, texts):
        self._db = sqlite3.connect(':memory:', check_same_thread=False)
        self._db.execute('PRAGMA temp_store=MEMORY')
        self._db.execute("CREATE VIRTUAL TABLE messages USING fts5(body, content='', "
                         "tokenize='trigram case_sensitive 1')")
        with self._db:
            self._db.executemany('INSERT INTO messages(rowid, body) VALUES (?, ?)',
                                 ((i, text.casefold()) for i, text in enumerate(texts, 1)))
        self._version = version

    def candidates(self, version, texts, needle):
        """Return candidate positions in result order. Always confirm literal hits."""
        with self._lock:
            if self._version != version:
                self._discard()
            # Trigrams cannot represent shorter terms. Limit memory for huge
            # archives and fall back to the same exact check on every message.
            if len(needle) < 3 or not texts or sum(map(len, texts)) > 8_000_000:
                return range(len(texts))
            try:
                if self._db is None:
                    self._build(version, texts)
                phrase = '"' + needle.replace('"', '""') + '"'
                rows = self._db.execute('SELECT rowid FROM messages WHERE messages MATCH ? ORDER BY rowid',
                                        (phrase,))
                return [rowid - 1 for rowid, in rows]
            except sqlite3.Error:
                # Python builds without the FTS5 extension or trigram tokenizer.
                self._discard()
                return range(len(texts))


message_index = MessageIndex()
atexit.register(message_index.close)
