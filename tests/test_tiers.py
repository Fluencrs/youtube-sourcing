"""Size tiers and view floors (Trusted). Offline, made-up numbers.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import filters, settings, tiers  # noqa: E402

with open(os.path.join(ROOT, "motions", "trusted.yml")) as f:
    TABLE = yaml.safe_load(f)["common"]["tier_table"]
CFG = {"tier_table": TABLE}


class Tiers(unittest.TestCase):
    def test_the_agreed_table(self):
        self.assertEqual([(n, r["min_followers"], r["floor"]) for n, r in tiers.table(CFG)],
                         [("nano", 500, 1000), ("micro", 10000, 3000), ("mid", 100000, 20000), ("macro", 250000, 50000), ("mega", 1000000, 200000)])

    def test_followers_decide_the_tier(self):
        self.assertEqual([tiers.by_followers(CFG, f) for f in (499, 500, 9999, 10000, 99999, 100000, 250000, 1000000, None)],
                         [None, "nano", "nano", "micro", "micro", "mid", "macro", "mega", None])

    def test_micro_followers_under_the_micro_floor_are_priced_as_nano(self):
        t = tiers.assign(CFG, 45000, 2100)
        self.assertEqual((t["followers"], t["priced"]), ("micro", "nano"))
        self.assertIn("price as nano", t["note"])

    def test_views_never_lift_the_price_above_the_follower_tier(self):
        self.assertEqual(tiers.assign(CFG, 8000, 90000)["priced"], "nano")
        self.assertIsNone(tiers.assign(CFG, 8000, 90000)["note"])

    def test_mid_with_micro_views_is_priced_as_micro(self):
        t = tiers.assign(CFG, 150000, 8000)
        self.assertEqual((t["followers"], t["priced"]), ("mid", "micro"))

    def test_views_not_verified_keep_the_follower_tier(self):
        t = tiers.assign(CFG, 45000, None)
        self.assertEqual((t["priced"], t["views"]), ("micro", None))

    def test_the_motion_reference_shows_the_same_numbers(self):
        """motions/trusted.md repeats the tier table for people; it must never drift from trusted.yml."""
        import re
        with open(os.path.join(ROOT, "motions", "trusted.md")) as f:
            md = f.read()
        for name, row in tiers.table(CFG):
            m = re.search(r"^\| %s \| ([\d,]+)[^|]*\| ([\d,]+) \|$" % name.capitalize(), md, re.M)
            self.assertTrue(m, name)
            self.assertEqual((int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))), (row["min_followers"], row["floor"]), name)

    def test_the_band_spans_the_chosen_tiers(self):
        self.assertEqual(tiers.band(["nano", "micro"], TABLE), {"min_followers": 500, "max_followers": 100000})
        self.assertEqual(tiers.band(["micro", "mid", "macro"], TABLE), {"min_followers": 10000, "max_followers": 1000000})
        self.assertIsNone(tiers.band([], TABLE))


class Band(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = os.environ.get(settings.HOME_ENV)
        os.environ[settings.HOME_ENV] = self.home

    def tearDown(self):
        if self.saved is None:
            os.environ.pop(settings.HOME_ENV, None)
        else:
            os.environ[settings.HOME_ENV] = self.saved

    def write(self, doc):
        os.makedirs(os.path.join(self.home, "clients"), exist_ok=True)
        with open(settings.client_path("leafly"), "w") as f:
            yaml.safe_dump(doc, f)

    def test_a_client_without_a_band_gets_the_span_of_its_tiers(self):
        self.write({"tiers": ["micro", "mid"], "platforms": {filters.PLATFORM: {}}})
        self.assertEqual(settings.load(ROOT, "leafly", filters.PLATFORM)["band"], {"min_followers": 10000, "max_followers": 250000})

    def test_a_clients_own_band_wins(self):
        self.write({"tiers": ["micro", "mid"], "platforms": {filters.PLATFORM: {"band": {"min_followers": 1000, "max_followers": 100000}}}})
        self.assertEqual(settings.load(ROOT, "leafly", filters.PLATFORM)["band"], {"min_followers": 1000, "max_followers": 100000})


if __name__ == "__main__":
    unittest.main()
