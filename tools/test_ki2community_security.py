"""Local HTTPS, SMTP, load, malware and publication contract integration."""
import base64
import concurrent.futures
import contextlib
import email
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import socketserver
import ssl
import subprocess
import tempfile
import threading
import time
import unittest

from ki2community import server
from ki2community_extra import totp, scan_attachment, signing_status
from ki2ci_signing import SigningStore
import ki2ci_stable as stable


class MailHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b'220 local.test SMTP\r\n')
        data=False
        lines=[]
        while line:=self.rfile.readline():
            if data:
                if line==b'.\r\n':
                    self.server.messages.append(b''.join(lines))
                    data=False
                    self.wfile.write(b'250 accepted\r\n')
                else: lines.append(line)
            elif line.upper().startswith(b'DATA'):
                data=True
                self.wfile.write(b'354 send message\r\n')
            elif line.upper().startswith(b'QUIT'):
                self.wfile.write(b'221 bye\r\n')
                return
            else:
                self.wfile.write(b'250 OK\r\n')


class BrowserClient:
    def __init__(self, srv, context):
        self.port=srv.server_port
        self.context=context
        self.cookie=''
        self.csrf=''

    def call(self, op='community', status=200, origin=None, csrf=None, **data):
        with contextlib.closing(http.client.HTTPSConnection('127.0.0.1',self.port,context=self.context,timeout=20)) as conn:
            conn.request('GET' if op=='community' else 'POST','/api/'+op,json.dumps(data),
                         {'Origin':origin or f'https://127.0.0.1:{self.port}','Content-Type':'application/json',
                          'Cookie':self.cookie,'X-CSRF':self.csrf if csrf is None else csrf})
            response=conn.getresponse()
            value=json.loads(response.read())
            assert response.status==status,(op,response.status,value)
            assert response.getheader('Strict-Transport-Security')
            assert response.getheader('X-Content-Type-Options')=='nosniff'
            assert 'frame-ancestors' in response.getheader('Content-Security-Policy')
            cookie=response.getheader('Set-Cookie')
            if cookie:
                assert all(flag in cookie for flag in ('Secure','HttpOnly','SameSite=Strict'))
                self.cookie=cookie.split(';')[0]
            if 'csrf' in value:self.csrf=value['csrf'] or ''
            return value


