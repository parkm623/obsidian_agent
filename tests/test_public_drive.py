"""No credential files, network traffic or real Drive objects."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from obsidian_agent import public_drive, sync_drive
from obsidian_agent.record_io import digest, encoded


TOKEN = Path('synthetic-token.json')
ZIP = 'obsidian-12345678-abcd-1234-abcd-123456789abc-2026-12-23-1000.zip'
URL = 'https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id=test'


class FakeDrive:
    def __init__(self):
        self.folders, self.files, self.actions = {}, [], []

    def request(self, path, headers, body=None, *, timeout):
        assert headers['Authorization'] == 'Bearer test-token'
        endpoint, params = urlsplit(path).path, parse_qs(urlsplit(path).query)
        if endpoint.endswith('/generateIds'):
            assert params['count'] == ['2']
            self.actions.append('generate')
            return {'ids': ['sync-id', 'backup-id']}
        if endpoint == '/drive/v3/files':
            if body is not None:
                data = json.loads(body)
                assert data['id'] not in self.folders
                data.update(ownedByMe=True, shared=False, trashed=False)
                self.folders[data['id']] = data
                self.actions.append(data['id'])
                return deepcopy(data)
            query = params['q'][0]
            if 'in parents' in query:
                assert "'backup-id' in parents" in query
                return dict(files=deepcopy(self.files))
            assert 'appProperties' in query and 'trashed = false' in query
            return dict(files=deepcopy(list(self.folders.values())))
        assert endpoint.startswith('/drive/v3/files/') and body is None
        return deepcopy(self.folders[endpoint.rsplit('/', 1)[1]])


def archive(name, raw, **kwargs):
    mime = 'application/zip' if name == ZIP else 'application/json'
    return dict(dict(name=name, id='archive', mimeType=mime, parents=['backup-id'],
                     size=str(len(raw)), sha256Checksum=digest(raw), version='1',
                     ownedByMe=True, shared=False, trashed=False, modifiedTime='2026-12-23T01:02:03Z'),
                **kwargs)


class TransportTests(TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.temp) / 'backup'
        self.remote = FakeDrive()
        self.public_token = self.enterContext(patch.object(sync_drive, 'public_access_token', create=True,
                                                            return_value='test-token'))
        self.enterContext(patch.object(sync_drive, '_access_token',
                                       side_effect=AssertionError('must not touch personal credentials')))
        self.request = self.enterContext(patch.object(sync_drive, '_request', side_effect=self.remote.request))
        self.connect = self.enterContext(patch('http.client.HTTPSConnection'))
        self.connect.side_effect = AssertionError('unexpected additional network request')

    def setup_pair(self):
        pair = public_drive.ensure_pair(TOKEN, None)
        self.assertEqual((pair['sync'], pair['backup']), ('sync-id', 'backup-id'))
        self.assertEqual(self.remote.actions, ['generate', 'sync-id', 'backup-id'])
        self.assertTrue(pair['pair'])
        self.assertEqual(sync_drive._folder_id(self.remote.folders[pair['sync']]), 'sync-id')
        self.assertEqual(self.remote.folders['backup-id']['appProperties']['obsidianAgentBackup'], 'v1')
        return pair

    def test_preview_and_reuse_do_not_write_to_a_second_accounts_drive(self):
        self.assertEqual(public_drive.list_pairs(TOKEN), [])
        self.assertEqual(self.remote.actions, [])
        pair = self.setup_pair()
        self.remote.actions.clear()
        self.assertEqual(public_drive.list_pairs(TOKEN), [pair])
        self.assertEqual(public_drive.ensure_pair(TOKEN, pair), pair)
        with self.assertRaises(ValueError):
            public_drive.ensure_pair(TOKEN, None)
        with self.assertRaises(ValueError):
            public_drive.ensure_pair(TOKEN, dict(pair, sync='someone-else'))
        self.assertEqual(self.remote.actions, [])
        self.public_token.assert_called_with(8, token_file=str(TOKEN))

    def test_unmarked_legacy_folder_must_never_be_adopted(self):
        self.remote.folders['private'] = dict(id='private', mimeType=sync_drive._FOLDER_TYPE,
                                              appProperties={'obsidianAgentSync':'v1'}, shared=False,
                                              ownedByMe=True, trashed=False)
        self.assertEqual(public_drive.list_pairs(TOKEN), [])
        self.setup_pair()
        with self.assertRaises(ValueError):
            public_drive.backup_store('private','backup-id', TOKEN)
        self.assertEqual(self.remote.folders['private']['appProperties'], {'obsidianAgentSync':'v1'})

    def test_lost_ack_after_first_create_reuses_existing_folder_and_peer_id(self):
        def interrupt(path, headers, body=None, **options):
            result = self.remote.request(path, headers, body, **options)
            if body and result['id'] == 'sync-id':
                raise sync_drive.DriveConnectionError('offline')
            return result
        self.request.side_effect = interrupt
        with self.assertRaises(sync_drive.DriveConnectionError):
            public_drive.ensure_pair(TOKEN, None)
        self.request.side_effect = self.remote.request
        pending, = public_drive.list_pairs(TOKEN)
        self.assertIsNone(pending['backup'])
        self.assertEqual(public_drive.ensure_pair(TOKEN, pending)['backup'], 'backup-id')
        self.assertEqual(self.remote.actions, ['generate','sync-id','backup-id'])

    def test_incomplete_or_duplicate_listing_must_not_create_more_folders(self):
        for page in (dict(incompleteSearch=True, files=[]), dict(files=[], nextPageToken='one'), {}):
            self.request.side_effect = None
            self.request.return_value = page
            with self.subTest(page=page), self.assertRaises(ValueError):
                public_drive.ensure_pair(TOKEN, None)
        self.assertEqual(self.remote.actions, [])

    def test_racing_first_setup_and_stale_results_require_explicit_selection(self):
        self.setup_pair()
        complete = public_drive.list_pairs(TOKEN)[0]
        other = deepcopy(self.remote.folders['sync-id'])
        other['appProperties'].update(obsidianAgentPair='second', obsidianAgentBackupId='other')
        other['id'] = 'second'
        self.remote.folders['second'] = other
        self.assertEqual(len(public_drive.list_pairs(TOKEN)), 2)
        self.assertEqual(public_drive.ensure_pair(TOKEN,complete), complete)
        self.assertEqual(self.remote.actions, ['generate','sync-id','backup-id'])

    def test_regular_sync_connection_checks_the_paired_public_backup(self):
        self.setup_pair()
        sync_drive.connect('sync-id',token_file=str(TOKEN), public_backup_id='backup-id')
        with self.assertRaises(ValueError):
            sync_drive.connect('sync-id',token_file=str(TOKEN), public_backup_id='another-account')

    def test_skipping_local_backup_performs_no_network_or_refresh_until_listing(self):
        self.setup_pair()
        self.public_token.reset_mock()
        self.request.reset_mock()
        store = public_drive.backup_store('sync-id', 'backup-id', TOKEN, lazy=True)
        self.assertEqual(store.folder_id, 'backup-id')
        self.request.assert_not_called()
        self.public_token.assert_not_called()
        self.remote.folders['backup-id']['shared'] = True
        with self.assertRaises(ValueError):
            store.list_files()
        self.public_token.assert_called_once_with(8, token_file=str(TOKEN))

    def test_malformed_folder_markers_fail_closed(self):
        self.setup_pair()
        self.remote.folders['backup-id']['appProperties'] = 1
        with self.assertRaises(ValueError):
            public_drive.list_pairs(TOKEN)

    def test_unowned_shared_mismatched_or_damaged_folders_are_never_written(self):
        pair = self.setup_pair()
        self.remote.actions.clear()
        for edit in (dict(id='sync-id'), dict(shared=True), dict(ownedByMe=False), dict(trashed=True),
                     dict(mimeType='text/plain'), dict(appProperties={})):
            with self.subTest(edit=edit),patch.dict(self.remote.folders['backup-id'],edit):
                with self.assertRaises(ValueError):
                    public_drive.ensure_pair(TOKEN, pair)
                with self.assertRaises(ValueError):
                    public_drive.backup_store('sync-id','backup-id', TOKEN)
        self.assertFalse(self.remote.actions)

    def store(self):
        self.setup_pair()
        store = public_drive.backup_store('sync-id','backup-id', TOKEN)
        self.assertEqual(store.folder_id,'backup-id')
        return store

    def test_duplicate_names_must_match_exactly(self):
        store = self.store()
        self.remote.files = [archive(ZIP,b'one')]
        self.assertEqual(store.list_files(),self.remote.files)
        self.path.write_bytes(b'one')
        self.assertEqual(store.upload(ZIP,self.path),self.remote.files[0])
        self.path.write_bytes(b'two')
        with self.assertRaises(ValueError):
            store.upload(ZIP,self.path)
        self.connect.assert_not_called()

    def test_reject_backup_paths_and_unknown_file_metadata(self):
        store = self.store()
        self.path.write_bytes(b'local backup')
        for value in ('not-a-backup', '../'+ZIP, ZIP+'.tmp', 'obsidian-group-settings-'+'a'*64+'.json'):
            with self.subTest(name=value),self.assertRaises(ValueError):
                store.upload(value,self.path)
        for edit in (dict(parents=['sync-id']),dict(shared=True),dict(ownedByMe=False),dict(trashed=True),
                     dict(sha256Checksum=None),dict(size='-1'),dict(mimeType='application/json'),
                     dict(modifiedTime='missing')):
            self.remote.files = [archive(ZIP,b'content',**edit)]
            with self.subTest(edit=edit),self.assertRaises(ValueError):
                store.list_files()

    def transport(self, *responses):
        requests = []
        answers = iter(responses)
        def connect(host, **options):
            self.assertEqual(host,'www.googleapis.com')
            transport = Mock()
            transport.request.side_effect = lambda method,path,body,headers: requests.append(
                dict(method=method,path=path,body=body,headers=headers))
            status, headers, payload = next(answers)
            stream = BytesIO(encoded(payload))
            stream.status, stream.getheader = status, headers.get
            transport.getresponse.return_value = stream
            return transport
        self.connect.side_effect = connect
        return requests

    def test_resumable_large_archive_and_credential_isolation(self):
        store = self.store()
        raw = b'backup'*1_000_000
        self.path.write_bytes(raw)
        commit = archive(ZIP, raw)
        requests = self.transport((200, {'Location':URL}, {}), (308, {'Range':'bytes=0-4194303'}, {}),
                                  (201, {}, commit))
        self.assertEqual(store.upload(ZIP, self.path),commit)
        init, first, last = requests
        self.assertEqual([x['method'] for x in requests],['POST','PUT','PUT'])
        self.assertEqual(json.loads(init['body'])['parents'],['backup-id'])
        self.assertEqual(init['headers']['X-Upload-Content-Length'],str(len(raw)))
        self.assertIn('uploadType=resumable',init['path'])
        self.assertEqual(first['headers']['Content-Range'],'bytes 0-4194303/6000000')
        self.assertEqual(last['headers']['Content-Range'],'bytes 4194304-5999999/6000000')
        self.assertEqual(first['body']+last['body'],raw)
        self.assertTrue(all(r['path'].startswith('/upload/drive/v3/files?') for r in requests))

    def test_immutable_group_name_and_complete_response_required(self):
        store = self.store()
        raw = b'{}'
        self.path.write_bytes(raw)
        name = f'obsidian-group-settings-{digest(raw)}.json'
        for edit in (dict(size='3'),dict(sha256Checksum='a'*64),dict(shared=True),dict(parents=['elsewhere'])):
            self.transport((200,{'Location':URL},{}),(200,{},archive(name,raw,**edit)))
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                store.upload(name,self.path)
        self.transport((200,{'Location':URL},{}),(200,{},archive(name,raw)))
        self.assertEqual(store.upload(name,self.path),archive(name,raw))

    def test_lost_upload_ack_rechecks_name_before_any_retry(self):
        store = self.store()
        self.path.write_bytes(b'zip')
        requests = self.transport((200,{'Location':URL},{}),(503,{},{}))
        with self.assertRaises(ValueError):
            store.upload(ZIP,self.path)
        self.remote.files = [archive(ZIP,b'zip')]
        self.assertEqual(store.upload(ZIP,self.path),self.remote.files[0])
        self.assertEqual(len(requests),2)

    def test_partial_range_restarts_at_acknowledged_byte(self):
        store = self.store()
        self.path.write_bytes(b'abcdefg')
        requests = self.transport((200,{'Location':URL},{}),(308,{'Range':'bytes=0-1'},{}),
                                  (200,{},archive(ZIP,b'abcdefg')))
        store.upload(ZIP,self.path)
        self.assertEqual(requests[-1]['body'], b'cdefg')
        self.assertEqual(requests[-1]['headers']['Content-Range'], 'bytes 2-6/7')

    def test_reject_untrusted_resumable_locations_and_nonadvancing_ranges(self):
        store = self.store()
        self.path.write_bytes(b'1'*100)
        for url in (URL.replace('https','http'),URL.replace('googleapis.com','googleapis.com.example'),
                    URL.replace('www.','x@www.'),URL.replace('/upload/', '/other/'),None):
            requests = self.transport((200,{'Location':url},{}))
            with self.subTest(url=url),self.assertRaises(ValueError):
                store.upload(ZIP, self.path)
            self.assertEqual(len(requests),1)
        for response in ((308,{'Range':'bytes=0-150'},{}),(308,{},{}),(307,{'Location':'https://example/'},{})):
            self.transport((200,{'Location':URL},{}), response)
            with self.assertRaises(ValueError):
                store.upload(ZIP,self.path)
