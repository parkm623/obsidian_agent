"""Exercise sync against an in-memory HTTPS endpoint. No live account is used."""
from email.parser import BytesParser
from email.policy import default
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from tests.test_restore_drive import Response

_SCOPE = 'https://www.googleapis.com/auth/drive.file'
_FOLDER = dict(id='sync1', mimeType='application/vnd.google-apps.folder', trashed=False,
               appProperties={'obsidianAgentSync': 'v1'}, ownedByMe=True, shared=False)
_DATA = '{"message":"보존\\r\\n"}\n'.encode()
_SHA = hashlib.sha256(_DATA).hexdigest()
_ITEM = dict(id='batch1', name=f'obsidian-sync-v1-{_SHA}.json', parents=['sync1'],
             mimeType='application/json', size=str(len(_DATA)), sha256Checksum=_SHA,
             trashed=False, modifiedTime='2026-01-12T00:00:00Z', version='1', shared=False, ownedByMe=True)


class SyncDriveTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = self.enterContext(patch.dict(os.environ, {'OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN': 'token'}, clear=True))
        self.responses = []
        self.requests = []
        self.timeouts = []

        def https(host, timeout):
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 8)
            self.timeouts.append(timeout)
            connection = Mock()
            connection.request.side_effect = lambda method, path, headers, body: self.requests.append(
                (host, method, path, headers, body))
            connection.getresponse.side_effect = lambda: self.responses.pop(0)
            return connection

        self.enterContext(patch('http.client.HTTPSConnection', https))
        from obsidian_agent import sync_drive
        self.api = sync_drive

    def connect(self):
        self.responses.append(Response(_FOLDER))
        return self.api.connect('sync1')

    def test_authorize_on_each_device_with_separate_restricted_token(self):
        self.env.clear()
        self.env['OBSIDIAN_AGENT_DRIVE_ACCESS_TOKEN'] = 'restore-only'
        with self.assertRaises(ValueError):
            self.api.connect('sync1')
        config = dict(client_id='app-id', client_secret='secret', token_uri='https://oauth2.googleapis.com/token',
                      auth_uri='https://accounts.google.com/o/oauth2/auth')
        client, token = self.temp / 'desktop.json', self.temp / 'sync.json'
        self.env.update(OBSIDIAN_AGENT_SYNC_CLIENT_FILE=str(client), OBSIDIAN_AGENT_SYNC_TOKEN_FILE=str(token))
        client.write_text(json.dumps(dict(installed=config)))
        flow = Mock()
        auth = flow.from_client_config.return_value.run_local_server
        auth.return_value = SimpleNamespace(refresh_token='private', granted_scopes=[_SCOPE])
        with patch.dict(sys.modules, {'google_auth_oauthlib.flow': SimpleNamespace(InstalledAppFlow=flow)}):
            self.api.authorize_sync()
            with self.assertRaises(ValueError):
                self.api.authorize_sync()
        self.assertEqual(flow.from_client_config.call_args.kwargs['scopes'], [_SCOPE])
        self.assertTrue(flow.from_client_config.call_args.kwargs['autogenerate_code_verifier'])
        self.assertEqual(auth.call_args.kwargs['host'], '127.0.0.1')
        auth.assert_called_once()
        self.assertEqual(json.loads(token.read_bytes())['scopes'], [_SCOPE])
        self.responses.append(Response(dict(access_token='renewed', scope=_SCOPE)))
        self.connect()
        host, method, path, _, body = self.requests[0]
        self.assertEqual((host, method, path), ('oauth2.googleapis.com', 'POST', '/token'))
        self.assertEqual(parse_qs(body)['refresh_token'], ['private'])
        self.assertEqual(self.requests[1][3]['Authorization'], 'Bearer renewed')

    def test_local_token_file_without_parent_environment(self):
        self.env.clear()
        token_file = self.temp / 'sync.json'
        token_file.write_text(json.dumps(dict(client_id='id', client_secret='secret', refresh_token='local',
                                             token_uri='https://oauth2.googleapis.com/token', scopes=[_SCOPE])))
        for invalid in ('relative-token.json', '', 42):
            with self.assertRaises(ValueError):
                self.api.connect('sync1', token_file=invalid)
        self.assertFalse(self.requests)
        self.responses.extend([Response(dict(access_token='renewed', scope=_SCOPE)), Response(_FOLDER)])
        self.api.connect('sync1', token_file=str(token_file))
        self.assertEqual(parse_qs(self.requests[0][-1])['refresh_token'], ['local'])
        self.assertNotIn('OBSIDIAN_AGENT_SYNC_TOKEN_FILE', os.environ)
        self.env['OBSIDIAN_AGENT_SYNC_TOKEN_FILE'] = str(token_file)
        self.responses.extend([Response(dict(access_token='env-token', scope=_SCOPE)), Response(_FOLDER)])
        self.api.connect('sync1', token_file=str(self.temp / 'absent.json'))
        self.assertEqual(self.requests[-1][3]['Authorization'], 'Bearer env-token')

    def test_refuse_wrong_scope_or_untrusted_token_endpoint_before_network(self):
        self.env.clear()
        token_file = self.temp / 'sync.json'
        self.env['OBSIDIAN_AGENT_SYNC_TOKEN_FILE'] = str(token_file)
        valid = dict(client_id='id', client_secret='secret', refresh_token='private',
                     token_uri='https://oauth2.googleapis.com/token', scopes=[_SCOPE])
        for changed in (dict(scopes=['https://www.googleapis.com/auth/drive.readonly']),
                        dict(token_uri='https://other.invalid/'), dict(refresh_token='')):
            token_file.write_text(json.dumps({**valid, **changed}))
            with self.assertRaises(ValueError):
                self.api.connect('sync1')
        self.assertFalse(self.requests)
        token_file.write_text(json.dumps(valid))
        self.responses.append(Response(dict(access_token='renewed', scope='https://www.googleapis.com/auth/drive')))
        with self.assertRaises(ValueError):
            self.api.connect('sync1')
        self.assertEqual([r[0] for r in self.requests], ['oauth2.googleapis.com'])

    def test_authorize_rejects_untrusted_endpoint_and_excess_permissions(self):
        client, token = self.temp / 'desktop.json', self.temp / 'sync.json'
        self.env.update(OBSIDIAN_AGENT_SYNC_CLIENT_FILE=str(client), OBSIDIAN_AGENT_SYNC_TOKEN_FILE=str(token))
        config = dict(client_id='app-id', client_secret='secret', token_uri='https://oauth2.googleapis.com/token',
                      auth_uri='https://accounts.google.com/o/oauth2/auth')
        flow = Mock()
        with patch.dict(sys.modules, {'google_auth_oauthlib.flow': SimpleNamespace(InstalledAppFlow=flow)}):
            for key in ('auth_uri', 'token_uri'):
                client.write_text(json.dumps({'installed': {**config, key: 'https://example.invalid'}}))
                with self.assertRaises(ValueError):
                    self.api.authorize_sync()
            flow.from_client_config.assert_not_called()
            client.write_text(json.dumps({'installed': config}))
            flow.from_client_config.return_value.run_local_server.return_value = SimpleNamespace(
                refresh_token='private', granted_scopes=[_SCOPE, 'other'])
            with self.assertRaises(ValueError):
                self.api.authorize_sync()
        self.assertFalse(token.exists())

    def test_create_folder_cli_returns_new_private_application_folder_id(self):
        self.responses.append(Response(_FOLDER))
        with patch('builtins.print') as output:
            self.api.main(['create-folder'])
        self.assertEqual(json.loads(output.call_args.args[0]), {'folder_id': 'sync1'})
        host, method, path, _, body = self.requests[0]
        self.assertEqual((host, method, urlsplit(path).path), ('www.googleapis.com', 'POST', '/drive/v3/files'))
        self.assertEqual(json.loads(body)['appProperties'], _FOLDER['appProperties'])
        self.assertEqual(json.loads(body)['mimeType'], _FOLDER['mimeType'])
        self.assertNotIn('parents', json.loads(body))

    def test_no_sync_to_backup_shared_deleted_or_unrelated_folders(self):
        for invalid in (dict(shared=True), dict(ownedByMe=False), dict(trashed=True), dict(appProperties={}),
                        dict(id='other'), dict(mimeType='application/json')):
            self.responses.append(Response({**_FOLDER, **invalid}))
            with self.assertRaises(ValueError):
                self.api.connect('sync1')
        self.assertEqual({r[1] for r in self.requests}, {'GET'})
        with self.assertRaises(ValueError):
            self.api.connect('../other')

    def test_list_then_download_only_sync_batches_and_preserve_existing_files(self):
        drive = self.connect()
        self.responses.extend([Response(dict(files=[dict(_ITEM, id='backup', name='old.zip')], nextPageToken='page')),
                               Response(dict(files=[_ITEM])), Response(_DATA)])
        self.assertEqual(drive.list_files(), [_ITEM])
        self.assertEqual(parse_qs(urlsplit(self.requests[2][2]).query)['pageToken'], ['page'])
        path = self.temp / 'batch.json'
        drive.download(_ITEM, path)
        with self.assertRaises(FileExistsError):
            drive.download(_ITEM, path)
        self.assertEqual(path.read_bytes(), _DATA)
        for change in (dict(name='backup.zip'), dict(size=0), dict(size='4194305'),
                       dict(sha256Checksum='b' * 64), dict(parents=['other'])):
            with self.assertRaises(ValueError):
                drive.download(dict(_ITEM, **change), self.temp / 'other.json')
        self.responses.append(Response(b'X' * len(_DATA)))
        with self.assertRaises(ValueError):
            drive.download(_ITEM, self.temp / 'other.json')
        self.assertFalse((self.temp / 'other.json').exists())
        self.assertEqual({r[1] for r in self.requests}, {'GET'})

    def test_configurable_short_timeout_applies_to_all_requests_without_retry(self):
        for timeout in (True, 0, 8.5, float('nan')):
            with self.assertRaises(ValueError):
                self.api.connect('sync1', timeout=timeout)
        self.assertFalse(self.requests)
        self.responses.extend([Response(_FOLDER), Response(dict(files=[_ITEM])), Response(_DATA),
                               Response(dict(id='batch1')), Response(_ITEM)])
        drive = self.api.connect('sync1', timeout=2.5)
        drive.download(drive.list_files()[0], self.temp / 'batch.json')
        drive.upload(_ITEM['name'], _DATA)
        with patch('http.client.HTTPSConnection', side_effect=TimeoutError('private-token')) as interrupted:
            with self.assertRaises(ValueError) as err:
                drive.list_files()
            interrupted.assert_called_once()
            self.assertNotIn('private-token', str(err.exception))
        self.assertEqual(self.timeouts, [2.5] * 5)

    def test_incomplete_repeated_or_foreign_pages_fail_closed(self):
        drive = self.connect()
        for pages in ([{'files': [], 'incompleteSearch': True}], [{'files': [_ITEM, _ITEM]}],
                      [{'files': [], 'nextPageToken': 'dup'}] * 2, [{'files': [dict(_ITEM, parents=['other'])]}]):
            self.responses.extend(Response(page) for page in pages)
            with self.assertRaises(ValueError):
                drive.list_files()

    def test_append_upload_bytes_and_independently_confirm_drive_metadata(self):
        drive = self.connect()
        self.responses.extend([Response(dict(id='batch1')), Response(_ITEM)])
        self.assertEqual(drive.upload(_ITEM['name'], _DATA), _ITEM)
        self.assertEqual([r[1] for r in self.requests], ['GET', 'POST', 'GET'])
        host, _, path, headers, body = self.requests[1]
        self.assertEqual((host, urlsplit(path).path), ('www.googleapis.com', '/upload/drive/v3/files'))
        self.assertEqual(parse_qs(urlsplit(path).query)['uploadType'], ['multipart'])
        mime = BytesParser(policy=default).parsebytes(
            ('Content-Type: ' + headers['Content-Type'] + '\r\n\r\n').encode() + body)
        metadata, payload = mime.iter_parts()
        self.assertEqual(json.loads(metadata.get_payload(decode=True)),
                         dict(name=_ITEM['name'], mimeType='application/json', parents=['sync1']))
        self.assertEqual(payload.get_payload(decode=True), _DATA)
        self.assertEqual(urlsplit(self.requests[2][2]).path, '/drive/v3/files/batch1')

    def test_bad_name_digest_or_oversize_never_posts(self):
        drive = self.connect()
        too_big = b' ' * (self.api.MAX_BATCH_BYTES + 1)
        for name, data in [('old.zip', _DATA), (_ITEM['name'], b'{}'),
                           (f'obsidian-sync-v1-{hashlib.sha256(too_big).hexdigest()}.json', too_big)]:
            with self.assertRaises(ValueError):
                drive.upload(name, data)
        self.assertEqual(len(self.requests), 1)

    def test_upload_chunk_then_list_both_chunk_and_commit(self):
        drive = self.connect()
        chunk = dict(_ITEM, id='part1', name=f'obsidian-sync-v1-part-{_SHA}.json')
        self.responses.extend([Response(dict(id='part1')), Response(chunk),
                               Response(dict(files=[chunk, _ITEM])), Response(_DATA)])
        self.assertEqual(drive.upload(chunk['name'], _DATA), chunk)
        self.assertEqual(drive.list_files(), [chunk, _ITEM])
        drive.download(chunk, self.temp / 'chunk')
        self.assertEqual((self.temp / 'chunk').read_bytes(), _DATA)

    def test_metadata_disagreement_or_ambiguous_post_fails_without_mutating_or_retrying(self):
        drive = self.connect()
        for delta in (dict(sha256Checksum='0' * 64), dict(size='1'), dict(parents=['other']),
                      dict(id='other'), dict(name='different.json'), dict(trashed=True),
                      dict(shared=True), dict(ownedByMe=False)):
            self.responses.extend([Response(dict(id='batch1')), Response({**_ITEM, **delta})])
            with self.assertRaises(ValueError):
                drive.upload(_ITEM['name'], _DATA)
        self.responses.append(Response(b'private-token', 307))
        with self.assertRaises(ValueError) as err:
            drive.upload(_ITEM['name'], _DATA)
        self.assertNotIn('private-token', str(err.exception))
        self.assertEqual([r[1] for r in self.requests].count('POST'), 9)
        self.assertEqual({r[1] for r in self.requests}, {'POST', 'GET'})
