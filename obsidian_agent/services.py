import json
import posixpath
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from obsidian_agent.index import markdown_note_paths, note_index_row, replace_index_row
from obsidian_agent.notes import note_name, note_path


ConnectionFactory = Callable[[], sqlite3.Connection]
SchemaInitializer = Callable[[sqlite3.Connection], None]


def list_notes_in_vault(vault_path: Path, ignored_folders: set[str] | None = None) -> list[str]:
    return [note_name(path, vault_path) for path in markdown_note_paths(vault_path, ignored_folders)]


def read_note_from_vault(title: str, vault_path: Path) -> str:
    try:
        file_path = note_path(title, vault_path)
        if not file_path.exists():
            return f"ERROR: note '{title}' was not found."
        return file_path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        return f"ERROR: failed to read note: {exc}"


def search_notes_in_vault(query: str, vault_path: Path, ignored_folders: set[str] | None = None) -> list[str]:
    normalized_query = query.strip().lower()
    if not normalized_query:
        return []

    results = []
    for path in markdown_note_paths(vault_path, ignored_folders):
        title = note_name(path, vault_path)
        content = path.read_text(encoding="utf-8")
        if normalized_query in title.lower() or normalized_query in content.lower():
            results.append(title)

    return sorted(results)


def rebuild_index(
    connect: ConnectionFactory,
    ensure_schema: SchemaInitializer,
    vault_path: Path,
    ignored_folders: set[str],
) -> str:
    indexed_at = datetime.now().isoformat(timespec="seconds")
    rows = []

    try:
        for path in markdown_note_paths(vault_path, ignored_folders):
            rows.append(note_index_row(path, vault_path, indexed_at))

        connection = connect()
        try:
            ensure_schema(connection)
            connection.execute("DELETE FROM notes")
            connection.execute("DELETE FROM notes_fts")
            connection.executemany(
                """
                INSERT INTO notes (path, title, mtime, size_bytes, content_hash, tags, links, aliases, indexed_at)
                VALUES (:path, :title, :mtime, :size_bytes, :content_hash, :tags, :links, :aliases, :indexed_at)
                """,
                rows,
            )
            connection.executemany(
                """
                INSERT INTO notes_fts (path, title, content)
                VALUES (:path, :title, :content)
                """,
                rows,
            )
            connection.commit()
        finally:
            connection.close()

        return f"OK: indexed {len(rows)} notes."
    except (OSError, sqlite3.Error) as exc:
        return f"ERROR: failed to rebuild note index: {exc}"


def sync_index(
    connect: ConnectionFactory,
    ensure_schema: SchemaInitializer,
    vault_path: Path,
    ignored_folders: set[str],
) -> str:
    indexed_at = datetime.now().isoformat(timespec="seconds")
    counts = {"added": 0, "updated": 0, "removed": 0, "unchanged": 0}

    try:
        connection = connect()
        try:
            ensure_schema(connection)
            existing_rows = connection.execute("SELECT path, content_hash, tags, links, aliases FROM notes").fetchall()
            existing_hashes = {row["path"]: row["content_hash"] for row in existing_rows}
            existing_metadata = {row['path']: (row['tags'], row['links'], row['aliases']) for row in existing_rows}
            current_paths = {
                note_name(path, vault_path) + ".md": path
                for path in markdown_note_paths(vault_path, ignored_folders)
            }

            for removed_path in sorted(set(existing_hashes) - set(current_paths)):
                connection.execute("DELETE FROM notes WHERE path = ?", (removed_path,))
                connection.execute("DELETE FROM notes_fts WHERE path = ?", (removed_path,))
                counts["removed"] += 1

            for relative_path, path in sorted(current_paths.items()):
                row = note_index_row(path, vault_path, indexed_at)
                old_hash = existing_hashes.get(relative_path)
                if old_hash is None:
                    replace_index_row(connection, row)
                    counts["added"] += 1
                elif old_hash != row["content_hash"] or existing_metadata[relative_path] != (row['tags'], row['links'], row['aliases']):
                    replace_index_row(connection, row)
                    counts["updated"] += 1
                else:
                    counts["unchanged"] += 1

            connection.commit()
        finally:
            connection.close()

        return (
            "OK: synced index "
            f"(added={counts['added']}, updated={counts['updated']}, "
            f"removed={counts['removed']}, unchanged={counts['unchanged']})."
        )
    except (OSError, sqlite3.Error) as exc:
        return f"ERROR: failed to sync note index: {exc}"


def get_indexed_note_rows(
    connect: ConnectionFactory,
    ensure_schema: SchemaInitializer,
) -> list[dict[str, object]]:
    try:
        connection = connect()
        try:
            ensure_schema(connection)
            rows = connection.execute(
                """
                SELECT path, title, mtime, size_bytes, content_hash, tags, links, aliases, indexed_at
                FROM notes
                ORDER BY path
                """
            ).fetchall()
        finally:
            connection.close()
        notes = []
        for row in rows:
            note = dict(row)
            note["tags"] = json.loads(note["tags"])
            note["links"] = json.loads(note["links"])
            note["aliases"] = json.loads(note["aliases"])
            notes.append(note)
        return notes
    except sqlite3.Error:
        raise


def search_indexed_note_rows(
    connect: ConnectionFactory,
    ensure_schema: SchemaInitializer,
    query: str,
    limit: int = 10,
) -> list[dict[str, str]]:
    normalized_query = query.strip()
    if not normalized_query:
        return []

    safe_limit = max(1, min(int(limit), 50))
    connection = connect()
    try:
        ensure_schema(connection)
        try:
            rows = connection.execute(
                "SELECT title, path FROM notes_fts WHERE notes_fts MATCH ? ORDER BY rank, title LIMIT ?",
                (normalized_query, safe_limit),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            # Invalid FTS expressions can still be useful literal search text.
            if not any(fragment in str(exc).lower() for fragment in ('fts5: syntax', 'unterminated string', 'no such column', 'unknown special query')):
                raise
            rows = []
        results = [dict(row) for row in rows]
        seen = {row['path'] for row in results}
        if len(results) < safe_limit:
            for row in connection.execute("SELECT title, path, content FROM notes_fts ORDER BY title").fetchall():
                if row['path'] not in seen and (
                    normalized_query.casefold() in row['title'].casefold()
                    or normalized_query.casefold() in row['content'].casefold()
                ):
                    results.append({'title': row['title'], 'path': row['path']})
                    seen.add(row['path'])
                    if len(results) >= safe_limit:
                        break
        return results
    finally:
        connection.close()


from obsidian_agent.note_graph import resolve_wiki_link, build_note_graph, find_missing_links_in_graph, find_orphan_notes_in_graph