class Security(unittest.TestCase):
    def test_https_smtp_mfa_load(self):
        openssl=shutil.which('openssl')
        self.assertTrue(openssl,'OpenSSL is required')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            cert=root/'cert.pem'; key=root/'key.pem'
            subprocess.run([openssl,'req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                            '-subj','/CN=127.0.0.1','-addext','subjectAltName=IP:127.0.0.1',
                            '-keyout',str(key),'-out',str(cert)],check=True,capture_output=True)
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.minimum_version=ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(cert,key)
            client_tls=ssl.create_default_context(cafile=str(cert))
            mail=socketserver.ThreadingTCPServer(('127.0.0.1',0),MailHandler)
            mail.messages=[]
            threading.Thread(target=mail.serve_forever,daemon=True).start()
            srv=server(root/'db',tls=tls,smtp=mail.server_address)
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            try:
                admin=BrowserClient(srv,client_tls)
                pw=secrets.token_urlsafe(30); secret=base64.b32encode(secrets.token_bytes(20)).decode()
                admin.call('setup',name='admin',password=pw,code=(root/'db'/'setup-code').read_text().strip())
                self.assertTrue(admin.call()['mfa_required'])
                admin.call('invite',403,name='blocked')
                admin.call('mfa',password=pw,secret=secret,otp=totp(secret))
                self.assertIsNone(admin.call()['name'])
                admin.call('login',401,name='admin',password=pw)
                otp=totp(secret)
                admin.call('login',name='admin',password=pw,otp=otp)
                self.assertEqual(admin.call()['role'],'admin')
                replay=BrowserClient(srv,client_tls)
                replay.call('login',401,name='admin',password=pw,otp=otp)
                admin.call('capability',403,origin='https://foreign.example',name='admin',capability='moderator')
                admin.call('capability',403,csrf='wrong',name='admin',capability='moderator')
                member=BrowserClient(srv,client_tls)
                member_pw=secrets.token_urlsafe(30)
                member.call('signup',name='member',email='member@example.test',password=member_pw)
                self.assertEqual(len(mail.messages),1)
                code=email.message_from_bytes(mail.messages[-1]).get_payload(decode=True).decode().splitlines()[0].split(': ')[1]
                member.call('verify',name='member',code=code)
                self.assertEqual(len(mail.messages),1)
                member.call('login',name='member',password=member_pw); member.call()
                member.call('capability',403,name='member',capability='moderator')
                post=member.call('post',title='<script>alert(1)</script>',body='text',group=1)['id']
                member.call('attachment',503,id=post,filename='clean.log',payload=base64.b64encode(b'hello').decode())
                member.call('attachment',422,id=post,filename='test.log',payload=base64.b64encode(b'EICAR-STANDARD-ANTIVIRUS-TEST-FILE').decode())
                member.call('logout')
                member.call('recovery',name='member')
                self.assertEqual(len(mail.messages),2)
                code=email.message_from_bytes(mail.messages[-1]).get_payload(decode=True).decode().splitlines()[0].split(': ')[1]
                member.call('reset',name='member',code=code,password=secrets.token_urlsafe(30))
                start=time.monotonic()
                def load(_):
                    guest=BrowserClient(srv,client_tls)
                    return bool(guest.call()['items'])
                with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
                    self.assertTrue(all(pool.map(load,range(256))))
                print(f'HTTPS load: 256 requests / 32 workers / {time.monotonic()-start:.2f}s')
            finally:
                srv.shutdown();srv.server_close();mail.shutdown();mail.server_close()

    def test_hostname_tls_and_smtp_policy(self):
        from ki2community_extra import SMTPConfig
        from email.message import EmailMessage
        import socket
        msg=EmailMessage()
        msg['From']='qa@example.test';msg['To']='wrong@example.test';msg.set_content('QA')
        with self.assertRaises(ValueError):
            SMTPConfig('smtp.example.test',587,'qa@example.test','plain').deliver(msg)
        with self.assertRaises(ValueError):
            SMTPConfig('smtp.example.test',587,'qa@example.test','starttls',recipient='approved@example.test').deliver(msg)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            cert=root/'cert.pem';key=root/'key.pem'
            subprocess.run([shutil.which('openssl'),'req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                            '-subj','/CN=build.kikios.test','-addext','subjectAltName=DNS:build.kikios.test',
                            '-keyout',str(key),'-out',str(cert)],check=True,capture_output=True)
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert,key)
            srv=server(root/'db',demo=True,tls=tls,hostname='build.kikios.test')
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            try:
                context=ssl.create_default_context(cafile=str(cert))
                with socket.create_connection(('127.0.0.1',srv.server_port),timeout=5) as raw:
                    with context.wrap_socket(raw,server_hostname='build.kikios.test') as conn:
                        conn.sendall(f'GET /api/community HTTP/1.1\r\nHost: build.kikios.test:{srv.server_port}\r\nConnection: close\r\n\r\n'.encode())
                        response=http.client.HTTPResponse(conn);response.begin()
                        self.assertEqual(response.status,200)
                        self.assertIn('max-age',response.getheader('Strict-Transport-Security'))
                        response.read()
                with self.assertRaises(ssl.SSLCertVerificationError):
                    with socket.create_connection(('127.0.0.1',srv.server_port),timeout=5) as raw:
                        with context.wrap_socket(raw,server_hostname='wrong.kikios.test'):pass
            finally:
                srv.shutdown();srv.server_close()

    def test_signing_read_only(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'signing.sqlite3'
            # Existing signing schema; synthetic records are intentionally separate from official signatures.
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.executescript("""
                CREATE TABLE signing_keys(id TEXT,active INTEGER,der BLOB);
                CREATE TABLE signing_requests(id TEXT,key_id TEXT,payload TEXT,signature TEXT,verified_by TEXT,approved_by TEXT);
                CREATE TABLE stable_workflow(request_id TEXT,metadata_signature TEXT,published_by TEXT,published_metadata TEXT,checked_by TEXT,blocked TEXT);

                """)
                openssl=shutil.which('openssl')
                private=Path(tmp)/'test-private.pem'
                subprocess.run([openssl,'genpkey','-algorithm','ED25519','-out',str(private)],check=True,capture_output=True)
                der=subprocess.check_output([openssl,'pkey','-in',str(private),'-pubout','-outform','DER'])
                keyid=stable.sha(der)
                db.execute('INSERT INTO signing_keys VALUES(?,?,?)',(keyid,1,der))
                digest='a'*64
                manifest=dict(schema=stable.SCHEMA,purpose='release',request_id='fixture',artifacts={stable.INDEX:digest})
                payload=json.dumps(manifest)
                message=Path(tmp)/'manifest.json';message.write_text(payload,encoding='utf-8')
                signature=base64.b64encode(subprocess.check_output([openssl,'pkeyutl','-sign','-rawin','-inkey',str(private),'-in',str(message)])).decode()
                db.execute("INSERT INTO signing_requests VALUES(?,?,?,?,?,?)",('fixture',keyid,payload,signature,'qa','qa'))
                db.execute("INSERT INTO stable_workflow VALUES(?,?,?,?,?,?)",('fixture','test','qa','metadata','qa',None))
                db.commit()
            original=hashlib.sha256(path.read_bytes()).digest()
            self.assertEqual(signing_status(path,'fixture',digest,der)['state'],'external_checked')
            self.assertIsNone(signing_status(path,'fixture','b'*64,der))
            self.assertIsNone(signing_status(path,'fixture',digest))
            self.assertEqual(hashlib.sha256(path.read_bytes()).digest(),original)
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute('DROP TABLE stable_workflow')
                manifest['schema']='kiki-release-signing-request-v1'
                manifest.pop('request_id')
                payload=json.dumps(manifest);message.write_text(payload,encoding='utf-8')
                signature=base64.b64encode(subprocess.check_output([openssl,'pkeyutl','-sign','-rawin','-inkey',str(private),'-in',str(message)])).decode()
                db.execute('UPDATE signing_requests SET payload=?,signature=?',(payload,signature));db.commit()
            self.assertEqual(signing_status(path,'fixture',digest,der)['state'],'legacy_approved')

    def test_scanner_contract(self):
        with self.assertRaises(ValueError):
            scan_attachment(b'EICAR-STANDARD-ANTIVIRUS-TEST-FILE')
        with self.assertRaises(RuntimeError):
            scan_attachment(b'clean')
        scanner=os.environ.get('KIKI_QA_SCANNER')
        if scanner:
            print('Antivirus clean scan:',scan_attachment(b'KIKI QA plain text',Path(scanner)))


if __name__=='__main__':
    unittest.main()
