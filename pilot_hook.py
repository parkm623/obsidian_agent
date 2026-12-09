"""Local stdio hook entrypoint; no server/config discovery and no transcript reader."""
import sys
from obsidian_agent.hook_pilot import hook_main

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    raise SystemExit(hook_main())
