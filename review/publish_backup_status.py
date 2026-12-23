"""Publish checked Drive/restore evidence for the existing MCP status tools."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from obsidian_agent.backup_status import import_backup_receipt, import_scheduler_receipt

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault')
    parser.add_argument('project_id')
    parser.add_argument('--backup-receipt')
    parser.add_argument('--scheduler-receipt')
    args = parser.parse_args()
    if not args.backup_receipt and not args.scheduler_receipt:
        parser.error('At least one receipt is required')
    result = {}
    if args.backup_receipt:
        result['backup'] = import_backup_receipt(args.vault, args.project_id, args.backup_receipt)
    if args.scheduler_receipt:
        result['scheduler'] = import_scheduler_receipt(args.vault, args.project_id, args.scheduler_receipt)
    print(json.dumps(result, ensure_ascii=False, indent=2))
