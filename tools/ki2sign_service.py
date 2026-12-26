"""Authenticated transport to a separately operated signing service."""
import ssl
import urllib.parse
import urllib.request
from pathlib import Path

import ki2artifact_signing as artifacts
import ki2ci_stable as stable


def dispatch(store, rid, expected, actor, configuration):
    manifest, _ = artifacts.read_request(store,rid)
    stable.check(stable.sha(manifest) == expected,'검토한 요청서 SHA-256 불일치')
    url = urllib.parse.urlsplit(configuration['url'])
    stable.check(url.scheme == 'https' and url.hostname and not url.username
                 and not url.password and not url.fragment,'HTTPS 서명 서비스 URL 필요')
    context = ssl.create_default_context(cafile=configuration['ca'])
    context.load_cert_chain(configuration['certificate'],configuration['key'])
    opener = urllib.request.build_opener(stable.NoRedirect(),
                                         urllib.request.HTTPSHandler(context=context))
    body = artifacts.bundle(store,rid)
    request = urllib.request.Request(url.geturl(),data=body,method='POST',
                                    headers={'Content-Type':'application/json',
                                             'Idempotency-Key':rid,
                                             'X-KIKI-Manifest-SHA256':expected})
    try:
        with opener.open(request,timeout=10) as response:
            stable.check(response.status == 200,'서명 서비스 응답 오류')
            result = stable.bounded(response)
    except OSError as exc:
        raise ValueError('서명 서비스 연결 또는 응답 실패. 같은 요청을 다시 시도할 수 있습니다.') from exc
    artifacts.submit(store,rid,result,actor,source='service')


def configuration(path):
    value = stable.parse(stable.read(Path(path)))
    stable.check(set(value) == {'url','ca','certificate','key'} and
                 all(isinstance(v,str) and v for v in value.values()),'서명 서비스 구성 오류')
    return value

