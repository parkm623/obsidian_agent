"""Public PKCE authorization must never consult the personal OAuth configuration."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from obsidian_agent import sync_drive as drive
from obsidian_agent.record_io import encoded, read_json

CLIENT = '123-abc.apps.googleusercontent.com'


class ExternalLogin(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.folder / 'token.json'
        self.enterContext(patch('obsidian_agent.device_token.protect', side_effect=lambda data: b'opaque'+data[::-1]))
        self.enterContext(patch('obsidian_agent.device_token.unprotect', side_effect=lambda data: data[6:][::-1]))
        self.private = self.folder / 'personal.json'
        self.private.write_bytes(encoded(dict(client_id=CLIENT,client_secret='local-only',
                                              scopes=[drive._SCOPE],token_uri=drive._TOKEN_URI,refresh_token='private')))
        self.enterContext(patch.dict(os.environ, OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN='old-bearer',
                                    OBSIDIAN_AGENT_SYNC_TOKEN_FILE=str(self.private)))

    def test_public_browser_flow_uses_a_verifier_and_no_client_secret(self):
        try:
            import requests
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError:
            self.skipTest('Drive extra is required')
        def issue(request, **kwargs):
            self.assertEqual(request.url,drive._TOKEN_URI)
            self.assertNotIn('Authorization',request.headers)
            params = parse_qs(request.body,keep_blank_values=True)
            self.assertEqual(params['client_id'],[CLIENT])
            self.assertNotIn('client_secret',params)
            self.assertGreaterEqual(len(params['code_verifier'][0]),43)
            response = requests.Response()
            response.request = request
            response.status_code=200
            response._content=encoded(dict(access_token='example',refresh_token='mine',expires_in=3600,
                                           scope=drive._SCOPE,token_type='Bearer'))
            return response
        def browser(flow, **kwargs):
            self.assertEqual(kwargs['host'],'127.0.0.1')
            flow.redirect_uri='http://127.0.0.1:4567/'
            url, state=flow.authorization_url()
            query=parse_qs(urlsplit(url).query)
            self.assertEqual(query['scope'],[drive._SCOPE])
            self.assertEqual(query['access_type'],['offline'])
            self.assertEqual(query['code_challenge_method'],['S256'])
            with patch.object(requests.Session,'send',side_effect=issue):
                flow.fetch_token(authorization_response='https://127.0.0.1:4567/?code=ok&state='+state)
            return flow.credentials
        with patch.object(InstalledAppFlow, 'run_local_server', browser):
            drive.authorize_public(CLIENT,self.path)
        self.assertNotIn(b'mine',self.path.read_bytes())
        self.assertTrue(self.path.read_bytes().startswith(b'opaque'))
        data=json.loads(self.path.read_bytes()[6:][::-1])
        self.assertEqual(data['refresh_token'],'mine')
        self.assertNotIn('client_secret',data)
        self.assertNotIn('access_token',data)
        self.assertEqual(read_json(self.private)['refresh_token'],'private')
        with patch.object(drive,'_request',return_value={'access_token':'own'}) as post:
            self.assertEqual(drive.public_access_token(8,token_file=str(self.path)),'own')
            self.assertEqual(parse_qs(post.call_args.args[2]),dict(client_id=[CLIENT],
                            grant_type=['refresh_token'],refresh_token=['mine']))
        self.assertEqual(drive._access_token(8),'old-bearer')

    def test_personal_token_and_injected_client_cannot_start_a_public_connection(self):
        with patch.object(drive,'_request') as call:
            with self.assertRaises(ValueError):
                drive.public_access_token(8,token_file=str(self.private))
            for value in (None,'','../x',CLIENT+'?bad',CLIENT+' ', 'https://example.org/'):
                with self.assertRaises(ValueError):
                    drive.authorize_public(value,self.path)
            with self.assertRaises(ValueError):
                drive.authorize_public(CLIENT,self.private)
            call.assert_not_called()
            self.assertFalse(self.path.exists())

    def test_denial_or_extra_scopes_leave_no_token(self):
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError:
            self.skipTest('Drive extra is required')
        with patch.object(InstalledAppFlow,'run_local_server') as login:
            login.return_value.refresh_token='sensitive'
            login.return_value.granted_scopes=[drive._SCOPE,'full-drive']
            with self.assertRaisesRegex(ValueError,'authorization failed'):
                drive.authorize_public(CLIENT,self.path)
            login.side_effect=OSError('private information')
            with self.assertRaisesRegex(ValueError,'authorization failed') as caught:
                drive.authorize_public(CLIENT,self.path)
            self.assertNotIn('private',str(caught.exception))
            self.assertFalse(self.path.exists())
