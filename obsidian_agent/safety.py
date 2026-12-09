import difflib
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from obsidian_agent.notes import is_safe_path, note_name, safe_backup_name


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8") if path.exists() else ""


def atomic_write_text(path: Path, content: str) -> None:
    """Replace a file atomically, retaining the original if replacement fails."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


_FRONTMATTER = re.compile(r"\A---[^\S\r\n]*\r?\n.*?^---[^\S\r\n]*(?:\r?\n|\Z)", re.DOTALL | re.MULTILINE)


def prepare_note_content(old_content: str, new_content: str) -> str:
    """Preserve YAML on body-only updates and refresh its updated date."""
    if old_content.replace("\r\n", "\n") == new_content.replace("\r\n", "\n"):
        return old_content
    old_front = _FRONTMATTER.match(old_content)
    new_front = _FRONTMATTER.match(new_content)
    if old_front and not new_front:
        old_body = old_content[old_front.end():]
        spacing = old_body[:len(old_body) - len(old_body.lstrip("\r\n"))]
        new_content = old_front.group() + spacing + new_content.lstrip("\r\n")
        if new_content.replace("\r\n", "\n") == old_content.replace("\r\n", "\n"):
            return old_content
        new_front = _FRONTMATTER.match(new_content)
    if new_front:
        block = new_front.group()
        newline = "\r\n" if "\r\n" in block else "\n"
        updated = f"updated: {datetime.now().strftime('%Y-%m-%d')}"
        if re.search(r"^updated\s*:", block, re.MULTILINE):
            block = re.sub(r"^updated\s*:[^\r\n]*", updated, block, count=1, flags=re.MULTILINE)
        else:
            closing = block.rfind("---")
            block = block[:closing] + updated + newline + block[closing:]
        new_content = block + new_content[new_front.end():]
    return new_content


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _conflict(content: str, expected_hash: str | None) -> bool:
    return expected_hash is not None and expected_hash != _content_hash(content)


def audit(audit_log_path: Path, vault_path: Path, action: str, note_path: Path, reason: str = "") -> None:
    audit_log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "action": action,
        "path": note_path.relative_to(vault_path).as_posix(),
        "reason": reason,
    }
    with audit_log_path.open("a", encoding="utf-8") as log_file:
        log_file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _audit_after_write(audit_log_path: Path, vault_path: Path, action: str, note_path: Path, reason: str) -> str:
    try:
        audit(audit_log_path, vault_path, action, note_path, reason)
        return ""
    except OSError as exc:
        return f" Warning: content saved, but audit logging failed: {exc}"


def backup_id_for(note_path: Path, vault_path: Path) -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    relative = note_path.relative_to(vault_path).as_posix()
    safe_relative = safe_backup_name(relative)
    return f"{timestamp}__{safe_relative}"


def find_heading_section(content: str, heading: str) -> tuple[int, int, str] | None:
    lines = content.splitlines(keepends=True)
    target = heading.strip().lstrip("#").strip()
    start = None
    level = None

    headings = []
    fence = None
    for index, line in enumerate(lines):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line.rstrip("\r\n"))
        if fence:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence) and not marker.group(2).strip():
                fence = None
            continue
        if marker:
            if marker.group(1)[0] != "`" or "`" not in marker.group(2):
                fence = marker.group(1)
            continue
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line.rstrip("\n"))
        if not match:
            continue
        headings.append((index, match))

    for index, match in headings:
        if match.group(2).strip() == target:
            start = index
            level = len(match.group(1))
            break

    if start is None or level is None:
        return None

    end = len(lines)
    for index, match in headings:
        if index > start and len(match.group(1)) <= level:
            end = index
            break

    return start, end, "".join(lines[start:end])


def replace_heading_section(content: str, heading: str, new_body: str) -> tuple[str, str] | None:
    section = find_heading_section(content, heading)
    if section is None:
        return None

    start, end, old_section = section
    lines = content.splitlines(keepends=True)
    newline = "\r\n" if lines[start].endswith("\r\n") else "\n"
    heading_line = lines[start].rstrip("\r\n")
    body = new_body.replace("\r\n", "\n").rstrip("\n").replace("\n", newline)
    replacement = f"{heading_line}{newline}{body}{newline}"
    if end < len(lines):
        replacement += newline

    new_content = "".join(lines[:start]) + replacement + "".join(lines[end:])
    return new_content, old_section


def preview_note_update(note_path: Path, vault_path: Path, new_content: str) -> dict[str, object]:
    old_content = _read_text(note_path)
    new_content = prepare_note_content(old_content, new_content)
    title = note_name(note_path, vault_path)
    diff = "".join(
        difflib.unified_diff(
            old_content.splitlines(keepends=True),
            new_content.splitlines(keepends=True),
            fromfile=f"{title} (current)",
            tofile=f"{title} (new)",
        )
    )
    return {
        "title": title,
        "path": note_path.relative_to(vault_path).as_posix(),
        "exists": note_path.exists(),
        "content_hash": _content_hash(old_content),
        "new_content": new_content,
        "diff": diff,
    }


def preview_section_update(note_path: Path, vault_path: Path, heading: str, new_body: str) -> dict[str, object]:
    if not note_path.exists():
        return {"title": note_path.stem, "path": "", "exists": False, "diff": "", "error": "note not found"}

    old_content = _read_text(note_path)
    replaced = replace_heading_section(old_content, heading, new_body)
    title = note_name(note_path, vault_path)
    if replaced is None:
        return {
            "title": title,
            "path": note_path.relative_to(vault_path).as_posix(),
            "exists": True,
            "diff": "",
            "error": f"section '{heading}' was not found",
        }
    new_content, _old_section = replaced
    new_content = prepare_note_content(old_content, new_content)
    diff = "".join(
        difflib.unified_diff(
            old_content.splitlines(keepends=True),
            new_content.splitlines(keepends=True),
            fromfile=f"{title} (current)",
            tofile=f"{title} (new)",
        )
    )
    return {
        "title": title,
        "path": note_path.relative_to(vault_path).as_posix(),
        "exists": True,
        "content_hash": _content_hash(old_content),
        "new_content": new_content,
        "diff": diff,
    }


def write_note_replacement(
    note_path: Path,
    vault_path: Path,
    audit_log_path: Path,
    new_content: str,
    reason: str = "",
    expected_hash: str | None = None,
    backup_path: Path | None = None,
) -> str:
    old_content = _read_text(note_path)
    if _conflict(old_content, expected_hash):
        return "ERROR: content conflict; note changed since preview."
    new_content = prepare_note_content(old_content, new_content)
    if note_path.exists() and new_content == old_content:
        return f"OK: '{note_name(note_path, vault_path)}' is unchanged."
    if note_path.exists():
        create_backup(note_path, vault_path, backup_path or vault_path / ".obsidian_agent" / "backups", audit_log_path, reason)
    atomic_write_text(note_path, new_content)
    warning = _audit_after_write(audit_log_path, vault_path, "replace_note", note_path, reason)
    return f"OK: replaced '{note_name(note_path, vault_path)}'.{warning}"


def write_section_replacement(
    note_path: Path,
    vault_path: Path,
    audit_log_path: Path,
    heading: str,
    new_body: str,
    reason: str = "",
    expected_hash: str | None = None,
    backup_path: Path | None = None,
) -> str:
    if not note_path.exists():
        return "ERROR: note was not found."

    old_content = _read_text(note_path)
    if _conflict(old_content, expected_hash):
        return "ERROR: content conflict; note changed since preview."
    replaced = replace_heading_section(old_content, heading, new_body)
    if replaced is None:
        return f"ERROR: section '{heading}' was not found."

    new_content, _old_section = replaced
    new_content = prepare_note_content(old_content, new_content)
    if new_content == old_content:
        return f"OK: section '{heading}' is unchanged."
    create_backup(note_path, vault_path, backup_path or vault_path / ".obsidian_agent" / "backups", audit_log_path, reason)
    atomic_write_text(note_path, new_content)
    warning = _audit_after_write(audit_log_path, vault_path, "replace_section", note_path, reason)
    return f"OK: replaced section '{heading}' in '{note_name(note_path, vault_path)}'.{warning}"


def create_backup(
    note_path: Path,
    vault_path: Path,
    backup_path: Path,
    audit_log_path: Path,
    reason: str = "",
) -> dict[str, object]:
    if not note_path.exists():
        return {"error": "note was not found"}

    backup_path.mkdir(parents=True, exist_ok=True)
    backup_id = backup_id_for(note_path, vault_path)
    backup_file = backup_path / backup_id
    metadata_file = backup_path / f"{backup_id}.json"
    content = _read_text(note_path)
    atomic_write_text(backup_file, content)

    metadata = {
        "backup_id": backup_id,
        "title": note_name(note_path, vault_path),
        "path": note_path.relative_to(vault_path).as_posix(),
        "reason": reason,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    metadata_file.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    audit(audit_log_path, vault_path, "backup_note", note_path, reason)
    return metadata


def restore_backup(
    backup_path: Path,
    vault_path: Path,
    audit_log_path: Path,
    backup_id: str,
    reason: str = "",
) -> str:
    clean_backup_id = Path(backup_id).name
    backup_file = backup_path / clean_backup_id
    metadata_file = backup_path / f"{clean_backup_id}.json"
    if not backup_file.exists() or not metadata_file.exists():
        return f"ERROR: backup '{backup_id}' was not found."

    try:
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or not isinstance(metadata.get("path"), str):
            return "ERROR: invalid backup metadata."
        relative_path = Path(metadata["path"])
        if relative_path.is_absolute() or ".." in relative_path.parts or any(part.startswith(".") for part in relative_path.parts) or relative_path.suffix.lower() != ".md":
            return "ERROR: invalid backup target path."
        target_path = vault_path / relative_path
        if not is_safe_path(target_path, vault_path):
            return "ERROR: backup target is outside the configured vault."

        restored_content = _read_text(backup_file)
        if target_path.exists() and _read_text(target_path) == restored_content:
            return f"OK: '{note_name(target_path, vault_path)}' is unchanged."
        if target_path.exists():
            create_backup(target_path, vault_path, backup_path, audit_log_path, reason)
        atomic_write_text(target_path, restored_content)
        warning = _audit_after_write(audit_log_path, vault_path, "restore_note_version", target_path, reason)
        return f"OK: restored '{note_name(target_path, vault_path)}' from backup.{warning}"
    except (OSError, KeyError, ValueError, TypeError) as exc:
        return f"ERROR: failed to restore backup: {exc}"


def list_audit_entries(audit_log_path: Path, limit: int = 50) -> list[dict[str, object]]:
    if not audit_log_path.exists():
        return []

    safe_limit = max(1, min(int(limit), 500))
    try:
        entries = []
        for line in audit_log_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entries.append(json.loads(line))
        return list(reversed(entries))[:safe_limit]
    except (OSError, ValueError, json.JSONDecodeError):
        return []


def get_backup_metadata(backup_path: Path, backup_id: str) -> dict[str, object]:
    clean_backup_id = Path(backup_id).name
    metadata_file = backup_path / f"{clean_backup_id}.json"
    if not metadata_file.exists():
        return {}

    try:
        return json.loads(metadata_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def list_backups(backup_path: Path, title: str | None = None) -> list[dict[str, object]]:
    if not backup_path.exists():
        return []

    target_title = title.strip() if isinstance(title, str) and title.strip() else None
    backups = []
    for metadata_file in sorted(backup_path.glob("*.json")):
        try:
            metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if target_title is None or metadata.get("title") == target_title:
            backups.append(metadata)

    return sorted(backups, key=lambda backup: backup.get("created_at", ""), reverse=True)
