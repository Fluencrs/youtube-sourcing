"""The one-creator check: which creator, worked with before, the engine's gate under a time budget, one reply.
Offline: the gate is a stand-in, the CRM a made-up snapshot.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import date
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import claims, crm_match, crm_push, settings, single  # noqa: E402

TODAY = date(2026, 11, 20)
CONTACTS = [
    {"id": "1", "name": "Jo Fern", "emails": ["jo@plantcorner.example"], "handles": {"tiktok": ["plantcorner"]}, "status": "Active",
     "history": {"last_deal_won": "2026-08-01", "deals": "2"}},
    {"id": "2", "name": "Sam Moss", "emails": ["sam@moss.example"], "handles": {"tiktok": ["mossysam"]}, "status": "Inactive",
     "history": {"reason": "Unresponsive", "status_changed": "2026-10-01"}},
    {"id": "3", "name": "Kit", "emails": [], "handles": {"tiktok": ["kit_pots"]}, "status": "Inactive", "history": {"deals": "1", "status_changed": "2025-01-01"}},
]


def passes(handle, **extra):
    return dict({"handle": handle, "lane": "review", "reason": "passed free gates", "score": 71, "followers": 12000, "email": None,
                 "stats": {"median_views_organic": 4200}, "flags": ["a made-up flag"]}, **extra)


class Base(unittest.TestCase):
    def setUp(self):
        self.root, self.home = tempfile.mkdtemp(), tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {settings.HOME_ENV: self.home})
        self._env.start()
        p = crm_match.path(self.root, "leafly")
        os.makedirs(os.path.dirname(p))
        with open(p, "w") as f:
            json.dump({"source": "hubspot", "taken": "2026-11-20T08:00:00Z", "record_url": "https://crm.example/record/{id}", "contacts": CONTACTS}, f)

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.home, ignore_errors=True)

    def check(self, text, gate=None, platform="tiktok", **kw):
        return single.check(self.root, "leafly", {}, platform, text, gate or (lambda h: passes(h)), today=TODAY, **kw)


class Target(unittest.TestCase):
    def test_handles_and_links_on_this_platform(self):
        for t in ("@PlantCorner", "plantcorner", " https://www.tiktok.com/@plantcorner?lang=en ", "<https://www.tiktok.com/@plantcorner|tiktok.com/@plantcorner>"):
            self.assertEqual(single.parse_target(t, "tiktok"), ("tiktok", "plantcorner"), t)
        self.assertEqual(single.parse_target("https://www.instagram.com/plant.corner/", "instagram"), ("instagram", "plant.corner"))
        self.assertEqual(single.parse_target("https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv", "youtube"), ("youtube", "UCabcdefghijklmnopqrstuv"))
        self.assertEqual(single.parse_target("UCabcdefghijklmnopqrstuv", "youtube"), ("youtube", "UCabcdefghijklmnopqrstuv"))
        self.assertEqual(single.parse_target("@PlantCornerTV", "youtube"), ("youtube", "plantcornertv"))

    def test_another_platforms_link_says_which_engine(self):
        with self.assertRaises(single.NotThisPlatform) as e:
            single.parse_target("https://www.instagram.com/plant.corner/", "tiktok")
        self.assertEqual(e.exception.platform, "instagram")
        self.assertIn("Instagram engine", str(e.exception))

    def test_nothing_usable_is_refused(self):
        for t in ("", "   ", "https://example.com/page", "not a handle!"):
            with self.assertRaises(ValueError):
                single.parse_target(t, "tiktok")


class History(Base):
    def test_a_partner_with_deals_is_worked_with_before(self):
        h = single.history(self.root, "leafly", {}, "tiktok", "plantcorner", today=TODAY)
        self.assertTrue(h["worked_before"])
        self.assertIn("Worked with before: yes (status Active, 2 deal(s), last deal won 2026-08-01)", h["summary"])

    def test_a_past_partner_with_a_deal_counts_too(self):
        h = single.history(self.root, "leafly", {}, "tiktok", "kit_pots", today=TODAY)
        self.assertTrue(h["worked_before"])
        self.assertIn("Re-approach: reapproach", h["summary"])

    def test_known_but_never_worked_with_and_in_a_cooldown(self):
        h = single.history(self.root, "leafly", {}, "tiktok", "mossysam", today=TODAY)
        self.assertEqual((h["worked_before"], h["in_crm"]), (False, True))
        self.assertIn("already in the CRM (status Inactive, stopped: Unresponsive)", h["summary"])
        self.assertIn("Re-approach: wait from 2027-03-30", h["summary"])

    def test_not_in_the_crm(self):
        h = single.history(self.root, "leafly", {}, "tiktok", "newface", today=TODAY)
        self.assertEqual(h["summary"], "Worked with before: no, not in the CRM")

    def test_without_a_snapshot_the_answer_says_unknown(self):
        os.remove(crm_match.path(self.root, "leafly"))
        h = single.history(self.root, "leafly", {}, "tiktok", "plantcorner", today=TODAY)
        self.assertIsNone(h["worked_before"])
        self.assertIn("unknown", h["summary"])

    def test_earlier_drafts_and_pushes_are_named(self):
        claims.record("leafly", "tiktok", "newface", "", "seeding", "Alex Example", "2026-11-01")
        crm_push.Ledger("leafly").write(kind="contact", key="contact:tiktok:newface", state="done", contact_id="88", keys=[["tiktok", "newface"]])
        h = single.history(self.root, "leafly", {}, "tiktok", "newface", today=TODAY)
        self.assertIn("Pushed to the CRM by an earlier run (contact 88)", h["summary"])
        self.assertIn("Already drafted for this client under seeding on 2026-11-01", h["summary"])


class Check(Base):
    def test_a_passing_creator_gets_a_short_reply_with_the_facts(self):
        out = self.check("@newface")
        self.assertTrue(out["ok"] and out["finished"])
        r = out["reply"]
        self.assertIn("@newface (TikTok) https://www.tiktok.com/@newface", r)
        self.assertIn("Passes the free checks, score 71 (median views 4,200, 12,000 followers, no public email).", r)
        self.assertIn("- a made-up flag", r)
        self.assertIn("Worked with before: no, not in the CRM.", r)
        self.assertIn("Nothing was written to the CRM and nothing was sent.", r)
        self.assertLessEqual(len(r.splitlines()), 10)

    def test_a_creator_the_client_works_with_says_so_with_the_record_link(self):
        out = self.check("https://www.tiktok.com/@plantcorner", lambda h: passes(h, email="jo@plantcorner.example"))
        self.assertIn("Worked with before: yes", out["reply"])
        self.assertIn("CRM: https://crm.example/record/1", out["reply"])
        self.assertTrue(out["history"]["worked_before"])

    def test_an_email_the_gates_find_shows_an_older_contact_under_another_handle(self):
        gate = lambda h: passes(h, email="sam@moss.example", emails_found=[{"email": "sam@moss.example", "accepted": True, "type": "personal"}])
        out = self.check("@sam_new_account", gate)
        self.assertTrue(out["history"]["in_crm"])
        self.assertIn("already in the CRM", out["reply"])

    def test_a_failing_creator_says_why(self):
        out = self.check("@offtopic", lambda h: {"handle": h, "lane": "reject", "reason": "off_niche:car reviews"})
        self.assertIn("Does not pass: off_niche:car reviews.", out["reply"])

    def test_a_slow_check_replies_within_the_budget_with_what_is_open(self):
        t0 = time.monotonic()
        out = self.check("@slowpoke", lambda h: time.sleep(5) or passes(h), budget=1)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertFalse(out["finished"])
        self.assertIn("still open", out["reply"])
        self.assertIn("Worked with before: no, not in the CRM.", out["reply"])  # the CRM answer never waits for the gates

    def test_a_gate_that_breaks_still_gives_a_reply(self):
        def boom(h):
            raise RuntimeError("profile page changed")
        out = self.check("@newface", boom)
        self.assertTrue(out["ok"])
        self.assertIn("Could not be read", out["reply"])

    def test_another_platform_or_nonsense_is_not_checked(self):
        called = []
        out = self.check("https://www.youtube.com/@plantcornertv", lambda h: called.append(h))
        self.assertFalse(out["ok"])
        self.assertIn("YouTube engine", out["reply"])
        self.assertFalse(self.check("hello there!")["ok"])
        self.assertEqual(called, [])

    def test_the_check_writes_nothing(self):
        before = sorted(os.path.join(d, f) for d, _, fs in os.walk(self.root) for f in fs)
        self.check("@plantcorner")
        self.check("@newface")
        after = sorted(os.path.join(d, f) for d, _, fs in os.walk(self.root) for f in fs)
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(crm_push.ledger_path("leafly")))
        self.assertFalse(os.path.exists(claims.path("leafly")))


if __name__ == "__main__":
    unittest.main()
