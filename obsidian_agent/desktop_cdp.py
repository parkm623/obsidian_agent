"""Passive, loopback-only CDP adapter. Does not send requests to Claude APIs."""
import base64
import json
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from obsidian_agent.conversations import MAX_INPUT_BYTES
from obsidian_agent.project_identity import auto_save_enabled
from obsidian_agent.record_io import atomic, encoded, now
from obsidian_agent.shared_work import project_lock


def select_targets(targets, port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Invalid loopback port')
    if not isinstance(targets, list):
        raise ValueError('Invalid target list')
    result = []
    for target in targets:
        if not isinstance(target, dict):
            continue
        page = urlsplit(target.get('url', ''))
        socket = urlsplit(target.get('webSocketDebuggerUrl', ''))
        if (target.get('type') == 'page' and page.scheme == 'https' and page.netloc == 'claude.ai'
                and socket.scheme == 'ws' and socket.netloc == f'127.0.0.1:{port}'
                and socket.path.startswith('/devtools/page/') and not socket.query and not socket.fragment):
            result.append(target)
    return result


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Debugger redirects are not allowed')


def discover(port):
    select_targets([], port)
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(f'http://127.0.0.1:{port}/json/list', timeout=3) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('Debugger target list exceeds limit')
    return select_targets(json.loads(raw), port)


class CaptureSession:
    def __init__(self, bridge, send):
        self.bridge, self.send = bridge, send
        self.requests, self.pending = {}, {}
        self.next_id = 2  # Network.enable uses 1.
        self.saved = self.gaps = 0
        self.last_issue = None
        self.last_heartbeat = time.monotonic()

    def status(self, state='observing'):
        value = dict(state=state, heartbeat_at=now(), captured_responses=self.saved,
                     gaps=self.gaps, last_issue=self.last_issue,
                     scope='current_target_observed_json_responses_only')
        atomic(self.bridge.store._path('desktop-chat-collector.json'), encoded(value))
        self.last_heartbeat = time.monotonic()

    def gap(self, reason):
        self.gaps += 1
        self.last_issue = reason
        self.status()

    def expire(self):
        if time.monotonic() - self.last_heartbeat > 5:
            self.status()
        for bucket in (self.requests, self.pending):
            for key, (_, started) in list(bucket.items()):
                if time.monotonic() - started > 30:
                    del bucket[key]
                    self.gap('response_timeout')

    def event(self, event):
        if not isinstance(event, dict):
            raise ValueError('Invalid CDP event')
        self.expire()
        if event.get('id') in self.pending:
            url, _ = self.pending.pop(event['id'])
            if 'error' in event:
                self.gap('response_body_unavailable')
                return
            try:
                value = event['result']
                body = value['body']
                if not isinstance(body, str) or len(body) > MAX_INPUT_BYTES * 2:
                    raise ValueError('Response exceeds limit')
                if type(value.get('base64Encoded')) is not bool:
                    raise ValueError('Missing body encoding')
                raw = base64.b64decode(body, validate=True) if value['base64Encoded'] else body.encode('utf-8')
                result = self.bridge.ingest(url, raw)
            except (OSError, ValueError, KeyError, TypeError):
                self.gap('snapshot_rejected_or_write_failed')
                return
            self.saved += 1
            if result['views'].get('error') or result['views'].get('conflicts'):
                self.last_issue = 'raw_saved_notes_need_rebuild'
            self.status()
            return
        params = event.get('params', {})
        method = event.get('method')
        request = params.get('requestId')
        if method == 'Network.responseReceived':
            response = params.get('response', {})
            self.requests.pop(request, None)
            if not isinstance(request, str) or not self.bridge.accepts_url(response.get('url', '')):
                return
            if response.get('status') != 200 or response.get('mimeType') != 'application/json':
                self.gap('detail_response_not_json_success')
                return
            if len(self.requests) + len(self.pending) >= 64:
                self.gap('capture_queue_full')
                return
            self.requests[request] = (response['url'], time.monotonic())
        elif method == 'Network.loadingFailed' and request in self.requests:
            del self.requests[request]
            self.gap('response_load_failed')
        elif method == 'Network.loadingFinished' and request in self.requests:
            url, _ = self.requests.pop(request)
            cid = self.next_id
            self.next_id += 1
            self.pending[cid] = (url, time.monotonic())
            self.send({'id': cid, 'method': 'Network.getResponseBody', 'params': {'requestId': request}})

    def disconnected(self, reason):
        self.gaps += len(self.requests) + len(self.pending)
        self.requests.clear()
        self.pending.clear()
        self.last_issue = reason
        self.status('disconnected')


def watch(bridge, port, target_id=None):
    """A foreground experimental collector; returns nonzero on connection failure."""
    try:
        from websockets.sync.client import connect
        from websockets.exceptions import WebSocketException
    except ImportError:
        print(json.dumps({'error': 'install_desktop_extra', 'connected': False}))
        return 1
    # Prevent concurrent processes from overwriting each other's collector status.
    with project_lock(bridge.store.vault, '_desktop_watch_' + bridge.store.project_id):
        session = CaptureSession(bridge, lambda _: None)
        session.status('connecting')
        try:
            if not bridge.binding() or not bridge.status()['enabled']:
                raise ValueError('Desktop Chat binding required')
            targets = discover(port)
            if target_id:
                targets = [t for t in targets if t.get('id') == target_id]
            if len(targets) != 1:
                session.disconnected('no_unique_claude_target')
                print(json.dumps({'error': 'no_unique_claude_target', 'target_count': len(targets)}))
                return 1
            with connect(targets[0]['webSocketDebuggerUrl'], proxy=None,
                         open_timeout=3, close_timeout=2, max_size=MAX_INPUT_BYTES * 2,
                         max_queue=4) as socket:
                session.send = lambda message: socket.send(json.dumps(message))
                session.send({'id': 1, 'method': 'Network.enable', 'params': {
                    'maxTotalBufferSize': MAX_INPUT_BYTES * 2, 'maxResourceBufferSize': MAX_INPUT_BYTES}})
                deadline = time.monotonic() + 5
                # An open socket isn't proof that Network.enable was accepted.
                while True:
                    reply = json.loads(socket.recv(timeout=max(0.01, deadline - time.monotonic())))
                    if reply.get('id') == 1:
                        if 'error' in reply:
                            raise ValueError('Network observation unavailable')
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Network enable timeout')
                session.status()
                print(json.dumps({'state': 'observing', 'live_verified': False,
                                  'coverage': 'observed_snapshots_only'}), flush=True)
                while True:
                    if not bridge.binding() or not auto_save_enabled(bridge.store.registry.get(bridge.store.project_id)):
                        session.disconnected('recording_disabled')
                        return 0
                    try:
                        session.event(json.loads(socket.recv(timeout=5)))
                    except TimeoutError:
                        session.expire()
                        session.status()
        except KeyboardInterrupt:
            session.disconnected('collector_stopped')
            return 0
        except (OSError, ValueError, WebSocketException):
            session.disconnected('debugger_connection_failed')
            print(json.dumps({'error': 'debugger_connection_failed', 'connected': False}))
            return 1
