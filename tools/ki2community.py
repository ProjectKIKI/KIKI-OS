"""Loopback-only KIKI community server. Always use a separate account directory."""
import argparse
import os
import datetime as dt
import json
import secrets
import base64
import re
import ssl
import signal
import time
import threading
import hmac
import sqlite3
import hashlib
from contextlib import closing
import ki2community_extra as extra
import tempfile
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from ki2ci import JobStore
from ki2ci_auth import AuthStore, password_valid
from ki2users import AccountError

WEB = Path(__file__).resolve().parents[1] / 'community-portal'
FLOW = {'접수':['검토 중','중복 요청'], '검토 중':['추가 정보 요청','채택','반려','중복 요청'],
        '추가 정보 요청':['검토 중'], '채택':['개발 진행','시험 빌드','해결 완료'],
        '개발 진행':['시험 빌드','해결 완료'], '시험 빌드':['자동 검증','개발 진행'],
        '자동 검증':['릴리즈 반영','개발 진행'], '릴리즈 반영':['해결 완료'],
        '반려':[], '중복 요청':[], '해결 완료':[]}
FILES = {'index.html':'text/html','community.js':'text/javascript','app.js':'text/javascript',
         'qrcode-generator.js':'text/javascript',
         'forms.js':'text/javascript','style.css':'text/css','data.json':'application/json','kiki.svg':'image/svg+xml'}


def check(ok, status=400, message='입력 내용을 확인하세요.'):
    if not ok:
        raise Failure(status, message)


class Failure(Exception):
    pass


def text(value, limit):
    check(isinstance(value, str) and 0 < len(value.strip()) <= limit)
    return value.strip()


