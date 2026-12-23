"""Local stdio hook entrypoint; no server/config discovery and no transcript reader."""
import argparse
import os
import sys
from obsidian_agent.hook_pilot import hook_main

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument('--agent-config')
    options, forwarded = parser.parse_known_args()
    if options.agent_config:
        # Only this hook and its follow-up sync process use the installer settings.
        os.environ['OBSIDIAN_AGENT_CONFIG'] = options.agent_config
        os.environ.pop('OBSIDIAN_VAULT_PATH', None)
    raise SystemExit(hook_main(forwarded))
