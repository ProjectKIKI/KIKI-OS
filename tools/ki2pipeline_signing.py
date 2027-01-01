"""Reconcile successful candidate pipeline jobs with the signing database."""
from datetime import datetime, timezone
import re
import sqlite3
import time

import ki2artifact_signing as artifacts
import ki2ci_stable as stable

MODES = {'build', 'kernel', 'full', 'iso'}


def sbom(index, created):
    rows = stable.packages(index)
    identifiers = {name: f'SPDXRef-Package-{i}' for i, name in enumerate(sorted(rows))}
    packages, relationships = [], []
    for name in sorted(rows):
        row = rows[name]
        identifier = identifiers[name]
        packages.append(dict(name=name, SPDXID=identifier,
                             versionInfo=f"{row['version']}-{row['release']}",
                             downloadLocation='NOASSERTION', filesAnalyzed=False,
                             licenseConcluded='NOASSERTION', licenseDeclared='NOASSERTION',
                             copyrightText='NOASSERTION',
                             checksums=[dict(algorithm='SHA256', checksumValue=row['sha256'])]))
        relationships.append(dict(spdxElementId='SPDXRef-DOCUMENT', relationshipType='DESCRIBES',
                                  relatedSpdxElement=identifier))
        for dependency in sorted(set(row.get('runtime_dependencies', []))):
            stable.check(dependency in identifiers, 'SBOM 의존성이 인덱스에 없습니다.')
            relationships.append(dict(spdxElementId=identifier, relationshipType='DEPENDS_ON',
                                      relatedSpdxElement=identifiers[dependency]))
    date = datetime.fromisoformat(created).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return stable.canonical(dict(spdxVersion='SPDX-2.3', dataLicense='CC0-1.0',
        SPDXID='SPDXRef-DOCUMENT', name='KIKI KI2 package inventory',
        documentNamespace='https://repo.kikios.kr/sbom/signing/'+stable.sha(index),
        creationInfo=dict(created=date, creators=['Tool: KIKI-Web-Builder']),
        packages=packages, relationships=relationships))


def inputs_for(lib, job, key_id):
    result = job['result']
    snapshot = result['snapshot']
    stable.check(artifacts.NAME.fullmatch(snapshot), '스냅샷 식별자 오류')
    folder = lib.root/'snapshots'/snapshot
    raw_manifest = stable.read(folder/'manifest.json')
    stable.check(stable.sha(raw_manifest) == result['manifest_sha256'], '스냅샷 명세 변경')
    manifest = stable.parse(raw_manifest)
    index = stable.read(folder/'repo'/stable.INDEX)
    path = folder/'repo'/stable.META
    signed = stable.read(path)
    stable.check(stable.sha(index) == manifest['index_sha256'] and
                 stable.sha(signed) == manifest['metadata_sha256'] and
                 lib.repo.verify_metadata_file(path, folder/'candidate.pub'),
                 '후보 인덱스 또는 메타데이터 변경')
    metadata = stable.parse(signed)
    metadata['security']['signature'] = None
    metadata['security']['key_id'] = key_id[:16]
    targets = [('ki2-metadata', 'metadata.payload', stable.canonical(metadata), {stable.INDEX:index}),
               ('spdx-sbom', 'packages.spdx.json', sbom(index, manifest['created_at']), {stable.INDEX:index})]
    commit = job['values'].get('commit')
    if result.get('iso_job'):
        child = lib.job(result['iso_job'])
        iso = child['result']
        stable.check(child['status'] == 'succeeded' and child['values']['pipeline_id'] == job['id']
                     and iso['snapshot_manifest_sha256'] == result['manifest_sha256']
                     and iso['sha256'] == result['iso_sha256'] and artifacts.NAME.fullmatch(iso['file']),
                     '완료한 ISO 결과와 파이프라인이 일치하지 않습니다.')
        directory = lib.root/'jobs'/child['id']
        targets.append(('iso-checksums', 'SHA256SUMS',
                        f"{iso['sha256']}  {iso['file']}\n".encode(), {iso['file']:directory/iso['file']}))
        if not commit:
            commit = stable.parse(stable.read(directory/'iso-manifest.json')).get('build', {}).get('commit')
    stable.check(isinstance(commit,str) and re.fullmatch('[a-f0-9]{40}',commit),
                 '검증 가능한 소스 커밋이 필요합니다.')
    return dict(release='ci-'+job['id'], commit=commit, key_id=key_id,
                purpose='evaluation', targets=targets, actor='build-pipeline')


