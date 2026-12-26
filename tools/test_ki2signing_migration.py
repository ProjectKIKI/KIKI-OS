"""Migration and rollback rehearsals; all files are isolated test fixtures."""
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import ki2ci_stable as stable
from ki2ci_signing import SigningStore, signed_payload
from ki2sign_status import signing_status
from ki2signing_migration import LEGACY, prepare, rollback, readonly, fingerprint, tables


class Migration(unittest.TestCase):
    def setUp(self):
        from test_ki2ci_stable import StableTests
        self.fixture=StableTests('test_cumulative_scope_and_state')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root
        self.source=self.root/'legacy.sqlite3'
        self.workspace=self.root/'migration'
        self.channel=self.fixture.store.channel
        self.key=self.fixture.key
        self.legacy='legacy-approved'
        index=self.fixture.base.name
        payload=signed_payload('old-release','a'*40,index+'  '+stable.INDEX,'release')
        signature=self.fixture.sign(payload.encode())
        with closing(sqlite3.connect(self.source)) as db,db:
            db.executescript("""
            CREATE TABLE signing_keys(id TEXT PRIMARY KEY, der BLOB NOT NULL,label TEXT NOT NULL,active INTEGER NOT NULL,actor TEXT NOT NULL);
            CREATE TABLE signing_requests(id TEXT PRIMARY KEY,key_id TEXT NOT NULL,payload TEXT NOT NULL,actor TEXT NOT NULL,signature TEXT,verified_by TEXT,approved_by TEXT,FOREIGN KEY(key_id) REFERENCES signing_keys(id));
            CREATE TABLE signing_history(at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,action TEXT NOT NULL,subject TEXT NOT NULL,actor TEXT NOT NULL);
            """)
            db.execute('INSERT INTO signing_keys VALUES(?,?,?,?,?)',(self.key,self.channel.der,'fixture',1,'admin'))
            db.execute('INSERT INTO signing_requests VALUES(?,?,?,?,?,?,?)',(self.legacy,self.key,payload,'author',signature,'reviewer','admin'))
            db.execute('INSERT INTO signing_history(action,subject,actor) VALUES(?,?,?)',('approve',self.legacy,'admin'))
        self.original=self.source.read_bytes()

    def test_prepare_restore_and_old_record(self):
        report=prepare(self.source,self.workspace)
        self.assertEqual(report['legacy']['signing_requests']['count'],1)
        self.assertEqual(report['migrated']['stable_workflow']['count'],0)
        self.assertEqual(self.source.read_bytes(),self.original)
        staged=self.workspace/'release-signing.sqlite3'
        approved=signing_status(staged,self.legacy,self.fixture.base.name,self.channel.der)
        self.assertEqual(approved['state'],'legacy_approved')
        store=SigningStore(self.workspace,self.channel)
        self.assertEqual(json.loads(store.export(self.legacy))['schema'],'kiki-release-signing-request-v1')
        for action in ('publish','external-check','approve'):
            with self.assertRaises(ValueError):
                store.change(action,{'request':self.legacy,'confirm':'yes'},'admin')
        restored=Path(rollback(self.workspace)['restored'])
        self.assertTrue(staged.exists())
        with closing(readonly(restored)) as db:
            self.assertEqual(tables(db),set(LEGACY))
            self.assertEqual(fingerprint(db,LEGACY),report['legacy'])
        with self.assertRaises(ValueError):prepare(self.source,self.workspace)

    def test_v2_workflow_after_migration_and_divergent_rollback(self):
        report=prepare(self.source,self.workspace)
        store=SigningStore(self.workspace,self.channel)
        rid=store.change('request',self.fixture.request,'author')
        manifest=store.export(rid)
        fields=dict(self.fixture.fields,request=rid,signature=self.fixture.sign(manifest.encode()),changes_sha256=json.loads(manifest)['changes_sha256'])
        store.change('submit-signatures',fields,'admin')
        store.change('verify',fields,'admin')
        store.change('approve',fields,'admin')
        with closing(readonly(self.workspace/'release-signing.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM stable_workflow').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT approved_by FROM signing_requests WHERE id=?',(rid,)).fetchone()[0],'admin')
            self.assertIsNone(db.execute('SELECT published_by FROM stable_workflow WHERE request_id=?',(rid,)).fetchone()[0])
        with self.assertRaisesRegex(ValueError,'New or changed'):
            rollback(self.workspace)
        self.assertFalse((self.workspace/'rollback-v1.sqlite3').exists())
        self.assertEqual(self.source.read_bytes(),self.original)

    def test_schema_drift_blocks_rollback(self):
        prepare(self.source,self.workspace)
        with closing(sqlite3.connect(self.workspace/'release-signing.sqlite3')) as db,db:
            db.execute('CREATE INDEX unexpected_index ON signing_requests(actor)')
        with self.assertRaisesRegex(ValueError,'schema changed'):
            rollback(self.workspace)

    def test_tampered_backup_and_source_rejected(self):
        prepare(self.source,self.workspace)
        backup=self.workspace/'backup-v1.sqlite3'
        with closing(sqlite3.connect(backup)) as db,db:
            db.execute("UPDATE signing_history SET actor='tampered'")
        with self.assertRaisesRegex(ValueError,'checksum'):rollback(self.workspace)
        corrupt=self.root/'invalid.sqlite3';corrupt.write_bytes(b'bad')
        with self.assertRaises(sqlite3.DatabaseError):prepare(corrupt,self.root/'bad-migration')


if __name__=='__main__':
    unittest.main()
