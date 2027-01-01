"""Per-user Windows KI2 signer. No key or password input from HTTP."""
import contextlib
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import ki2sign_agent as agent
from ki2ci_stable import sha, check

ORIGIN = 'https://admin.build.kikios.kr'
HOST = '127.0.0.1'
PORT = 18762
KEY = HOME.parent / 'kiki-os-release-ed25519.pem'
BUSY = threading.Lock()


def prompt(v, digest):
    import tkinter as tk
    from tkinter import ttk
    win = tk.Tk()
    win.title('KIKI OS · 담당자 PC 서명')
    win.attributes('-topmost', True)
    box = ttk.Frame(win, padding=20)
    box.pack(fill='both', expand=True)
    ttk.Label(box, text='KI2 안정 채널 서명 · ' + v['release'], font=('맑은 고딕', 14, 'bold')).pack(anchor='w')
    details = tk.Text(box, width=84, height=16, wrap='word', font=('Consolas', 10))
    details.pack(fill='both', expand=True, pady=12)
    lines = ['요청  '+v['request_id'], 'Git   '+v['commit'], '요청서 SHA-256', digest,
             '공식 키 지문', v['key_sha256'], '기존 인덱스', v['baseline']['index_sha256'],
             '변경 패키지 '+str(len(v['changes']))+'개']
    for change in v['changes']:
        def label(row):
            return row['version']+'-'+row['release'] if row else '없음'
        lines.append(change['name']+'   '+label(change['before'])+' → '+label(change['after']))
    lines.extend(name+'\n'+value for name,value in v['artifacts'].items())
    details.insert('1.0','\n'.join(lines))
    details.configure(state='disabled')
    ttk.Label(box,text='내용을 확인하고 이 PC에서만 키 암호를 입력하세요. 서명과 검증 후에도 공개는 별도입니다.').pack(anchor='w')
    field = ttk.Entry(box, show='●')
    field.pack(fill='x', pady=10)
    answer = []
    def accept(*_):
        if field.get():
            answer.append(field.get())
            field.delete(0, 'end')
            win.destroy()
    ttk.Button(box,text='두 파일 서명 및 전송',command=accept).pack(side='right')
    ttk.Button(box,text='취소',command=win.destroy).pack(side='left')
    win.bind('<Escape>',lambda _:win.destroy())
    field.bind('<Return>',accept)
    win.after(120000,win.destroy)
    win.after(200,field.focus_force)
    win.mainloop()
    if not answer:
        raise InterruptedError()
    return answer.pop()


def sign(body, rid, digest, ask=prompt, key=KEY, der=agent.stable.OFFICIAL_DER):
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        path = Path(tmp)/'bundle.json'
        path.write_bytes(body)
        v, manifest, metadata = agent.inspect_bundle(path, der)
        check(v['request_id']==rid and sha(manifest)==digest, 'request mismatch')
        check(all(re.fullmatch('[a-zA-Z0-9._+-]{1,160}', str(field))
                  for c in v['changes'] for row in [c['before'],c['after']] if row
                  for field in [c['name'],row['version'],row['release']]),'invalid field')
        password = ask(v,digest)
        with contextlib.redirect_stdout(None):
            result = agent.sign_bundle(path,key,lambda _:rid[-8:],lambda _:password,der)
        return result.read_bytes()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def allowed(self):
        return (self.client_address[0]==HOST and self.headers.get_all('Origin')==[ORIGIN]
                and self.headers.get_all('Host')==[f'{HOST}:{PORT}']
                and re.fullmatch(r'/sign/[a-f0-9]{32}/[a-f0-9]{64}',self.path))

    def reply(self,status,data=b''):
        self.send_response(status)
        self.send_header('Access-Control-Allow-Origin',ORIGIN)
        self.send_header('Access-Control-Allow-Methods','POST')
        self.send_header('Access-Control-Allow-Headers','Content-Type, X-KIKI-Agent')
        self.send_header('Access-Control-Allow-Private-Network','true')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        if not self.allowed() or self.headers.get('Access-Control-Request-Method')!='POST':
            return self.send_error(403)
        self.reply(204)

    def do_POST(self):
        if not self.allowed() or self.headers.get('X-KIKI-Agent')!='1' or self.headers.get_content_type()!='application/json':
            return self.send_error(403)
        length = self.headers.get('Content-Length','')
        if self.headers.get('Transfer-Encoding') or not re.fullmatch('[0-9]{1,8}',length) or not 0<int(length)<=16*1024**2:
            return self.reply(413)
        if not BUSY.acquire(False):
            return self.reply(409)
        try:
            body = self.rfile.read(int(length))
            if len(body)!=int(length):
                return self.reply(400)
            result = self.server.signer(body,*self.path.split('/')[2:])
            self.reply(200,result)
        except InterruptedError:
            self.reply(408)
        except Exception:
            self.reply(422)
        finally:
            BUSY.release()


class Server(HTTPServer):
    allow_reuse_address = False
    signer = staticmethod(sign)
    def server_bind(self):
        if os.name=='nt':
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


if __name__=='__main__':
    tempfile.tempdir = str(HOME)
    with Server((HOST,PORT),Handler) as server:
        server.serve_forever()