def standalone_iso_inputs(lib, job, key_id):
    result = job['result']
    snapshot = job['values']['snapshot']
    parent_id = re.fullmatch(r'ci-([a-f0-9]{32})', snapshot)
    stable.check(parent_id is not None, 'Standalone ISO requires a pinned Git snapshot')
    parent = lib.job(parent_id[1])
    digest = result['snapshot_manifest_sha256']
    stable.check(parent['kind'] == 'pipeline' and parent['status'] == 'succeeded'
                 and parent['result']['snapshot'] == snapshot
                 and parent['result']['manifest_sha256'] == digest,
                 'ISO and source snapshot provenance do not match')
    stable.check(stable.sha(stable.read(lib.root/'snapshots'/snapshot/'manifest.json')) == digest,
                 'Snapshot manifest changed')
    commit = parent['values'].get('commit')
    stable.check(isinstance(commit, str) and re.fullmatch(r'[a-f0-9]{40}', commit),
                 'Missing pinned source commit')
    filename, sha256 = result['file'], result['sha256']
    stable.check(artifacts.NAME.fullmatch(filename) and filename.endswith('.iso')
                 and re.fullmatch(r'[a-f0-9]{64}', sha256), 'Invalid ISO output')
    return dict(release='ci-'+job['id'], commit=commit, key_id=key_id, purpose='evaluation',
                actor='build-pipeline', targets=[('iso-checksums', 'SHA256SUMS',
                f"{sha256}  {filename}\n".encode(), {filename:lib.root/'jobs'/job['id']/filename})])


def reconcile(lib, job, store, key_id, *, now=None):
    if job['status'] != 'succeeded' or not job.get('result', {}).get('auto_signing'):
        return
    if job['kind'] == 'iso' and not job['values'].get('pipeline_id'):
        prepare = standalone_iso_inputs
    elif job['kind'] == 'pipeline' and job['values']['mode'] in MODES:
        prepare = inputs_for
    else:
        return
    now = time.time() if now is None else now
    state = job.get('signing_request', {})
    if state.get('status') == 'created' or state.get('retry_at', 0) > now:
        return
    attempts = state.get('attempts', 0)+1
    try:
        stable.check(job['result']['auto_signing'] == key_id, '작업의 고정 서명 키 불일치')
        arguments = prepare(lib, job, key_id)
        if state.get('requested_by'):
            arguments['actor'] = state['requested_by']
        request = store.create_artifact_request(**arguments)
    except (ValueError, OSError, KeyError, sqlite3.Error) as exc:
        lib.update(job, signing_request=dict(status='retry', attempts=attempts,
                   requested_by=state.get('requested_by'), retry_at=now+min(3600, 15*2**min(attempts-1,8)), error=str(exc)[:500]))
    else:
        lib.update(job, signing_request=dict(status='created', attempts=attempts, id=request))


def retry_iso(lib, job_id, expected_sha256, actor):
    """Schedule only reconciliation; never enqueue a new build."""
    config = getattr(lib, 'artifact_signing', None)
    stable.check(bool(config), 'Signing is not configured')
    job = lib.job(job_id)
    stable.check(job['kind'] == 'iso' and job['status'] == 'succeeded'
                 and not job['values'].get('pipeline_id')
                 and job['result']['sha256'] == expected_sha256,
                 'Only the selected completed standalone ISO can be retried')
    state = job.get('signing_request', {})
    if state.get('status') in {'created', 'queued'}:
        return
    standalone_iso_inputs(lib, job, config[1])
    result = dict(job['result'], auto_signing=config[1])
    lib.update(job, result=result, signing_request=dict(status='queued',
               attempts=state.get('attempts', 0), requested_by=actor))


def tick(lib):
    config = getattr(lib, 'artifact_signing', None)
    if config:
        for entry in lib.jobs():
            with lib.lock:
                reconcile(lib, lib.job(entry['id']), *config)

