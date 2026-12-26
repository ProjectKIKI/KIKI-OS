"""Read the pinned KI2 channel and gate an explicitly configured local publication tree."""
import base64
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.request
import uuid

URL = 'https://repo.kikios.kr/ki2/v1.3/stable/'
CHANNEL = 'v13-lts-stable'
ARCH = 'x86_64'
INDEX = 'index.x86_64.json'
META = 'metadata.x86_64.json'
SCHEMA = 'kiki-release-signing-request-v2'
# Same DER fingerprint as ki2netinstall.OFFICIAL_KEY_SHA256. Never trust a key from the channel.
OFFICIAL_DER = base64.b64decode('MCowBQYDK2VwAyEA+3emk2l2ccYPYkRE9ghlwEUU3D8kgMxrZKynEBlBruU=')
LIMIT = 16 * 1024 * 1024


class Stale(ValueError):
    """A different authenticated baseline invalidates this request permanently."""


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode('utf-8')


def check(condition, message):
    if not condition:
        raise ValueError(message)


def parse(raw):
    def unique(pairs):
        result = dict(pairs)
        check(len(result) == len(pairs), 'JSON 중복 필드가 있습니다.')
        return result
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
        check(isinstance(value, dict), 'JSON 객체가 필요합니다.')
        return value
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError('저장소 JSON 형식 오류') from exc


def verify(der, payload, signature, *, executable='openssl'):
    try:
        sig = base64.b64decode(signature, validate=True)
        check(len(sig) == 64, 'Ed25519 서명 길이 오류')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name, blob in [('key', der), ('payload', payload), ('sig', sig)]:
                (folder/name).write_bytes(blob)
            subprocess.run([executable, 'pkeyutl', '-verify', '-pubin', '-keyform', 'DER',
                            '-rawin', '-inkey', str(folder/'key'), '-in', str(folder/'payload'),
                            '-sigfile', str(folder/'sig')], check=True, capture_output=True, timeout=10)
    except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
        raise ValueError('Ed25519 서명 검증 실패') from exc


def bounded(stream):
    body = stream.read(LIMIT + 1)
    check(0 < len(body) <= LIMIT, '빈 파일 또는 16 MiB 초과')
    return body


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(name):
    # Names are constants. Do not follow links from a catalog or a web form.
    request = urllib.request.Request(URL + 'repo/' + name, headers={'Cache-Control': 'no-cache'})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=6) as response:
        check(response.status == 200, '운영 채널 응답 오류')
        return bounded(response)


def read(path):
    try:
        check(path.is_file() and not path.is_symlink(), '필요한 일반 파일이 없습니다.')
        with path.open('rb') as stream:
            return bounded(stream)
    except OSError as exc:
        raise ValueError('저장소 파일을 읽을 수 없습니다.') from exc


def packages(raw):
    value = parse(raw)
    rows = value.get('packages')
    check(value.get('schema') == 'ki2-repository-v1' and value.get('arch') == ARCH
          and isinstance(rows, list) and rows, 'x86_64 KI2 인덱스가 필요합니다.')
    result, files = {}, set()
    for item in rows:
        check(isinstance(item, dict) and item.get('arch') == ARCH and
              all(isinstance(item.get(k), str) and item[k] for k in
                  ('name', 'version', 'release', 'file', 'sha256')) and
              re.fullmatch(r'[a-f0-9]{64}', item['sha256']) and
              re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,240}\.ki2', item['file']) and
              type(item.get('size')) is int and item['size'] > 0,
              '패키지 버전, 파일명, 크기 또는 SHA-256 오류')
        check(item['name'] not in result and item['file'] not in files, '중복 패키지 또는 파일명')
        result[item['name']] = item
        files.add(item['file'])
    return result


@dataclass
class Snapshot:
    raw: bytes
    payload: bytes
    rows: dict
    metadata_hash: str = ''
    signed_metadata: bytes = b''

    @property
    def identity(self):
        return dict(channel=CHANNEL, arch=ARCH, index_sha256=sha(self.raw),
                    metadata_sha256=self.metadata_hash, count=len(self.rows))


