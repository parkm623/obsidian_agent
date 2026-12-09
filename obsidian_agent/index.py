import hashlib
import json
import sqlite3
from pathlib import Path

from obsidian_agent.notes import extract_aliases, extract_links, extract_tags, is_safe_path


def connect(index_path: Path) -> sqlite3.Connection:
    index_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(index_path)
    connection.row_factory = sqlite3.Row
    return connection


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS notes (
            path TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            mtime REAL NOT NULL,
            size_bytes INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '[]',
            links TEXT NOT NULL DEFAULT '[]',
            indexed_at TEXT NOT NULL
        )
        """
    )
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(notes)").fetchall()}
    if "tags" not in columns:
        connection.execute("ALTER TABLE notes ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
    if "links" not in columns:
        connection.execute("ALTER TABLE notes ADD COLUMN links TEXT NOT NULL DEFAULT '[]'")
    if "aliases" not in columns:
        connection.execute("ALTER TABLE notes ADD COLUMN aliases TEXT NOT NULL DEFAULT '[]'")
    connection.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts
        USING fts5(path UNINDEXED, title, content)
        """
    )


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as note_file:
        for chunk in iter(lambda: note_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def note_index_row(path: Path, vault_path: Path, indexed_at: str) -> dict[str, object]:
    stat = path.stat()
    relative_path = path.relative_to(vault_path).as_posix()
    content = path.read_text(encoding="utf-8")
    return {
        "path": relative_path,
        "title": Path(relative_path).with_suffix("").as_posix(),
        "mtime": stat.st_mtime,
        "size_bytes": stat.st_size,
        "content_hash": hash_file(path),
        "tags": json.dumps(extract_tags(content), ensure_ascii=False),
        "links": json.dumps(extract_links(content), ensure_ascii=False),
        "aliases": json.dumps(extract_aliases(content), ensure_ascii=False),
        "content": content,
        "indexed_at": indexed_at,
    }


def markdown_note_paths(vault_path: Path, ignored_folders: set[str] | None = None) -> list[Path]:
    if not vault_path.is_dir():
        raise FileNotFoundError(f'Vault directory does not exist: {vault_path}')
    ignored = {'.obsidian_agent', *(ignored_folders or set())}
    return sorted(
        path
        for path in vault_path.rglob("*.md")
        if path.is_file() and is_safe_path(path, vault_path)
        and not any(part in ignored for part in path.relative_to(vault_path).parts)
        and not any(path.relative_to(vault_path).as_posix().startswith(folder.strip('/') + '/') for folder in ignored)
    )


def replace_index_row(connection: sqlite3.Connection, row: dict[str, object]) -> None:
    connection.execute(
        """
        INSERT OR REPLACE INTO notes (path, title, mtime, size_bytes, content_hash, tags, links, aliases, indexed_at)
        VALUES (:path, :title, :mtime, :size_bytes, :content_hash, :tags, :links, :aliases, :indexed_at)
        """,
        row,
    )
    connection.execute("DELETE FROM notes_fts WHERE path = ?", (row["path"],))
    connection.execute(
        """
        INSERT INTO notes_fts (path, title, content)
        VALUES (:path, :title, :content)
        """,
        row,
    )
