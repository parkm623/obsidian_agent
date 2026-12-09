"""Follow titles displayed in Claude Desktop for locally selected projects."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
from uuid import UUID

from obsidian_agent.conversation_titles import observe_claude_title
from obsidian_agent.conversation_view import native_claude_chat, readable_name
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_io import read_json
from obsidian_agent.record_store import RecordStore


LOG = logging.getLogger(__name__)
CHAT_URL = re.compile(r'https://claude\.ai/chat/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def recent(stamp, now):
    return 0 <= (now - datetime.fromisoformat(stamp)).total_seconds() <= 180


class SelectedChats:
    def __init__(self, vault, projects):
        self.vault = vault
        self.projects = projects
        self.cache = {}

    def _catalog(self, store):
        path = store._path('views.json')
        if not path.is_file():
            return []
        stamp = path.stat().st_mtime_ns
        cached = self.cache.get(store.project_id)
        if not cached or cached[0] != stamp:
            manifest = read_json(path)
            chats = [c for c in manifest.get('conversations', []) if c['service'] == 'Claude']
            for chat in chats:
                if not chat.get('conversation_url') and chat['records']:
                    native = native_claude_chat(store.read(chat['records'][0])[0]['source'])
                    if native:
                        chat['conversation_url'] = 'https://claude.ai/chat/' + native
            self.cache[store.project_id] = stamp, chats, manifest.get('claude_project_list')
        return self.cache[store.project_id][1]

    def list_projects(self):
        return {self.projects[r['project_id']]: r['project_id'] for r in ProjectRegistry(self.vault).list()
                if r['enabled'] and 'claude' in r['clients'] and r['project_id'] in self.projects}

    def save_list(self, project, rows):
        from obsidian_agent.record_views import project_records
        pid = self.list_projects().get(project)
        if not pid or not rows:
            return
        chats = []
        seen = set()
        for row in rows:
            url, title = row['url'], row['title'].strip()
            if (not CHAT_URL.fullmatch(url) or url in seen or not 0 < len(title) <= 500
                    or row.get('project', project) != project):
                return
            chats.append(dict(url=url, title=title))
            seen.add(url)
        roster = dict(project=project, chats=chats)
        self._catalog(RecordStore(self.vault, pid))
        if pid not in self.cache or self.cache[pid][2] != roster:
            project_records(self.vault, pid, claude_project_list=roster)

    def candidates(self):
        """Known chat URLs and recent, unbound user turns in mapped Claude projects."""
        known, pending = {}, {}
        now = datetime.now(timezone.utc)
        for reg in ProjectRegistry(self.vault).list():
            pid = reg['project_id']
            if not reg['enabled'] or 'claude' not in reg['clients']:
                continue
            store = RecordStore(self.vault, pid)
            for chat in self._catalog(store):
                url = (chat.get('conversation_url') or '').lower()
                if CHAT_URL.fullmatch(url):
                    known.setdefault(url, []).append((store, chat))
                if pid in self.projects and recent(chat['last_received_at'], now):
                    for key in reversed(chat['records']):
                        row = store.read(key)[0]
                        if not recent(row['received_at'], now):
                            break
                        source = row['source']
                        if source['kind'] == 'model_relay' and source['event_name'] == 'UserMessage':
                            prompt = source['messages'][0]['text']
                            if prompt:
                                token = hashlib.sha256(prompt.encode()).hexdigest()
                                pending.setdefault((self.projects[pid], token), []).append((store, key, url))
                            break
        return known, pending

    def apply(self, sample, known, pending):
        url, title = sample['url'], sample['title']
        if not CHAT_URL.fullmatch(url) or not title.strip():
            return
        matches = known.get(url, [])
        turns = pending.get((sample.get('project'), sample.get('prompt_hash')), [])
        if len(matches) > 1:
            return
        if matches:
            store, chat = matches[0]
            project = self.projects.get(store.project_id)
            if project and project != sample.get('project'):
                return
        if len(turns) == 1:
            owner, anchor, bound_url = turns[0]
            if not bound_url and (not matches or matches[0][0].project_id == owner.project_id):
                observe_claude_title(self.vault, owner.project_id, anchor, url, title)
                return
        if matches:
            if chat['title_origin'] == '원래 제목' and chat['title'] == readable_name(title):
                return
            # A relay anchor lets subsequent turns inherit the new service title.
            anchor = None
            for key in reversed(chat['records']):
                src = store.read(key)[0]['source']
                if not src['messages']:
                    continue
                if src['kind'] == 'model_relay':
                    anchor = key
                    break
                if not anchor and src['kind'] in ('import', 'history_import', 'desktop_snapshot'):
                    anchor = key
            if anchor:
                observe_claude_title(self.vault, store.project_id, anchor, url, title)


@contextmanager
def reader():
    script = Path(__file__).with_name('claude_title_reader.ps1').read_text(encoding='utf-8')
    command = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    with subprocess.Popen([str(shell), '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, encoding='utf-8', creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        with ThreadPoolExecutor(max_workers=1) as worker:
            def sample(request):
                proc.stdin.write(json.dumps(request) + '\n')
                proc.stdin.flush()
                line = worker.submit(proc.stdout.readline).result(timeout=8)
                if not line:
                    raise OSError('Claude title reader stopped')
                return json.loads(line)
            try:
                yield sample
            finally:
                proc.kill()


def follow(vault, projects, stop):
    # Several desktop clients may start an MCP for the same vault. The mutex is
    # local to this Windows login, so another PC can watch its own Claude window.
    import ctypes
    from ctypes import wintypes
    windows = ctypes.WinDLL('kernel32', use_last_error=True)
    windows.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    windows.CreateMutexW.restype = wintypes.HANDLE
    windows.CloseHandle.argtypes = (wintypes.HANDLE,)
    identity = hashlib.sha256(str(Path(vault).resolve()).casefold().encode()).hexdigest()
    while not stop.is_set():
        mutex = windows.CreateMutexW(None, False, 'Local\\ObsidianClaudeTitles-' + identity)
        if mutex:
            existed = ctypes.get_last_error() == 183
            try:
                if not existed:
                    _follow_selected(vault, projects, stop)
                    return
            finally:
                windows.CloseHandle(mutex)
        stop.wait(12)


def _follow_selected(vault, projects, stop):
    selected = SelectedChats(vault, projects)
    while not stop.is_set():
        try:
            with reader() as sample:
                previous = {}
                previous_list = None
                while not stop.is_set():
                    known, pending = selected.candidates()
                    projects_to_check = {project for (project, _), turns in pending.items()
                                         if any(not url for _, _, url in turns)}
                    list_projects = selected.list_projects()
                    request = dict(urls=list(known), projects=sorted(projects_to_check),
                                   listProjects=sorted(list_projects), checkPrompt=bool(projects_to_check))
                    observation = sample(request) if known or pending or list_projects else None
                    entries = observation.get('listed', [observation]) if observation else []
                    current = {}
                    for entry in entries:
                        url = entry['url']
                        # Multiple labels for the same link during a redraw are inconclusive.
                        current[url] = entry if url not in current else None
                    for url, entry in current.items():
                        if entry and previous.get(url) == entry:
                            selected.apply(entry, known, pending)
                    listing = observation if observation and 'listed' in observation else None
                    if listing and listing == previous_list:
                        selected.save_list(listing['project'], listing['listed'])
                    previous_list = listing
                    previous = current
                    stop.wait(4)
        except (OSError, ValueError, TimeoutError, KeyError):
            LOG.warning('Claude title check unavailable; retrying', exc_info=False)
            stop.wait(8)


@contextmanager
def watch_when_enabled(vault, config):
    settings = config.get('claude_desktop_titles', {})
    if os.name != 'nt' or not isinstance(settings, dict) or settings.get('enabled') is not True:
        yield
        return
    try:
        projects = {str(UUID(pid)): str(UUID(remote)) for pid, remote in settings.get('projects', {}).items()}
        if len(set(projects.values())) != len(projects):
            raise ValueError('Repeated project mapping')
    except (AttributeError, TypeError, ValueError):
        LOG.warning('Invalid Claude title project configuration; check the local settings file')
        yield
        return
    stop = threading.Event()
    thread = threading.Thread(target=follow, args=(vault, projects, stop), name='claude-title-watch', daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=10)
