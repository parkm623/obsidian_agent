"""Compatibility entry point for the existing scheduled Drive backup."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from obsidian_agent.portable_backup import main, rehearse


if __name__ == '__main__':
    main()
