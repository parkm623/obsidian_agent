"""Generate local stdio MCP configuration snippets without touching client files."""

import json
import os
from pathlib import PurePosixPath, PureWindowsPath


def _absolute_path(value: str | os.PathLike[str], name: str) -> str:
    path = os.fspath(value)
    if (not isinstance(path, str) or not path or path != path.strip()
            or any(ord(character) < 32 or ord(character) == 127 for character in path)
            or not (PureWindowsPath(path).is_absolute() or PurePosixPath(path).is_absolute())):
        raise ValueError(f"{name} must be an absolute path without control characters")
    return path


def generate_client_configs(
    python_path: str | os.PathLike[str],
    server_path: str | os.PathLike[str],
    config_path: str | os.PathLike[str],
) -> dict[str, str]:
    """Return provider snippets; callers merge only this server into their settings.

    Paths are explicit and preserved, including Windows paths on other platforms.
    The function does not read configuration contents, install anything, or connect
    to a client. All snippets use the same server and OBSIDIAN_AGENT_CONFIG.
    """
    python = _absolute_path(python_path, "python_path")
    server = _absolute_path(server_path, "server_path")
    config = _absolute_path(config_path, "config_path")
    entry = {"command": python, "args": [server], "env": {"OBSIDIAN_AGENT_CONFIG": config}}
    # JSON string escapes with ensure_ascii=False are also TOML basic-string escapes.
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    codex = (
        '[mcp_servers.obsidian_agent]\n'
        f'command = {quote(python)}\n'
        f'args = [{quote(server)}]\n\n'
        '[mcp_servers.obsidian_agent.env]\n'
        f'OBSIDIAN_AGENT_CONFIG = {quote(config)}\n'
    )
    generic = json.dumps({"mcpServers": {"obsidian_agent": entry}}, ensure_ascii=False, indent=2) + "\n"
    claude_code = json.dumps(
        {"mcpServers": {"obsidian_agent": {"type": "stdio", **entry}}},
        ensure_ascii=False, indent=2,
    ) + "\n"
    return {
        "codex": codex,
        "claude_desktop": generic,
        "claude_code": claude_code,
        "gemini_cli": generic,
        "generic": generic,
    }
