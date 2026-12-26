from types import SimpleNamespace
import unittest

import ki2ci_stable as stable
import ki2pipeline_signing as signing
import test_ki2ci_stable


class PipelineSigningTests(unittest.TestCase):
    def setUp(self):
        fixture = test_ki2ci_stable.StableTests('test_cumulative_scope_and_state')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        root = fixture.root
        folder = root/'snapshots'/'candidate'
        (folder/'repo').mkdir(parents=True)
        index = (fixture.new/'repo'/stable.INDEX).read_bytes()
        signed = stable.parse((fixture.new/'repo'/stable.META).read_bytes())
        signed.update(channel='candidate',base_url='')
        signed['security']['signature'] = None
        signed['security']['signature'] = fixture.sign(stable.canonical(signed))
        metadata = stable.canonical(signed)
        (folder/'repo'/stable.INDEX).write_bytes(index)
        (folder/'repo'/stable.META).write_bytes(metadata)
        record = stable.canonical(dict(created_at='2026-01-01T00:00:00+00:00',
                                     index_sha256=stable.sha(index), metadata_sha256=stable.sha(metadata)))
        (folder/'manifest.json').write_bytes(record)
        iso_dir = root/'jobs'/'child'
        iso_dir.mkdir(parents=True)
        self.iso = iso_dir/'test.iso'
        self.iso.write_bytes(b'ISO fixture')
        digest = stable.sha(self.iso.read_bytes())
        child = dict(id='child',status='succeeded',values=dict(pipeline_id='parent'),
                     result=dict(sha256=digest,file=self.iso.name,snapshot_manifest_sha256=stable.sha(record)))
        self.job = dict(id='parent',kind='pipeline',status='succeeded',
                        values=dict(mode='full',commit='a'*40),
                        result=dict(snapshot='candidate',manifest_sha256=stable.sha(record),
                                    iso_job='child',iso_sha256=digest,auto_signing=fixture.key))
        def verify(path, _):
            value = stable.parse(path.read_bytes())
            signature = value['security']['signature']
            value['security']['signature'] = None
            stable.verify(fixture.store.channel.der,stable.canonical(value),signature)
            return True
        self.lib = SimpleNamespace(root=root, repo=SimpleNamespace(verify_metadata_file=verify),
                                   job=lambda _:child, update=lambda job,**kw:job.update(kw))

    def run_job(self, at):
        signing.reconcile(self.lib,self.job,self.fixture.store,self.fixture.key,now=at)

    def test_retry_after_missing_file_and_deduplicate(self):
        data = self.iso.read_bytes()
        self.iso.unlink()
        self.run_job(100)
        self.assertEqual('succeeded',self.job['status'])
        self.assertEqual('retry',self.job['signing_request']['status'])
        self.iso.write_bytes(data)
        self.run_job(101)
        self.assertEqual(1,self.job['signing_request']['attempts'])
        self.run_job(115)
        rid = self.job['signing_request']['id']
        _, targets = self.fixture.store.artifact_request(rid)
        self.assertEqual({'metadata.payload','packages.spdx.json','SHA256SUMS'},set(targets))
        del self.job['signing_request']  # Simulate SQLite commit before job status is persisted.
        self.run_job(120)
        self.assertEqual(rid,self.job['signing_request']['id'])

    def test_no_requests_for_failed_jobs(self):
        self.job['status']='failed'
        self.run_job(100)
        self.assertNotIn('signing_request',self.job)

    def test_tampered_iso_and_pinned_key(self):
        self.iso.write_bytes(b'tampered')
        self.run_job(100)
        self.assertEqual('retry',self.job['signing_request']['status'])
        self.assertIn('ISO',self.job['signing_request']['error'])
        signing.reconcile(self.lib,self.job,self.fixture.store,'b'*64,now=116)
        self.assertIn('키',self.job['signing_request']['error'])

    def test_package_only(self):
        self.job['values']['mode']='build'
        del self.job['result']['iso_job']
        self.run_job(100)
        _, targets = self.fixture.store.artifact_request(self.job['signing_request']['id'])
        self.assertEqual({'metadata.payload','packages.spdx.json'},set(targets))

