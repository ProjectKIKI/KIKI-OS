"""KIKI Signing Agent. Local files and OpenSSL only. No network or browser session."""
import argparse
import base64
import getpass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ki2ci_stable as stable
from ki2ci_stable import check, sha


def executable():
    # Avoid searching the download directory for executables on Windows.
    if os.name == 'nt':
        path = Path(r'C:\Program Files\Git\usr\bin\openssl.exe')
        check(path.is_file(), 'Git for Windows OpenSSL이 필요합니다.')
        return str(path)
    path = shutil.which('openssl', path='/usr/bin:/bin:/usr/local/bin')
    check(path, 'OpenSSL 실행 파일을 찾지 못했습니다.')
    return path


def inspect_bundle(path, der=stable.OFFICIAL_DER):
    with path.open('rb') as stream:
        blob = stream.read(112 * 1024**2 + 1)
    check(len(blob) <= 112 * 1024**2, '묶음 용량 초과')
    bundle = stable.parse(blob)
    files = bundle.get('files')
    check(bundle.get('schema') == 'kiki-signing-bundle-v1' and isinstance(files, dict)
          and set(files) == {'manifest', 'metadata', 'index', 'baseline', 'signed_metadata'},
          '지원하지 않는 요청 묶음입니다.')
    def decode(key):
        raw = base64.b64decode(files[key], validate=True)
        check(0 < len(raw) <= stable.LIMIT, '파일 크기 오류')
        return raw
    manifest, metadata = decode('manifest'), decode('metadata')
    base = stable.snapshot(decode('baseline'), decode('signed_metadata'), der, True, executable=executable())
    candidate = stable.snapshot(decode('index'), metadata, der, False)
    v = stable.parse(manifest)
    check(set(v) == {'schema', 'release', 'commit', 'artifacts', 'purpose', 'request_id',
                     'key_sha256', 'candidate', 'baseline', 'changes', 'changes_sha256'}
          and v['schema'] == stable.SCHEMA and v['purpose'] == 'release'
          and v['key_sha256'] == sha(der) and v['baseline'] == base.identity
          and re.fullmatch('[a-f0-9]{32}', v['request_id']) and re.fullmatch('[a-f0-9]{40}', v['commit'])
          and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,63}', v['release'])
          and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,95}', v['candidate']), '요청 형식, 키 또는 기준선 불일치')
    artifacts = v['artifacts']
    check(isinstance(artifacts, dict) and 2 <= len(artifacts) <= 128
          and artifacts.get(stable.INDEX) == sha(candidate.raw)
          and artifacts.get('metadata.payload') == sha(metadata), '후보 해시 불일치')
    packages = {row['file']: row['sha256'] for row in candidate.rows.values()}
    for name, digest in artifacts.items():
        check(re.fullmatch('[A-Za-z0-9][A-Za-z0-9._+-]{0,127}', name)
              and re.fullmatch('[0-9a-f]{64}', digest)
              and (not name.endswith('.ki2') or packages.get(name) == digest), '파일 명세 오류')
    diff = stable.changes(base.rows, candidate.rows)
    check(diff and stable.canonical(diff) == stable.canonical(v['changes'])
          and sha(stable.canonical(diff)) == v['changes_sha256'], '운영 대비 변경 명세 불일치')
    return v, manifest, metadata


def review(v, manifest):
    print('KIKI Signing Agent  |  KI2 정식 서명  | ', stable.URL, stable.ARCH)
    print('요청 ID', v['request_id'], '\n요청서 SHA-256', sha(manifest))
    print('릴리즈', v['release'], ' 후보', v['candidate'], '\nGit', v['commit'])
    print('공식 키 SHA-256', v['key_sha256'])
    print('묶음에 포함된 서명된 운영 기준', v['baseline']['index_sha256'])
    print('운영 메타데이터', v['baseline']['metadata_sha256'])
    print('누적 변경', len(v['changes']), '개')
    for item in v['changes']:
        print(ascii(item['name']), ascii(item['changed_fields']))
        for field, label in [('before', '기존'), ('after', '후보')]:
            print(' ', label, ascii(item[field]) if item[field] else '없음')
    print('인덱스와 metadata.payload를 대조했습니다. 기타 산출물은 별도로 확인하세요.')
    for name, digest in v['artifacts'].items():
        print(name, digest)
    print('웹의 요청 ID와 요청서 해시, 키 지문 및 변경 내용을 대조하세요.')


def run_ssl(args, password):
    result = subprocess.run([executable(), *args], input=password + b'\n', capture_output=True, timeout=30)
    check(result.returncode == 0, '암호 또는 OpenSSL 처리 오류')
    return result.stdout