def snapshot(raw, metadata, der, signed, *, executable='openssl', channel=CHANNEL, base_url=URL):
    rows = packages(raw)
    doc = parse(metadata)
    security = doc.get('security')
    check(doc.get('schema') == 'ki2-repository-metadata-v1' and doc.get('channel') == channel
          and doc.get('arch') == ARCH and doc.get('base_url') == base_url and isinstance(security, dict)
          and security.get('signed') is True and security.get('algorithm') == 'ed25519'
          and security.get('key_id') == sha(der)[:16], '채널, 아키텍처 또는 공식 키 불일치')
    signature = security.get('signature')
    security['signature'] = None
    payload = canonical(doc)
    if signed:
        verify(der, payload, signature, executable=executable)
    else:
        check(signature is None and metadata == payload, '정규화된 미서명 metadata.payload가 필요합니다.')
    idx = doc.get('index')
    check(isinstance(idx, dict) and idx.get('path') == 'repo/'+INDEX and
          idx.get('sha256') == sha(raw) and idx.get('size') == len(raw) and
          idx.get('package_count') == len(rows), '메타데이터의 인덱스 해시·크기·개수 불일치')
    info = doc.get('packages')
    check(isinstance(info, dict) and info.get('path') == 'packages/' and
          info.get('count') == len(rows) and isinstance(info.get('latest'), list) and
          len(info['latest']) == len(rows), '메타데이터 패키지 목록 오류')
    seen = set()
    for item in info['latest']:
        check(isinstance(item, dict) and isinstance(item.get('name'), str)
              and item['name'] in rows and item['name'] not in seen and
              all(item.get(k) == rows[item['name']][k] for k in
                  ('arch', 'version', 'release', 'file', 'size', 'sha256')),
              '메타데이터와 패키지 목록 불일치')
        seen.add(item['name'])
    return Snapshot(raw, payload, rows, sha(metadata) if signed else '', metadata if signed else b'')


def live(get=fetch, der=OFFICIAL_DER):
    try:
        first = get('channels.json')
        channels = parse(first).get('channels')
        entry = channels.get(CHANNEL) if isinstance(channels, dict) else None
        check(isinstance(entry, dict) and entry.get('arch') == ARCH and entry.get('base_url') == URL
              and entry.get('index') == 'repo/'+INDEX and entry.get('metadata') == 'repo/'+META,
              '공식 채널 경로 불일치')
        meta, raw = get(META), get(INDEX)
        check(sha(raw) == entry.get('index_sha256') and sha(meta) == entry.get('metadata_sha256'),
              '채널 인덱스 또는 메타데이터 SHA-256 불일치')
        result = snapshot(raw, meta, der, True)
        check(first == get('channels.json'), '운영 조회 중 채널이 변경됐습니다. 다시 확인하세요.')
        return result
    except (OSError, http.client.HTTPException) as exc:
        raise ValueError('운영 조회 실패 · 기존 조회값으로 승인하거나 공개할 수 없습니다.') from exc


def changes(before, after):
    def fields(row):
        if row:
            return {k: row[k] for k in ('version', 'release', 'file', 'size', 'sha256')}
    return [dict(name=name, before=fields(before.get(name)), after=fields(after.get(name)),
                 changed_fields=sorted(k for k in before.get(name, {}).keys() | after.get(name, {}).keys()
                                       if k not in before.get(name, {}) or k not in after.get(name, {})
                                       or before[name][k] != after[name][k]))
            for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)]


