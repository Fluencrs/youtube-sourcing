"""One creator, one cold email: the claims ledger. Offline, made-up data, a temporary client folder.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import csv
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import claims, settings  # noqa: E402


class Ledger(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = os.environ.get(settings.HOME_ENV)
        os.environ[settings.HOME_ENV] = self.home

    def tearDown(self):
        if self.saved is None:
            os.environ.pop(settings.HOME_ENV, None)
        else:
            os.environ[settings.HOME_ENV] = self.saved

    def test_the_first_motion_keeps_the_creator(self):
        ok, flag = claims.gate("leafly", "tiktok", "trusted", "Ana", "2026-01-01", "@Mia_Plants", "Mia@Example.com")
        self.assertEqual((ok, flag), (True, None))
        ok, flag = claims.gate("leafly", "tiktok", "seeding", "Ben", "2026-01-05", "mia_plants", "")
        self.assertFalse(ok)
        self.assertIn("tiktok @mia_plants under trusted by Ana on 2026-01-01", flag)
        self.assertTrue(claims.path("leafly").startswith(self.home))

    def test_the_same_email_on_another_platform_is_the_same_person(self):
        claims.gate("leafly", "tiktok", "ugc", "Ana", "2026-01-01", "mia_plants", "mia@example.com")
        ok, flag = claims.gate("leafly", "instagram", "blank_canvas", "Ben", "2026-01-02", "mia.ig", "MIA@example.com")
        self.assertFalse(ok)
        self.assertIn("under ugc", flag)

    def test_redrafting_under_the_same_motion_is_fine(self):
        for _ in range(2):
            self.assertEqual(claims.gate("leafly", "tiktok", "trusted", "Ana", "2026-01-01", "mia_plants", "mia@example.com"), (True, None))
        self.assertEqual(len(claims.load("leafly")), 1)

    def test_a_second_approach_on_purpose(self):
        claims.gate("leafly", "tiktok", "trusted", "Ana", "2026-01-01", "mia_plants", "")
        ok, flag = claims.gate("leafly", "tiktok", "seeding", "Ben", "2026-01-05", "mia_plants", "", second_approach=True)
        self.assertTrue(ok)
        self.assertIn("Second approach, on purpose", flag)

    def test_other_clients_never_conflict(self):
        claims.gate("leafly", "tiktok", "trusted", "Ana", "2026-01-01", "mia_plants", "")
        self.assertEqual(claims.gate("rootsy", "tiktok", "seeding", "Ben", "2026-01-05", "mia_plants", ""), (True, None))

    def test_backfill_claims_existing_drafts_oldest_first(self):
        root = tempfile.mkdtemp()
        fields = ["handle", "email", "send_via", "motion", "owner", "run_date"]
        for sub, rows in (("", [("mia_plants", "mia@example.com", "email", "trusted", "Ana", "2026-01-01"), ("cut", "", "", "trusted", "Ana", "2026-01-01")]),
                          ("seeding", [("mia_plants", "mia@example.com", "email", "seeding", "Ben", "2026-01-09")])):
            d = os.path.join(root, "crm", "leafly", sub)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "contacts.csv"), "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(fields)
                w.writerows(rows)
        self.assertEqual(claims.backfill("leafly", root, "tiktok"), (2, 0))
        prior = claims.conflict("leafly", "tiktok", "mia_plants", "", "seeding")
        self.assertEqual(prior["motion"], "trusted")  # the first approach keeps the claim



class DraftingHoldsADoubleContact(unittest.TestCase):
    """The engine's stage 5: the same creator drafted under a second motion is held, not drafted."""

    def setUp(self):
        try:
            from engine import stage5, filters
        except ImportError:
            self.skipTest("no stage 5 in this repository")
        import shutil
        import json
        import yaml
        self.stage5, self.p = stage5, filters.PLATFORM
        if self.p == "youtube":
            self.skipTest("only Trusted on YouTube")
        self.home, self.root = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.saved = (os.environ.get(settings.HOME_ENV), stage5.ROOT)
        os.environ[settings.HOME_ENV] = self.home
        shutil.copytree(os.path.join(ROOT, "motions"), os.path.join(self.root, "motions"))
        os.makedirs(os.path.join(self.home, "clients"))
        with open(settings.client_path("leafly"), "w") as f:
            yaml.safe_dump({"company": "Leafly Pots", "website": "https://leafly.example", "outreach": {"vp": "Self-watering pots."},
                            "seeding": {"gift": "a pot"}, "ugc": {"usage_terms": "30 days"}, "platforms": {self.p: {}}}, f)
        r = {"handle": "mia_plants", "url": "https://example.com/mia", "email": "mia@example.com", "lanes": ["keyword_post"], "followers": 3000,
             "email_meta": {"type": "personal", "step": "bio", "source": "https://example.com/mia"}, "stats": {}, "flags": []}
        for m in ("seeding", "ugc"):
            d = os.path.join(self.root, "out", "leafly", m, "2026-01-01")
            os.makedirs(d)
            json.dump({"handoff": [dict(r)], "motion": m, "owner": "Ana"}, open(os.path.join(d, "handoff.json"), "w"))
        stage5.ROOT = self.root

    def tearDown(self):
        if self.saved[0] is None:
            os.environ.pop(settings.HOME_ENV, None)
        else:
            os.environ[settings.HOME_ENV] = self.saved[0]
        self.stage5.ROOT = self.saved[1]

    def build(self, motion, **extra):
        c = dict(handle="mia_plants", verdict="advance", first="Mia", niche="-", why="Fits.", geo="UK", cfit="", pain="default", obs="Great posts.", entry=[], flags=[], **extra)
        d, _, _ = self.stage5.write_all("leafly/%s" % motion, "2026-01-01", {"unfilled": ""}, {}, [c])
        return open(os.path.join(d, "notes", "mia_plants.md")).read()

    def test_the_second_motion_is_held_with_who_drafted_first(self):
        self.assertIn("OUTREACH DRAFT", self.build("seeding"))
        md = self.build("ugc")
        self.assertIn("- HOLD", md.split("\n")[0].upper().replace("@MIA_PLANTS ", ""))
        self.assertIn("Already drafted for this client", md)
        self.assertNotIn("OUTREACH DRAFT", md)

    def test_a_second_approach_on_purpose_is_drafted(self):
        self.build("seeding")
        md = self.build("ugc", second_approach=True)
        self.assertIn("OUTREACH DRAFT", md)
        self.assertIn("Second approach, on purpose", md)


if __name__ == "__main__":
    unittest.main()