def server(root, port=0, jobs=None, demo=False, tls=None, strict_forms=True, validation=None, signing_db=None, smtp=None, scanner=None, enforce_admin_mfa=True, archive=None, archive_index=None, archive_metadata=None, hostname='127.0.0.1', public_signing_request=None, oidc=None, bind='127.0.0.1', public_port=None):
    root = root.resolve()
    check(root != WEB and WEB not in root.parents)
    root.mkdir(parents=True, exist_ok=True)
    marker = root / '.community'
    if not marker.exists():
        check(not any(root.iterdir()))
        marker.touch()
    store = AuthStore(root)
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS topics (id TEXT PRIMARY KEY, owner TEXT, post INTEGER, payload TEXT)')
        extra.initialize(db)
        db.execute("CREATE TABLE IF NOT EXISTS community_otp_used(name TEXT PRIMARY KEY,counter INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS community_mfa_sessions(token TEXT PRIMARY KEY)")
    credentials = {}
    if demo:
        check(not store.configured() and jobs is None)
        jobs = JobStore(root / 'ci')
        job = jobs.create('community-preview')
        job.update(status='success', finished_at=dt.datetime.now(dt.timezone.utc).isoformat())
        jobs.write(job)
        credentials = {n:secrets.token_urlsafe(32) for n in ('manager','member','reader')}
        store.bootstrap()
        store.setup((root/'setup-code').read_text().strip(),'manager',credentials['manager'])
        for n, role in [('member','operator'),('reader','viewer')]:
            store.change_password(n,store.create_user('manager',n,role),credentials[n])
    elif not store.configured():
        store.bootstrap()

    def validation_rows():
        if archive:
            from ki2validation import archived_openstack_inventory
            rows=archived_openstack_inventory(archive,archive_index,archive_metadata)['rows']
            if signing_db and public_signing_request:
                for row in rows:
                    observed=row.get('observed_publication')
                    if observed:
                        row['observed_signing']=extra.signing_status(signing_db,public_signing_request,observed['index_sha256'])
            return rows
        if validation is None: return []
        result=json.loads(validation.read_text(encoding='utf-8'))
        check(result.get('schema')=='kiki-validation-overview-v1' and result.get('automatic_promotion') is False)
        return result['rows']

    def job_data(j):
        return dict(id=j['id'],status=j['status'],pipeline=j.get('pipeline',''))

    class Handler(BaseHTTPRequestHandler):
        def log_request(self, code='-', size='-'):
            if self.path.startswith('/sso/callback?'):
                self.log_message('%s /sso/callback %s %s', self.command, str(code), str(size))
                return
            super().log_request(code, size)

        def reply(self, status, obj, mime='application/json', cookie=None):
            body = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type',mime+'; charset=utf-8')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=()')
            if tls: self.send_header('Strict-Transport-Security','max-age=31536000')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; form-action 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; connect-src 'self'")
            if cookie is not None:
                self.send_header('Set-Cookie','kiki_community='+cookie+'; Path=/; HttpOnly; SameSite=Strict'+('; Secure' if tls else ''))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            try:
                self.dispatch()
            except Failure as e:
                self.reply(e.args[0],dict(error=e.args[1]))
            except AccountError as e:
                self.reply(400,dict(error=str(e)))
            except (KeyError,ValueError,TypeError,IndexError,UnicodeError):
                self.reply(400,dict(error='입력값 또는 빌드 번호를 확인하세요.'))
            except Exception:
                self.reply(500,dict(error='저장소를 확인하세요.'))

        do_POST = do_GET

        def prepare_oidc_session(self, token, session):
            if session['role'] == 'admin':
                with store.connect() as db:
                    row = db.execute('SELECT mfa FROM community_identity WHERE name=?',(session['name'],)).fetchone()
                    check(row and row[0],403,'관리자 OTP 등록이 필요합니다.')
                    db.execute('INSERT INTO community_mfa_sessions VALUES(?)',(oidc.digest(token),))

        def dispatch(self):
            host = hostname+('' if (public_port or self.server.server_port)==(443 if tls else 80) else ':'+str((public_port or self.server.server_port)))
            check(self.headers.get('Host')==host,403)
            post = self.command=='POST'
            path = urlsplit(self.path).path
            if oidc and not post and path in {'/sso/login', '/sso/callback'}:
                try:
                    if path == '/sso/login':
                        destination, cookie = oidc.start()
                    else:
                        token = oidc.finish(self.path, self.headers.get('Cookie', ''), store,
                                            prepare_session=self.prepare_oidc_session)
                        destination = '/#community'
                        cookie = f'kiki_community={token}; Path=/; HttpOnly; SameSite=Strict'
                        if tls:
                            cookie += '; Secure'
                except Exception:
                    return self.reply(403,dict(error='SSO 로그인에 실패했습니다. 기존 로그인에서 다시 시도하세요.'))
                self.send_response(303)
                self.send_header('Location',destination)
                self.send_header('Set-Cookie',cookie)
                self.send_header('Cache-Control','no-store')
                self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Content-Length','0')
                self.end_headers()
                return
            if not post and self.path!='/api/community' and not self.path.startswith('/api/attachment/'):
                name = self.path[1:] or 'index.html'
                check(name in FILES,404)
                content = (WEB/name).read_bytes()
                if name=='index.html':
                    attrs = b'<html data-community '
                    if oidc and oidc.links.generation() is not None:
                        attrs += b'data-oidc '
                    content = content.replace(b'<html ',attrs)
                return self.reply(200,content,FILES[name])
            cookies = SimpleCookie(self.headers.get('Cookie',''))
            token = cookies['kiki_community'].value if 'kiki_community' in cookies else ''
            if oidc and not oidc.session_allowed(token):
                token = ''
            user = store.session(token) if token else None
            actor = user and user['name']
            is_admin = bool(actor and user['role']=='admin')
            with store.connect() as db:
                identity=db.execute('SELECT mfa FROM community_identity WHERE name=?',(actor,)).fetchone()
            mfa_required=bool(is_admin and enforce_admin_mfa and not demo and not (identity and identity[0]))
            if is_admin and enforce_admin_mfa and not demo and identity and identity[0]:
                with store.connect() as db:
                    proven=db.execute('SELECT 1 FROM community_mfa_sessions WHERE token=?',(hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
                if not proven:
                    store.revoke(token)
                    actor=user=None
                    is_admin=False
            admin=is_admin and not mfa_required
            if not post and self.path.startswith('/api/attachment/'):
                check(not mfa_required,403)
                with store.connect() as db:
                    row=db.execute('SELECT a.payload,t.payload FROM community_attachments a JOIN topics t ON t.id=a.topic WHERE a.id=? AND (t.owner=? OR ?) ',(self.path.split('/')[-1],actor,admin)).fetchone()
                check(row,404)
                attachment_id=self.path.split('/')[-1]
                meta=next((a for a in json.loads(row[1]).get('attachments',[]) if a['id']==attachment_id),{})
                if not demo and (not meta.get('scan') or meta.get('scan')=='demo-signature-check'):
                    try:extra.scan_attachment(row[0],scanner)
                    except ValueError:raise Failure(422,'악성코드 검사에서 차단했습니다.')
                    except RuntimeError:raise Failure(503,'이전 첨부의 재검사가 필요합니다.')
                return self.reply(200,dict(payload=base64.b64encode(row[0]).decode()))
            if not post and mfa_required:
                return self.reply(200,dict(items=[],name=actor,role='viewer',csrf=user['csrf'],mfa_required=True,demo=[],setup=False,users=[],jobs=[],notifications=[],audit=[],validation_choices=[]))
            if not post:
                with store.connect() as db:
                    items = [json.loads(x[0]) for x in db.execute(
                        'SELECT payload FROM topics WHERE post=1 OR owner=? OR ? OR json_extract(payload,"$.assignee")=? ORDER BY rowid DESC',(actor,admin,actor))]
                    capability = db.execute('SELECT capability FROM community_roles WHERE name=?',(actor,)).fetchone()
                    notices = list(db.execute('SELECT id,body,read FROM community_notifications WHERE recipient=? ORDER BY id DESC LIMIT 100',(actor,)))
                    audits = list(db.execute('SELECT actor,action,target,at FROM community_audit ORDER BY id DESC LIMIT 100')) if admin else []
                items = [item for item in items if not item.get('hidden') or admin or item['owner']==actor or capability and capability[0]=='moderator']
                for item in items:
                    if item.get('release_request'):
                        item['release']=extra.signing_status(signing_db,item['release_request'],item.get('release_index'))
                    if item.get('validation_id'):
                        evidence=next((v for v in validation_rows() if v['id']==item['validation_id']),None)
                        item['validation']=dict(id=evidence['id'],kind=evidence['kind'],gates=evidence['gates'],routes=evidence.get('routes',{}),error=evidence.get('error',''),candidate_index_sha256=evidence.get('candidate_index_sha256',''),observed_index_sha256=evidence.get('observed_index_sha256',''),observed_publication=evidence.get('observed_publication'),observed_signing=evidence.get('observed_signing'),all_checks_verified=evidence['all_checks_verified']) if evidence else None
                    if item.get('job'):
                        try:
                            item['build'] = job_data(jobs.read(item['job'])) if jobs else None
                        except KeyError:
                            item['build'] = None
                return self.reply(200,dict(items=items,name=actor,role=user and user['role'],
                    csrf=user and user['csrf'],mfa_required=False,mail_mode='smtp' if smtp else 'outbox',capability=capability[0] if capability else '',notifications=notices,audit=audits,demo=list(credentials),setup=not store.configured(),
                    users=store.users() if admin else [],validation_choices=[dict(id=v['id'],kind=v['kind']) for v in validation_rows()] if admin else [],jobs=[job_data(j) for j in jobs.list()[:100]] if admin and jobs else []))
            check(self.headers.get('Origin')==('https://' if tls else 'http://')+host and self.headers.get_content_type()=='application/json',403)
            size = int(self.headers.get('Content-Length','0'))
            check(0<size<=131072,413)
            d = json.loads(self.rfile.read(size))
            check(isinstance(d,dict) and self.path.startswith('/api/'))
            op = self.path[5:]
            if op in ('signup','verify','recovery','reset'):
                check(not actor,409)
                check(store.configured(),409,'관리자 초기 설정이 필요합니다.')
                check(not store.limited('local'),429)
                name=text(d['name'],64)
                check(re.fullmatch(r'[A-Za-z0-9_.-]{1,64}',name))
                store.limited('local',True)
                with store.connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    identity=db.execute('SELECT email,verified FROM community_identity WHERE name=?',(name,)).fetchone()
                    if op=='signup':
                        email=text(d['email'],254).lower()
                        check(re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) and password_valid(d['password']))
                        check(not db.execute('SELECT 1 FROM users WHERE lower(name)=lower(?)',(name,)).fetchone(),409)
                        check(not db.execute('SELECT 1 FROM community_identity WHERE email=?',(email,)).fetchone(),409)
                        salt,hashed=store.password_material(d['password'])
                        db.execute('INSERT INTO users(name,salt,password,role,enabled,must_change,revision,created_at,updated_at) VALUES(?,?,?,?,0,0,1,?,?)',(name,salt,hashed,'operator',time.time(),time.time()))
                        db.execute('INSERT INTO community_identity(name,email) VALUES(?,?)',(name,email))
                        extra.issue_code(db,root,name,email,'verify',demo,smtp)
                    elif op=='verify':
                        check(identity and not identity[1] and extra.consume_code(db,name,'verify',d['code']),403)
                        db.execute('UPDATE community_identity SET verified=1 WHERE name=?',(name,))
                        db.execute('UPDATE users SET enabled=1,revision=revision+1 WHERE name=?',(name,))
                    elif op=='recovery':
                        if identity and identity[1]:
                            extra.issue_code(db,root,name,identity[0],'reset',demo,smtp)
                    else:
                        check(identity and identity[1] and password_valid(d['password']) and extra.consume_code(db,name,'reset',d['code']),403)
                        salt,hashed=store.password_material(d['password'])
                        db.execute('UPDATE users SET salt=?,password=?,revision=revision+1 WHERE name=?',(salt,hashed,name))
                        db.execute('DELETE FROM sessions WHERE name=?',(name,))
                    extra.audit(db,name,op,name)
                return self.reply(200,{})
            if op in ('login','setup','demo'):
                check(not actor,409,'먼저 로그아웃하세요.')
                check(not store.limited('local'),429,'잠시 후 다시 시도하세요.')
                name = text(d['name'],64)
                if op=='demo':
                    check(name in credentials,403)
                    pw = credentials[name]
                else:
                    pw = d['password']
                    check(isinstance(pw,str) and len(pw)<=1024)
                if op=='setup':
                    check(re.fullmatch('[A-Za-z0-9_-]+',name) and password_valid(pw))
                    if not store.setup(d['code'],name,pw):
                        store.limited('local',True)
                        raise Failure(403,'초기 설정 코드를 확인하세요.')
                if not store.verify_password(name,pw):
                    store.limited('local',True)
                    raise Failure(401,'계정과 비밀번호를 확인하세요.')
                check(not store.user(name)['must_change'],403)
                with store.connect() as db:
                    secret=db.execute('SELECT mfa FROM community_identity WHERE name=?',(name,)).fetchone()
                if secret and secret[0] and not extra.valid_totp(secret[0],d.get('otp')):
                    store.limited('local',True)
                    raise Failure(401,'인증 코드를 확인하세요.')
                if secret and secret[0] and store.user(name)['role']=='admin':
                    counter=next((int(time.time()//30)+i for i in (-1,0,1) if hmac.compare_digest(extra.totp(secret[0],time.time()+i*30),d['otp'])),None)
                    check(counter is not None,401)
                    with store.connect() as db:
                        db.execute('BEGIN IMMEDIATE')
                        old=db.execute('SELECT counter FROM community_otp_used WHERE name=?',(name,)).fetchone()
                        check(not old or counter>old[0],401,'이미 사용한 OTP입니다.')
                        db.execute('INSERT INTO community_otp_used VALUES(?,?) ON CONFLICT(name) DO UPDATE SET counter=excluded.counter',(name,counter))
                new_token=store.new_session(name)[0]
                if secret and secret[0] and store.user(name)['role']=='admin':
                    with store.connect() as db:
                        db.execute('INSERT INTO community_mfa_sessions VALUES(?)',(hashlib.sha256(new_token.encode()).hexdigest(),))
                return self.reply(200,{},cookie=new_token)
            check(actor,401,'로그인이 필요합니다.')
            check(hmac.compare_digest(self.headers.get('X-CSRF',''),user['csrf']),403,'세션이 변경되었습니다. 새로고침하세요.')
            if op=='logout':
                follow=oidc.logout(token) if oidc else None
                with store.connect() as db:db.execute('DELETE FROM community_mfa_sessions WHERE token=?',(hashlib.sha256(token.encode()).hexdigest(),))
                store.revoke(token)
                return self.reply(200,{'end_session':follow} if follow else {},cookie='; Max-Age=0')
            check(not mfa_required or op=='mfa',403,'관리자 OTP 등록이 필요합니다.')
            if op=='change-password':
                current=d.get('current_password')
                new=d.get('new_password')
                otp=d.get('otp')
                check(isinstance(current,str) and len(current)<=1024)
                check(isinstance(new,str) and password_valid(new),400,'새 비밀번호는 15자 이상이어야 합니다.')
                check(new==d.get('confirm_password'),400,'새 비밀번호 확인이 일치하지 않습니다.')
                check(new!=current,400,'현재 비밀번호와 다른 비밀번호를 입력하세요.')
                check(isinstance(otp,str) and re.fullmatch('[0-9]{6}',otp),400,'OTP 6자리를 입력하세요.')
                peer='community-password:'+actor
                check(not store.limited(peer),429,'잠시 후 다시 시도하세요.')
                token_hash=hashlib.sha256(token.encode()).hexdigest()
                failure=None
                with store.connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    check(db.execute('SELECT 1 FROM sessions WHERE token=? AND name=?',(token_hash,actor)).fetchone(),401,'다시 로그인하세요.')
                    enrolled=db.execute('SELECT mfa FROM community_identity WHERE name=?',(actor,)).fetchone()
                    check(enrolled and enrolled[0],403,'계정 보안에서 OTP를 먼저 등록하세요.')
                    now=time.time()
                    counter=next((int(now//30)+i for i in (-1,0,1) if hmac.compare_digest(extra.totp(enrolled[0],now+i*30),otp)),None)
                    used=db.execute('SELECT counter FROM community_otp_used WHERE name=?',(actor,)).fetchone()
                    if not store.verify_password(actor,current):
                        failure='현재 비밀번호를 확인하세요.'
                    elif counter is None:
                        failure='인증 앱에 표시된 최신 OTP를 확인하세요.'
                    elif used and counter<=used[0]:
                        raise Failure(403,'이미 사용한 OTP입니다. 다음 코드가 표시되면 다시 시도하세요.')
                    else:
                        salt,hashed=store.password_material(new)
                        db.execute('UPDATE users SET salt=?,password=?,revision=revision+1,updated_at=? WHERE name=?',(salt,hashed,now,actor))
                        db.execute('INSERT INTO community_otp_used VALUES(?,?) ON CONFLICT(name) DO UPDATE SET counter=excluded.counter',(actor,counter))
                        db.execute('DELETE FROM community_mfa_sessions WHERE token IN (SELECT token FROM sessions WHERE name=?)',(actor,))
                        db.execute('DELETE FROM sessions WHERE name=?',(actor,))
                        extra.audit(db,actor,'password_changed',actor)
                if failure:
                    store.limited(peer,True)
                    raise Failure(403,failure)
                return self.reply(200,{},cookie='; Max-Age=0')
            if op=='mfa':
                check(store.verify_password(actor,d['password']),403)
                if identity and identity[0]: check(extra.valid_totp(identity[0],d.get('old_otp')),403,'기존 OTP를 확인하세요.')
                secret=d['secret']
                check(isinstance(secret,str) and re.fullmatch('[A-Z2-7]{32}',secret) and extra.valid_totp(secret,d.get('otp')),403)
                with store.connect() as db:
                    db.execute('INSERT INTO community_identity(name,mfa) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET mfa=excluded.mfa',(actor,secret))
                    extra.audit(db,actor,'mfa_enabled',actor)
                    db.execute('DELETE FROM sessions WHERE name=?',(actor,))
                    db.execute('DELETE FROM community_otp_used WHERE name=?',(actor,))
                return self.reply(200,{})
            if op=='notification':
                with store.connect() as db:
                    db.execute('UPDATE community_notifications SET read=1 WHERE recipient=?',(actor,))
                return self.reply(200,{})
            if op=='capability':
                check(admin,403)
                name=text(d['name'],64)
                check(store.user(name) and d['capability'] in ('','moderator','developer','build-reviewer'))
                with store.connect() as db:
                    store._admin(db,actor)
                    db.execute('INSERT INTO community_roles VALUES(?,?) ON CONFLICT(name) DO UPDATE SET capability=excluded.capability',(name,d['capability']))
                    extra.audit(db,actor,'capability',name)
                return self.reply(200,{})
            if op in ('account','invite'):
                check(admin,403,'관리자 권한이 필요합니다.')
                name = text(d['name'],64)
                if op=='invite':
                    check(not demo and password_valid(d['password']))
                    store.change_password(name,store.create_user(actor,name,d['role']),d['password'])
                else:
                    store.manage_user(actor,name,int(d['revision']),'update',d['role'],int(d['enabled']))
                return self.reply(200,{})
            check(user['role'] in ('operator','admin'),403,'작성 권한이 없습니다.')
            now = dt.datetime.now(dt.timezone.utc).isoformat()
            event = dict(date=now,actor=actor)
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current = store._account(db,actor)
                check(current['enabled'] and current['revision']==user['revision'],403)
                cap=db.execute('SELECT capability FROM community_roles WHERE name=?',(actor,)).fetchone()
                moderator=admin or cap and cap[0]=='moderator'
                if op in ('post','request'):
                    recent=db.execute("SELECT count(*) FROM community_audit WHERE actor=? AND action IN ('post','request') AND at>?",(actor,time.time()-60)).fetchone()[0]
                    check(recent<10,429)
                    topic = dict(title=text(d['title'],120),owner=actor,date=now,comments=[])
                    if op=='post':
                        check(type(d['group']) is int and (1<=d['group']<=4 or admin and d['group']==0))
                        topic.update(group=d['group'],body=text(d['body'],6000))
                        prefix='POST'
                    else:
                        n,rows = d['type'],d['rows']
                        check(type(n) is int and 0<=n<4 and isinstance(rows,list) and 1<=len(rows)<=40)
                        check(all(isinstance(x,list) and len(x)==2 for x in rows))
                        topic.update(type=n,rows=[[text(k,100),text(v,20000)] for k,v in rows],
                                     history=[dict(event,status='접수',note='기여 양식에서 등록')])
                        if strict_forms: extra.validate_rows(n,topic['rows'])
                        prefix=['BUG','PKG','CON','HCL'][n]
                    num=db.execute('SELECT count(*) FROM topics WHERE id LIKE ?',(prefix+'-%',)).fetchone()[0]+100001
                    ident=f'{prefix}-{num}'
                    topic['id']=ident
                    db.execute('INSERT INTO topics VALUES(?,?,?,?)',(ident,actor,op=='post',json.dumps(topic)))
                else:
                    ident = d['id']
                    row = db.execute('SELECT payload FROM topics WHERE id=? AND (post OR owner=? OR ? OR json_extract(payload,"$.assignee")=?)',(ident,actor,admin,actor)).fetchone()
                    check(row,404,'글을 찾을 수 없습니다.')
                    topic=json.loads(row[0])
                    check(not topic.get('hidden') or moderator or topic['owner']==actor,404)
                    if op=='report':
                        check('group' in topic and not topic.get('hidden'))
                        extra.audit(db,actor,'report',ident)
                    elif op=='moderate':
                        check(moderator and 'group' in topic,403)
                        topic['hidden']=bool(d['hidden'])
                        topic['moderation']=dict(event,note=text(d['note'],500))
                    elif op=='assign':
                        check(admin and 'history' in topic,403)
                        check(len(topic['history'])==d['revision'],409)
                        assignee=d['assignee']
                        target=store._account(db,assignee)
                        check(target and target['enabled'])
                        topic['assignee']=assignee
                        topic['history'].append(dict(event,status=topic['history'][-1]['status'],note='담당자 지정: '+assignee))
                        extra.notify(db,assignee,ident+' 담당자 지정')
                    elif op=='attachment':
                        check(topic['owner']==actor or admin,403)
                        name=text(d['filename'],120)
                        check(re.fullmatch(r'[^/\\:]+\.(txt|log|json|png|jpg|jpeg)',name,re.I))
                        raw=base64.b64decode(d['payload'],validate=True)
                        check(0<len(raw)<=80000)
                        suffix=name.rsplit('.',1)[1].lower()
                        if suffix in ('txt','log','json'):
                            raw.decode('utf-8')
                            check(not re.search(rb'(?i)(private key|password\s*[:=]|token\s*[:=]|authorization:)',raw))
                        elif suffix=='png': check(raw.startswith(b'\x89PNG\r\n\x1a\n'))
                        else: check(raw.startswith(b'\xff\xd8\xff'))
                        try:
                            scan=extra.scan_attachment(raw,scanner) if scanner or not demo else 'demo-signature-check'
                            if demo and not scanner and b'EICAR-STANDARD-ANTIVIRUS-TEST-FILE' in raw: raise ValueError('test signature')
                        except RuntimeError:
                            raise Failure(503,'악성코드 검사기가 응답하지 않습니다.')
                        except ValueError:
                            raise Failure(422,'악성코드 검사에서 차단했습니다.')
                        check(len(topic.get('attachments',[]))<5)
                        aid=secrets.token_hex(16)
                        db.execute('INSERT INTO community_attachments VALUES(?,?,?,?,?)',(aid,ident,name,'application/octet-stream',raw))
                        topic.setdefault('attachments',[]).append(dict(id=aid,name=name,size=len(raw),scan=scan))
                    elif op=='comment':
                        check(not topic.get('hidden') or moderator,403)
                        topic['comments'].append(dict(event,body=text(d['body'],2000)))
                    elif op=='reopen':
                        check(admin and 'history' in topic and topic['history'][-1]['status'] in ('반려','중복 요청','해결 완료'),403)
                        check(len(topic['history'])==d['revision'],409)
                        topic['history'].append(dict(event,status='검토 중',note=text(d['note'],500)))
                    else:
                        check(op=='advance' and admin and 'history' in topic,403,'관리자 권한이 필요합니다.')
                        history=topic['history']
                        check(len(history)==d['revision'],409,'다른 관리자가 처리했습니다. 새로고침하세요.')
                        check(d['status'] in FLOW[history[-1]['status']])
                        if d.get('job'):
                            check(jobs is not None)
                            topic['job']=jobs.read(d['job'])['id']
                        if d['status']=='중복 요청':
                            duplicate=d.get('duplicate')
                            check(duplicate!=ident and db.execute('SELECT 1 FROM topics WHERE id=? AND post=0',(duplicate,)).fetchone())
                            topic['duplicate']=duplicate
                        if d.get('validation_id'):
                            evidence=next((v for v in validation_rows() if v['id']==d['validation_id']),None)
                            check(evidence,400,'검증 기록을 확인하세요.')
                            topic['validation_id']=evidence['id']
                        if d['status'] in ('자동 검증','릴리즈 반영'):
                            evidence=next((v for v in validation_rows() if v['id']==topic.get('validation_id')),None)
                            check(evidence and evidence.get('all_checks_verified') is True,409,'기존 빌드 시스템의 검증 결과가 필요합니다.')
                        if d.get('release_request'):
                            evidence=next((v for v in validation_rows() if v['id']==topic.get('validation_id')),None)
                            check(evidence and evidence.get('index_sha256'),409,'검증된 운영 인덱스 연결이 필요합니다.')
                            release=extra.signing_status(signing_db,d['release_request'],evidence['index_sha256'])
                            check(release,409,'서명 요청과 검증 인덱스가 일치하지 않습니다.')
                            topic.update(release_request=release['id'],release_index=release['index_sha256'])
                        if d['status']=='릴리즈 반영':
                            release=extra.signing_status(signing_db,topic.get('release_request'),topic.get('release_index'))
                            check(release and release['state']=='external_checked',409,'기존 릴리즈 외부 검증이 필요합니다.')
                        history.append(dict(event,status=d['status'],note=text(d['note'],500),job=topic.get('job')))
                    if op in ('comment','advance') and topic['owner']!=actor: extra.notify(db,topic['owner'],ident+' '+op)
                    db.execute('UPDATE topics SET payload=? WHERE id=?',(json.dumps(topic),ident))
                extra.audit(db,actor,op,ident)
            self.reply(200,dict(id=ident))

    class CommunityServer(ThreadingHTTPServer):
        request_queue_size=128
        # Allow active bounded requests to finish before closing the state directory.
        daemon_threads=False

        def __init__(self,address,handler):
            self.slots=threading.BoundedSemaphore(64)
            super().__init__(address,handler)

        def process_request(self,request,address):
            if not self.slots.acquire(timeout=2):
                self.shutdown_request(request)
                return
            try:
                super().process_request(request,address)
            except BaseException:
                self.slots.release()
                raise

        def process_request_thread(self,request,address):
            try:
                request.settimeout(12)
                if tls:
                    try: request=tls.wrap_socket(request,server_side=True)
                    except (OSError,ssl.SSLError):
                        self.shutdown_request(request)
                        return
                super().process_request_thread(request,address)
            finally:
                self.slots.release()

    return CommunityServer((bind,port),Handler)


def serve_until_stopped(instance):
    # A container's PID 1 needs an explicit SIGTERM handler. Run shutdown off the serving thread.
    previous = signal.signal(signal.SIGTERM, lambda *_: threading.Thread(
        target=instance.shutdown, daemon=True).start())
    try:
        instance.serve_forever()
    finally:
        instance.server_close()
        signal.signal(signal.SIGTERM, previous)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--jobs',type=Path)
    parser.add_argument('--validation-report',type=Path)
    parser.add_argument('--signing-db',type=Path)
    parser.add_argument('--public-signing-request')
    parser.add_argument('--smtp-port',type=int)
    parser.add_argument('--smtp-host',default='127.0.0.1')
    parser.add_argument('--smtp-mode',choices=('plain','starttls','ssl'))
    parser.add_argument('--smtp-sender',default='community@kikios.test')
    parser.add_argument('--smtp-user')
    parser.add_argument('--smtp-recipient')
    parser.add_argument('--hostname',default='127.0.0.1')
    parser.add_argument('--scanner',type=Path)
    parser.add_argument('--openstack-archive',type=Path)
    parser.add_argument('--archive-index',type=Path)
    parser.add_argument('--archive-metadata',type=Path)
    parser.add_argument('--port',type=int,default=18465)
    parser.add_argument('--cert',type=Path)
    parser.add_argument('--key',type=Path)
    parser.add_argument('--backup',type=Path)
    parser.add_argument('--backup-directory',type=Path)
    parser.add_argument('--backup-interval',type=int,default=86400)
    parser.add_argument('--restore',type=Path)
    parser.add_argument('--demo',action='store_true')
    parser.add_argument('--bind',default='127.0.0.1')
    parser.add_argument('--public-port',type=int)
    parser.add_argument('--oidc-config',type=Path)
    args=parser.parse_args()
    check(bool(args.cert)==bool(args.key))
    check(re.fullmatch(r'[A-Za-z0-9.-]+',args.hostname))
    check(args.hostname=='127.0.0.1' or args.cert)
    smtp=None
    if args.smtp_port:
        mode=args.smtp_mode or ('plain' if args.smtp_host in ('127.0.0.1','localhost','::1') else 'starttls')
        if args.smtp_host not in ('127.0.0.1','localhost','::1'):
            check(args.smtp_recipient and args.smtp_sender!='community@kikios.test' and mode!='plain')
        smtp=extra.SMTPConfig(args.smtp_host,args.smtp_port,args.smtp_sender,mode,args.smtp_user,os.environ.get('KIKI_COMMUNITY_SMTP_PASSWORD'),args.smtp_recipient)
    check(bool(args.openstack_archive)==bool(args.archive_index))
    tls=None
    if args.cert:
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version=ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(args.cert,args.key)
    if args.backup:
        check((args.root/'.community').is_file())
        extra.backup(args.root/'auth.sqlite3',args.backup)
        raise SystemExit(0)
    if args.restore:
        check(not args.root.exists() or not any(args.root.iterdir()))
        args.root.mkdir(parents=True,exist_ok=True)
        extra.backup(args.restore,args.root/'auth.sqlite3')
        import sqlite3
        with closing(sqlite3.connect(args.root/'auth.sqlite3')) as db:
            with db:
                db.execute('DELETE FROM sessions')
                db.execute('DELETE FROM community_codes')
        (args.root/'.community').touch()
        raise SystemExit(0)
    if args.demo:
        check(not args.jobs)
        args.root.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.root) as tmp:
            instance=server(Path(tmp),args.port,demo=True,tls=tls,smtp=smtp,scanner=args.scanner,signing_db=args.signing_db,archive=args.openstack_archive,archive_index=args.archive_index,archive_metadata=args.archive_metadata,hostname=args.hostname,bind=args.bind,public_port=args.public_port,public_signing_request=args.public_signing_request)
            serve_until_stopped(instance)
    else:
        check(not args.jobs or (args.jobs/'jobs').is_dir())
        oidc=None
        if args.oidc_config:
            check(tls)
            from ki2sso_oidc import OIDC
            origin='https://'+args.hostname+('' if (args.public_port or args.port)==443 else ':'+str(args.public_port or args.port))
            oidc=OIDC.from_file(args.oidc_config,'community',{origin})
        instance=server(args.root,args.port,JobStore(args.jobs) if args.jobs else None,tls=tls,validation=args.validation_report,signing_db=args.signing_db,smtp=smtp,scanner=args.scanner,archive=args.openstack_archive,archive_index=args.archive_index,archive_metadata=args.archive_metadata,hostname=args.hostname,bind=args.bind,public_port=args.public_port,public_signing_request=args.public_signing_request,oidc=oidc)
        if args.backup_directory:
            check(args.backup_interval>=60)
            def periodic_backup():
                while True:
                    try:
                        extra.backup(args.root/'auth.sqlite3',args.backup_directory/(dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(4)+'.sqlite3'))
                    except (OSError,ValueError) as error:
                        print('Community backup failed:',type(error).__name__,flush=True)
                    time.sleep(args.backup_interval)
            threading.Thread(target=periodic_backup,daemon=True).start()
        serve_until_stopped(instance)
