"""Two runs at the same time never lose each other's spend or quota counts. Offline.

    python3 -m unittest discover -s tests -v
"""
import json
import multiprocessing
import os
import sys
import tempfile
import unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import ledger  # noqa: E402
from engine.providers import yt  # noqa: E402


def _charge_many(path, n):
    ledger.PATH = path
    ledger.start_run({}, None)
    for _ in range(n):
        ledger.charge("serper", 1, "test", "search")


def _quota_many(path, n):
    yt._LEDGER = path
    for _ in range(n):
        yt._ledger_add(units=3, tag="test")


class Ledger(unittest.TestCase):
    def run_parallel(self, target, path, n=40, procs=8):
        ps = [multiprocessing.Process(target=target, args=(path, n)) for _ in range(procs)]
        for p in ps:
            p.start()
        for p in ps:
            p.join()
        with open(path) as f:
            return json.load(f)

    def test_parallel_runs_keep_every_credit(self):
        d = self.run_parallel(_charge_many, os.path.join(tempfile.mkdtemp(), "state", "ledger.json"))
        self.assertEqual(d[str(date.today())]["serper"], 8 * 40)

    def test_parallel_runs_keep_every_quota_unit(self):
        d = self.run_parallel(_quota_many, os.path.join(tempfile.mkdtemp(), "state", "youtube_quota.json"))
        day = d[yt._pacific_day()]
        self.assertEqual((day["units"], day["run_units"]["test"]), (8 * 40 * 3, 8 * 40 * 3))


if __name__ == "__main__":
    unittest.main()
