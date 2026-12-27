"""Opt-in OpenID Connect client for isolated build and community instances."""

import hashlib
from urllib.parse import urlencode
import json
import os
import secrets
import threading
import time
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


class OIDC:
    def __init__(self, *, service, links, issuer, origin, client_id, client_secret, required_acr):
        self.service, self.links = service, links
        self.issuer, self.origin = issuer, origin
        self.client_id, self.client_secret = client_id, client_secret
        self.required_acr = required_acr
        for url in (issuer, origin):
            parts = urlsplit(url)
            loopback = parts.hostname == 'localhost' or (parts.hostname or '').endswith('.localhost')
            if parts.scheme != 'https' and not (parts.scheme == 'http' and loopback):
                raise ValueError('OIDC requires HTTPS outside local rehearsal')
            if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError('Invalid OIDC URL')
        if urlsplit(origin).path:
            raise ValueError('Configure the application origin without a path')
        if not required_acr:
            raise ValueError('Configure the provider assurance level')
        self.metadata = None
        self.flows = {}
        self.logout_tokens = {}
        self.logout_dirs = None
        self.lock = threading.Lock()

    @classmethod
    def from_file(cls, path, service, origins):
        from ki2sso_links import AccountLinks

        settings = json.loads(Path(path).read_text(encoding='utf-8'))
        origin = settings['origin']
        if origin not in origins or not origin.startswith('https://') or not settings['issuer'].startswith('https://'):
            raise ValueError('SSO configuration requires explicit HTTPS service and issuer origins')
        secret_path = Path(settings.pop('client_secret_file'))
        if os.name == 'posix' and secret_path.stat().st_mode & 0o077:
            raise ValueError('The OIDC client secret file must be readable only by its owner')
        secret = secret_path.read_text(encoding='utf-8').strip()
        if not secret:
            raise ValueError('Missing OIDC client secret')
        dirs = settings.pop('logout_dirs', None)
        obj = cls(service=service, links=AccountLinks(settings.pop('links_db')), client_secret=secret, **settings)
        if dirs is not None:
            obj.enable_logout(dirs)
        return obj

    def enable_logout(self, dirs):
        if len(dirs) != 2 or not all(Path(d).is_dir() for d in dirs):
            raise ValueError('Missing local or peer revocation directory')
        self.logout_dirs = tuple(map(Path, dirs))
        with self.links.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS oidc_sid (
                token_hash TEXT PRIMARY KEY, sid_hash TEXT NOT NULL)""")

    def revoked(self, sid_hash):
        for folder in self.logout_dirs:
            try:
                (folder / sid_hash).lstat()
                return True
            except FileNotFoundError:
                if not folder.is_dir():
                    return True
            except OSError:
                return True
        return False

    def register_logout(self, token_hash, sid, refresh):
        if not isinstance(sid, str) or not sid:
            raise PermissionError('Missing provider session')
        digest = self.digest(self.issuer + '\0' + sid)
        if self.revoked(digest):
            raise PermissionError('Provider session ended')
        with self.links.connect() as db:
            db.execute('INSERT INTO oidc_sid VALUES (?,?)', (token_hash, digest))
        now = time.monotonic()
        with self.lock:
            self.logout_tokens = {k:v for k,v in self.logout_tokens.items() if v[0]>now}
            if refresh:
                self.logout_tokens[token_hash] = (now+28800, refresh)

    def sid_for(self, token_hash):
        with self.links.connect() as db:
            row = db.execute('SELECT sid_hash FROM oidc_sid WHERE token_hash=?',(token_hash,)).fetchone()
            if row:
                return row[0]
            if db.execute('SELECT 1 FROM sso_sessions WHERE service=? AND token_hash=?',
                          (self.service,token_hash)).fetchone():
                return ''  # Pre-migration SSO must reauthenticate.
            return None

    def logout(self, token):
        if not self.logout_dirs or not token:
            return None
        key = self.digest(token)
        sid = self.sid_for(key)
        if not sid:
            return None
        marker = self.logout_dirs[0] / sid
        try:
            marker.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
        with self.lock:
            cached = self.logout_tokens.pop(key, None)
        endpoint = self.issuer.rstrip('/') + '/protocol/openid-connect/logout'
        if cached and cached[0] > time.monotonic():
            import requests
            try:
                response = requests.post(endpoint, data={'refresh_token':cached[1]},
                    auth=(self.client_id,self.client_secret), timeout=5, allow_redirects=False)
                if response.status_code == 204:
                    return None
            except requests.RequestException:
                pass
        # After restart or timeout let Keycloak confirm logout in the browser.
        return endpoint + '?' + urlencode({'client_id':self.client_id})


    def discover(self):
        import requests

        if self.metadata is not None:
            return self.metadata
        response = requests.get(self.issuer.rstrip('/')+'/.well-known/openid-configuration', timeout=5)
        response.raise_for_status()
        metadata = response.json()
        if metadata['issuer'] != self.issuer:
            raise ValueError('Unexpected provider issuer')
        for key in ('authorization_endpoint', 'token_endpoint', 'jwks_uri'):
            endpoint = urlsplit(metadata[key])
            if (not endpoint.hostname or endpoint.username or endpoint.password or endpoint.fragment
                    or endpoint.scheme != urlsplit(self.issuer).scheme
                    or (endpoint.scheme == 'http' and endpoint.netloc != urlsplit(self.issuer).netloc)):
                raise ValueError('Invalid provider endpoint')
        self.metadata = metadata
        return metadata

    def client(self, **kwargs):
        from authlib.integrations.requests_client import OAuth2Session
        return OAuth2Session(self.client_id, self.client_secret, scope='openid',
                             redirect_uri=self.origin+'/sso/callback', code_challenge_method='S256', **kwargs)

    def start(self):
        generation = self.links.generation()
        if generation is None:
            raise PermissionError('SSO disabled')
        metadata = self.discover()
        browser, state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(4))
        now = time.monotonic()
        with self.lock:
            self.flows = {key: value for key, value in self.flows.items() if value[0] > now}
            if len(self.flows) >= 128:
                raise PermissionError('Too many pending SSO requests')
            self.flows[browser] = (now+300, state, nonce, verifier, generation)
        with self.client() as client:
            url, _ = client.create_authorization_url(metadata['authorization_endpoint'],
                state=state, nonce=nonce, code_verifier=verifier, acr_values=self.required_acr)
        secure = '; Secure' if self.origin.startswith('https:') else ''
        return url, f'kiki_oidc_flow={browser}; Path=/sso/callback; HttpOnly; SameSite=Lax; Max-Age=300{secure}'

    def finish(self, path, cookies, store, *, prepare_session=None):
        import requests
        from authlib.jose import JsonWebToken
        from authlib.oidc.core import CodeIDToken

        jar = SimpleCookie(cookies)
        browser = jar.get('kiki_oidc_flow')
        with self.lock:
            flow = self.flows.pop(browser.value, None) if browser else None
        if not flow:
            raise PermissionError('Missing SSO transaction')
        expiry, state, nonce, verifier, generation = flow
        query = parse_qs(urlsplit(path).query)
        if (time.monotonic() >= expiry or self.links.generation() != generation
                or query.get('state') != [state] or len(query.get('code', [])) != 1
                or query.get('iss', [self.issuer]) != [self.issuer]):
            raise PermissionError('Invalid SSO transaction')
        metadata = self.discover()
        with self.client(state=state) as client:
            token = client.fetch_token(metadata['token_endpoint'],
                                       code=query['code'][0], code_verifier=verifier, timeout=5)
        keys = requests.get(metadata['jwks_uri'], timeout=5)
        keys.raise_for_status()
        claims = JsonWebToken(['RS256']).decode(token['id_token'], keys.json(), claims_cls=CodeIDToken,
            claims_options={'iss': {'essential': True, 'value': self.issuer},
                            'aud': {'essential': True, 'value': self.client_id}},
            claims_params={'nonce': nonce, 'client_id': self.client_id, 'access_token': token.get('access_token')})
        claims.validate(leeway=10)
        if claims.get('acr') != self.required_acr:
            raise PermissionError('Required authentication assurance missing')
        account = self.links.resolve(self.service, (claims['iss'], claims['sub']), store.user)
        if not account:
            raise PermissionError('No enabled local account binding')
        local_token, session = store.new_session(account['name'])
        try:
            if not self.links.track(self.service, self.digest(local_token), generation):
                raise PermissionError('SSO disabled during login')
            if self.logout_dirs:
                self.register_logout(self.digest(local_token), claims.get('sid'), token.get('refresh_token'))
            if prepare_session:
                prepare_session(local_token, session)
        except Exception:
            store.revoke(local_token)
            raise
        return local_token

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def session_allowed(self, token):
        if not token:
            return True
        key = self.digest(token)
        if not self.links.session_allowed(self.service, key):
            return False
        if not self.logout_dirs:
            return True
        sid = self.sid_for(key)
        return sid is None or bool(sid and not self.revoked(sid))
