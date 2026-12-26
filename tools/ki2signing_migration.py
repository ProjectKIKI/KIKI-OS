"""Prepare and validate a signing database migration using disposable copies only.

Never activates a database, changes an auth service, or alters the source.
"""
import argparse
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from ki2ci_signing import install_stable_workflow
from ki2ci_stable import SCHEMA

LEGACY = ('signing_keys', 'signing_requests', 'signing_history')
V2 = 'stable_workflow'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def readonly(path):
    connection = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    connection.execute('PRAGMA query_only=ON')
    return connection


def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def validate(db):
    require(db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'SQLite integrity check failed')
    require(not db.execute('PRAGMA foreign_key_check').fetchall(), 'SQLite foreign key check failed')


def encoded(value):
    if isinstance(value, bytes):
        return {'blob': base64.b64encode(value).decode('ascii')}
    return value


def fingerprint(db, names):
    result = {}
    for name in names:
        require(name in LEGACY + (V2,), 'Unknown table')
        columns = [r[1] for r in db.execute(f'PRAGMA table_info({name})')]
        rows = [[encoded(v) for v in row] for row in db.execute(f'SELECT * FROM {name} ORDER BY rowid')]
        payload = json.dumps([columns, rows], ensure_ascii=False, separators=(',', ':')).encode()
        result[name] = {'count': len(rows), 'sha256': hashlib.sha256(payload).hexdigest()}
    return result


def schema_fingerprint(db, names=None):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
    if names is not None:
        rows = [row for row in rows if row[2] in names]
    payload = json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(payload).hexdigest()


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def copy_database(source, destination):
    destination = Path(destination)
    require(not destination.exists(), 'Destination already exists')
    with closing(readonly(source)) as src, closing(sqlite3.connect(destination)) as dst:
        validate(src)
        src.backup(dst)
        validate(dst)
    destination.chmod(0o600)


def prepare(source, workspace):
    source, workspace = Path(source).resolve(), Path(workspace).resolve()
    require(source.is_file(), 'Source database missing')
    require(not workspace.exists(), 'Use a fresh dedicated migration directory')
    workspace.mkdir(mode=0o700, parents=True)
    backup, staged = workspace/'backup-v1.sqlite3', workspace/'release-signing.sqlite3'
    copy_database(source, backup)
    with closing(readonly(backup)) as db:
        require(tables(db)==set(LEGACY), 'Source is not the expected v1 schema')
        version=db.execute('PRAGMA user_version').fetchone()[0]
        require(version in (0,1), 'Unexpected source schema version')
        before=fingerprint(db,LEGACY)
        before_schema=schema_fingerprint(db)
        requests=[json.loads(r[0]) for r in db.execute('SELECT payload FROM signing_requests')]
        require(all(r.get('schema')=='kiki-release-signing-request-v1' for r in requests),
                'Unexpected request schema; refusing to classify as legacy')
    copy_database(backup, staged)
    with closing(sqlite3.connect(staged)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        install_stable_workflow(db)
        db.execute('PRAGMA user_version=2')
        validate(db)
        require(fingerprint(db,LEGACY)==before, 'Legacy records changed during migration')
        require(schema_fingerprint(db,LEGACY)==before_schema, 'Legacy schema changed during migration')
        require(db.execute('SELECT count(*) FROM stable_workflow').fetchone()[0]==0,
                'Legacy release state was unexpectedly synthesized')
    with closing(readonly(staged)) as db:
        migrated=fingerprint(db,LEGACY+(V2,))
        migrated_schema=schema_fingerprint(db)
    manifest=dict(schema='kiki-signing-migration-v1',source_version=version,target_version=2,
                  backup_sha256=file_sha(backup),legacy=before,migrated=migrated,
                  legacy_schema_sha256=before_schema,migrated_schema_sha256=migrated_schema)
    report=workspace/'migration.json'
    report.write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    report.chmod(0o600)
    return manifest


def rollback(workspace):
    workspace=Path(workspace).resolve()
    manifest=json.loads((workspace/'migration.json').read_text(encoding='utf-8'))
    require(manifest.get('schema')=='kiki-signing-migration-v1','Unknown migration record')
    backup, staged=workspace/'backup-v1.sqlite3',workspace/'release-signing.sqlite3'
    require(file_sha(backup)==manifest['backup_sha256'], 'Backup checksum mismatch')
    with closing(readonly(staged)) as db:
        validate(db)
        require(tables(db)==set(LEGACY+(V2,)), 'Unexpected staged schema')
        require(db.execute('PRAGMA user_version').fetchone()[0]==2, 'Unexpected staged version')
        require(schema_fingerprint(db)==manifest['migrated_schema_sha256'], 'Staged schema changed; preserve v2')
        require(fingerprint(db,LEGACY+(V2,))==manifest['migrated'],
                'New or changed signing records exist; preserve v2 and reconcile before rollback')
    # Restore to a separate file. The caller must stop writers before any eventual activation.
    restored=workspace/'rollback-v1.sqlite3'
    copy_database(backup,restored)
    with closing(readonly(restored)) as db:
        require(tables(db)==set(LEGACY), 'Rollback schema mismatch')
        require(db.execute('PRAGMA user_version').fetchone()[0]==manifest['source_version'], 'Rollback version mismatch')
        require(fingerprint(db,LEGACY)==manifest['legacy'], 'Rollback data mismatch')
        require(schema_fingerprint(db)==manifest['legacy_schema_sha256'], 'Rollback schema fingerprint mismatch')
    return {'restored':str(restored),'legacy':manifest['legacy'],'staged_preserved':True}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='action',required=True)
    migration=sub.add_parser('prepare')
    migration.add_argument('--source',type=Path,required=True)
    migration.add_argument('--workspace',type=Path,required=True)
    reverse=sub.add_parser('rollback')
    reverse.add_argument('--workspace',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(prepare(args.source,args.workspace) if args.action=='prepare' else rollback(args.workspace),indent=2))
