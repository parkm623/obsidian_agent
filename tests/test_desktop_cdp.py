"""CDP event contract using a synthetic transport, not live Claude evidence."""
import importlib.util
import json
import threading
import base64
from unittest.mock import patch

from tests.test_desktop_chat import ORG, PROJECT, URL, payload
from tests.record_helpers import RecordCase


class DesktopCDPTests(RecordCase):
    def engine(self):
        self.assertIsNotNone(importlib.util.find_spec('obsidian_agent.desktop_cdp'),
                             'Passive CDP collector is not implemented')
        from obsidian_agent.desktop_chat import DesktopChat
        from obsidian_agent.desktop_cdp import CaptureSession
        bridge = DesktopChat(self.vault, self.reg['project_id'])
        bridge.bind(ORG, PROJECT)
        self.sent = []
        # Only the external CDP wire is substituted; parsing, opt-in and writes are real.
        return CaptureSession(bridge, self.sent.append)

    def response(self, engine, request='r1', url=URL, mime='application/json', status=200):
        engine.event({'method': 'Network.responseReceived', 'params': {
            'requestId': request, 'response': {'url': url, 'mimeType': mime, 'status': status}}})

    def test_body_requested_only_after_loading_finished_and_written_on_matching_reply(self):
        engine = self.engine()
        self.response(engine)
        self.assertEqual(self.sent, [])
        engine.event({'method': 'Network.loadingFinished', 'params': {'requestId': 'r1'}})
        self.assertEqual(self.sent[0]['method'], 'Network.getResponseBody')
        engine.event({'id': 9999, 'result': {'body': payload().decode(), 'base64Encoded': False}})
        self.assertEqual(self.store.list(), [])
        engine.event({'id': self.sent[0]['id'], 'result': {'body': payload().decode(), 'base64Encoded': False}})
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(engine.saved, 1)

    def test_error_html_stream_and_foreign_account_are_not_collected(self):
        engine = self.engine()
        for i, kwargs in enumerate([{'mime': 'text/html'}, {'mime': 'text/event-stream'},
                                    {'status': 403}, {'url': URL.replace(ORG, PROJECT)}]):
            self.response(engine, request=str(i), **kwargs)
            engine.event({'method': 'Network.loadingFinished', 'params': {'requestId': str(i)}})
        self.assertEqual(self.sent, [])
        self.assertEqual(self.store.list(), [])

    def test_loading_failure_and_cdp_body_eviction_report_gap_without_payload_logging(self):
        engine = self.engine()
        self.response(engine)
        engine.event({'method': 'Network.loadingFailed', 'params': {'requestId': 'r1', 'errorText': 'private'}})
        self.response(engine, request='r2')
        engine.event({'method': 'Network.loadingFinished', 'params': {'requestId': 'r2'}})
        engine.event({'id': self.sent[0]['id'], 'error': {'code': -32000, 'message': 'secret body'}})
        self.assertEqual(engine.gaps, 2)
        status = engine.bridge.status()
        self.assertEqual(status['collector']['gaps'], 2)
        self.assertNotIn('secret', json.dumps(status))
        self.assertEqual(self.store.list(), [])

    def test_missing_project_binding_never_becomes_saved(self):
        engine = self.engine()
        self.response(engine)
        engine.event({'method': 'Network.loadingFinished', 'params': {'requestId': 'r1'}})
        engine.event({'id': self.sent[0]['id'], 'result': {
            'body': payload(project=ORG).decode(), 'base64Encoded': False}})
        self.assertEqual(engine.saved, 0)
        self.assertEqual(self.store.list(), [])

    def test_redirect_to_foreign_origin_drops_previous_candidate(self):
        engine = self.engine()
        self.response(engine)
        self.response(engine, url='https://example.com/unselected')
        engine.event({'method': 'Network.loadingFinished', 'params': {'requestId': 'r1'}})
        self.assertEqual(self.sent, [])

    def test_base64_body_and_receipt_survive_new_collector_instance(self):
        engine = self.engine()
        self.response(engine)
        engine.event({'method': 'Network.loadingFinished', 'params': {'requestId': 'r1'}})
        body = base64.b64encode(payload()).decode('ascii')
        engine.event({'id': self.sent[0]['id'], 'result': {'body': body, 'base64Encoded': True}})
        restarted = self.engine()
        self.response(restarted)
        restarted.event({'method': 'Network.loadingFinished', 'params': {'requestId': 'r1'}})
        restarted.event({'id': self.sent[0]['id'], 'result': {'body': body, 'base64Encoded': True}})
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(self.store.read(self.store.list()[0]['record_id'])[1], payload())

    def test_busy_irrelevant_events_refresh_heartbeat(self):
        engine = self.engine()
        with patch('obsidian_agent.desktop_cdp.time.monotonic', return_value=1000):
            engine.status()
        before = engine.bridge.status()['collector']['heartbeat_at']
        with patch('obsidian_agent.desktop_cdp.time.monotonic', return_value=1010):
            engine.event({'method': 'Network.dataReceived', 'params': {'requestId': 'unrelated'}})
        self.assertNotEqual(engine.bridge.status()['collector']['heartbeat_at'], before)

    def test_discovery_rejects_external_websockets_and_wrong_targets(self):
        self.engine()
        from obsidian_agent.desktop_cdp import select_targets
        targets = [
            {'id': 'a', 'type': 'page', 'url': 'https://claude.ai/new', 'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/a'},
            {'id': 'b', 'type': 'page', 'url': 'https://claude.ai/new', 'webSocketDebuggerUrl': 'ws://evil.example:9222/devtools/page/b'},
            {'id': 'c', 'type': 'page', 'url': 'https://claude.ai/new', 'webSocketDebuggerUrl': 'ws://127.0.0.1:9223/devtools/page/c'},
            {'id': 'd', 'type': 'page', 'url': 'https://other.example', 'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/d'}]
        self.assertEqual(select_targets(targets, 9222), [targets[0]])

    def test_real_loopback_discovery_and_websocket_preserve_body(self):
        from websockets.sync.server import serve
        from obsidian_agent.desktop_cdp import watch, discover
        engine = self.engine()
        fixture_port = []

        def route(connection, request):
            if request.path == '/json/list':
                return connection.respond(200, json.dumps([{
                    'id': 'fixture', 'type': 'page', 'url': 'https://claude.ai/new',
                    'webSocketDebuggerUrl': f'ws://127.0.0.1:{fixture_port[0]}/devtools/page/fixture'}]))

        def handler(socket):
            request = json.loads(socket.recv(timeout=3))
            if request['method'] != 'Network.enable':
                return
            socket.send(json.dumps({'id': request['id'], 'result': {}}))
            socket.send(json.dumps({'method': 'Network.responseReceived', 'params': {
                'requestId': 'fixture-request', 'response': {'url': URL, 'status': 200, 'mimeType': 'application/json'}}}))
            socket.send(json.dumps({'method': 'Network.loadingFinished', 'params': {'requestId': 'fixture-request'}}))
            request = json.loads(socket.recv(timeout=3))
            if request['method'] == 'Network.getResponseBody' and request['params']['requestId'] == 'fixture-request':
                socket.send(json.dumps({'id': request['id'], 'result': {'body': payload().decode(), 'base64Encoded': False}}))

        with serve(handler, '127.0.0.1', 0, process_request=route) as server:
            fixture_port.append(server.socket.getsockname()[1])
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            self.assertEqual(len(discover(fixture_port[0])), 1)
            result = watch(engine.bridge, fixture_port[0])
            server.shutdown()
            worker.join(timeout=3)
        # Peer closure must not be reported as a running collector.
        self.assertEqual(result, 1)
        rows = self.store.list()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.store.read(rows[0]['record_id'])[1], payload())
        self.assertEqual(engine.bridge.status()['collector']['state'], 'disconnected')

