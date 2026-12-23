"""Exercise the loopback login, credential boundary and existing personal folder on a mock Drive."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from obsidian_agent import device_token, new_pc, personal_pc, sync_drive, drive_sync
from obsidian_agent.config import load_settings
from obsidian_agent.drive_backup import load_policy
from obsidian_agent.display_numbers import numbered_sources, read_numbers
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.record_views import project_records
from tests.test_drive_sync import SyncCase
from tests.test_public_auth import CLIENT


def grant():
    return dict(access_token='access-example', refresh_token='refresh-example',
                scope=sync_drive._SCOPE, token_type='Bearer', expires_in=3599)


class PersonalLogin(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.profile = self.enterContext(personal_pc.PersonalSession(self.home/'profiles',self.home))
        self.path = self.profile.token
        self.old = self.home/'sync-token.json'
        self.old.write_bytes(b'old-personal-token')
        self.enterContext(patch.dict(os.environ,OBSIDIAN_AGENT_SYNC_TOKEN_FILE=str(self.old),
                                     OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN='legacy-access'))
        self.enterContext(patch.object(device_token,'protect',side_effect=lambda raw:b'WIN'+raw[::-1]))
        self.enterContext(patch.object(device_token,'unprotect',side_effect=lambda raw:raw[3:][::-1]))
        self.enterContext(patch.object(personal_pc,'HOST','example.workers.dev'))
        self.enterContext(patch.object(personal_pc,'CLIENT_SHA256',hashlib.sha256(CLIENT.encode()).hexdigest()))
        self.response = grant()
        self.enterContext(patch.object(sync_drive,'_request',side_effect=self.request))
        self.calls = []
        self.state_ok = True

    def request(self,path,headers,body=None,*,host,timeout):
        self.assertEqual(host,'example.workers.dev')
        self.assertNotIn('Authorization',headers)
        self.calls.append((path,body))
        if path=='/v1/client':
            self.assertIsNone(body)
            return {'client_id':CLIENT}
        self.assertEqual(path,'/v1/token')
        self.assertNotIn('client_secret',str(body))
        return self.response

    def login(self):
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError:
            self.skipTest('Drive extra is required')
        def browser(flow,**kw):
            self.assertEqual(kw['host'],'127.0.0.1')
            self.assertEqual(kw['port'],0)
            flow.redirect_uri='http://127.0.0.1:40009/'
            url,state=flow.authorization_url()
            parts=urlsplit(url)
            self.assertEqual(parts.hostname,'accounts.google.com')
            query=parse_qs(parts.query)
            self.assertEqual(query['code_challenge_method'],['S256'])
            self.assertEqual(query['client_id'],[CLIENT])
            self.assertEqual(query['scope'],[sync_drive._SCOPE])
            self.assertEqual(query['access_type'],['offline'])
            if not self.state_ok:
                state='forged'
            flow.fetch_token(authorization_response='https://127.0.0.1:40009/?code=test-code&state='+state)
            return flow.credentials
        with patch.object(InstalledAppFlow,'run_local_server',browser):
            self.profile.login()

    def test_secretless_device_uses_same_personal_client_and_ignores_environment(self):
        self.login()
        code=json.loads(self.calls[1][1])
        self.assertEqual(set(code),{'grant_type','code','redirect_uri','code_verifier'})
        self.assertEqual(code['grant_type'],'authorization_code')
        self.assertEqual(code['code'],'test-code')
        self.assertGreaterEqual(len(code['code_verifier']),43)
        self.assertEqual(code['redirect_uri'],'http://127.0.0.1:40009/')
        self.assertNotIn(b'refresh-example',self.path.read_bytes())
        raw=device_token.unprotect(self.path.read_bytes())
        self.assertNotIn(b'access-example',raw)
        self.assertNotIn(b'client_secret',raw)
        self.response.pop('refresh_token')
        self.assertEqual(sync_drive._access_token(8,str(self.path)),'access-example')
        self.assertEqual(json.loads(self.calls[2][1]),dict(grant_type='refresh_token',refresh_token='refresh-example'))
        self.assertEqual(sync_drive._access_token(8,str(self.old)),'legacy-access')
        self.assertEqual(self.old.read_bytes(),b'old-personal-token')
        self.profile.close()
        self.assertFalse(self.path.exists())

    def test_bad_client_or_callback_never_sends_code(self):
        with patch.object(personal_pc,'CLIENT_SHA256','d'*64), self.assertRaises(ValueError):
            self.login()
        self.state_ok=False
        with self.assertRaises(ValueError):
            self.login()
        self.assertEqual([p for p,_ in self.calls],['/v1/client']*2)
        self.assertFalse(self.path.exists())

    def test_no_legacy_grant_fallback_or_token_export(self):
        self.path.write_bytes(self.old.read_bytes())
        with self.assertRaises(ValueError):
            sync_drive._access_token(8,str(self.path))
        self.assertFalse(self.calls)
        self.path.unlink()
        self.login()
        with patch.object(personal_pc,'HOST','wrong.workers.dev'), self.assertRaises(ValueError):
            sync_drive._access_token(8,str(self.path))
        self.assertEqual(len(self.calls),2)
        self.response['scope']='https://www.googleapis.com/auth/drive'
        with self.assertRaises(ValueError):
            sync_drive._access_token(8,str(self.path))
        self.assertEqual(self.old.read_bytes(),b'old-personal-token')

    def test_consent_failure_and_extra_scopes_leave_no_credential(self):
        for response in [dict(grant(),refresh_token=''), dict(grant(),scope='wrong'),dict(grant(),client_secret='bad')]:
            self.response=response
            with self.assertRaises(ValueError):
                self.login()
            self.assertFalse(self.path.exists())


class PersonalRestore(SyncCase):
    def test_restore_existing_personal_drive_then_offline_save_and_retry(self):
        self.record(self.a,'chat-1','한글과 줄바꿈\n보존')
        project_records(self.a, self.pid)
        numbered_sources(self.a, self.pid)
        table = read_numbers(self.a)
        cid = next(iter(table[1][self.pid]))
        groups = ProjectGroups(self.a)
        g = groups.create('개발', [dict(project_id=self.pid,mode='selected',source_conversation_ids=[cid])])
        groups.set_default(self.pid,g['group_id'])
        self.sync(self.a)
        self.cloud.list_note_files = self.cloud.list_files
        before = dict(self.cloud.data)
        original = self.raw(self.a)
        policy = load_policy(self.a)
        with personal_pc.PersonalSession(self.root/'new-profile',self.root) as pc:
            pc.token.write_bytes(b'fake')
            with patch.object(new_pc,'folders',return_value=[self.cloud.folder_id]), \
                    patch.object(sync_drive,'connect',return_value=self.cloud) as connect, \
                    patch('obsidian_agent.public_drive.ensure_pair',side_effect=AssertionError):
                folder, = pc.discover()
                preview,_ = pc.inspect(folder,lambda n:None)
                self.assertEqual(preview['groups'],1)
                self.assertEqual(before,self.cloud.data)
                self.assertFalse(pc.config.exists())
                result = pc.install(new_pc.Selection(self.b,{self.pid:self.code_b},[],[],False))
                self.assertEqual(result['status'],'restored')
                self.assertEqual(self.cloud.data,before)
                self.assertEqual(self.raw(self.b),original)
                self.assertEqual(read_numbers(self.b),table)
                self.assertEqual(load_policy(self.b),policy)
                self.enterContext(new_pc._environment(OBSIDIAN_AGENT_CONFIG=pc.config,OBSIDIAN_VAULT_PATH=self.b))
                settings=load_settings(self.root)
                self.assertNotIn('public_backup_folder_id',settings.config['drive_sync'])
                self.record(self.b,'chat-2','오프라인')
                local=self.raw(self.b)
                self.cloud.offline=True
                self.assertEqual(drive_sync.run_sync(settings,'save')['status'],'pending')
                self.assertEqual(self.raw(self.b),local)
                self.cloud.offline=False
                self.assertEqual(drive_sync.run_sync(settings,'save')['uploaded_records'],1)
                self.assertEqual(drive_sync.run_sync(settings,'save')['uploaded_records'],0)
                self.assertTrue(all(c.kwargs['token_file']==str(pc.token) for c in connect.call_args_list))
                self.assertEqual(self.raw(self.a),original)
                self.assertEqual(load_policy(self.a),policy)
                self.assertEqual(self.sync(self.a)['downloaded_records'],1)
        self.assertTrue(pc.token.is_file())
