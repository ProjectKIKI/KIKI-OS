import ki2audit_mail as m
import unittest

class Test(unittest.TestCase):
    def test_change(self):
        out=[]
        state={}
        for i,x in enumerate(["running","review","review","checking","review","ok","ok"]):
            state=m.update(state,x,i,out.append)
        self.assertEqual(len(out),2)
        self.assertIn("복구",out[-1])

    def test_timeout(self):
        state=m.update({},"pending",0,print)
        self.assertEqual(m.update(state,"running",3000,print)["sent"],"timeout")

    def test_unknown(self):
        state={}
        out=[]
        for i in range(3):
            self.assertFalse(out)
            state=m.update(state,"unknown",i,out.append)
        self.assertEqual(len(out),1)

    def test_retry(self):
        def fail(_):
            raise OSError()
        old={"sent":"ok"}
        with self.assertRaises(OSError):
            m.update(old,"failed",0,fail)
        self.assertEqual(old,{"sent":"ok"})
