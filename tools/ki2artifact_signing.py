"""Immutable, content-bound multi-artifact signing requests.

The existing KI2 promotion workflow retains its own baseline and approval rules.
This model is the shared request envelope for build outputs and signing clients.
"""
import base64
import hashlib
import re
import uuid
from contextlib import closing
from pathlib import Path

import ki2ci_stable as stable

SCHEMA = 'kiki-artifact-signing-request-v1'
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,127}')
KINDS = {'ki2-metadata', 'iso-checksums', 'spdx-sbom'}
DDL = """
CREATE TABLE IF NOT EXISTS artifact_signing_requests (
    id TEXT PRIMARY KEY, key_id TEXT NOT NULL REFERENCES signing_keys(id),
    manifest BLOB NOT NULL, identity TEXT NOT NULL UNIQUE,
    actor TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS artifact_signing_results (
    request_id TEXT PRIMARY KEY REFERENCES artifact_signing_requests(id),
    result BLOB NOT NULL, verified_by TEXT NOT NULL,
    verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS artifact_signing_approvals (
    request_id TEXT PRIMARY KEY REFERENCES artifact_signing_results(request_id),
    approved_by TEXT NOT NULL, approved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS artifact_signing_targets (
    request_id TEXT NOT NULL REFERENCES artifact_signing_requests(id),
    name TEXT NOT NULL, kind TEXT NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY(request_id,name)
);
"""


def install(db):
    db.executescript(DDL)


def file_descriptor(path):
    path = Path(path)
    h = hashlib.sha256()
    size = 0
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
            size += len(chunk)
    stable.check(size > 0, '빈 산출물입니다.')
    return dict(size=size, sha256=h.hexdigest())


def prepare_target(kind, name, payload, inputs, der, *, evaluation=False):
    stable.check(kind in KINDS and NAME.fullmatch(name), '지원하지 않는 서명 대상')
    stable.check(isinstance(payload, bytes) and 0 < len(payload) <= stable.LIMIT,
                 '서명 대상 크기 오류')
    descriptors = {}
    if kind == 'ki2-metadata':
        stable.check(set(inputs) == {stable.INDEX}, 'KI2 인덱스 필요')
        raw = inputs[stable.INDEX]
        stable.check(isinstance(raw, bytes) and 0 < len(raw) <= stable.LIMIT,
                     '인덱스 크기 오류')
        metadata = stable.parse(payload)
        channel = metadata.get('channel')
        if evaluation and isinstance(channel, str) and NAME.fullmatch(channel) and metadata.get('base_url') == '':
            stable.snapshot(raw, payload, der, False, channel=channel, base_url='')
        else:
            stable.snapshot(raw, payload, der, False)
        descriptors[stable.INDEX] = dict(size=len(raw), sha256=stable.sha(raw))
    elif kind == 'iso-checksums':
        checksums = {}
        for line in payload.decode('ascii').splitlines():
            match = re.fullmatch(r'([a-f0-9]{64})  ([A-Za-z0-9][A-Za-z0-9._+-]{0,123}\.iso)', line)
            stable.check(match and match[2] not in checksums, 'ISO 체크섬 형식 또는 중복 오류')
            checksums[match[2]] = match[1]
        stable.check(0 < len(checksums) <= 128 and set(inputs) == set(checksums),
                     'ISO 목록 불일치')
        for filename, path in inputs.items():
            stable.check(Path(path).name == filename, 'ISO 파일명 불일치')
            descriptor = file_descriptor(path)
            stable.check(descriptor['sha256'] == checksums[filename], 'ISO 해시 불일치')
            descriptors[filename] = descriptor
    else:
        doc = stable.parse(payload)
        stable.check(doc.get('spdxVersion') == 'SPDX-2.3' and
                     doc.get('SPDXID') == 'SPDXRef-DOCUMENT' and
                     isinstance(doc.get('documentNamespace'), str) and
                     isinstance(doc.get('packages'), list) and doc['packages'],
                     'SPDX 2.3 문서 필요')
        stable.check(set(inputs) == {stable.INDEX}, 'SBOM 인덱스 필요')
        raw = inputs[stable.INDEX]
        stable.check(isinstance(raw, bytes) and 0 < len(raw) <= stable.LIMIT, '인덱스 크기 오류')
        rows = stable.packages(raw)
        actual = {}
        for item in doc['packages']:
            stable.check(isinstance(item, dict) and isinstance(item.get('name'), str)
                         and item['name'] not in actual, 'SBOM 패키지 중복 또는 오류')
            hashes = [c.get('checksumValue') for c in item.get('checksums', [])
                      if isinstance(c, dict) and c.get('algorithm') == 'SHA256']
            stable.check(len(hashes) == 1, 'SBOM SHA256 누락 또는 중복')
            actual[item['name']] = (item.get('versionInfo'), hashes[0])
        expected = {n: (str(r['version'])+'-'+str(r['release']), r['sha256'])
                    for n, r in rows.items()}
        stable.check(actual == expected and doc['documentNamespace'].endswith(stable.sha(raw)),
                     'SBOM과 인덱스 불일치')
        descriptors[stable.INDEX] = dict(size=len(raw), sha256=stable.sha(raw))
    return dict(name=name, kind=kind, size=len(payload), sha256=stable.sha(payload),
                inputs=descriptors)


