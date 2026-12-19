"""The shared vetting rules and cross-platform identity, wired into the YouTube gates. Offline, made-up data.

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import time
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import phase1  # noqa: E402
from engine import comments, emails, filters, identity  # noqa: E402


def make_cfg(**over):
    raw = yaml.safe_load(open(os.path.join(ROOT, "config", "_template.yml")))
    raw.update(company="Leafly Pots", website="https://example.com", brand_terms=["leafly"], brand_handles=["leaflypots"],
               direct_competitors=[{"name": "Rootsy", "terms": ["rootsy"], "handles": ["rootsy"], "edge": "price"}],
               indirect_competitors=[{"name": "Soilbox", "terms": ["soilbox"], "handles": ["soilbox"]}],
               format_focus="longform_first", core_rx="repot|care guide|how to", domain_rx="plant|houseplant|monstera",
               off_hard_rx="zzzz_never", existing_partners=[], lanes={"keyword": ["houseplant care uk"]})
    raw["geo"] = dict(raw["geo"], mode="reject", markets=["GB"], market_langs=["en"], home_markers_rx=None, out_markers_rx=None)
    raw["seeds"] = dict(raw.get("seeds") or {}, suffix="uk")
    raw.update(over)
    path = os.path.join(tempfile.mkdtemp(), "brand.yml")
    yaml.safe_dump(raw, open(path, "w"))
    return filters.Cfg(path)


def videos(n=12, desc="", title="How to repot my monstera and the soil that works for this houseplant"):
    now = time.time()
    return [{"id": "vid%02d" % i, "url": "https://www.youtube.com/watch?v=vid%02d" % i, "caption": "%s part %d" % (title, i),
             "description": desc, "views": 4000 + 50 * i, "likes": 200, "comments": 40, "ts": now - (i + 5) * 86400, "is_short": False}
            for i in range(n)]


def cand(cid="UCtest"):
    return {"channel_id": cid, "name": "Plant Corner", "lanes": ["keyword"], "entry_posts": [], "texts": ["How to repot a monstera"],
            "snippet_emails": [], "collab_hits": []}


def meta(name="Plant Corner", about="Houseplant care from my flat in Leeds, UK.", handle="plantcorner"):
    return {"name": name, "handle": handle, "subs": 20000, "description": about, "country": None}


class Gates(unittest.TestCase):
    def setUp(self):
        self.cfg = make_cfg()
        self.cfg.seed_ids, self.cfg.seed_profiles = {}, None

    def judge(self, m, vids=None):
        emails.serper.available = lambda: False  # offline: no paid search
        return phase1.judge(self.cfg, cand(), m, vids or videos(), fetch_links=False)

    def test_a_plain_creator_passes(self):
        r = self.judge(meta())
        self.assertIn(r["lane"], ("review", "auto"), r.get("reason"))

    def test_an_institution_is_never_a_creator(self):
        r = self.judge(meta(name="Leeds University Plant Society"))
        self.assertEqual(r["lane"], "reject")
        self.assertTrue(r["reason"].startswith("institution"), r["reason"])

    def test_an_adviser_business_is_rejected_and_a_person_flagged(self):
        r = self.judge(meta(about="Mortgage broker in Leeds, UK. Book a free call today. Houseplants on weekends."))
        self.assertEqual(r["lane"], "reject")
        self.assertTrue(r["reason"].startswith("adviser_business"), r["reason"])
        r = self.judge(meta(about="Mortgage adviser by day in Leeds, UK, houseplant nerd by night."))
        self.assertIn(r["lane"], ("review", "auto"), r.get("reason"))
        self.assertTrue(any(f.startswith("regulated adviser") for f in r["flags"]))

    def test_a_journalist_is_flagged_not_rejected(self):
        r = self.judge(meta(about="Gardening presenter on the BBC. Houseplant care from Leeds, UK."))
        self.assertIn(r["lane"], ("review", "auto"), r.get("reason"))
        self.assertTrue(any(f.startswith("journalist or broadcaster") for f in r["flags"]))

    def test_brand_safety_words_reject(self):
        r = self.judge(meta(about="Houseplant care from Leeds, UK. Link to my OnlyFans below."))
        self.assertEqual(r["lane"], "reject")
        self.assertTrue(r["reason"].startswith("brand_safety"), r["reason"])

    def test_a_relocated_creator_is_flagged_not_rejected(self):
        r = self.judge(meta(about="UK plant mum, living in Bangkok now. Houseplant care in a tiny flat."))
        self.assertIn(r["lane"], ("review", "auto"), r.get("reason"))
        self.assertEqual(r["geo"]["verdict"], "expat")
        self.assertTrue(any(f.startswith("lives outside the market") for f in r["flags"]))

    def test_standing_affiliate_lines_are_a_positive_signal_not_a_sponsorship(self):
        desc = "Repotting my monstera today.\nGet 10% off soil with my affiliate link https://soilbox.example/?ref=plantcorner\nMusic by me."
        r = self.judge(meta(), videos(desc=desc))
        self.assertIn(r["lane"], ("review", "auto"), r.get("reason"))
        self.assertTrue(r.get("affiliate_lines"))
        self.assertEqual(r.get("affiliate_brands"), ["Soilbox"])
        proof = next(x for x in r["score_why"] if "brand proof" in x)
        self.assertIn("referral, affiliate or code link", proof)
        self.assertFalse(any("risk" in f or "warning" in f for f in r["flags"]))
        self.assertFalse([x for x in r["relationships"] if x["brand"] == "Soilbox" and x["paid_posts"]])  # never a sponsorship

    def test_links_in_a_long_about_text_survive_the_trim(self):
        about = "Houseplant care from Leeds, UK. " + "Every week I share the way my plants grow and what I have learned. " * 12 + "TikTok: https://www.tiktok.com/@plantcorner.uk"
        r = self.judge(meta(about=about))
        self.assertLess(len(r["bio"]), len(about))
        self.assertEqual(identity.linked_accounts("youtube", r), {"tiktok": "plantcorner.uk"})


class LinkPage(unittest.TestCase):
    def test_referral_links_and_hosts_are_counted(self):
        html = ('<script id="__NEXT_DATA__">{"props": {"links": [{"title": "My soil discount code PLANT10", "url": "https://soilbox.example/x"},'
                ' {"title": "Free share with my link", "url": "https://broker.example/invite/abc"}, {"title": "My shop", "url": "https://plantcorner.example"}]}}</script>')
        lp = filters.link_page_stats(html)
        self.assertEqual((lp["links"], lp["codes"], lp["referrals"]), (3, 1, 1))
        self.assertIn("soilbox.example", lp["hosts"])


class BaitComments(unittest.TestCase):
    def test_keyword_bait_is_left_out_of_the_audience_check(self):
        rows = [{"text": "PLANT"}, {"text": "plant"}, {"text": "plant"}, {"text": "plant"},
                {"text": "Which soil mix do you use for a monstera in a north facing room?"},
                {"text": "This helped me save my fiddle leaf fig after overwatering it all winter"}]
        tx = comments.texture(rows)
        self.assertEqual((tx["read"], tx["bait"], tx["n"]), (6, 4, 2))


class Identity(unittest.TestCase):
    def test_one_person_across_platforms_is_one_creator(self):
        c = identity.conn(os.path.join(tempfile.mkdtemp(), "ids.db"))
        tt = {"handle": "plantcorner.uk", "name": "Plant Corner", "bio": "YouTube: @plantcorner", "email": "hello@plantcorner.example"}
        identity.register(c, "tiktok", tt, "leafly", "review", "2026-01-01")
        self.assertEqual(identity.linked_candidates(c, "youtube"), ["plantcorner"])
        yt = {"handle": "plantcorner", "name": "Plant Corner", "bio": "Houseplant care", "url": "https://www.youtube.com/@plantcorner"}
        identity.register(c, "youtube", yt, "leafly", "review", "2026-02-01")
        res = identity.resolve(c, "youtube", yt, "2026-02-01")
        self.assertEqual([(a["platform"], a["handle"]) for a in res["also_on"]], [("tiktok", "plantcorner.uk")])
        self.assertTrue(res["also_on"][0]["known_before"])
        self.assertEqual(identity.linked_candidates(c, "youtube"), [])

    def test_a_matching_name_alone_is_only_a_possible_match(self):
        c = identity.conn(os.path.join(tempfile.mkdtemp(), "ids.db"))
        identity.register(c, "instagram", {"handle": "greenthumbjo", "name": "Green Thumb Jo"}, "leafly", "review")
        yt = {"handle": "jogrowsplants", "name": "Green Thumb Jo"}
        identity.register(c, "youtube", yt, "leafly", "review")
        res = identity.resolve(c, "youtube", yt)
        self.assertEqual(res["also_on"], [])
        self.assertEqual([p["why"] for p in res["possible"]], ["same display name"])


if __name__ == "__main__":
    unittest.main()
