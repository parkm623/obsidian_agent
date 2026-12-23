"""New personal PC. Only PKCE exchange and refresh use the fixed login relay."""
import hashlib
import json
import os
from pathlib import Path
import re
import time

from obsidian_agent import device_token, sync_drive
from obsidian_agent.new_pc import Session
from obsidian_agent.record_io import checked, encoded
from obsidian_agent.restore_drive import _bearer, _private_output


# The distribution binds the relay to the original personal Google application.
# Never take a token destination from a downloaded vault, user input or environment.
HOST = 'obsidian-agent-personal-auth.pages.dev'
CLIENT_SHA256 = '50879e3be1ac70bcd3089b6b7e811824fbb5970e00542423655711aba247df6d'
TOKEN_NAME = 'personal-login.dpapi'
_PROFILE = 'personal-drive-v1'


def _endpoint():
    if (not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+\.workers|\.pages|\.workers)\.dev', HOST)
            or not re.fullmatch(r'[a-f0-9]{64}', CLIENT_SHA256)):
        raise ValueError('Personal login relay has not been configured')
    return HOST


def _exchange(body, timeout):
    result = sync_drive._request('/v1/token', {'Content-Type': 'application/json'}, encoded(body),
                                 host=_endpoint(), timeout=timeout)
    if (set(result) - {'scope','token_type','expires_in','access_token','refresh_token'}
            or result.get('scope') != sync_drive._SCOPE or result.get('token_type') != 'Bearer'
            or type(result.get('expires_in')) is not int or result['expires_in'] < 1):
        raise ValueError('Unexpected personal login token response')
    _bearer(result.get('access_token'))
    return result


def _refresh_grant(value):
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{1,8192}', value):
        raise ValueError('Invalid personal refresh token')
    return value


def _authorize():
    from google_auth_oauthlib.flow import InstalledAppFlow
    from oauthlib.oauth2.rfc6749.parameters import parse_authorization_code_response

    class PersonalFlow(InstalledAppFlow):
        def authorization_url(self, **kwargs):
            url, self.login_state = super().authorization_url(**kwargs)
            return url, self.login_state

        def fetch_token(self, *, authorization_response, **kwargs):
            # run_local_server uses https in the returned URL for oauthlib parsing.
            if not self.login_state or not authorization_response.startswith(
                    self.redirect_uri.replace('http://', 'https://', 1) + '?'):
                raise ValueError('Unexpected login redirect')
            reply = parse_authorization_code_response(authorization_response, state=self.login_state)
            result = _exchange(dict(grant_type='authorization_code', code=reply['code'],
                                    code_verifier=self.code_verifier, redirect_uri=self.redirect_uri), 15)
            self.oauth2session.token = dict(result, expires_at=time.time() + result['expires_in'])
            return result

    info = sync_drive._request('/v1/client', {}, host=_endpoint(), timeout=8)
    client_id = sync_drive.public_client_id(info.get('client_id'))
    if set(info) != {'client_id'} or hashlib.sha256(client_id.encode('ascii')).hexdigest() != CLIENT_SHA256:
        raise ValueError('Unexpected personal application')
    config = dict(client_id=client_id, client_secret=None, token_uri=sync_drive._TOKEN_URI,
                  auth_uri='https://accounts.google.com/o/oauth2/v2/auth')
    flow = PersonalFlow.from_client_config({'installed': config}, scopes=[sync_drive._SCOPE],
                                           autogenerate_code_verifier=True)
    grant = flow.run_local_server(host='127.0.0.1', port=0, timeout_seconds=180,
                                  authorization_prompt_message=None, prompt='consent select_account')
    return _refresh_grant(grant.refresh_token)


def access_token(timeout, path):
    from obsidian_agent.new_pc_clients import _local
    path = _local(Path(path))
    if path.name != TOKEN_NAME or path.stat().st_size > 65536 or path.stat().st_nlink != 1:
        raise ValueError('Invalid personal token file')
    try:
        saved = json.loads(device_token.unprotect(path.read_bytes()))
        if not isinstance(saved, dict):
            raise ValueError
        refresh = _refresh_grant(saved.pop('refresh_token', None))
        if saved != dict(profile=_PROFILE, host=_endpoint(), client_sha256=CLIENT_SHA256,
                         scope=sync_drive._SCOPE):
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise ValueError('Invalid personal device token') from None
    return _exchange(dict(grant_type='refresh_token', refresh_token=refresh), timeout)['access_token']


class PersonalSession(Session):
    """Use the legacy personal Drive layout and existing read-only restore wizard."""
    personal_relay = True

    def __init__(self, base, home):
        super().__init__(base, home, None)
        self.token = checked(self.profile, self.profile / TOKEN_NAME)

    def login(self):
        _endpoint()
        if self.token.exists():
            raise ValueError('Existing personal login')
        try:
            refresh = _authorize()
        except Exception:
            raise ValueError('Google authorization failed or was cancelled') from None
        credential = encoded(dict(profile=_PROFILE, host=HOST, client_sha256=CLIENT_SHA256,
                                  scope=sync_drive._SCOPE, refresh_token=refresh))
        protected = device_token.protect(credential)
        with _private_output(self.token) as output:
            output.write(protected)


def main():
    from obsidian_agent.new_pc_ui import launch
    base = Path(os.environ['LOCALAPPDATA']) / 'ObsidianAgent' / 'Personal'
    with PersonalSession(base, Path.home()) as session:
        return launch(session)


if __name__ == '__main__':
    raise SystemExit(main())