def create(store, *, release, commit, key_id, purpose, targets, actor):
    stable.check(isinstance(release, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', release)
                 and isinstance(commit, str) and re.fullmatch('[a-f0-9]{40}', commit)
                 and purpose in {'evaluation', 'release'}, '릴리즈 요청 형식 오류')
    stable.check(0 < len(targets) <= 16, '서명 대상 수 오류')
    with closing(store.connect()) as db, db:
        install(db)
        key = db.execute('SELECT der,active FROM signing_keys WHERE id=?', (key_id,)).fetchone()
        stable.check(key and key['active'] and stable.sha(key['der']) == key_id, '활성 키 필요')
        if purpose == 'release':
            stable.check(key['der'] == store.channel.der, '공식 키 필요')
        descriptors = [prepare_target(kind, name, payload, inputs, key['der'], evaluation=purpose == 'evaluation')
                       for kind, name, payload, inputs in targets]
        stable.check(len({d['name'] for d in descriptors}) == len(descriptors), '중복 대상')
        body = dict(schema=SCHEMA, release=release, commit=commit, purpose=purpose,
                    key_sha256=key_id, targets=sorted(descriptors, key=lambda d: d['name']))
        identity = stable.sha(stable.canonical(body))
        db.execute('BEGIN IMMEDIATE')
        active = db.execute('SELECT active FROM signing_keys WHERE id=?', (key_id,)).fetchone()
        stable.check(active and active[0], '활성 키 필요')
        existing = db.execute('SELECT id FROM artifact_signing_requests WHERE identity=?',
                              (identity,)).fetchone()
        if existing:
            return existing[0]
        rid = uuid.uuid4().hex
        manifest = stable.canonical(dict(body, request_id=rid))
        db.execute('INSERT INTO artifact_signing_requests(id,key_id,manifest,identity,actor) VALUES(?,?,?,?,?)',
                   (rid, key_id, manifest, identity, actor))
        db.executemany('INSERT INTO artifact_signing_targets VALUES(?,?,?,?)',
                       [(rid, name, kind, payload) for kind, name, payload, _ in targets])
        db.execute("INSERT INTO signing_history(action,subject,actor) VALUES('artifact-request',?,?)",
                   (rid, actor))
        return rid


def read_request(store, rid):
    with closing(store.connect()) as db:
        install(db)
        request = db.execute('SELECT r.*,k.active FROM artifact_signing_requests r '
                             'JOIN signing_keys k ON k.id=r.key_id WHERE r.id=?', (rid,)).fetchone()
        stable.check(request and request['active'], '활성 서명 요청 필요')
        manifest = stable.parse(request['manifest'])
        identity_body = dict(manifest)
        stable.check(identity_body.pop('request_id') == rid and
                     manifest['key_sha256'] == request['key_id'] and
                     stable.sha(stable.canonical(identity_body)) == request['identity'],
                     '요청 명세 변경됨')
        rows = db.execute('SELECT * FROM artifact_signing_targets WHERE request_id=?', (rid,)).fetchall()
        files = {row['name']: row['payload'] for row in rows}
        stable.check(len(rows) == len(manifest['targets']) and
                     {row['name']: row['kind'] for row in rows} ==
                     {d['name']: d['kind'] for d in manifest['targets']}, '대상 목록 불일치')
        for item in manifest['targets']:
            stable.check(item['name'] in files and len(files[item['name']]) == item['size'] and
                         stable.sha(files[item['name']]) == item['sha256'], '서명 대상 변조')
        return request['manifest'], files




def bundle(store, rid):
    manifest, files = read_request(store, rid)
    return stable.canonical(dict(schema='kiki-artifact-signing-bundle-v1',
        manifest=encode(manifest), targets={name:encode(raw) for name,raw in files.items()}))


def encode(raw):
    return base64.b64encode(raw).decode('ascii')


def inspect_bundle(raw, der, expected):
    stable.check(len(raw) <= 24 * stable.LIMIT, '요청 묶음 크기 초과')
    doc = stable.parse(raw)
    stable.check(doc.get('schema') == 'kiki-artifact-signing-bundle-v1', '묶음 형식 오류')
    manifest = base64.b64decode(doc['manifest'],validate=True)
    stable.check(stable.sha(manifest) == expected, '웹 요청서 SHA-256 불일치')
    value = stable.parse(manifest)
    stable.check(value.get('schema') == SCHEMA and value.get('key_sha256') == stable.sha(der)
                 and re.fullmatch('[a-f0-9]{32}',value['request_id']), '요청 또는 공개 키 불일치')
    files = {name:base64.b64decode(content,validate=True) for name,content in doc['targets'].items()}
    stable.check(len(files) == len(value['targets']) and
                 set(files) == {item['name'] for item in value['targets']}, '서명 대상 목록 불일치')
    for item in value['targets']:
        name = item['name']
        stable.check(NAME.fullmatch(name) and item['kind'] in KINDS and
                     0 < len(files[name]) == item['size'] <= stable.LIMIT and
                     stable.sha(files[name]) == item['sha256'], '대상 형식 또는 SHA-256 불일치')
    return value, manifest, files


def submit(store, rid, raw, actor, *, source='agent'):
    result = stable.parse(raw)
    stable.check(result.get('schema') == 'kiki-artifact-signing-result-v1' and
                 result.get('request') == rid, '서명 결과의 요청 ID 불일치')
    manifest, files = read_request(store, rid)
    stable.check(result.get('manifest_sha256') == stable.sha(manifest) and
                 isinstance(result.get('targets'),dict) and set(result['targets']) == set(files),
                 '요청서 또는 서명 대상 불일치')
    with closing(store.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT r.manifest,k.active,k.der FROM artifact_signing_requests r '
                         'JOIN signing_keys k ON k.id=r.key_id WHERE r.id=?',(rid,)).fetchone()
        stable.check(row and row['active'] and row['manifest'] == manifest, '활성 요청 필요')
        stable.check(not db.execute('SELECT 1 FROM artifact_signing_results WHERE request_id=?',(rid,)).fetchone(),
                     '이미 검증된 요청입니다.')
        stable.verify(row['der'],manifest,result.get('signature'))
        for name, content in files.items():
            stable.verify(row['der'],content,result['targets'][name])
        db.execute('INSERT INTO artifact_signing_results(request_id,result,verified_by) VALUES(?,?,?)',
                   (rid,stable.canonical(result),actor))
        db.execute('INSERT INTO signing_history(action,subject,actor) VALUES(?,?,?)',
                   ('artifact-service-verify' if source == 'service' else 'artifact-verify',rid,actor))



def approve(store, rid, manifest_sha256, actor):
    manifest, _ = read_request(store,rid)
    stable.check(stable.sha(manifest) == manifest_sha256,'검토한 요청서 SHA-256 불일치')
    with closing(store.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT r.manifest,k.active,v.verified_by FROM artifact_signing_requests r '
                         'JOIN signing_keys k ON k.id=r.key_id '
                         'JOIN artifact_signing_results v ON v.request_id=r.id WHERE r.id=?',(rid,)).fetchone()
        stable.check(row and row['active'] and row['manifest'] == manifest, '검증 완료된 활성 요청 필요')
        stable.check(not db.execute('SELECT 1 FROM artifact_signing_approvals WHERE request_id=?',
                                    (rid,)).fetchone(), '이미 승인한 요청입니다.')
        db.execute('INSERT INTO artifact_signing_approvals(request_id,approved_by) VALUES(?,?)',(rid,actor))
        db.execute("INSERT INTO signing_history(action,subject,actor) VALUES('artifact-approve',?,?)",(rid,actor))


def render(store, csrf, service_enabled=False):
    from html import escape
    with closing(store.connect()) as db:
        install(db)
        rows = db.execute("""SELECT r.id,r.manifest,k.active,v.verified_by,a.approved_by
            FROM artifact_signing_requests r JOIN signing_keys k ON k.id=r.key_id
            LEFT JOIN artifact_signing_results v ON v.request_id=r.id
            LEFT JOIN artifact_signing_approvals a ON a.request_id=r.id
            ORDER BY r.rowid DESC LIMIT 100""").fetchall()
    parts = ['<section class="card"><h2>통합 산출물 서명</h2>',
             '<p>요청 묶음을 내려받아 담당자 PC에서 검토하고 결과 JSON을 제출하세요.</p>']
    for row in rows:
        rid = row['id']
        value = stable.parse(row['manifest'])
        state = ('키 폐기' if not row['active'] else '승인 완료' if row['approved_by']
                 else '검증 완료' if row['verified_by'] else '서명 대기')
        parts.append(f'<article id="artifact-{rid}" data-desktop-manifest="{stable.sha(row["manifest"])}"><h3>{escape(value["release"])} · '
                     f'{escape(value["purpose"])} · {state}</h3><p>요청 <code>{rid}</code> · '
                     f'요청서 SHA-256 <code>{stable.sha(row["manifest"])}</code></p>'
                     f'<p>커밋 <code>{escape(value["commit"])}</code> · 키 지문 '
                     f'<code>{escape(value["key_sha256"])}</code></p><ul>')
        for item in value['targets']:
            parts.append(f'<li>{escape(item["kind"])} · {escape(item["name"])} · '
                         f'<code>{escape(item["sha256"])}</code></li>')
        parts.append('</ul>')
        if row['active'] and not row['verified_by']:
            parts.append(f'<p><a href="/release-signing/artifacts/{rid}/agent.json">요청 묶음 다운로드</a></p>'
                         '<form method="post" action="/release-signing/artifact-verify">'+csrf+
                         f'<input type="hidden" name="request" value="{rid}">'
                         '<label>Signing Agent 결과 JSON<textarea name="result" required></textarea></label>'
                         '<button type="submit">서명 검증</button></form>')
        if value['purpose'] == 'evaluation' and row['active'] and not row['verified_by']:
            parts.append('<p><button type="button" class="desktop-artifact-sign">'
                         'PC에서 평가 서명하기</button> <span class="desktop-artifact-status" '
                         'role="status"></span></p>')
        if service_enabled and row['active'] and not row['verified_by']:
            parts.append('<form method="post" action="/release-signing/artifact-dispatch">'+csrf+
                         f'<input type="hidden" name="request" value="{rid}">'
                         f'<input type="hidden" name="manifest_sha256" value="{stable.sha(row["manifest"])}">'
                         '<label><input type="checkbox" name="confirm" value="yes" required>검토한 요청을 서명 서비스로 전송</label>'
                         '<button type="submit">별도 서명 서비스 요청</button></form>')
        if row['verified_by']:
            parts.append(f'<p>검증 담당자 {escape(row["verified_by"])}</p>')
        if row['approved_by']:
            parts.append(f'<p>승인 담당자 {escape(row["approved_by"])}</p>')
        elif row['active'] and row['verified_by']:
            label = '평가 결과 승인' if value['purpose'] == 'evaluation' else '배포 승인 기록'
            parts.append('<form method="post" action="/release-signing/artifact-approve">'+csrf+
                         f'<input type="hidden" name="request" value="{rid}">'
                         f'<input type="hidden" name="manifest_sha256" value="{stable.sha(row["manifest"])}">'
                         '<label><input type="checkbox" name="confirm" value="yes" required>검토한 요청과 대상 확인</label>'
                         f'<button type="submit">{label}</button></form>')
        parts.append('</article>')
    return ''.join(parts)+'</section>'