def sign_bundle(path, key, confirm=input, prompt=getpass.getpass, der=stable.OFFICIAL_DER):
    v, manifest, metadata = inspect_bundle(path, der)
    rid = v['request_id']
    review(v, manifest)
    check(confirm('서명하려면 요청 ID 마지막 8자 입력 (Enter 취소) > ').strip() == rid[-8:], '서명을 취소했습니다.')
    with key.open('rb') as stream:
        check(stream.readline(100).strip() == b'-----BEGIN ENCRYPTED PRIVATE KEY-----',
              '암호화된 PKCS#8 개인 키가 필요합니다.')
    password = prompt('담당자 PC의 개인 키 암호 > ').encode('utf-8')
    check(password and not any(c in password for c in (b'\r', b'\n', b'\0')), '키 암호 오류')
    public = run_ssl(['pkey', '-in', str(key), '-passin', 'stdin', '-pubout', '-outform', 'DER'], password)
    check(public == der, '담당자 개인 키와 공식 공개 키 지문이 다릅니다.')
    result = dict(schema='kiki-signing-result-v1', request=rid, manifest_sha256=sha(manifest))
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)/'payload'
        for field, blob in [('signature', manifest), ('metadata_signature', metadata)]:
            source.write_bytes(blob)
            sig = run_ssl(['pkeyutl', '-sign', '-inkey', str(key), '-passin', 'stdin',
                           '-rawin', '-in', str(source)], password)
            result[field] = base64.b64encode(sig).decode()
            stable.verify(der, blob, result[field], executable=executable())
    output = path.with_name(rid + '.result.json')
    with output.open('xb') as stream:
        stream.write(stable.canonical(result))
    return output



def artifact_agent(path, der, expected, key=None, confirm=input, prompt=getpass.getpass):
    import ki2artifact_signing as artifacts
    with path.open('rb') as stream:
        value, manifest, files = artifacts.inspect_bundle(stream.read(24*stable.LIMIT+1),der,expected)
    rid = value['request_id']
    print('요청',rid,'릴리즈',ascii(value['release']),'커밋',ascii(value['commit']))
    print('요청서 SHA-256',expected,'키 SHA-256',sha(der))
    for item in value['targets']:
        print(item['kind'],item['name'],item['size'],item['sha256'])
        for name, descriptor in item['inputs'].items():
            print(' ',ascii(name),descriptor['size'],ascii(descriptor['sha256']))
    if key is None:
        return None
    check(confirm('서명하려면 요청 ID 마지막 8자 입력 > ').strip() == rid[-8:], '서명 취소')
    with key.open('rb') as stream:
        check(stream.readline(100).strip() == b'-----BEGIN ENCRYPTED PRIVATE KEY-----',
              '암호화된 PKCS#8 개인 키가 필요합니다.')
    password = prompt('담당자 PC의 개인 키 암호 > ').encode('utf-8')
    check(password and not any(c in password for c in (b'\r',b'\n',b'\0')), '키 암호 오류')
    public = run_ssl(['pkey','-in',str(key),'-passin','stdin','-pubout','-outform','DER'],password)
    check(public == der,'요청과 개인 키 불일치')
    def sign(source, blob):
        source.write_bytes(blob)
        sig = base64.b64encode(run_ssl(['pkeyutl','-sign','-inkey',str(key),'-passin','stdin',
                                       '-rawin','-in',str(source)],password)).decode('ascii')
        stable.verify(der,blob,sig,executable=executable())
        return sig
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)/'payload'
        result = dict(schema='kiki-artifact-signing-result-v1',request=rid,manifest_sha256=expected,
                      signature=sign(source,manifest),
                      targets={name:sign(source,blob) for name,blob in files.items()})
    output = path.with_name(rid+'.artifact-result.json')
    with output.open('xb') as stream:
        stream.write(stable.canonical(result))
    return output


def main():
    parser = argparse.ArgumentParser(description='KIKI Signing Agent · 오프라인 서명')
    parser.add_argument('bundle', type=Path, help='웹에서 받은 요청별 agent.json')
    parser.add_argument('--key', type=Path, default=Path('D:/KIKI-OS-Signing/kiki-os-release-ed25519.pem'),
                        help='담당자 PC의 암호화된 키 경로')
    parser.add_argument('--review', action='store_true', help='키 접근 없이 내용만 검토')
    parser.add_argument('--artifact-manifest-sha256', help='웹 화면에서 확인한 통합 요청서 SHA-256')
    parser.add_argument('--artifact-public-key', type=Path, help='신뢰한 공개 키 PEM')
    args = parser.parse_args()
    warnings.simplefilter('error', getpass.GetPassWarning)
    if args.artifact_manifest_sha256:
        der = stable.OFFICIAL_DER
        if args.artifact_public_key:
            der = subprocess.check_output([executable(), 'pkey', '-pubin', '-in',
                                           str(args.artifact_public_key), '-outform', 'DER'], timeout=10)
        if not args.review:
            check(sys.stdin.isatty() and sys.stdout.isatty(), '대화형 터미널에서 실행하세요.')
        output = artifact_agent(args.bundle, der,args.artifact_manifest_sha256,
                                None if args.review else args.key)
        if output:
            print('웹에서 이 결과 파일의 JSON을 제출하세요.',output)
        return
    if args.review:
        review(*inspect_bundle(args.bundle)[:2])
    else:
        check(sys.stdin.isatty() and sys.stdout.isatty(), '대화형 터미널에서 실행하세요.')
        print('웹에서 이 결과 파일만 선택하세요.', sign_bundle(args.bundle, args.key))


if __name__ == '__main__':
    try:
        main()
    except FileExistsError:
        sys.exit('결과 파일이 이미 있습니다. 기존 파일을 확인하세요.')
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt, OSError, subprocess.SubprocessError, ValueError,
            KeyError, TypeError, RecursionError):
        sys.exit('서명을 중단했습니다. 요청 묶음, 확인 입력, 키 지문 및 암호를 확인하세요.')
