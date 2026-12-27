"""Community-only validation, identity recovery and database maintenance."""
from __future__ import annotations
import base64
from contextlib import closing
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import struct
import smtplib
from dataclasses import dataclass
import ssl
import subprocess
import tempfile
from email.message import EmailMessage
import time
from pathlib import Path
from urllib.parse import urlsplit

REQUIRED = [
    "오류 제목|오류 분류|발생 빈도|KIKI OS 버전|설치 종류|사용 환경|오류 증상|재현 절차|기대 결과|실제 결과",
    "요청 유형|패키지 이름|요청 버전|대상 아키텍처|소스 저장소|라이선스|사용 목적",
    "기여 유형|대상 프로젝트|대상 버전|대상 브랜치|변경 목적|변경 사항|테스트 방법 및 결과|호환성 영향",
    "제조사|모델명|사용 환경|KIKI OS 버전|커널 버전|CPU|GPU|메모리 (GiB)|펌웨어|Secure Boot|설치 결과|설치 종류|저장장치|유선 네트워크|무선 네트워크|그래픽|오디오|블루투스|USB|절전|재부팅",
]
OPTIONS = {
    "오류 분류":"설치|부팅|커널|패키지|업데이트|그래픽·GUI|네트워크|기타",
    "발생 빈도":"항상|간헐적|한 번만 발생",
    "설치 종류":"Minimal|GNOME|기타",
    "사용 환경":"데스크톱|노트북|물리 서버|가상 머신|클라우드|기타",
    "요청 유형":"신규|업데이트|재빌드|삭제 검토",
    "대상 아키텍처":"x86_64|aarch64|noarch|기타",
    "기여 유형":"코드|문서|번역|레시피|디자인|테스트",
    "대상 프로젝트":"KIKI OS|KI2|Installer|KIKI DE|빌드 포털|기타",
    "호환성 영향":"없음|있음|확인 필요",
    "펌웨어":"UEFI|BIOS|모름",
    "Secure Boot":"활성|비활성|미지원|모름",
    "설치 결과":"성공|부분 성공|실패",
}
for label in REQUIRED[3].split("|")[12:]:
    OPTIONS[label] = "정상|부분 동작|미지원|미시험|장치 없음"


def validate_rows(kind, rows):
    values = dict(rows)
    if len(values) != len(rows) or any(not values.get(k, "").strip() for k in REQUIRED[kind].split("|")):
        raise ValueError("required fields")
    for key, val in values.items():
        if key in OPTIONS and val not in OPTIONS[key].split("|"):
            raise ValueError("invalid option")
        if key in ("소스 저장소", "공식 홈페이지", "GitHub PR"):
            url = urlsplit(val)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError("invalid URL")
        if key == "메모리 (GiB)" and not 0 < float(val) <= 65536:
            raise ValueError("invalid RAM")
    if values.get("호환성 영향") == "있음" and not values.get("영향 설명"):
        raise ValueError("missing compatibility details")


