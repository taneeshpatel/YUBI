import concurrent.futures
import random
import tempfile
import unittest
from datetime import date
from pathlib import Path
from aegis.audit import verify
from aegis.gateway import Gateway,Rejected
from aegis.ledger import Ledger
from aegis.mandates import profiles
from aegis.market import sample_market


class Invariants(unittest.TestCase):
    def test_concurrent_fill_and_random_rejections(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"test.db"
            l = Ledger(path)
            m = list(profiles(3))[2]
            l.open(m)
            market = sample_market(end=date(2024,1,3))
            s,t = list(market.stream())[-2:]
            g = Gateway(l,market.instruments)
            rng = random.Random(27)
            for i in range(50):
                with self.assertRaises(Rejected):
                    g.authorize(m.account,s,"GILT",-rng.randint(1,100000),str(i))
            p = g.authorize(m.account,s,"EQ-TECH",5,"first")
            def execute(_):
                conn = Ledger(path)
                try:
                    return Gateway(conn,market.instruments).execute(m.account,p.id,t)
                finally:
                    conn.close()
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                result = list(pool.map(execute,range(8)))
            self.assertEqual(result.count("filled"),1)
            self.assertEqual(result.count("duplicate"),7)
            self.assertFalse(verify(l,market.instruments)["findings"])
            l.db.execute("UPDATE journal SET amount=1 WHERE book='fees'")
            self.assertTrue(verify(l,market.instruments)["findings"])
            l.close()
