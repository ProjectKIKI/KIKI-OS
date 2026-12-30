import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import ki2clock_view as view
import ki2clock_watch as watch
import ki2clock_collect as collect


class ClockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.report = Path(tmp.name)/"clock.json"
        self.sent = []
        self.clock = 100000
        self.state = {}
        self.data = dict(time=self.clock, delta=.002,
                         build=collect.parse(["3,0.000002,Normal", "yes"]),
                         keycloak=collect.parse(["2,-0.000008,Normal", "yes"]))

    def tick(self, delta=0, build=0, synced=True, send=None):
        self.clock += 30
        row = dict(keycloak=delta, build=build, synced=synced)
        self.state = watch.update(self.state, row, self.clock, send or self.sent.append)

    def status(self, **values):
        self.report.write_text(json.dumps(dict(self.data, **values)))
        return view.status(self.report, self.clock)

    def test_boundary(self):
        for diff, tone in [(0,"ok"),(-2.99,"ok"),(3,"warn"),(-7,"bad"),(12,"bad")]:
            self.assertEqual(self.status(delta=diff)["tone"], tone)
        self.assertIn("느림",self.status(delta=-8)["difference"])

    def test_stale_and_future(self):
        for t in (self.clock-96, self.clock+3):
            self.assertEqual(self.status(time=t)["build"], "확인 불가")

    def test_missing_and_corrupt(self):
        self.assertEqual(view.status(self.report)["tone"], "warn")
        for bad in ("[", "{}", "x"*5000, "null"):
            self.report.write_text(bad)
            self.assertEqual(view.status(self.report)["tone"], "warn")
        for bad in (float("nan"),float("inf"),"<script>",False,None):
            self.assertEqual(self.status(delta=bad)["tone"], "warn")

    def test_no_false_green(self):
        self.assertEqual(self.status(build={"sync":False})["tone"],"warn")
        self.assertEqual(self.status(keycloak=None)["tone"],"warn")
        self.assertFalse(collect.parse(["0,0,Not synchronised","no"])["sync"])
        self.assertFalse(collect.parse(["3,0,Normal","no"])["sync"])

    def test_https_only(self):
        fallback = self.status(keycloak=None, estimate=True)
        self.assertIn("미확인", fallback["keycloak"])
        self.assertEqual(fallback["tone"], "info")
        self.assertEqual(self.status(estimate=True,delta=4)["tone"], "warn")
        self.assertEqual(self.status(estimate=True,delta=None)["tone"], "warn")

    @patch.object(collect, "remote", side_effect=TimeoutError())
    @patch.object(collect, "local", return_value=dict(sync=True))
    def test_unreachable(self, *_):
        data = collect.collect()
        self.assertTrue(data["build"]["sync"])
        self.assertIsNone(data["keycloak"])
        self.assertIsNone(data["delta"])

    def test_spike(self):
        for n in (0,3.1,1,4,0,None,None,0):
            self.tick(n)
        self.assertFalse(self.sent)

    def test_transition_and_dedup(self):
        for n in (3,3,3.1,2.6,7,10,12,6.6,0,0,0):
            self.tick(n)
        self.assertEqual(len(self.sent),3)
        for s,label in zip(self.sent, ("주의","위험","복구")):
            self.assertIn(label,s.splitlines()[0])

    def test_immediate_risk(self):
        self.tick(-4, 4)
        self.assertEqual(self.state["notified"],"critical")
        self.assertEqual(len(self.sent),1)

    def test_common_drift(self):
        self.tick(5,5)
        self.tick(5,5)
        self.assertEqual(self.state["notified"],"warn")

    def test_outage(self):
        for _ in range(6):
            self.tick(None)
        self.assertEqual(len(self.sent),1)
        self.assertIn("조회 실패",self.sent[0])

    def test_observer(self):
        for _ in range(3):
            self.tick(0,synced=False)
        self.assertIn("감시 서버",self.sent[0])

    def test_retry(self):
        def fail(_):
            raise OSError()
        self.tick(12,send=fail)
        self.assertTrue(self.state["failed"])
        self.assertEqual(self.state["notified"],"ok")
        self.tick(12)
        self.assertEqual(len(self.sent),1)

    def test_gap(self):
        self.tick(4)
        self.clock+=300
        self.tick(4)
        self.assertFalse(self.sent)

    def test_panel(self):
        with patch.object(view,"status",return_value=self.status()):
            panel = view.panel()
        self.assertIn("동기화됨",panel)
        self.assertNotIn("ssh",panel)
        self.assertNotIn("10.0.",panel)


if __name__=="__main__":
    unittest.main()
