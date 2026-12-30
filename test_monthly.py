import unittest, tempfile
import numpy as np
import pandas as pd
from pathlib import Path
from monthly_analysis import night_pairs,mean_ci,fixed_effect_model,ephemerides
from publish_monthly import build,FILES
class TestMonthly(unittest.TestCase):
    def test_pair_equal_night_weight(self):
        f=pd.DataFrame({"night":["n1"]*6+["n2"]*9,"moon_up":[True]*3+[False]*3+[True]*6+[False]*3,"watts":[4]*3+[2]*3+[11]*6+[10]*3})
        self.assertAlmostEqual(mean_ci(night_pairs(f))["estimate"],1.5)
    def test_empty_pair(self):
        self.assertEqual(len(night_pairs(pd.DataFrame())),0)
    def test_night_offsets(self):
        rows=[]
        for n in range(12):
            for i in range(12):
                up=int(i>=6)
                rows.append((n,up,n*4+up*.2+i*.1,i))
        f=pd.DataFrame(rows,columns=["night","up","watts","hour"])
        got=fixed_effect_model(f,"up",["hour"])
        self.assertAlmostEqual(got["estimate"],.2)
    def test_midday_sun(self):
        times=pd.Series(pd.to_datetime(["2026-12-20T02:00:00Z","2026-12-20T14:00:00Z"],utc=True))
        r=ephemerides(times)
        self.assertGreater(r[0,1],60);self.assertLess(r[1,1],-18)
        self.assertTrue(np.all((r[:,4]>=0)&(r[:,4]<=1)))
    def test_bundle_allowlist(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            for n in FILES:(p/n).write_bytes(b"example")
            (p/"private.csv").write_text("secret")
            self.assertNotIn("private.csv",build(p))
            self.assertNotIn("secret",build(p))
if __name__=="__main__":unittest.main()
