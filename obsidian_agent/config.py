import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    config: dict[str, object]
    vault_path: Path
    index_path: Path
    audit_log_path: Path
    backup_path: Path
    ignored_folders: set[str]
    vault_source: str = "default"
    config_path: Path | None = None
    warnings: tuple[str, ...] = ()


def load_config(default_config_path: Path) -> dict[str, object]:
    config_path = Path(os.getenv("OBSIDIAN_AGENT_CONFIG", default_config_path)).expanduser()
    if not config_path.exists():
        if os.getenv("OBSIDIAN_AGENT_CONFIG"):
            raise ValueError(f"Configured settings file does not exist: {config_path}")
        return {}

    try:
        return tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"Cannot read settings file {config_path}: {exc}") from exc


def load_settings(project_root: Path) -> Settings:
    default_vault_path = project_root / "obsidian_vault"
    default_config_path = project_root / "obsidian_agent.toml"
    config_path = Path(os.getenv("OBSIDIAN_AGENT_CONFIG", default_config_path)).expanduser().resolve()
    config = load_config(default_config_path)
    config_vault_path = config.get("vault_path", default_vault_path)
    if not isinstance(config_vault_path, (str, Path)) or not str(config_vault_path).strip():
        raise ValueError("vault_path must be a non-empty path")
    configured_path = Path(config_vault_path).expanduser()
    if not configured_path.is_absolute():
        configured_path = config_path.parent / configured_path
    configured_path = configured_path.resolve()
    env_path = os.getenv("OBSIDIAN_VAULT_PATH")
    if env_path is not None and not env_path.strip():
        raise ValueError("OBSIDIAN_VAULT_PATH must not be empty")
    vault_path = Path(env_path).expanduser().resolve() if env_path else configured_path
    source = "environment" if env_path else "config" if "vault_path" in config else "default"
    warnings = []
    if env_path and "vault_path" in config and vault_path != configured_path:
        warnings.append(f"OBSIDIAN_VAULT_PATH overrides configured vault {configured_path}; active vault is {vault_path}")
    agent_path = vault_path / ".obsidian_agent"
    ignored = config.get("ignored_folders", [])
    if not isinstance(ignored, list) or not all(isinstance(folder, str) for folder in ignored):
        raise ValueError("ignored_folders must be an array of folder names")
    ignored_folders = {
        ".obsidian_agent", ".obsidian", ".git", ".trash", "_templates",
        *ignored,
    }

    return Settings(
        config=config,
        vault_path=vault_path,
        index_path=agent_path / "index.sqlite3",
        audit_log_path=agent_path / "audit.log",
        backup_path=agent_path / "backups",
        ignored_folders=ignored_folders,
        vault_source=source,
        config_path=config_path,
        warnings=tuple(warnings),
    )
