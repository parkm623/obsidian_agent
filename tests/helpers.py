import importlib
import os
import sys
from pathlib import Path


def load_server(vault_path: Path | None, config_path: Path | None = None):
    if vault_path is not None:
        os.environ["OBSIDIAN_VAULT_PATH"] = str(vault_path)
    # Never load the operator's Drive settings into a temporary test vault.
    os.environ["OBSIDIAN_AGENT_CONFIG"] = str(config_path or Path(__file__).with_name("empty.toml"))
    sys.modules.pop("server", None)
    return importlib.import_module("server")
