"""Drive restoration over a simulated HTTPS boundary, never a user's account."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit


class Response(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.status = status

    def read(self, count=-1):
        if count < 1:
            raise AssertionError('Drive reads must be bounded')
        return super().read(count)


class DriveTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.env = self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.output = Path(self.temp) / 'snapshot.zip'
        self.responses = []
        self.requests = []
        self.bodies = []
        bodies = self.bodies
        requests, responses = self.requests, self.responses

        class HTTPS:
            def __init__(self, host, timeout):
                self.host, self.timeout = host, timeout

            def request(self, method, path, *, headers, body=None):
                requests.append((self.host, self.timeout, method, path, headers))
                bodies.append(body)

            def getresponse(self):
                response = responses.pop(0)
                if isinstance(response, Exception):
                    raise response
                return response

            def close(self):
                pass

        self.enterContext(patch('http.client.HTTPSConnection', HTTPS))
        from obsidian_agent import restore_drive
        self.transport = restore_drive
        self.drive = restore_drive.GoogleDrive('allowed', 'private-token')
        self.item = dict(id='file-id', parents=['allowed'], trashed=False, name='snapshot.zip',
                         size='3', sha256Checksum=hashlib.sha256(b'abc').hexdigest())

    def test_queries_only_authorized_parent_and_walks_empty_pages(self):
        self.responses.extend([Response(dict(files=[], nextPageToken='ab+c /')),
                               Response(dict(files=[self.item]))])
        self.assertEqual(self.drive.list_files(), [self.item])
        for host, timeout, method, path, headers in self.requests:
            self.assertEqual((host, method, urlsplit(path).path),
                             ('www.googleapis.com', 'GET', '/drive/v3/files'))
            self.assertGreater(timeout, 0)
            self.assertNotIn('private-token', path)
            self.assertEqual(headers['Authorization'], 'Bearer private-token')
            params = parse_qs(urlsplit(path).query)
            self.assertEqual(params['q'], ["'allowed' in parents and trashed = false"])
            self.assertEqual(params['supportsAllDrives'], ['true'])
            self.assertEqual(params['includeItemsFromAllDrives'], ['true'])
            self.assertIn('sha256Checksum', params['fields'][0])
        self.assertEqual(params['pageToken'], ['ab+c /'])

    def test_incomplete_duplicate_malformed_or_out_of_scope_list_fails(self):
        for pages in [[dict(files=[], incompleteSearch=True)], [dict(files=[self.item, self.item])],
                      [dict(files=[], nextPageToken='same')] * 2, [b'bad-json'], [dict(files=None)],
                      [dict(files=[dict(self.item, parents=['other'])])]]:
            self.responses[:] = [Response(p) for p in pages]
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.drive.list_files()

    def test_no_redirect_or_server_body_or_credentials_in_errors(self):
        for response in [Response(b'private-token', 302), Response(b'private-token', 401),
                         Response(b'private-token', 500), TimeoutError('private-token')]:
            self.responses.append(response)
            with self.assertRaises(ValueError) as error:
                self.drive.list_files()
            self.assertNotIn('private-token', str(error.exception))
        self.assertEqual(len(self.requests), 4)

    def test_streams_to_new_file_and_does_not_follow_item_urls(self):
        body = b'a' * 3_000_000
        self.responses.append(Response(body))
        item = dict(self.item, size=str(len(body)), sha256Checksum=hashlib.sha256(body).hexdigest(),
                    webContentLink='https://other.invalid/')
        self.drive.download(item, self.output)
        self.assertEqual(self.output.read_bytes(), body)
        host, _, method, path, headers = self.requests[0]
        self.assertEqual((host, method, urlsplit(path).path),
                         ('www.googleapis.com', 'GET', '/drive/v3/files/file-id'))
        self.assertEqual(parse_qs(urlsplit(path).query)['alt'], ['media'])
        self.assertNotIn('private-token', path)
        with self.assertRaises(FileExistsError):
            self.drive.download(self.item, self.output)
        self.assertEqual(self.output.read_bytes(), body)
        self.assertEqual(len(self.requests), 1)

    def test_corrupt_truncated_oversized_and_failed_download_leave_no_partial_file(self):
        for response in [Response(b'ABC'), Response(b'ab'), Response(b'abcd'), Response(b'abc', 404)]:
            self.responses.append(response)
            with self.assertRaises(ValueError):
                self.drive.download(self.item, self.output)
            self.assertFalse(self.output.exists())
            self.assertTrue(response.closed)

    def test_interrupted_stream_is_removed_and_error_is_redacted(self):
        response = Response(b'')
        response.read = Mock(side_effect=[b'ab', TimeoutError('private-token')])
        self.responses.append(response)
        with self.assertRaises(ValueError) as error:
            self.drive.download(self.item, self.output)
        self.assertNotIn('private-token', str(error.exception))
        self.assertFalse(self.output.exists())
        self.assertTrue(response.closed)

    def test_invalid_ids_headers_checksums_and_scope_fail_before_network(self):
        for folder, token in [("a' or 'b", 'token'), ('allowed', 'x\r\ny:z'), ('allowed', '')]:
            with self.assertRaises(ValueError):
                self.transport.GoogleDrive(folder, token)
        for change in [dict(id='../other'), dict(id='a?other'), dict(parents=['other']), dict(trashed=True),
                       dict(size=-1), dict(size=None), dict(sha256Checksum=None), dict(sha256Checksum='invalid')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.drive.download(dict(self.item, **change), self.output)
        self.assertEqual(self.requests, [])
        self.assertFalse(self.output.exists())

    def test_token_from_environment_never_triggers_interactive_login(self):
        with self.assertRaises(ValueError):
            self.transport.get_access_token()
        self.env['OBSIDIAN_AGENT_DRIVE_ACCESS_TOKEN'] = 'direct-token'
        self.assertEqual(self.transport.get_access_token(), 'direct-token')
        self.assertFalse(self.requests)

    def test_explicit_authorization_only_then_refresh_without_browser(self):
        scope = 'https://www.googleapis.com/auth/drive.readonly'
        client = dict(client_id='id', client_secret='secret', auth_uri='https://accounts.google.com/o/oauth2/auth',
                      token_uri='https://oauth2.googleapis.com/token')
        config = Path(self.temp) / 'client.json'
        config.write_text(json.dumps(dict(installed=client)))
        self.env['OBSIDIAN_AGENT_DRIVE_CLIENT_FILE'] = str(config)
        self.env['OBSIDIAN_AGENT_DRIVE_TOKEN_FILE'] = str(self.output)
        flow = Mock()
        flow.from_client_config.return_value.run_local_server.return_value = SimpleNamespace(
            refresh_token='new-refresh', granted_scopes=[scope], token='short-lived')
        modules = {'google_auth_oauthlib.flow': SimpleNamespace(InstalledAppFlow=flow)}
        with patch.dict(sys.modules, modules), patch('sys.stdout', new_callable=io.StringIO) as out:
            with self.assertRaises(ValueError):
                self.transport.get_access_token()
            flow.from_client_config.assert_not_called()
            self.transport.authorize_drive()
            flow.from_client_config.assert_called_once_with(dict(installed=client), scopes=[scope],
                                                            autogenerate_code_verifier=True)
            self.assertEqual(out.getvalue(), '')
            self.assertNotIn('short-lived', self.output.read_text())
            with self.assertRaises(ValueError):
                self.transport.authorize_drive()
            self.assertEqual(flow.from_client_config.call_count, 1)
        del self.env['OBSIDIAN_AGENT_DRIVE_CLIENT_FILE']
        self.responses.append(Response(dict(access_token='renewed', scope=scope)))
        self.assertEqual(self.transport.get_access_token(), 'renewed')
        host, timeout, method, path, headers = self.requests[0]
        self.assertEqual((host, method, path), ('oauth2.googleapis.com', 'POST', '/token'))
        self.assertGreater(timeout, 0)
        self.assertEqual(parse_qs(self.bodies[0])['refresh_token'], ['new-refresh'])
        self.responses.append(Response(dict(access_token='secret', scope='other')))
        with self.assertRaises(ValueError):
            self.transport.get_access_token()
        self.responses.append(Response(b'secret', 307))
        with self.assertRaises(ValueError) as error:
            self.transport.get_access_token()
        self.assertNotIn('secret', str(error.exception))

    def test_credential_cache_rejects_other_scopes_and_untrusted_endpoints(self):
        self.env['OBSIDIAN_AGENT_DRIVE_TOKEN_FILE'] = str(self.output)
        for invalid in [dict(scopes=['https://www.googleapis.com/auth/drive']),
                        dict(token_uri='https://other.invalid/')]:
            token = dict(refresh_token='secret', client_id='id', client_secret='sec',
                         scopes=['https://www.googleapis.com/auth/drive.readonly'],
                         token_uri='https://oauth2.googleapis.com/token')
            self.output.write_text(json.dumps({**token, **invalid}))
            with self.assertRaises(ValueError) as error:
                self.transport.get_access_token()
            self.assertNotIn('secret', str(error.exception))
        self.assertFalse(self.requests)

    def test_authorization_rejects_foreign_endpoint_and_excessive_grants(self):
        client = dict(client_id='id', client_secret='secret', auth_uri='https://accounts.google.com/o/oauth2/auth',
                      token_uri='https://oauth2.googleapis.com/token')
        config = Path(self.temp) / 'client.json'
        self.env['OBSIDIAN_AGENT_DRIVE_CLIENT_FILE'] = str(config)
        self.env['OBSIDIAN_AGENT_DRIVE_TOKEN_FILE'] = str(self.output)
        flow = Mock()
        modules = {'google_auth_oauthlib.flow': SimpleNamespace(InstalledAppFlow=flow)}
        with patch.dict(sys.modules, modules):
            for key in ('token_uri', 'auth_uri'):
                config.write_text(json.dumps(dict(installed={**client, key: 'https://example.invalid'})))
                with self.assertRaises(ValueError):
                    self.transport.authorize_drive()
                flow.from_client_config.assert_not_called()
            config.write_text(json.dumps(dict(installed=client)))
            auth = flow.from_client_config.return_value.run_local_server
            auth.return_value = SimpleNamespace(refresh_token='secret', granted_scopes=['extra'])
            with self.assertRaises(ValueError):
                self.transport.authorize_drive()
            auth.return_value = SimpleNamespace(refresh_token='secret', granted_scopes=None)
            with patch('builtins.open', side_effect=OSError('secret')):
                with self.assertRaises(ValueError) as error:
                    self.transport.authorize_drive()
            self.assertNotIn('secret', str(error.exception))
        self.assertFalse(self.output.exists())