class Channel:
    def __init__(self, candidates, publication=None, *, get=fetch, der=OFFICIAL_DER):
        self.candidates = Path(candidates)
        self.publication = Path(publication) if publication else None
        self.get, self.der = get, der

    def current(self):
        return live(self.get, self.der)

    def candidate(self, name):
        check(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}', name), '후보 폴더 이름 오류')
        folder = self.candidates / name
        check(not folder.is_symlink(), '후보 링크는 허용되지 않습니다.')
        return snapshot(read(folder/INDEX), read(folder/'metadata.payload'), self.der, False)

    def bind(self, value, rid, key, name):
        check(key == sha(self.der), '정식 KI2 요청은 공식 키가 필요합니다.')
        candidate = self.candidate(name)
        for file, blob in [(INDEX, candidate.raw), ('metadata.payload', candidate.payload)]:
            check(value['artifacts'].get(file) == sha(blob), file+' SHA-256 불일치')
        for file, digest in value['artifacts'].items():
            if file.endswith('.ki2'):
                check(any(p['file'] == file and p['sha256'] == digest for p in candidate.rows.values()),
                      '요청 패키지와 후보 불일치')
        base = self.current()
        diff = changes(base.rows, candidate.rows)
        check(diff, '운영 대비 변경된 패키지가 없습니다.')
        value.update(schema=SCHEMA, request_id=rid, key_sha256=key, candidate=name,
                     baseline=base.identity, changes=diff, changes_sha256=sha(canonical(diff)))
        return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n'

    def checked_pair(self, value):
        candidate = self.candidate(value['candidate'])
        if (sha(candidate.raw) != value['artifacts'][INDEX] or
                sha(candidate.payload) != value['artifacts']['metadata.payload']):
            raise Stale('후보 파일이 변경됐습니다. 새 요청이 필요합니다.')
        base = self.current()
        if base.identity != value['baseline'] or changes(base.rows, candidate.rows) != value['changes']:
            raise Stale('운영 기준선이 변경됐습니다. 누적 변경을 다시 검토하고 재서명하세요.')
        return base, candidate

    def recheck(self, value):
        return self.checked_pair(value)[1]

    def publish(self, value, signature):
        """Only a configured, local, versioned tree. The serving host owns the lock."""
        check(self.publication and os.name == 'posix', '공개 경로 미설정 · 공개를 실행하지 않았습니다.')
        import fcntl
        root = self.publication
        stable = root/'stable'
        target = root/'versions'/value['artifacts'][INDEX]
        try:
            with (root/'.ki2-publish.lock').open('a+b') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                check(stable.is_symlink() and all(folder.is_dir() and not folder.is_symlink()
                      for folder in (root/'versions', target, target/'repo', target/'packages',
                                     target/'packages'/ARCH)),
                      '버전별 공개 준비 폴더와 stable 링크가 필요합니다.')
                prepared = live(lambda name: read(target/'repo'/name), self.der)
                check(sha(prepared.raw) == value['artifacts'][INDEX] and
                      sha(prepared.payload) == value['artifacts']['metadata.payload'] and
                      parse(read(target/'repo'/META))['security']['signature'] == signature,
                      '준비된 저장소가 승인된 후보와 다릅니다.')
                for row in prepared.rows.values():
                    file = target/'packages'/ARCH/row['file']
                    check(file.is_file() and not file.is_symlink() and file.stat().st_size == row['size'],
                          '패키지 파일 크기 불일치')
                    digest = hashlib.sha256()
                    with file.open('rb') as src:
                        for block in iter(lambda: src.read(1024*1024), b''):
                            digest.update(block)
                    check(digest.hexdigest() == row['sha256'], '패키지 SHA-256 불일치')
                self.recheck(value)
                local = live(lambda name: read(stable/'repo'/name), self.der)
                if local.identity != value['baseline']:
                    raise Stale('공개 서버의 기준선이 변경됐습니다.')
                check(live(lambda name: read(target/'repo'/name), self.der).identity == prepared.identity,
                      '공개 준비본이 변경됐습니다.')
                temp = root/('.stable-'+uuid.uuid4().hex)
                temp.symlink_to(Path('versions')/target.name)
                try:
                    os.replace(temp, stable)
                finally:
                    temp.unlink(missing_ok=True)
                return prepared.metadata_hash
        except OSError as exc:
            raise ValueError('공개 경로, 파일 또는 배포 잠금을 확인하세요.') from exc
