import re
import json
from datetime import datetime
from pathlib import Path
from typing import Iterable


INVALID_FILENAME_CHARS = re.compile(r'[*?:"<>|]')
FRONTMATTER_BLOCK = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
INLINE_TAG = re.compile(r"(?<![\w/])#([^\W_][\w/-]*)", re.UNICODE)
WIKI_LINK = re.compile(r"\[\[([^\]|#]+?)(?:#[^\]|]+)?(?:\\?\|[^\]]+)?\]\]")


def is_safe_path(target_path: Path, vault_path: Path) -> bool:
    """Return True when target_path stays inside the configured vault."""
    try:
        return target_path.resolve().is_relative_to(vault_path.resolve())
    except OSError:
        return False


def sanitize_path(title: str) -> str:
    """Allow nested folders while removing Windows-invalid filename characters."""
    normalized = title.replace("\\", "/").strip()
    normalized = INVALID_FILENAME_CHARS.sub("_", normalized)
    parts = []

    for part in normalized.split("/"):
        part = part.strip()
        if not part or part in {".", ".."}:
            continue
        parts.append(part)

    return "/".join(parts)


def note_path(title: str, vault_path: Path) -> Path:
    sanitized_title = sanitize_path(title)
    if not sanitized_title:
        raise ValueError("note title is empty after sanitization")

    if sanitized_title.lower().endswith('.md'):
        sanitized_title = sanitized_title[:-3]
    file_path = vault_path / f"{sanitized_title}.md"
    if not is_safe_path(file_path, vault_path):
        raise ValueError("note path is outside the configured vault")
    relative_parts = file_path.resolve().relative_to(vault_path.resolve()).parts[:-1]
    if any(part.casefold() in {'.obsidian', '.obsidian_agent'} for part in relative_parts):
        raise ValueError("note path targets an internal control folder")

    return file_path


def normalize_tags(tags: object) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        return [tag.strip() for tag in tags.split(",") if tag.strip()]
    if isinstance(tags, Iterable):
        return [str(tag).strip() for tag in tags if str(tag).strip()]
    return [str(tags).strip()]


def frontmatter(tags: object) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    final_tags = normalize_tags(tags)

    if final_tags:
        tags_yaml = "".join(f"\n  - {_yaml_tag(tag)}" for tag in final_tags)
        return f"---\nstatus: active\ndate: {today}\nupdated: {today}\ntags:{tags_yaml}\n---\n\n"

    return f"---\nstatus: active\ndate: {today}\nupdated: {today}\ntags: []\n---\n\n"


def _yaml_tag(tag: str) -> str:
    if re.fullmatch(r'[^\W\d_][\w/-]*', tag) and tag.casefold() not in {'true', 'false', 'yes', 'no', 'on', 'off', 'null'}:
        return tag
    return json.dumps(tag, ensure_ascii=False)


def note_name(path: Path, vault_path: Path) -> str:
    return path.relative_to(vault_path).with_suffix("").as_posix()


def unique_path(file_path: Path) -> Path:
    if not file_path.exists():
        return file_path

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = file_path.with_name(f"{file_path.stem}_{timestamp}{file_path.suffix}")
    counter = 1
    while candidate.exists():
        candidate = file_path.with_name(f"{file_path.stem}_{timestamp}_{counter}{file_path.suffix}")
        counter += 1
    return candidate


def frontmatter_text(content: str) -> str:
    match = FRONTMATTER_BLOCK.match(content)
    if not match:
        return ""
    return match.group(1)


def body_text(content: str) -> str:
    return FRONTMATTER_BLOCK.sub("", content, count=1)


def _yaml_scalar(value: str) -> str:
    value = value.strip()
    if value.startswith('"') and value.endswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    return value


def _yaml_list_values(value: str) -> list[str]:
    values, current = [], []
    quote = None
    escaped = False
    index = 0
    while index < len(value):
        character = value[index]
        index += 1
        if escaped:
            escaped = False
        elif quote == '"' and character == '\\':
            escaped = True
        elif quote == "'" and character == "'" and index < len(value) and value[index] == "'":
            current.extend((character, value[index]))
            index += 1
            continue
        elif character == quote:
            quote = None
        elif quote is None and character in ('"', "'") and not ''.join(current).strip():
            quote = character
        elif quote is None and character == ',':
            values.append(_yaml_scalar(''.join(current)))
            current = []
            continue
        current.append(character)
    values.append(_yaml_scalar(''.join(current)))
    return values


def frontmatter_list(content: str, key: str) -> list[str]:
    frontmatter = frontmatter_text(content)
    if not frontmatter:
        return []

    tags = []
    lines = frontmatter.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if line == line.lstrip() and stripped.startswith(key + ':'):
            value = stripped.removeprefix(key + ':').strip()
            if value.startswith("[") and value.endswith("]"):
                tags.extend(_yaml_list_values(value[1:-1]))
            elif value:
                tags.extend(_yaml_list_values(value))
            else:
                index += 1
                while index < len(lines) and lines[index].lstrip().startswith("- "):
                    tags.append(_yaml_scalar(lines[index].split("- ", 1)[1]))
                    index += 1
                continue
        index += 1

    return [tag for tag in tags if tag]


def frontmatter_tags(content: str) -> list[str]:
    return frontmatter_list(content, 'tags')


def extract_aliases(content: str) -> list[str]:
    return sorted(set(frontmatter_list(content, 'aliases') + frontmatter_list(content, 'alias')))


def without_fenced_code(content: str) -> str:
    visible = []
    fence = None
    for line in content.splitlines(keepends=True):
        match = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line.rstrip('\r\n'))
        if fence:
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
            continue
        if match and (match[1][0] != '`' or '`' not in match[2]):
            fence = match[1]
            continue
        visible.append(line)
    return ''.join(visible)


def extract_tags(content: str) -> list[str]:
    tags = set(frontmatter_tags(content))
    tags.update(INLINE_TAG.findall(without_code(body_text(content))))
    return sorted(tags)


def extract_links(content: str) -> list[str]:
    links = {match.strip() for match in WIKI_LINK.findall(without_code(body_text(content)))}
    return sorted(link for link in links if link)


def without_code(content: str) -> str:
    visible = without_fenced_code(content)
    # A code span closes only on a backtick run of the same length.
    return re.sub(r'(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)', '', visible)


def safe_backup_name(relative_path: str) -> str:
    return INVALID_FILENAME_CHARS.sub("_", relative_path.replace("/", "__"))
