import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import ki2storage_report as host
import ki2storage_view as view
import ki2storage as storage


class Display(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.state=self.base/'web-deploy-fa68348/cleanup-state'
        self.ledger=self.base/'p01-1228/ledger'
        for p in (self.state,self.ledger):
            p.mkdir(parents=True,mode=0o700)
        env=patch.dict(os.environ,KIKI_SPACE_LEDGER=str(self.ledger))
        env.start()
        self.addCleanup(env.stop)
        self.now=time.time()-60
        self.job='c'*32
        self.manager=SimpleNamespace(state=self.state,root=self.base)
        self.plan=dict(enabled=True,protected=[],pins=[],active=[])
        self.path='release-store/jobs/'+self.job+'/test.iso'
        self.failed=dict(checked_at=self.now,pending={self.path:dict(since=self.now,record=dict(bytes=100))},
                         history=[],removed=[])
        self.scratch=dict(checked_at=self.now,pending={},blocked=[],removed=['d'*32])
        self.mock=patch.object(host,'timer',return_value=dict(active=True,enabled=True,ok=True,next_at=self.now+3600))
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def collect(self):
        host.publish(self.state/'report.json',self.scratch)
        host.publish(self.state/'failed-artifacts.json',self.failed)
        host.collect(self.base)
        return view.snapshot()

    @unittest.skipUnless(os.name=='posix','Linux host')
    def test_no_paths_or_repeated_events(self):
        self.collect()
        data=self.collect()
        self.assertEqual(len(data['history']),1)
        self.assertNotIn(self.path,json.dumps(data))
        self.assertIn(self.job,view.scheduled(data))
        self.assertIn('예고 종료',view.scheduled(data))
        self.assertIn('ISO 임시 폴더 정리 완료',view.history(self.manager,data,True))
        self.assertNotIn('d'*32,view.history(self.manager,data,False))
        self.assertIn('디스크 사용량',view.overview(storage,self.manager,self.plan,data,True))
        self.assertNotIn('실패 패키지',view.overview(storage,self.manager,self.plan,data,False))

    @unittest.skipUnless(os.name=='posix','Linux host')
    def test_stale_failed_disabled(self):
        self.plan['enabled']=False
        self.assertIn('정책으로 보류',view.overview(storage,self.manager,self.plan,self.collect(),True))
        self.failed['checked_at']-=2*86400
        self.assertIn('확인할 수 없습니다',view.scheduled(self.collect()))
        self.failed['intent']='x'
        self.assertIsNone(self.collect()['policies']['failed'])
        self.assertIn('확인 필요',view.overview(storage,self.manager,self.plan,self.collect(),True))

    def test_invalid_and_stale_report(self):
        for row in ({},{'created':self.now-1000,'version':1},{'created':self.now+100,'version':1}):
            host.publish(self.ledger/'storage-view.json',row)
            self.assertEqual(view.snapshot(),{})
            self.assertIn('role="alert"',view.scheduled(view.snapshot()))

    def test_package_event(self):
        item=host.artifact('repo/build/ki2ci/jobs/20261230-095055-1234/packages/x86_64/test.ki2',self.now,{'bytes':500})
        self.assertEqual(item['kind'],'package')
        self.assertIn('0 B',view.size(0))
        with self.assertRaises(ValueError):
            host.artifact('bad',self.now,{'bytes':5})

    def test_history_escaped(self):
        host.publish(self.state/'history.json',[dict(at=self.now,action='완료 isolate',job='abc',actor='<x>')])
        html=view.history(self.manager,{},True)
        self.assertIn('&lt;x&gt;',html)
        self.assertIn('완료 격리',html)
        self.assertNotIn('<x>',html)
        self.assertIn('role="alert"',html)
