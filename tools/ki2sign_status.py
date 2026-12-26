import json, re, sqlite3
from contextlib import closing
from pathlib import Path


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
