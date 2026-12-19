"""phase1 asks the search memory for the run: the client file's keyword and competitor searches are the pool, the
seed lanes keep their share and rotation, and a later page is the next results_per_search results of the same
search. Offline: YouTube's search is a stand-in. (The module's own tests are tests/test_search_memory.py.)

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import fixtures  # noqa: E402
import phase1  # noqa: E402
from engine import search_memory  # noqa: E402
from engine.providers import yt  # noqa: E402

CALLS = []


def fake_search(query, n=20):
    """n made-up videos, each from its own made-up channel, in a stable order like a real result list."""
    CALLS.append((query, n))
    return {"error": None, "rows": [{"video_id": "v%d" % i, "title": "Plant video %d" % i, "channel_id": "UCplant%d" % i, "channel": "Plant folk %d" % i,
                                     "channel_url": "https://www.youtube.com/channel/UCplant%d" % i, "views": 1000} for i in range(n)]}


class SearchPlan(unittest.TestCase):
    def setUp(self):
        self.cfg = fixtures.config()
        self.saved = yt._k_search
        yt._k_search = fake_search
        del CALLS[:]

    def tearDown(self):
        yt._k_search = self.saved

    def test_the_pool_is_every_lane_and_the_seeds_keep_their_share(self):
        self.cfg.raw["max_searches"] = 3
        self.cfg.raw["lanes"] = dict(self.cfg["lanes"], competitor_collab=True)
        seeds = [("seed", "my best video title", "Seed One")]
        pool, budget, sp = phase1.plan_run(self.cfg, search_memory.Memory(), "2026-10-30", "leafly", seeds)
        self.assertEqual(pool, phase1.plan_queries(self.cfg))
        self.assertGreater(len(pool), 2, "every lane in the pool: no cut at max_searches")
        self.assertEqual(budget, {"serper": 2}, "max_searches less the seed searches")
        self.assertEqual(len([p for p in sp["searches"] if p["bucket"] != "seed"]), 2)
        self.assertEqual(sp["searches"][-1]["text"], "my best video title")
        self.assertEqual(sp["searches"][-1]["bucket"], "seed")
        lines = search_memory.plan_lines(sp, budget)
        self.assertTrue(any(l.startswith("searches planned: youtube search") and "seed lanes 1" in l for l in lines), lines)

    def test_a_later_page_is_the_next_results_of_the_same_search(self):
        n = self.cfg.get("results_per_search", 25)
        cands, qlog = phase1.discover(self.cfg, None, [("keyword", "houseplant care uk", None, 1), ("keyword", "houseplant care uk", None, 2)], False)
        self.assertEqual([x["page"] for x in qlog], [1, 2])
        self.assertEqual(CALLS, [("houseplant care uk", n), ("houseplant care uk", 2 * n)])
        self.assertEqual(len(cands), 2 * n, "page 2 brought the next channels, not the same ones")
        self.assertEqual(cands["UCplant%d" % n]["queries"], [["keyword", "houseplant care uk", 2]])

    def test_a_posted_this_week_search_asks_for_the_newest_uploads(self):
        seen = []
        saved = yt.search_recent
        yt.search_recent = lambda q, n=20: (seen.append((q, n)), {"error": None, "rows": []})[1]
        try:
            tagged = "houseplant care uk " + search_memory.RECENT
            cands, qlog = phase1.discover(self.cfg, None, [("keyword", tagged, None, 1)], False)
        finally:
            yt.search_recent = saved
        self.assertEqual(seen, [("houseplant care uk", self.cfg.get("results_per_search", 25))])
        self.assertEqual(CALLS, [], "not the ordinary search")
        self.assertEqual(qlog[0]["query"], tagged)

    def test_the_client_files_lists_become_youtube_searches(self):
        self.cfg.raw["search_axes"] = {"city": "leeds", "places": ["headingley", "kirkstall"], "formats": ["week in my life"],
                                       "templates": {"keyword": ["{format} {place} vlog"]}}
        texts = [t for _, t, _ in phase1.plan_queries(self.cfg, "2026-10-30")]
        self.assertEqual(texts[:3], ["houseplant care uk", "week in my life headingley vlog", "week in my life kirkstall vlog"])

    def test_the_run_is_recorded_and_the_next_plan_continues_on_page_two(self):
        m = search_memory.Memory()
        pool, budget, sp = phase1.plan_run(self.cfg, m, "2026-10-30", "leafly")
        kw = [p for p in sp["searches"] if p["lane"] == "keyword"]
        cands, qlog = phase1.discover(self.cfg, None, [(p["lane"], p["text"], p["brand"], p["page"]) for p in kw], False)
        results = [{"handle": "creator%d" % i, "channel_id": cid, "lane": "review" if i % 2 else "reject"} for i, cid in enumerate(cands)]
        out = search_memory.record(m, "2026-10-30", kw, {"candidates": cands, "queries": qlog}, results, self.cfg)
        self.assertEqual((out["new"], out["passed"]), (len(cands), len(cands) // 2))
        _, _, sp2 = phase1.plan_run(self.cfg, m, "2026-10-31", "leafly")
        nxt = next(p for p in sp2["searches"] if p["lane"] == "keyword")
        self.assertEqual(nxt["page"], max(p["page"] for p in kw) + 1)
        self.assertIn("best by score", nxt["why"])


if __name__ == "__main__":
    unittest.main()
