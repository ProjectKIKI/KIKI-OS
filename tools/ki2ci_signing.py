"""Operator-managed release manifests and offline Ed25519 signatures."""
import base64
import binascii
from contextlib import closing
import hashlib
import html
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import uuid

import ki2ci_stable as stable
import ki2artifact_signing as artifacts


def openssl(*args, payload=None):
    try:
        return subprocess.run(
            ['openssl', *args], input=payload, capture_output=True, timeout=10, check=True
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('Ed25519 키 또는 서명을 검증할 수 없습니다.') from exc


def public_key(pem):
    if not re.fullmatch(r'-----BEGIN PUBLIC KEY-----\n[A-Za-z0-9+/=\n]{30,160}-----END PUBLIC KEY-----\n?', pem):
        raise ValueError('Ed25519 공개 키 PEM만 입력할 수 있습니다.')
    der = openssl('pkey', '-pubin', '-outform', 'DER', payload=pem.encode('ascii'))
    prefix = bytes.fromhex('302a300506032b6570032100')
    if len(der) != len(prefix) + 32 or not der.startswith(prefix):
        raise ValueError('Ed25519 공개 키가 필요합니다.')
    return hashlib.sha256(der).hexdigest(), der


def signed_payload(release, commit, checksums, purpose='evaluation'):
    if purpose not in {'evaluation', 'release'}:
        raise ValueError('요청 구분을 선택해 주세요.')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', release):
        raise ValueError('릴리즈 버전이 올바르지 않습니다.')
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Git 커밋 SHA 40자가 필요합니다.')
    artifacts = {}
    for line in checksums.splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  ([A-Za-z0-9][A-Za-z0-9._+-]{0,127})', line)
        if not match or match[2] in artifacts:
            raise ValueError('SHA256SUMS 형식 또는 중복 파일명을 확인해 주세요.')
        artifacts[match[2]] = match[1]
    if not artifacts or len(artifacts) > 128:
        raise ValueError('파일은 1~128개를 지정해 주세요.')
    value = dict(schema='kiki-release-signing-request-v1', release=release,
                 commit=commit, artifacts=artifacts, purpose=purpose)
    return json.dumps(value, sort_keys=True, indent=2) + '\n'


STABLE_WORKFLOW_DDL = """CREATE TABLE IF NOT EXISTS stable_workflow (
    request_id TEXT PRIMARY KEY REFERENCES signing_requests(id),
    metadata_signature TEXT, signed_by TEXT, published_by TEXT,
    published_metadata TEXT, checked_by TEXT, blocked TEXT)"""


def install_stable_workflow(db):
    """Add the v2 workflow without assigning new state to legacy requests."""
    db.execute(STABLE_WORKFLOW_DDL)


class SigningStore:
    def __init__(self, root, channel=None):
        self.channel = channel or stable.Channel(Path(root)/"release-candidates")
        self.path = Path(root) / 'release-signing.sqlite3'

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.executescript('''
            CREATE TABLE IF NOT EXISTS signing_keys (
                id TEXT PRIMARY KEY, der BLOB NOT NULL, label TEXT NOT NULL,
                active INTEGER NOT NULL, actor TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS signing_requests (
                id TEXT PRIMARY KEY, key_id TEXT NOT NULL, payload TEXT NOT NULL,
                actor TEXT NOT NULL, signature TEXT, verified_by TEXT, approved_by TEXT,
                FOREIGN KEY (key_id) REFERENCES signing_keys(id));
            CREATE TABLE IF NOT EXISTS signing_history (
                at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, action TEXT NOT NULL,
                subject TEXT NOT NULL, actor TEXT NOT NULL);
        ''')
        install_stable_workflow(db)
        return db

    def create_artifact_request(self, **fields):
        return artifacts.create(self, **fields)

    def artifact_request(self, rid):
        return artifacts.read_request(self, rid)

    def list_records(self):
        with closing(self.connect()) as db:
            keys = db.execute('SELECT id,label,active FROM signing_keys ORDER BY rowid DESC').fetchall()
            requests = db.execute("""SELECT r.*,w.*, EXISTS(SELECT 1 FROM signing_history h WHERE h.subject=r.id AND h.action='agent-submit') AS via_agent FROM signing_requests r LEFT JOIN stable_workflow w ON w.request_id=r.id ORDER BY r.rowid DESC LIMIT 100""").fetchall()
            return keys, requests

    def signing_files(self, rid, name):
        with closing(self.connect()) as db:
            row = db.execute("""SELECT r.payload, r.key_id, k.active, w.blocked, r.verified_by
                FROM signing_requests r JOIN signing_keys k ON k.id=r.key_id
                JOIN stable_workflow w ON w.request_id=r.id WHERE r.id=?""", (rid,)).fetchone()
        stable.check(row and row['active'] and not row['blocked'] and not row['verified_by'],
                     '서명 가능한 정식 요청이 아닙니다.')
        value = json.loads(row['payload'])
        stable.check(row['key_id'] == value['key_sha256'] == stable.sha(self.channel.der)
                     and value['request_id'] == rid, '요청 또는 키 불일치')
        base, candidate = self.channel.checked_pair(value)
        if name == 'metadata.payload':
            return candidate.payload
        if name == stable.INDEX:
            return candidate.raw
        stable.check(name == 'agent.json', '지원하지 않는 파일입니다.')
        blobs = dict(manifest=row['payload'].encode(), metadata=candidate.payload, index=candidate.raw,
                     baseline=base.raw, signed_metadata=base.signed_metadata)
        return stable.canonical(dict(schema='kiki-signing-bundle-v1',
                                     files={k: base64.b64encode(v).decode() for k, v in blobs.items()}))

    def export(self, request_id, approved=False):
        with closing(self.connect()) as db:
            row = db.execute('''SELECT r.*,k.active,k.der,w.* FROM signing_requests r LEFT JOIN stable_workflow w ON w.request_id=r.id
                JOIN signing_keys k ON k.id=r.key_id WHERE r.id=?''', (request_id,)).fetchone()
        if not row:
            raise ValueError('서명 요청을 찾을 수 없습니다.')
        if not approved:
            return row['payload']
        if not row['approved_by'] or not row['active'] or row['blocked']:
            raise ValueError('활성 키로 검증하고 승인한 요청만 내보낼 수 있습니다.')
        public_pem = openssl('pkey', '-pubin', '-inform', 'DER', '-pubout', payload=row['der']).decode('ascii')
        evidence = dict(key_sha256=row['key_id'], public_key=public_pem, manifest=row['payload'],
                        signature_base64=row['signature'], approved_by=row['approved_by'])
        if row['request_id']:
            evidence.update(request_id=request_id, metadata_signature_base64=row['metadata_signature'],
                            verified_by=row['verified_by'], published_by=row['published_by'],
                            external_checked_by=row['checked_by'], blocked=row['blocked'])
        return json.dumps(evidence, indent=2) + '\n'

    def change(self, action, data, actor):
        try:
            return self._change(action, data, actor)
        except sqlite3.OperationalError as exc:
            raise ValueError('서명 저장소가 사용 중이거나 기록에 실패했습니다. 상태를 다시 확인하세요.') from exc

    def _change(self, action, data, actor):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if action == 'register':
                label = data.get('label', '').strip()
                if not 1 <= len(label) <= 80:
                    raise ValueError('키 이름을 1~80자로 입력해 주세요.')
                key_id, der = public_key(data.get('pem', '').replace('\r\n', '\n').strip() + '\n')
                if db.execute('SELECT 1 FROM signing_keys WHERE id=?', (key_id,)).fetchone():
                    raise ValueError('이미 등록된 공개 키입니다.')
                db.execute('INSERT INTO signing_keys VALUES (?,?,?,1,?)', (key_id, der, label, actor))
                subject = key_id
            elif action == 'retire':
                subject = data.get('key', '')
                if not db.execute('UPDATE signing_keys SET active=0 WHERE id=? AND active=1', (subject,)).rowcount:
                    raise ValueError('활성 공개 키를 선택해 주세요.')
            elif action == 'request':
                key_id = data.get('key', '')
                if not db.execute('SELECT 1 FROM signing_keys WHERE id=? AND active=1', (key_id,)).fetchone():
                    raise ValueError('활성 공개 키를 선택해 주세요.')
                payload = signed_payload(data.get('release', ''), data.get('commit', ''),
                                         data.get('checksums', ''), data.get('purpose', 'evaluation'))
                subject = uuid.uuid4().hex
                value = json.loads(payload)
                if value['purpose'] == 'release':
                    payload = self.channel.bind(value, subject, key_id, data.get('candidate', ''))
                db.execute('INSERT INTO signing_requests(id,key_id,payload,actor) VALUES (?,?,?,?)',
                           (subject, key_id, payload, actor))
                if value['purpose'] == 'release':
                    db.execute('INSERT INTO stable_workflow(request_id) VALUES (?)', (subject,))
            elif action in {'agent-submit', 'submit-signatures', 'verify', 'approve', 'publish', 'external-check'}:
                subject = data.get('request', '')
                row = db.execute('''SELECT r.*,k.der,k.active,w.* FROM signing_requests r LEFT JOIN stable_workflow w ON w.request_id=r.id
                    JOIN signing_keys k ON k.id=r.key_id WHERE r.id=?''', (subject,)).fetchone()
                stable.check(row and row['active'], '활성 키와 서명 요청을 확인하세요.')
                value = json.loads(row['payload'])
                if row['request_id']:
                    try:
                        self.transition(db, row, value, action, data, actor)
                    except stable.Stale as exc:
                        # Invalidate before releasing the writer lock, even on a rejected POST.
                        db.execute("UPDATE stable_workflow SET blocked=? WHERE request_id=?",
                                   (str(exc), subject))
                        db.execute("INSERT INTO signing_history(action,subject,actor) VALUES ('blocked',?,?)",
                                   (subject, actor))
                        db.commit()
                        raise
                else:
                    stable.check(not row['approved_by'] and action in {'verify', 'approve'},
                                 '기존 요청이나 평가 요청은 공개할 수 없습니다.')
                    if action == 'verify':
                        signature = data.get('signature', '').strip()
                        stable.verify(row['der'], row['payload'].encode(), signature)
                        db.execute('UPDATE signing_requests SET signature=?,verified_by=? WHERE id=?',
                                   (signature, actor, subject))
                    else:
                        stable.check(value.get('purpose') == 'evaluation', '기준선이 없는 기존 정식 요청은 다시 생성하세요.')
                        stable.check(row['verified_by'] and data.get('confirm') == 'yes',
                                     '서명 검증 후 산출물 확인란을 선택해 주세요.')
                        db.execute('UPDATE signing_requests SET approved_by=? WHERE id=?', (actor, subject))
            else:
                raise ValueError('지원하지 않는 서명 작업입니다.')
            db.execute('INSERT INTO signing_history(action,subject,actor) VALUES (?,?,?)',
                       (action, subject, actor))
            return subject

    def transition(self, db, row, value, action, data, actor):
        rid = row['id']
        stable.check(value.get('purpose') == 'release' and value.get('schema') == stable.SCHEMA
                     and value['request_id'] == rid and row['key_id'] == value['key_sha256']
                     and row['der'] == self.channel.der, '정식 요청 또는 공식 키 불일치')
        stable.check(not row['blocked'], '기준선 변경으로 차단된 요청입니다. 새 요청을 만드세요.')
        if action == 'external-check':
            stable.check(row['published_by'] and not row['checked_by'], '공개 후에만 외부 검증할 수 있습니다.')
            result = self.channel.current()
            stable.check(stable.sha(result.raw) == value['artifacts'][stable.INDEX]
                         and result.metadata_hash == row['published_metadata'], '외부 공개본 불일치 · 재확인 필요')
            db.execute('UPDATE stable_workflow SET checked_by=? WHERE request_id=?', (actor, rid))
            return
        stable.check(not row['published_by'], '이미 공개했습니다.')
        if action in {'agent-submit', 'submit-signatures'}:
            stable.check(not row['verified_by'] and not row['approved_by'], '검증된 서명은 교체할 수 없습니다.')
            pair = [data.get(field, '').strip() for field in ('signature', 'metadata_signature')]
            for sig in pair:
                stable.check(len(base64.b64decode(sig, validate=True)) == 64, '두 서명 모두 Ed25519 Base64가 필요합니다.')
            stable.check(not db.execute("SELECT 1 FROM signing_history WHERE subject=? AND action='agent-submit'",
                                        (rid,)).fetchone(), '이미 Agent 결과를 제출한 요청입니다.')
            stable.check(pair != [row['signature'], row['metadata_signature']], '이미 제출한 서명입니다.')
            if action == 'agent-submit':
                stable.check(set(data) <= {'request', 'signature', 'metadata_signature', 'manifest_sha256',
                                           '_csrf', 'next'} and
                             data.get('manifest_sha256') == stable.sha(row['payload'].encode()),
                             'Agent 결과의 요청서 해시가 일치하지 않습니다.')
                stable.verify(row['der'], row['payload'].encode(), pair[0])
                candidate = self.channel.recheck(value)
                stable.verify(row['der'], candidate.payload, pair[1])
            db.execute('UPDATE signing_requests SET signature=? WHERE id=?', (pair[0], rid))
            db.execute('UPDATE stable_workflow SET signed_by=?,metadata_signature=? WHERE request_id=?',
                       (actor, pair[1], rid))
            return
        stable.check(row['signed_by'], '두 서명을 먼저 제출하세요.')
        if action == 'verify':
            stable.check(not row['verified_by'], '이미 검증했습니다.')
        elif action == 'approve':
            stable.check(row['verified_by'] and not row['approved_by'] and data.get('confirm') == 'yes'
                         and data.get('changes_sha256') == value['changes_sha256'], '검증된 누적 변경을 확인하세요.')
        elif action == 'publish':
            stable.check(row['verified_by'] and row['approved_by'] and data.get('confirm') == 'yes',
                         '공개 승인과 별도 공개 확인이 필요합니다.')
        stable.verify(row['der'], row['payload'].encode(), row['signature'])
        candidate = self.channel.recheck(value)
        stable.verify(row['der'], candidate.payload, row['metadata_signature'])
        if action == 'verify':
            db.execute('UPDATE signing_requests SET verified_by=? WHERE id=?', (actor, rid))
        elif action == 'approve':
            db.execute('UPDATE signing_requests SET approved_by=? WHERE id=?', (actor, rid))
        elif action == 'publish':
            digest = self.channel.publish(value, row['metadata_signature'])
            db.execute('UPDATE stable_workflow SET published_by=?,published_metadata=? WHERE request_id=?',
                       (actor, digest, rid))


def review_html(value, row):
    def version(item):
        if not item:
            return '없음'
        return (html.escape(item['version']+'-'+item['release']) +
                f'<details><summary>{item["sha256"][:12]}</summary><code>{html.escape(item["file"])} · {item["size"]} B</code><code>{item["sha256"]}</code></details>')

    steps = [('서명 제출', 'signed_by'), ('두 서명 검증', 'verified_by'), ('승인', 'approved_by'),
             ('공개', 'published_by'), ('외부 검증', 'checked_by')]
    history = ''.join(f'<li class="{"done" if row[field] else ""}">{label}<br>'
                      f'{html.escape(row[field] or "대기")}</li>' for label, field in steps)
    changes = ''.join(f'<tr><th scope="row">{html.escape(change["name"])}'
                      f'<small> · {html.escape(", ".join(change.get("changed_fields", [])))}</small></th>'
                      f'<td>{version(change["before"])}</td><td>{version(change["after"])}</td></tr>'
                      for change in value['changes'])
    index_sha = value["artifacts"][stable.INDEX]
    evidence = (f'<p><a href="/releases/validation?index={html.escape(index_sha, quote=True)}">'
                '이 인덱스의 검증 결과 보기</a></p>')
    rollback = ('<details><summary>이전 공개본 복구 검토</summary>'
                '<p>보관한 이전 공개본의 인덱스와 메타데이터를 확인하고 정식 후보로 준비하세요. '
                '현재 운영 기준으로 새 서명 요청을 만들어 누적 변경을 검토하고 두 서명, 승인, 공개, 외부 검증을 진행합니다.</p>'
                '<p>이 요청의 서명과 승인 이력은 기록으로 남습니다.</p></details>'
                if row["published_by"] else '')
    return (f'<ol class="sr-steps">{history}</ol>'
            f'<p class="sr-baseline" data-base="{value["baseline"]["index_sha256"]}" '
            f'data-meta="{value["baseline"]["metadata_sha256"]}">운영 기준 <code>{value["baseline"]["index_sha256"]}</code></p>'
            f'<p>운영 메타데이터 <code>{value["baseline"]["metadata_sha256"]}</code></p>'
            '<p class="sr-drift" role="alert" hidden></p>'
            f'<p>후보 <code>{html.escape(index_sha)}</code></p>'
            + evidence + rollback
            + f'<h3>운영 대비 누적 변경 {len(value["changes"])}개</h3>'
            '<div class="sr-results"><table><thead><tr><th>패키지</th><th>운영 기준</th>'
            f'<th>공개 후보</th></tr></thead><tbody>{changes}</tbody></table></div>')


def render(store, csrf_field):
    def form(action, fields, label):
        return (f'<form method="post" action="/release-signing/{action}">{csrf_field}{fields}'
                f'<button type="submit">{label}</button></form>')

    keys, requests = store.list_records()
    active = {key['id'] for key in keys if key['active']}
    key_items, choices, request_items = [], [], []
    for key in keys:
        key_id, label = key['id'], html.escape(key['label'])
        if key['active']:
            choices.append(f'<option value="{key_id}">{label} ({key_id[:12]})</option>')
        retire = form('retire', f'<input type="hidden" name="key" value="{key_id}">', '키 사용 중지') if key['active'] else ''
        key_items.append(f'<li><strong>{label}</strong> · <code>{key_id}</code> '
                         f'· {"활성" if key["active"] else "중지"}{retire}</li>')
    for request in requests:
        rid = request['id']
        value = json.loads(request['payload'])
        target = f'<input type="hidden" name="request" value="{rid}">'
        purpose = {'evaluation': '평가 요청', 'release': '정식 요청'}.get(value.get('purpose'), '기존 요청 · 구분 미지정')
        state = 'approved' if request['approved_by'] else 'verified' if request['verified_by'] else 'waiting'
        status = {'approved':'승인 기록됨', 'verified':'요청서 검증 완료', 'waiting':'서명 대기'}[state]
        actions = ''
        if request['key_id'] not in active:
            actions = '<p>사용 중지된 키입니다. 새 요청에는 활성 키를 선택하세요.</p>'
        elif request['approved_by']:
            actions = f'<a href="/release-signing/{rid}/approved.json">승인 증거 다운로드</a>'
        elif request['verified_by']:
            actions = form('approve', target + '<label><input type="checkbox" name="confirm" value="yes" required>'
                           '배포할 파일의 SHA와 인수 결과를 확인했습니다</label>', '배포 승인 기록')
        else:
            actions = form('verify', target + '<label>Base64 서명<input name="signature" required></label>', '서명 검증')
        review = ''
        if request['request_id']:
            review = review_html(value, request)
            evidence = actions if request['approved_by'] else ''
            state, status = next(((state_id, label) for field, state_id, label in [
                ('blocked', 'blocked', '재검토 필요'), ('checked_by', 'checked', '외부 검증 완료'),
                ('published_by', 'published', '공개 완료'), ('approved_by', 'approved', '승인 완료'),
                ('verified_by', 'verified', '두 서명 검증 완료'), ('signed_by', 'signed', '서명 제출됨')
            ] if request[field]), ('waiting', '서명 대기'))
            if request['key_id'] not in active:
                state, status = 'blocked', '키 사용 중지'
            elif request['blocked']:
                actions = '<p role="alert">'+html.escape(request['blocked'])+'</p>'
            elif request['checked_by']:
                actions = evidence
            elif request['published_by']:
                actions = evidence + form('external-check', target, '외부 서명·인덱스 대조')
            elif request['approved_by']:
                actions = evidence + (form('publish', target +
                    '<label><input type="checkbox" name="confirm" value="yes" required>승인된 저장소로 교체합니다</label>',
                    '운영 기준 재검사 후 공개') if store.channel.publication else '<p>공개 대상 미설정 · 실행 차단</p>')
            elif request['verified_by']:
                actions = form('approve', target +
                    f'<input type="hidden" name="changes_sha256" value="{value["changes_sha256"]}">'
                    '<label><input type="checkbox" name="confirm" value="yes" required>운영 대비 누적 변경 전체를 확인했습니다</label>',
                    '기준선 재검사 후 승인')
            else:
                actions = (form('verify', target, '두 서명 검증') if request['signed_by'] else '')
                if request['via_agent']:
                    actions += '<p>KIKI Signing Agent 결과 접수 완료 · 두 서명 검증을 진행하세요.</p>'
                else:
                    prefix = '/release-signing/' + rid + '/'
                    digest = stable.sha(request['payload'].encode())
                    actions += (f'<section class="sr-agent" data-digest="{digest}">'
                                '<h3>KIKI Signing Agent</h3>'
                                f'<p>요청서 SHA-256 <code>{digest}</code></p>'
                                f'<a href="{prefix}agent.json">① 서명 묶음 다운로드</a>'
                                '<p>② 담당자 PC에서 실행하고 요청 ID, 해시, 키 지문과 누적 변경을 확인하세요.</p>'
                                f'<code>python -I -B tools/ki2sign_agent.py &quot;{rid}-agent.json&quot;</code>'
                                '<p>개인 키와 암호는 PC에서만 사용하세요. 결과 파일에서 두 서명과 요청서 해시만 읽습니다.</p>'
                                + form('agent-submit', target +
                                       '<label>③ 결과 파일 (.result.json)<input type="file" accept=".json" required></label>'
                                       '<span role="status"></span>'
                                       + ''.join(f'<input type="hidden" name="{k}" required>'
                                                 for k in ('manifest_sha256', 'signature', 'metadata_signature')),
                                       'Agent 서명 제출') + '</section>')
                    actions += ('<details class="sr-manual"><summary>PowerShell 수동 서명</summary>'
                                '<p>요청서와 아래 파일을 확인한 뒤 기존 절차로 각각 서명하세요. '
                                '세 파일을 같은 폴더에 원래 이름으로 저장하세요.</p>'
                                f'<code>.\\tools\\ki2sign_fallback.ps1 -Manifest &quot;{rid}-manifest.json&quot; '
                                f'-ExpectedSHA256 {digest}</code><p>실행 전 화면의 요청서 해시와 대조하세요.</p>'
                                f'<a href="{prefix}index.x86_64.json">후보 인덱스</a> · '
                                f'<a href="{prefix}metadata.payload">metadata.payload</a>' +
                                form('submit-signatures', target +
                                     '<label>요청서 서명 (Base64)<input name="signature" required></label>'
                                     '<label>metadata.payload 서명 (Base64)<input name="metadata_signature" required></label>',
                                     '서명 다시 제출' if request['signed_by'] else '서명 제출') + '</details>')
        elif value.get('purpose') != 'evaluation' and not request['approved_by']:
            state, status = 'blocked', '기준선 없음'
            actions = '<p>이전 형식의 정식 요청입니다. 운영 기준선을 포함해 다시 생성하세요.</p>'
        elif value.get('purpose') == 'evaluation':
            actions = actions.replace('배포 승인 기록', '평가 승인 기록').replace('배포할 파일', '평가할 파일')
        files = ''.join(f'<li>{html.escape(name)} <code>{digest}</code></li>'
                        for name, digest in sorted(value['artifacts'].items()))
        index = html.escape(value['artifacts'].get('index.x86_64.json', ''))
        compare = (f'<button type="button" class="secondary" data-index="{index}" hidden>이 요청의 인덱스 비교</button>'
                   if index else '')
        request_items.append(
            f'<details id="request-{rid}" class="signing-request" data-state="{state}"><summary>'
            f'<span>{purpose}</span><strong>{html.escape(value["release"])}</strong>'
            f'<code>{rid[:10]}</code><b>{status}</b></summary>'
            f'<div class="sr-body"><dl><dt>요청 ID</dt><dd><code>{rid}</code></dd>'
            f'<dt>Git 커밋</dt><dd><code>{value["commit"]}</code></dd>'
            f'<dt>공개 키 지문</dt><dd><code>{request["key_id"]}</code></dd></dl>'
            f'<details><summary>검증 파일 및 SHA-256</summary><ul>{files}</ul></details>'
            f'{review}<p><a href="/release-signing/{rid}/manifest.json">서명 요청 다운로드</a></p>{compare}{actions}</div></details>')
    register = form('register', '<label>키 이름<input name="label" required></label>'
                    '<label>Ed25519 공개 키 (PEM)<textarea name="pem" rows="5" required '
                    'aria-describedby="public-key-help" spellcheck="false"></textarea></label>', '공개 키 등록')
    create = form('request', '<label>요청 구분<select name="purpose" required>'
                  '<option value="evaluation">평가 요청</option><option value="release">KI2 정식 요청</option></select></label>'
                  '<label>정식 후보 폴더 이름<input name="candidate" maxlength="96"></label>'
                  '<small>정식 요청은 서버 후보 폴더의 index.x86_64.json과 metadata.payload를 읽습니다. '
                  'SHA256SUMS에 두 파일의 해시를 포함하세요. 운영 기준은 서버에서 다시 조회합니다.</small>'
                  '<label>공개 키<select name="key" required>' + ''.join(choices) +
                  '</select></label><label>릴리즈 버전<input name="release" required></label>'
                  '<label>Git 커밋<input name="commit" required></label>'
                  '<label>SHA256SUMS<textarea name="checksums" rows="5" required spellcheck="false"></textarea></label>', '서명 요청 만들기')
    if not choices:
        create = '<p>먼저 공개 키 관리에서 활성 키를 등록하세요.</p>'
    return f'''<div class="signing-workflow">
      <section class="panel sr-review" hidden>
        <h2 tabindex="-1">운영 대비 변경 검토</h2>
        <p>공식 채널의 서명과 해시를 확인합니다. 수동 파일은 비교용이며 승인 기준으로 사용되지 않습니다.</p>
        <p class="sr-live" role="status">운영 인덱스 확인 중…</p>
        <button type="button" class="sr-refresh">운영 기준 다시 조회</button>
        <div class="sr-inputs">
          <label>비교용 기준 파일 (선택)<input type="file" accept=".json"><code></code></label>
          <label>직전 후보 (선택)<input type="file" accept=".json"><code></code></label>
          <label>공개 후보<input type="file" accept=".json"><code></code></label>
        </div>
        <p class="sr-target"></p><button type="button" class="secondary" hidden>요청 연결 해제</button>
        <div class="sr-summary" role="status"></div><div class="sr-results"></div>
      </section>
      <section class="panel sr-list">
        <h2>서명 요청 <small>최근 {len(requests)}건</small></h2>
        <p>승인과 공개는 별도입니다. 외부 검증은 공개된 서명 메타데이터와 인덱스를 확인합니다.</p>
        <div class="sr-filter" hidden><label>상태별 보기 <select><option value="">전체</option>
          <option value="waiting">서명 대기</option><option value="signed">서명 제출됨</option>
          <option value="verified">검증 완료</option><option value="approved">승인 기록됨</option>
          <option value="published">공개 완료</option><option value="checked">외부 검증 완료</option>
          <option value="blocked">재검토 필요</option></select></label>
          <label>요청 검색 <input type="search" placeholder="릴리즈 또는 요청 ID"></label></div>
        {''.join(request_items) or '<p>아직 요청이 없습니다. 아래에서 서명 요청을 만드세요.</p>'}
        <p role="status" hidden>조건에 맞는 요청이 없습니다.</p>
      </section>
      <details class="panel"><summary>서명 요청 만들기</summary>{create}</details>
      <details class="panel"><summary>공개 키 관리 · 활성 {len(active)}개</summary>
        <p id="public-key-help">Ed25519 공개 키만 등록하세요. 개인 키는 입력하지 마세요.</p>
        {register}<ul>{''.join(key_items)}</ul></details>
    </div>'''


DESKTOP_ARTIFACT_JS = '"use strict";\n\nfor (const panel of document.querySelectorAll("article[data-desktop-manifest]")) {\n  const form = panel.querySelector(\'form[action="/release-signing/artifact-verify"]\');\n  const button = panel.querySelector(".desktop-artifact-sign");\n  const status = panel.querySelector(".desktop-artifact-status");\n  if (!form || !button || !status) continue;\n  button.addEventListener("click", async () => {\n    const id = form.elements.request.value;\n    const digest = panel.dataset.desktopManifest;\n    if (!/^[a-f0-9]{32}$/.test(id) || !/^[a-f0-9]{64}$/.test(digest)) return;\n    button.disabled = true;\n    try {\n      const bundle = await fetch("/release-signing/artifacts/" + id + "/agent.json", {\n        cache: "no-store", redirect: "error"\n      });\n      if (!bundle.ok) throw Error("서명 요청을 읽을 수 없습니다.");\n      status.textContent = "담당자 PC의 서명 창에서 요청을 확인하세요.";\n      const reply = await fetch("http://127.0.0.1:18765/sign/" + id + "/" + digest, {\n        method: "POST", credentials: "omit", redirect: "error",\n        headers: {"Content-Type": "application/json", "X-KIKI-Agent": "1"},\n        body: await bundle.arrayBuffer(), signal: AbortSignal.timeout(165000)\n      });\n      if (!reply.ok) throw Error("PC 서명이 완료되지 않았습니다. 에이전트와 서명 창을 확인하세요.");\n      const result = await reply.json();\n      if (result.schema !== "kiki-artifact-signing-result-v1" ||\n          result.request !== id || result.manifest_sha256 !== digest) {\n        throw Error("서명 결과가 현재 요청과 일치하지 않습니다.");\n      }\n      form.elements.result.value = JSON.stringify(result);\n      form.requestSubmit();\n    } catch (error) {\n      status.textContent = error instanceof TypeError\n        ? "PC 에이전트 연결을 확인하세요."\n        : error.message;\n      button.disabled = false;\n    }\n  });\n}\n'
