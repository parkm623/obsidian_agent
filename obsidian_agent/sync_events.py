"""One exchange per relevant user action. No timers, folder watchers or resident sync process."""
from contextlib import contextmanager
from datetime import datetime
import os
import subprocess
import sys
from threading import Thread

from obsidian_agent.config import load_settings
from obsidian_agent.daily_chat import KST, daily_enabled
from obsidian_agent.drive_backup import load_policy
from obsidian_agent.drive_sync import _ROOT, _file, _has_pending, _included, _scope, run_sync, sync_status
from obsidian_agent.record_io import atomic, checked, digest, encoded


def number_stamp(vault):
    try:
        stat = checked(vault, vault / '.obsidian_agent/display-numbers.json').stat()
        return stat.st_mtime_ns, stat.st_size
    except (OSError, ValueError):
        return None


def enabled(settings):
    options = settings.config.get('drive_sync')
    return isinstance(options, dict) and options.get('enabled') is True


@contextmanager
def startup(settings):
    """Accept MCP handshakes while the one initial transfer is running."""
    if not enabled(settings):
        yield
        return
    worker = Thread(target=run_sync, args=(settings, 'startup'), name='drive-initial-sync', daemon=True)
    worker.start()
    try:
        yield
    finally:
        worker.join(timeout=2)


def before_chat(settings, service, key, *, new_chat=False):
    if not enabled(settings) or (not key and not new_chat):
        return
    try:
        day = datetime.now(KST).date().isoformat()
        identity = digest(encoded([service, key]))
        marker = _file(settings.vault_path, 'contexts/' + identity)
        if (key and not new_chat and marker.is_file() and marker.read_text('ascii') == day
                and sync_status(settings.vault_path)['status'] in ('synced','empty')):
            return
        result = run_sync(settings, 'chat')
        if key and result['status'] in ('synced', 'empty'):
            atomic(marker, day.encode('ascii'))
    except (OSError, ValueError, KeyError, TypeError):
        # Sync is optional. Reading the user's existing context must remain possible.
        return


def _sync_selected(settings, registration):
    if not enabled(settings):
        return False
    try:
        scope = _scope(settings.config['drive_sync'].get('project_ids'))
        policy = load_policy(settings.vault_path)
        if scope == 'enrolled' and policy and not policy['enabled']:
            return False
        return _included(registration, scope, policy)
    except (OSError, ValueError, KeyError, TypeError):
        # A bad Drive configuration must not strand locally queued messages.
        return False


def hook_event(store, registration, event, service, session):
    """Finish local daily captures independently of Drive. Stop has a 15s client timeout."""
    try:
        settings = load_settings(_ROOT)
        if settings.vault_path != store.vault:
            return
        selected = _sync_selected(settings, registration)
        if event == 'UserPromptSubmit' and selected:
            before_chat(settings, service, session)
        elif event == 'Stop':
            action = ['run']
            if not selected:
                if (not registration['enabled'] or not daily_enabled(store.vault)
                        or not _has_pending(store.vault, store.project_id)):
                    return
                action = ['flush-local', '--project-id', store.project_id]
            # Run once and exit. Do not inherit the hook's stdin/stdout, pass prompt text,
            # or let a slow transfer kill a capture halfway through a client timeout.
            env = dict(os.environ, OBSIDIAN_AGENT_CONFIG=str(settings.config_path),
                       OBSIDIAN_VAULT_PATH=str(store.vault))
            if not settings.config_path.exists():
                env.pop('OBSIDIAN_AGENT_CONFIG', None)
            subprocess.Popen([sys.executable, '-B', '-m', 'obsidian_agent.drive_sync', *action],
                             cwd=_ROOT, env=env, close_fds=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, ValueError, KeyError, TypeError):
        return
