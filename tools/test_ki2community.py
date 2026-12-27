import http.client
from contextlib import closing
import json
import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from ki2community import server, JobStore
from ki2community_extra import REQUIRED, OPTIONS, backup, totp


class Client:
    def __init__(self, srv):
        self.port = srv.server_port
        self.cookie = ''
        self.csrf = ''

    def call(self, op='community', expected=200, **data):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=8)
        c.request('GET' if op=='community' else 'POST','/api/'+op,json.dumps(data),
                  {'Origin':f'http://127.0.0.1:{self.port}','Content-Type':'application/json',
                   'Cookie':self.cookie,'X-CSRF':self.csrf})
        r = c.getresponse()
        body = json.loads(r.read())
        c.close()
        if r.status!=expected:
            raise AssertionError((op,r.status,body.get('error')))
        if r.getheader('Set-Cookie'):
            self.cookie = r.getheader('Set-Cookie').split(';')[0]
        if 'csrf' in body:
            self.csrf = body['csrf'] or ''
        return body


class Community(unittest.TestCase):
    def test_enhancements(self):
        import base64
        import sqlite3
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'community'
            s=server(root,demo=True)
            threading.Thread(target=s.serve_forever,daemon=True).start()
            try:
                manager, member, guest=Client(s),Client(s),Client(s)
                manager.call('demo',name='manager'); manager.call()
                member.call('demo',name='member'); member.call()
                member.call('request',400,type=0,title='invalid',rows=[['field','value']])
                rows=[[k, OPTIONS[k].split('|')[0] if k in OPTIONS else 'valid'] for k in REQUIRED[0].split('|')]
                ident=member.call('request',type=0,title='test',rows=rows)['id']
                manager.call('assign',id=ident,assignee='reader',revision=1)
                member.call('attachment',id=ident,filename='test.log',payload=base64.b64encode(b'harmless').decode())
                member.call('attachment',400,id=ident,filename='secret.log',payload=base64.b64encode(b'password=unsafe').decode())
                member.call('attachment',400,id=ident,filename='../test.log',payload='YQ==')
                self.assertEqual(len(member.call()['items'][0]['attachments']),1)
                manager.call('advance',id=ident,revision=2,status='검토 중',note='review')
                self.assertTrue(member.call()['notifications'])
                member.call('notification')
                self.assertTrue(all(n[2] for n in member.call()['notifications']))
                post=member.call('post',title='reported',body='body',group=1)['id']
                member.call('report',id=post)
                manager.call('moderate',id=post,hidden=True,note='reviewed')
                self.assertFalse(any(t['id']==post for t in guest.call()['items']))
                manager.call('moderate',id=post,hidden=False,note='restored')
                self.assertTrue(any(t['id']==post for t in guest.call()['items']))
                manager.call('capability',name='member',capability='moderator')
                self.assertEqual(member.call()['capability'],'moderator')
                self.assertTrue(manager.call()['audit'])
                # Independent sessions publish concurrently without duplicate IDs.
                clients=[Client(s) for _ in range(3)]
                for c in clients:
                    c.call('demo',name='member'); c.call()
                with ThreadPoolExecutor(max_workers=3) as pool:
                    results=list(pool.map(lambda c:c.call('post',title='concurrent',body='body',group=1)['id'],clients))
                self.assertEqual(len(set(results)),3)
                out=Path(tmp)/'backup.sqlite3'
                backup(root/'auth.sqlite3',out)
                with closing(sqlite3.connect(out)) as db:
                    self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
                    self.assertEqual(db.execute('SELECT count(*) FROM community_attachments').fetchone()[0],1)
            finally:
                s.shutdown(); s.server_close()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'community'
            s=server(root,enforce_admin_mfa=False)
            threading.Thread(target=s.serve_forever,daemon=True).start()
            try:
                c=Client(s); pw=secrets.token_urlsafe(32); newpw=secrets.token_urlsafe(32)
                c.call('signup',409,name='new-member',email='member@example.test',password=pw)
                initial=Client(s)
                initial.call('setup',name='qa-admin',password=secrets.token_urlsafe(32),code=(root/'setup-code').read_text().strip())
                c.call('signup',name='new-member',email='member@example.test',password=pw)
                code=json.loads(next((root/'mail-outbox').glob('*.json')).read_text())['code']
                c.call('verify',name='new-member',code=code)
                c.call('login',name='new-member',password=pw); c.call()
                secret=base64.b32encode(secrets.token_bytes(20)).decode()
                c.call('mfa',password=pw,secret=secret,otp=totp(secret))
                c.call()
                c.call('login',name='new-member',password=pw,otp=totp(secret)); c.call()
                c.call('logout')
                c.call('recovery',name='new-member')
                code=next(json.loads(f.read_text())['code'] for f in (root/'mail-outbox').glob('*.json') if json.loads(f.read_text())['purpose']=='reset')
                c.call('reset',name='new-member',code=code,password=newpw)
                c.call('login',name='new-member',password=newpw,otp=totp(secret))
            finally:
                s.shutdown(); s.server_close()

    def test_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'accounts'
            jobs = JobStore(Path(tmp)/'ki2ci')
            j = jobs.create('local-qa')
            s = server(root,jobs=jobs,enforce_admin_mfa=False)
            threading.Thread(target=s.serve_forever,daemon=True).start()
            try:
                a,b,c,g = (Client(s) for _ in range(4))
                pw = secrets.token_urlsafe(28)
                a.call('setup',code=(root/'setup-code').read_text().strip(),name='qa',password=pw)
                a.call()
                a.call('invite',name='bob',role='operator',password=pw)
                a.call('invite',name='kim',role='viewer',password=pw)
                b.call('login',401,name='bob',password='invalid')
                b.call('login',name='bob',password=pw)
                b.call('post',403,title='csrf',body='x',group=1)
                b.call()
                c.call('login',name='kim',password=pw)
                c.call()
                g.call('post',401)
                c.call('post',403)
                b.call('post',400,title='notice',body='x',group=0)
                b.call('post',title='test',body='public',group=1)
                for n in range(4):
                    item=b.call('request',title='local',rows=[[k, OPTIONS[k].split('|')[0] if k in OPTIONS else 'https://example.org/source' if k=='소스 저장소' else '16' if k=='메모리 (GiB)' else 'private'] for k in REQUIRED[n].split('|')],type=n)['id']
                self.assertEqual(len(g.call()['items']),1)
                self.assertEqual(len(c.call()['items']),1)
                self.assertEqual(len(a.call()['items']),5)
                self.assertFalse(b.call()['jobs'])
                b.call('account',403,name='bob')
                b.call('advance',403,id=item)
                b.call('comment',id=item,body='ok')
                a.call('advance',400,id=item,revision=1,status='해결 완료',note='skip')
                a.call('advance',400,id=item,revision=1,status='검토 중',note='missing',job='invalid')
                a.call('advance',id=item,revision=1,status='검토 중',note='QA',job=j['id'])
                a.call('advance',409,id=item,revision=1,status='검토 중',note='duplicate')
                self.assertEqual(b.call()['items'][0]['build']['status'],'pending')
                j['status']='success'
                jobs.write(j)
                self.assertEqual(b.call()['items'][0]['build']['status'],'success')
                def change(name,role,enabled):
                    u=next(x for x in a.call()['users'] if x['name']==name)
                    a.call('account',name=name,revision=u['revision'],role=role,enabled=enabled)
                change('kim','operator',1)
                if not c.call()['name']:
                    c.call('login',name='kim',password=pw)
                    c.call()
                c.call('comment',404,id=item,body='private')
                change('bob','operator',0)
                self.assertFalse(b.call()['name'])
                b.call('login',401,name='bob',password=pw)
                a.call('logout')
                self.assertFalse(a.call()['name'])
                g.call('demo',403,name='manager')
            finally:
                s.shutdown()
                s.server_close()
            s = server(root,jobs=jobs,enforce_admin_mfa=False)
            threading.Thread(target=s.serve_forever,daemon=True).start()
            try:
                a = Client(s)
                a.call('login',name='qa',password=pw)
                self.assertEqual(a.call()['items'][0]['history'][-1]['actor'],'qa')
            finally:
                s.shutdown()
                s.server_close()


if __name__=='__main__':
    unittest.main()