def initialize(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS community_identity(name TEXT PRIMARY KEY,email TEXT UNIQUE,verified INTEGER DEFAULT 0,mfa TEXT);
      CREATE TABLE IF NOT EXISTS community_codes(hash TEXT PRIMARY KEY,name TEXT,purpose TEXT,expires REAL);
      CREATE TABLE IF NOT EXISTS community_roles(name TEXT PRIMARY KEY,capability TEXT);
      CREATE TABLE IF NOT EXISTS community_audit(id INTEGER PRIMARY KEY,actor TEXT,action TEXT,target TEXT,at REAL);
      CREATE TABLE IF NOT EXISTS community_notifications(id INTEGER PRIMARY KEY,recipient TEXT,body TEXT,read INTEGER DEFAULT 0);
      CREATE TABLE IF NOT EXISTS community_attachments(id TEXT PRIMARY KEY,topic TEXT,name TEXT,mime TEXT,payload BLOB);
    """)


def audit(db, actor, action, target):
    db.execute("INSERT INTO community_audit(actor,action,target,at) VALUES(?,?,?,?)",(actor,action,target,time.time()))


def notify(db, recipient, body):
    db.execute("INSERT INTO community_notifications(recipient,body) VALUES(?,?)",(recipient,body))


@dataclass(frozen=True)
class SMTPConfig:
    host: str
    port: int
    sender: str
    mode: str = 'starttls'
    username: str | None = None
    password: str | None = None
    recipient: str | None = None

    def deliver(self, message):
        if self.recipient and message['To'].casefold() != self.recipient.casefold():
            raise ValueError('시험 수신자 제한')
        if self.mode=='plain':
            if self.host not in ('127.0.0.1','localhost','::1') or self.username or self.password:
                raise ValueError('평문 SMTP는 로컬 시험에만 허용합니다.')
        elif self.mode not in ('ssl','starttls'):
            raise ValueError('SMTP 보안 방식을 확인하세요.')
        context=ssl.create_default_context()
        client=(smtplib.SMTP_SSL(self.host,self.port,timeout=15,context=context)
                if self.mode=='ssl' else smtplib.SMTP(self.host,self.port,timeout=15))
        with client:
            client.ehlo()
            if self.mode=='starttls':
                client.starttls(context=context)
                client.ehlo()
            if self.username:
                if not self.password:
                    raise ValueError('SMTP 인증 정보가 필요합니다.')
                client.login(self.username,self.password)
            client.send_message(message)


def issue_code(db, root, name, email, purpose, demo=False, smtp=None):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM community_codes WHERE name=? AND purpose=?",(name,purpose))
    db.execute("INSERT INTO community_codes VALUES(?,?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),name,purpose,time.time()+900))
    if smtp:
        message=EmailMessage()
        message['From']=smtp.sender if isinstance(smtp,SMTPConfig) else 'community@kikios.test'
        message['To']=email
        message['Subject']='KIKI Community verification' if purpose=='verify' else 'KIKI Community recovery'
        message.set_content('Verification code: '+token+'\nExpires in 15 minutes.')
        config=smtp if isinstance(smtp,SMTPConfig) else SMTPConfig(*smtp,'community@kikios.test',mode='plain')
        config.deliver(message)
        return
    # Local delivery adapter. The directory is private and never served by HTTP.
    outbox = root / "mail-outbox"
    outbox.mkdir(mode=0o700,exist_ok=True)
    path = outbox / (secrets.token_hex(16)+".json")
    with path.open("x",encoding="utf-8") as stream:
        json.dump(dict(to=email,purpose=purpose,code=token),stream)
    path.chmod(0o600)


def consume_code(db, name, purpose, token):
    hashed = hashlib.sha256(token.encode()).hexdigest()
    return db.execute("DELETE FROM community_codes WHERE hash=? AND name=? AND purpose=? AND expires>?",(hashed,name,purpose,time.time())).rowcount == 1


def totp(secret, timestamp=None):
    counter = int((time.time() if timestamp is None else timestamp)//30)
    mac = hmac.new(base64.b32decode(secret),struct.pack(">Q",counter),hashlib.sha1).digest()
    pos = mac[-1]&15
    return str((struct.unpack(">I",mac[pos:pos+4])[0]&0x7fffffff)%1000000).zfill(6)


def valid_totp(secret, code):
    return isinstance(code,str) and any(hmac.compare_digest(totp(secret,time.time()+i*30),code) for i in (-1,0,1))


def backup(database, destination):
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(database)) as source, closing(sqlite3.connect(destination)) as copy:
        source.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("backup integrity failure")
    destination.chmod(0o600)


def scan_attachment(raw, scanner=None):
    """Return a result only for a clean scan. No executable attachment is run."""
    if b'EICAR-STANDARD-ANTIVIRUS-TEST-FILE' in raw:
        raise ValueError('antivirus test signature')
    if not scanner:
        raise RuntimeError('antivirus scanner unavailable')
    with tempfile.TemporaryDirectory(prefix='kiki-scan-') as folder:
        path=Path(folder)/'attachment.bin'
        path.write_bytes(raw)
        command=[str(scanner)]
        if scanner.name.lower()=='mpcmdrun.exe':
            command+=['-Scan','-ScanType','3','-File',str(path),'-DisableRemediation']
        else:
            command+=['--no-summary',str(path)]
        try:
            result=subprocess.run(command,capture_output=True,timeout=30)
        except (OSError,subprocess.TimeoutExpired) as error:
            raise RuntimeError('antivirus scanner unavailable') from error
        if result.returncode==1:
            raise ValueError('malware detected')
        if result.returncode!=0:
            raise RuntimeError('antivirus scan failed')
    return scanner.name


def signing_status(database, request_id, index_digest, expected_der=None):
    """Read the existing signing workflow without opening a writable connection."""
    if not database or not request_id or not re.fullmatch('[a-f0-9]{64}',index_digest or ''):
        return None
    import ki2ci_stable as stable
    expected_der=stable.OFFICIAL_DER if expected_der is None else expected_der
    uri=Path(database).resolve().as_uri()+'?mode=ro'
    with closing(sqlite3.connect(uri,uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        modern=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stable_workflow'").fetchone()
        workflow_columns='w.request_id AS workflow_id,w.metadata_signature,w.published_by,w.published_metadata,w.checked_by,w.blocked' if modern else 'NULL AS workflow_id,NULL AS metadata_signature,NULL AS published_by,NULL AS published_metadata,NULL AS checked_by,NULL AS blocked'
        workflow_join=' LEFT JOIN stable_workflow w ON r.id=w.request_id' if modern else ''
        row=db.execute('SELECT r.payload,r.signature,r.verified_by,r.approved_by,k.active,k.der,r.key_id,'+workflow_columns+
            ' FROM signing_requests r JOIN signing_keys k ON r.key_id=k.id'+workflow_join+' WHERE r.id=?',(request_id,)).fetchone()
    if not row or row['der']!=expected_der or row['key_id']!=stable.sha(expected_der):
        return None
    modern=bool(row['workflow_id'])
    manifest=json.loads(row['payload'])
    if (manifest.get('schema')!=(stable.SCHEMA if modern else 'kiki-release-signing-request-v1') or manifest.get('purpose')!='release'
        or (modern and manifest.get('request_id')!=request_id) or manifest.get('artifacts',{}).get(stable.INDEX)!=index_digest):
        return None
    state='blocked' if row['blocked'] or not row['active'] else 'external_checked' if all(row[k] for k in ('signature','metadata_signature','verified_by','approved_by','published_by','published_metadata','checked_by')) else 'published' if row['published_by'] else 'approved' if row['approved_by'] else 'verified' if row['verified_by'] else 'pending'
    if state in ('external_checked','published','approved','verified'):
        try: stable.verify(expected_der,row['payload'].encode(),row['signature'])
        except (ValueError,OSError): return None
    if not modern and state!='blocked':state='legacy_'+state
    return dict(id=request_id,state=state,index_sha256=index_digest,workflow='v2' if modern else 'legacy')
