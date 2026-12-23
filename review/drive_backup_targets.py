"""Read current eligible projects for a connected-Drive heartbeat run."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from obsidian_agent.drive_backup import list_targets

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault')
    parser.add_argument('--automation-id', required=True)
    args = parser.parse_args()
    print(json.dumps(list_targets(args.vault, args.automation_id), ensure_ascii=False, indent=2))
