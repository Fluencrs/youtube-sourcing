"""The search memory: a made-up brand's searches planned, run and scored over several made-up runs. Offline,
no creator data. (Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import search_memory as sm  # noqa: E402

CFG = {"client": "leafly", "search": {}}
BRANDS = ["Rootsy", "Soilbox", "Pottr", "Fernly", "Mossa", "Greenr", "Plantd", "Terra", "Sprout"]


def pool(phrases=("houseplant care uk", "repotting tips", "plant mum leeds", "monstera help"), brands=BRANDS, platform=("houseplant care",)):
    q = [("email_dork", 'site:x.example "%s" email' % t, None) for t in phrases]
    q += [("keyword_post", "site:x.example %s" % t, None) for t in phrases]
    q += [("competitor_collab", 'site:x.example "%s" ad OR gifted' % b, b) for b in brands]
    q += [("platform_search", t, None) for t in platform]
    return q


def fake_run(picks, yields):
    """discovery.json and results for a plan: yields = {text or (text, page): (results, new, passed)}; everything else finds nothing."""
    cands, qlog, results, n = {}, [], [], 0
    for p in picks:
        res, new, passed = yields.get((p["text"], p["page"]), yields.get(p["text"], (3, 0, 0)))
        qlog.append({"lane": p["lane"], "query": p["text"], "hits": res, "error": None, "page": p["page"]})
        for i in range(res):
            n += 1
            h = "c%d" % n
            cands[h] = {"handle": h, "queries": [[p["lane"], p["text"], p["page"]]]}
            lane = "review" if i < passed else ("reject" if i < new else "skip_seen")
            results.append({"handle": h, "lane": lane})
    return {"candidates": cands, "queries": qlog}, results


def texts(result, lane=None):
    return [p["text"] for p in result["searches"] if lane is None or p["lane"] == lane]


def memory(home=None):
    """A memory on the files backend in a temporary config home (the same backend a run without Supabase keys uses)."""
    return sm.Memory(sm.FileStore(home or tempfile.mkdtemp()), "leafly", "x", "trusted")


class Plan(unittest.TestCase):
    def setUp(self):
        self.m = memory()

    def test_first_run_tries_the_pools_and_caps_competitors_at_six(self):
        r = sm.plan(CFG, pool(), {"serper": 40, "platform": 1}, self.m, "2026-10-30", "leafly")
        lanes = [p["lane"] for p in r["searches"]]
        self.assertEqual(lanes.count("competitor_collab"), 6, "a long competitor list never crowds out the creator searches")
        self.assertEqual(set(texts(r, "email_dork") + texts(r, "keyword_post")), {t for l, t, _ in pool() if l in ("email_dork", "keyword_post")})
        self.assertTrue(all(p["page"] == 1 for p in r["searches"] if p["bucket"] != "extra"))
        self.assertTrue(all("never" in p["why"] or "page 2 too" in p["why"] or "cycle" in p["why"] or "budget left over" in p["why"] for p in r["searches"]))
        self.assertEqual(texts(r, "platform_search"), ["houseplant care"])
        # 6 competitor + 8 phrases at page 1 + 8 at page 2 = 22, so 18 of 40 stay unused and the plan says so
        self.assertEqual(sum(1 for p in r["searches"] if p["bucket"] == "extra"), 8)
        self.assertEqual(r["unused"]["serper"], 18)
        self.assertTrue(any("add phrases" in n for n in r["notes"]), r["notes"])

    def test_the_dry_run_and_the_run_see_the_same_plan(self):
        a = sm.plan(CFG, pool(), {"serper": 10, "platform": 1}, self.m, "2026-10-30", "leafly")
        b = sm.plan(CFG, pool(), {"serper": 10, "platform": 1}, self.m, "2026-10-30", "leafly")
        self.assertEqual([(p["text"], p["page"]) for p in a["searches"]], [(p["text"], p["page"]) for p in b["searches"]])
        self.assertTrue(self.m.fresh(), "planning writes nothing")
        self.assertFalse(os.path.exists(self.m.store.path("leafly", "x", "trusted")))

    def test_competitors_cycle_through_the_list_run_after_run(self):
        r1 = sm.plan(CFG, pool(), {"serper": 40, "platform": 0}, self.m, "2026-10-30", "leafly")
        d, res = fake_run(r1["searches"], {})
        sm.record(self.m, "2026-10-30", r1["searches"], d, res, CFG)
        r2 = sm.plan(CFG, pool(), {"serper": 40, "platform": 0}, self.m, "2026-10-31", "leafly")
        first, second = set(texts(r1, "competitor_collab")), set(texts(r2, "competitor_collab"))
        self.assertEqual(len(first & second), 3, "nine brands, six a run: the three never run come first, then the oldest")
        self.assertTrue(all(b in " ".join(second) for b in ("Plantd", "Terra", "Sprout")))

    def test_the_best_search_continues_on_the_next_page_and_the_split_holds(self):
        r1 = sm.plan(CFG, pool(phrases=tuple("phrase %d" % i for i in range(20))), {"serper": 30, "platform": 0}, self.m, "2026-10-30", "leafly")
        good = 'site:x.example "phrase 3" email'
        d, res = fake_run(r1["searches"], {good: (10, 8, 4)})
        out = sm.record(self.m, "2026-10-30", r1["searches"], d, res, CFG)
        self.assertEqual((out["new"], out["passed"]), (8, 4))
        r2 = sm.plan(CFG, pool(phrases=tuple("phrase %d" % i for i in range(20))), {"serper": 30, "platform": 0}, self.m, "2026-10-31", "leafly")
        best = next(p for p in r2["searches"] if p["text"] == good)
        self.assertEqual(best["page"], 2)
        self.assertIn("best by score (#1", best["why"])
        buckets = {b: sum(1 for p in r2["searches"] if p["bucket"] == b) for b in ("cycle", "exploit", "explore", "tail")}
        self.assertEqual(buckets["cycle"], 6)
        self.assertEqual(buckets["exploit"], 14, "60% of the 24 slots left after the competitor slice")
        self.assertEqual(buckets["explore"], 8, "30%, plus the rounding leftover")
        self.assertEqual(buckets["tail"], 2)
        self.assertTrue(all(p["page"] == 1 for p in r2["searches"] if p["bucket"] == "explore"))

    def test_two_pages_under_ten_percent_new_pause_a_search_for_thirty_days(self):
        pl = pool(phrases=("worn out", "fresh"))
        stale = 'site:x.example "worn out" email'
        events = []
        for day in ("2026-10-01", "2026-10-02"):
            r = sm.plan(CFG, pl, {"serper": 20, "platform": 0}, self.m, day, "leafly")
            d, res = fake_run(r["searches"], {stale: (10, 0, 0), 'site:x.example "fresh" email': (10, 5, 2)})
            events += sm.record(self.m, day, r["searches"], d, res, CFG)["events"]
        self.assertIn(("paused", stale), [(e["what"], e["text"]) for e in events])
        r = sm.plan(CFG, pl, {"serper": 3, "platform": 0}, self.m, "2026-10-03", "leafly")
        self.assertNotIn(stale, [p["text"] for p in r["searches"] if p["bucket"] != "tail"])
        r = sm.plan(CFG, pl, {"serper": 20, "platform": 0}, self.m, "2026-11-01", "leafly")
        back = next(p for p in r["searches"] if p["text"] == stale)
        self.assertTrue(back["revived"])
        self.assertEqual(back["page"], 1)
        self.assertIn("revived", back["why"])

    def test_a_search_read_to_the_last_page_pauses(self):
        pl = pool(phrases=("deep",))
        t = 'site:x.example "deep" email'
        for i in range(1, 4):
            day = "2026-10-%02d" % i
            r = sm.plan(CFG, pl, {"serper": 20, "platform": 0}, self.m, day, "leafly")
            mine = [p for p in r["searches"] if p["text"] == t]
            d, res = fake_run(r["searches"], {t: (10, 5, 1)})
            out = sm.record(self.m, day, r["searches"], d, res, CFG)
        self.assertEqual(max(p["page"] for p in mine), 5, "two pages a run when budget is left: 1-2, 3-4, 5")
        self.assertIn(("paused", t), [(e["what"], e["text"]) for e in out["events"]])

    def test_the_old_query_log_seeds_page_one(self):
        pl = pool()
        n = self.m.seed_from_log(pl, [('site:x.example "repotting tips" email', "2026-10-20T10:00:00Z", 7), ("something never in the pool", "2026-10-20T10:00:00Z", 2)])
        self.assertEqual(n, 1)
        r = sm.plan(CFG, pl, {"serper": 40, "platform": 0}, self.m, "2026-10-30", "leafly")
        p = next(p for p in r["searches"] if p["text"] == 'site:x.example "repotting tips" email')
        self.assertEqual(p["page"], 2, "page 1 was read before the memory existed")
        self.assertEqual(p["score"], 0.0, "known, not scored")

    def test_a_veto_is_remembered(self):
        self.m.veto("keyword_post", "site:x.example monstera help", "brings florists, not creators", "2026-10-29")
        r = sm.plan(CFG, pool(), {"serper": 40, "platform": 0}, self.m, "2026-10-30", "leafly")
        self.assertNotIn("site:x.example monstera help", texts(r))

    def test_a_phrase_removed_from_the_client_file_is_not_planned(self):
        r = sm.plan(CFG, pool(), {"serper": 40, "platform": 0}, self.m, "2026-10-30", "leafly")
        d, res = fake_run(r["searches"], {})
        sm.record(self.m, "2026-10-30", r["searches"], d, res, CFG)
        r2 = sm.plan(CFG, pool(phrases=("houseplant care uk",)), {"serper": 40, "platform": 0}, self.m, "2026-10-31", "leafly")
        self.assertNotIn('site:x.example "repotting tips" email', texts(r2))

    def test_platform_search_is_not_paged_and_spends_its_own_budget(self):
        pl = pool(platform=("a", "b", "c"))
        r = sm.plan(CFG, pl, {"serper": 0, "platform": 2}, self.m, "2026-10-30", "leafly")
        self.assertEqual(len(r["searches"]), 2)
        self.assertTrue(all(p["lane"] == "platform_search" and p["page"] == 1 for p in r["searches"]))
        d, res = fake_run(r["searches"], {"a": (30, 20, 9)})
        sm.record(self.m, "2026-10-30", r["searches"], d, res, CFG)
        r2 = sm.plan(CFG, pl, {"serper": 0, "platform": 2}, self.m, "2026-10-31", "leafly")
        a = next(p for p in r2["searches"] if p["text"] == "a")
        self.assertEqual(a["page"], 1)
        self.assertIn("platform's search again", a["why"])

    def test_partnership_ads_are_capped_at_two_a_run(self):
        pl = pool() + [("partnership_ad", b, b) for b in BRANDS]
        r = sm.plan(CFG, pl, {"serper": 0, "platform": 3}, self.m, "2026-10-30", "leafly")
        self.assertEqual([p["lane"] for p in r["searches"]].count("partnership_ad"), 2)
        self.assertEqual([p["lane"] for p in r["searches"]].count("platform_search"), 1)


class Score(unittest.TestCase):
    def test_a_pass_is_worth_three_finds_and_yield_decays(self):
        runs = [{"date": "2026-10-30", "new": 2, "passed": 1}]
        self.assertEqual(sm.score(runs, "2026-10-30"), 5.0)
        self.assertEqual(sm.score(runs, "2026-11-29"), 2.5, "half after 30 days")
        self.assertEqual(sm.score([{"date": "2026-10-30", "new": None, "passed": None}], "2026-10-30"), 0.0)

    def test_the_clients_search_section_tunes_the_numbers_only(self):
        s = sm.settings({"search": {"competitor_per_run": 3, "serper": 999, "exploit": 0.5}})
        self.assertEqual((s["competitor_per_run"], s["exploit"]), (3, 0.5))
        self.assertNotIn("serper", s, "caps are not this module's business")


class Digest(unittest.TestCase):
    def test_the_ledger_warns_on_a_low_run_and_shows_every_search(self):
        m = sm.Memory()
        pl = pool(phrases=("one", "two"))
        r = sm.plan(CFG, pl, {"serper": 10, "platform": 1}, m, "2026-10-30", "leafly")
        d, res = fake_run(r["searches"], {'site:x.example "one" email': (10, 2, 1)})
        res += [{"handle": "old%d" % i, "lane": "skip_seen"} for i in range(40)]
        out = sm.record(m, "2026-10-30", r["searches"], d, res, CFG)
        self.assertTrue(out["warning"].startswith("LOW YIELD: this run passed 1 new creator for leafly, under 15"))
        self.assertIn("already seen or in the CRM", out["warning"])
        md = "\n".join(sm.ledger_md(m, "2026-10-30", CFG, out["warning"]))
        self.assertIn("## Search ledger", md)
        self.assertIn("**LOW YIELD", md)
        self.assertIn("| email_dork | ", md)
        self.assertIn('| site:x.example "one" email | email_dork | 1 | 10 | 2 | 1 | 5.0 | active | never tried', md)
        self.assertIn("Paused after this run: none", md)

    def test_no_warning_on_a_healthy_run(self):
        self.assertIsNone(sm.warning(15, [], {"queries": []}))
        w = sm.warning(3, [{"handle": "a", "lane": "reject"}], {"queries": [{"error": "cap"}, {"error": None, "hits": 0}]})
        self.assertIn("1 searches were refused by the credit cap", w)
        self.assertIn("1 searches returned nothing", w)

    def test_the_dry_run_lines_say_why(self):
        m = sm.Memory()
        r = sm.plan(CFG, pool(), {"serper": 10, "platform": 1}, m, "2026-10-30", "leafly")
        lines = sm.plan_lines(r, {"serper": 10, "platform": 1})
        self.assertTrue(lines[0].startswith("query plan: "))
        self.assertTrue(all("<-" in l for l in lines[1:-1] if l.startswith("  ")), lines)
        self.assertIn("searches planned: serper 10 of budget 10 | platform 1 of budget 1", lines)


class Attribution(unittest.TestCase):
    def test_older_discovery_files_attribute_through_entry_posts(self):
        d = {"candidates": {"h1": {"entry_posts": [{"lane": "keyword_post", "query": "q", "url": "u"}]},
                            "h2": {"collab_hits": [{"query": "cq", "brand": "Rootsy", "url": "u"}]}}}
        f = sm._found(d)
        self.assertEqual(f[("keyword_post", "q", 1)], ["h1"])
        self.assertEqual(f[("competitor_collab", "cq", 1)], ["h2"])

    def test_a_capped_search_is_not_recorded_as_a_page(self):
        m = sm.Memory()
        r = sm.plan(CFG, pool(phrases=("one",)), {"serper": 10, "platform": 0}, m, "2026-10-30", "leafly")
        d, res = fake_run(r["searches"], {})
        for q in d["queries"]:
            q["error"] = "cap"
        out = sm.record(m, "2026-10-30", r["searches"], d, res, CFG)
        self.assertTrue(all(p["skipped"] == "cap" for p in out["searches"]))
        r2 = sm.plan(CFG, pool(phrases=("one",)), {"serper": 10, "platform": 0}, m, "2026-10-31", "leafly")
        first = {}
        for p in r2["searches"]:
            first.setdefault(p["text"], p["page"])
        self.assertTrue(all(pg == 1 for pg in first.values()), "nothing was read, so every search starts at page 1 again")


class Storage(unittest.TestCase):
    def test_files_backend_round_trips_and_a_second_save_of_the_same_run_replaces(self):
        home = tempfile.mkdtemp()
        m = memory(home)
        r = sm.plan(CFG, pool(phrases=("one",)), {"serper": 10, "platform": 0}, m, "2026-10-30", "leafly")
        d, res = fake_run(r["searches"], {'site:x.example "one" email': (10, 4, 2), ('site:x.example "one" email', 2): (3, 0, 0)})
        out = sm.record(m, "2026-10-30", r["searches"], d, res, CFG)
        self.assertIsNone(out["save_problem"])
        path = m.store.path("leafly", "x", "trusted")
        self.assertTrue(path.endswith(os.path.join("search", "leafly", "x.jsonl")))
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("c1", text, "no handle in the memory")
        again = memory(home)
        self.assertEqual(sorted(again.rows()), sorted(m.rows()))
        row = again.rows()[("email_dork", 'site:x.example "one" email')]
        self.assertEqual([(x["page"], x["new"], x["passed"]) for x in row["runs"]], [(1, 4, 2), (2, 0, 0)])
        # the same run saved again (a re-run of the day): same pages, not twice
        sm.record(again, "2026-10-30", r["searches"], d, res, CFG)
        third = memory(home)
        self.assertEqual(len(third.rows()[("email_dork", 'site:x.example "one" email')]["runs"]), 2)
        self.assertEqual(third.run_dates(), ["2026-10-30"])

    def test_two_machines_saving_in_any_order_agree(self):
        a = {"lane": "l", "text": "t", "page": 2, "last_run": "2026-10-02", "status": "active", "status_since": "2026-10-01", "status_why": None, "score": 1}
        b = {"lane": "l", "text": "t", "page": 1, "last_run": "2026-10-03", "status": "paused", "status_since": "2026-10-03", "status_why": "low", "score": 0}
        ab, ba = sm._merge_search(a, b), sm._merge_search(b, a)
        self.assertEqual(ab, ba)
        self.assertEqual((ab["page"], ab["last_run"], ab["status"]), (2, "2026-10-03", "paused"))

    def test_a_motion_other_than_trusted_gets_its_own_file(self):
        st = sm.FileStore("/h")
        self.assertEqual(st.path("leafly", "tiktok", "trusted"), "/h/search/leafly/tiktok.jsonl")
        self.assertEqual(st.path("leafly", "tiktok", "ugc"), "/h/search/leafly/tiktok-ugc.jsonl")

    def test_the_backend_is_supabase_only_when_both_keys_are_set(self):
        saved = {k: os.environ.pop(k, None) for k in (sm.URL_ENV, sm.KEY_ENV)}
        try:
            self.assertIsInstance(sm.store("/h"), sm.FileStore)
            self.assertIn("SUPABASE_URL and SUPABASE_SERVICE_KEY not set", sm.describe_store("/h"))
            os.environ[sm.URL_ENV] = "https://abc.supabase.co"
            os.environ[sm.KEY_ENV] = "sb_secret_test"
            st = sm.store("/h")
            self.assertIsInstance(st, sm.SupabaseStore)
            self.assertEqual(sm.describe_store("/h"), "supabase: abc.supabase.co (tables searches, search_pages)")
            self.assertNotIn("sb_secret", sm.describe_store("/h"))
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v


class FakeSupabase:
    """Stands in for PostgREST: two tables in dicts, the save function's merge rules, and a switch to go dark."""

    def __init__(self):
        self.searches, self.pages, self.calls, self.down = {}, {}, [], False

    def __call__(self, url, headers=None, body=None, timeout=30):
        self.calls.append((url, dict(headers or {}), body))
        if self.down:
            return 0, {"_error": "name resolution failed"}
        if headers.get("Authorization") != "Bearer sb_secret_test":
            return 401, {"_error": "bad key"}
        if "/rest/v1/rpc/save_search_run" in url:
            k = (body["p_client"], body["p_platform"], body["p_motion"])
            for srow in body["p_searches"]:
                kk = k + (srow["lane"], srow["text"])
                self.searches[kk] = sm._merge_search(self.searches.get(kk), srow)
            for prow in body["p_pages"]:
                self.pages[k + (prow["lane"], prow["text"], prow["run_id"], prow["page"])] = prow
            return 204, {}
        if "/rest/v1/searches?" in url:
            return 200, [dict(v) for v in self.searches.values()]
        if "/rest/v1/search_pages?" in url:
            return 200, [dict(v) for v in self.pages.values()]
        return 404, {"_error": "no such table"}


class Supabase(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSupabase()
        sm.HTTP[0] = self.fake
        self.store = sm.SupabaseStore("https://abc.supabase.co/", "sb_secret_test")
        self.pending = os.path.join(tempfile.mkdtemp(), "state", "leafly", "search-pending.jsonl")

    def tearDown(self):
        sm.HTTP[0] = sm._http

    def mem(self):
        return sm.Memory(self.store, "leafly", "tiktok", "trusted", pending_path=self.pending)

    def test_a_run_is_saved_once_through_the_rest_api_and_read_back(self):
        m = self.mem()
        self.assertTrue(m.fresh())
        r = sm.plan(CFG, pool(phrases=("one",)), {"serper": 10, "platform": 0}, m, "2026-10-30", "leafly")
        d, res = fake_run(r["searches"], {'site:x.example "one" email': (10, 4, 2), ('site:x.example "one" email', 2): (3, 0, 0)})
        out = sm.record(m, "2026-10-30", r["searches"], d, res, CFG)
        self.assertIsNone(out["save_problem"])
        posts = [c for c in self.fake.calls if c[2] is not None]
        self.assertEqual(len(posts), 1, "one batch at the end of the run")
        self.assertTrue(posts[0][0].endswith("/rest/v1/rpc/save_search_run"))
        self.assertEqual(posts[0][1]["apikey"], "sb_secret_test")
        self.assertEqual(posts[0][2]["p_run_id"], "2026-10-30")
        gets = [c[0] for c in self.fake.calls if c[2] is None]
        self.assertTrue(any("client=eq.leafly&platform=eq.tiktok&motion=eq.trusted" in g for g in gets))
        again = self.mem()
        row = again.rows()[("email_dork", 'site:x.example "one" email')]
        self.assertEqual([(x["page"], x["new"], x["passed"]) for x in row["runs"]], [(1, 4, 2), (2, 0, 0)])
        r2 = sm.plan(CFG, pool(phrases=("one",)), {"serper": 10, "platform": 0}, again, "2026-10-31", "leafly")
        self.assertEqual(next(p for p in r2["searches"] if p["lane"] == "email_dork")["page"], 3)

    def test_safe_mode_plans_from_the_lanes_and_saves_on_the_next_run(self):
        self.fake.down = True
        m = self.mem()
        self.assertTrue(m.problem.startswith("SEARCH MEMORY UNREADABLE"))
        r = sm.plan(CFG, pool(phrases=("one",)), {"serper": 10, "platform": 0}, m, "2026-10-30", "leafly")
        self.assertTrue(r["searches"], "the run still has searches")
        d, res = fake_run(r["searches"], {'site:x.example "one" email': (10, 4, 2), ('site:x.example "one" email', 2): (3, 0, 0)})
        out = sm.record(m, "2026-10-30", r["searches"], d, res, CFG)
        self.assertIn("kept in", out["save_problem"])
        self.assertTrue(os.path.exists(self.pending))
        md = "\n".join(sm.ledger_md(m, "2026-10-30", CFG, None, [out["save_problem"]]))
        self.assertIn("**SEARCH MEMORY UNREADABLE", md)
        self.assertIn("**search memory not saved", md)
        self.fake.down = False
        nxt = self.mem()
        self.assertFalse(os.path.exists(self.pending), "the waiting run was saved first")
        self.assertIn("1 earlier run saved to the search memory now", nxt.notes)
        self.assertEqual([(x["page"], x["new"]) for x in nxt.rows()[("email_dork", 'site:x.example "one" email')]["runs"]], [(1, 4), (2, 0)])

    def test_a_bad_key_is_reported_without_printing_it(self):
        bad = sm.Memory(sm.SupabaseStore("https://abc.supabase.co", "sb_secret_wrong"), "leafly", "tiktok", "trusted")
        self.assertIn("http 401", bad.problem)
        self.assertNotIn("sb_secret", bad.problem)


class ImportFiles(unittest.TestCase):
    """The files backend copied into Supabase once its keys arrive: every client, platform and motion, idempotent."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.fake = FakeSupabase()
        sm.HTTP[0] = self.fake
        self.dest = sm.SupabaseStore("https://abc.supabase.co", "sb_secret_test")

    def tearDown(self):
        sm.HTTP[0] = sm._http

    def two_runs(self, client, platform, motion):
        """Two made-up runs on the files backend; returns the memory as the files fold it."""
        files = sm.FileStore(self.home)
        for day, y in (("2026-10-30", (10, 6, 2)), ("2026-10-31", (10, 3, 1))):
            m = sm.Memory(files, client, platform, motion)
            r = sm.plan(CFG, pool(phrases=("one",)), {"serper": 4, "platform": 0}, m, day, client)
            d, res = fake_run(r["searches"], {'site:x.example "one" email': y})
            self.assertIsNone(sm.record(m, day, r["searches"], d, res, CFG)["save_problem"])
        return files.load(client, platform, motion)

    def test_every_file_is_copied_with_its_pages_and_their_own_run_ids(self):
        before = self.two_runs("leafly", "tiktok", "trusted")
        self.two_runs("leafly", "instagram", "ugc")
        report = sm.import_files(self.home, self.dest)
        self.assertEqual([(r["client"], r["platform"], r["motion"]) for r in report],
                         [("leafly", "instagram", "ugc"), ("leafly", "tiktok", "trusted")])
        self.assertTrue(all(r["error"] is None and r["runs"] == 2 for r in report))
        k3 = ("leafly", "tiktok", "trusted")  # the fake keeps every client's rows; read back this one's
        after = {"searches": [v for k, v in self.fake.searches.items() if k[:3] == k3],
                 "pages": [v for k, v in self.fake.pages.items() if k[:3] == k3]}
        key = lambda rows, f: sorted(tuple(str(x.get(k)) for k in f) for x in rows)
        self.assertEqual(key(after["searches"], sm.SEARCH_FIELDS), key(before["searches"], sm.SEARCH_FIELDS))
        self.assertEqual(key(after["pages"], sm.PAGE_FIELDS), key(before["pages"], sm.PAGE_FIELDS))
        self.assertEqual({p["run_id"] for p in after["pages"]}, {"2026-10-30", "2026-10-31"})

    def test_importing_twice_changes_nothing(self):
        self.two_runs("leafly", "tiktok", "trusted")
        sm.import_files(self.home, self.dest)
        once = (dict(self.fake.searches), dict(self.fake.pages))
        sm.import_files(self.home, self.dest)
        self.assertEqual((self.fake.searches, self.fake.pages), once)

    def test_a_dry_run_or_one_client_writes_only_what_it_says(self):
        self.two_runs("leafly", "tiktok", "trusted")
        self.two_runs("other", "tiktok", "trusted")
        report = sm.import_files(self.home, self.dest, dry_run=True)
        self.assertEqual(len(report), 2)
        self.assertFalse([c for c in self.fake.calls if c[2] is not None], "a dry run sends nothing")
        sm.import_files(self.home, self.dest, client="other")
        self.assertEqual({k[0] for k in self.fake.searches}, {"other"})

    def test_a_failed_save_is_reported_not_raised(self):
        self.two_runs("leafly", "tiktok", "trusted")
        self.fake.down = True
        report = sm.import_files(self.home, self.dest)
        self.assertIn("save_search_run", report[0]["error"])
        self.assertNotIn("sb_secret", report[0]["error"])

    def test_no_memory_files_means_nothing_to_copy(self):
        self.assertEqual(sm.import_files(self.home, self.dest), [])


class YouTubeShape(unittest.TestCase):
    """YouTube: one search budget (its own keyless search, paged by results_per_search), seed lanes planned by the
    seeds, and creators keyed by channel id."""

    def pool(self):
        q = [("keyword", "houseplant care vlog %d" % i, None) for i in range(6)]
        return q + [("competitor_collab", "%s review" % b, b) for b in BRANDS]

    def test_one_budget_named_for_youtube_with_the_competitor_slice(self):
        r = sm.plan(CFG, self.pool(), {"serper": 20}, sm.Memory(), "2026-10-30", "leafly", labels={"serper": "youtube search"})
        lanes = [p["lane"] for p in r["searches"]]
        self.assertEqual(lanes.count("competitor_collab"), 6)
        self.assertEqual(lanes.count("keyword"), 12, "six phrases, then their second page with the budget left over")
        lines = sm.plan_lines(r, {"serper": 20})
        self.assertIn("searches planned: youtube search 18 of budget 20", lines)
        self.assertTrue(any("2 youtube search searches unused" in n for n in r["notes"]), r["notes"])

    def test_seed_searches_are_recorded_and_shown_but_never_planned(self):
        m = memory()
        r = sm.plan(CFG, self.pool(), {"serper": 10}, m, "2026-10-30", "leafly", labels={"serper": "youtube search"})
        seeds = sm.fixed([("seed", "my best video title", "Seed One")], "seed lane: rotation through your top videos")
        picks = r["searches"] + seeds
        self.assertIn("seed lanes 1 (planned by the seeds)", sm.plan_lines(dict(r, searches=picks), {"serper": 10})[-1 - len(r["notes"])])
        d, res = fake_run(picks, {"my best video title": (25, 10, 4)})
        out = sm.record(m, "2026-10-30", picks, d, res, CFG)
        self.assertEqual(out["passed"], sum(1 for x in res if x["lane"] == "review"))
        row = memory(m.store.home).rows()[("seed", "my best video title")]
        self.assertEqual((row["source"], row["runs"][0]["new"], row["runs"][0]["passed"]), ("seed", 10, 4))
        r2 = sm.plan(CFG, self.pool(), {"serper": 40}, memory(m.store.home), "2026-10-31", "leafly")
        self.assertNotIn("my best video title", [p["text"] for p in r2["searches"]])

    def test_creators_keyed_by_channel_id(self):
        m = sm.Memory()
        r = sm.plan(CFG, self.pool(), {"serper": 7}, m, "2026-10-30", "leafly")
        kw = next(p for p in r["searches"] if p["lane"] == "keyword")
        d = {"candidates": {"UCaaa": {"queries": [[kw["lane"], kw["text"], kw["page"]]]}, "UCbbb": {"queries": [[kw["lane"], kw["text"], kw["page"]]]}},
             "queries": [{"lane": kw["lane"], "query": kw["text"], "hits": 2, "error": None, "page": kw["page"]}]}
        res = [{"handle": "plantfolk", "channel_id": "UCaaa", "lane": "review"}, {"handle": "UCbbb", "channel_id": "UCbbb", "lane": "skip_seen"}]
        out = sm.record(m, "2026-10-30", [kw], d, res, CFG)
        self.assertEqual((out["searches"][0]["new"], out["searches"][0]["passed"]), (1, 1))


AXES_CFG = {"client": "leafly", "lanes": {"keyword_post": ["houseplant care uk"]}, "search_axes": {
    "city": "leeds", "places": ["headingley", "chapel allerton", "kirkstall"],
    "moments": {"en": ["repotting day", "first plant"]}, "formats": ["week in my life", "vlog"],
    "calendar": {12: ["christmas cactus"]},
    "templates": {"platform_search": ["{moment} {place}"], "keyword_post": ['"{format}" "{place}"'], "keyword": ["{moment} tips"]}}}


class Axes(unittest.TestCase):
    def test_lists_combine_through_the_templates_and_keep_a_place(self):
        ph = sm.axes_phrases(AXES_CFG, "2026-10-30")
        self.assertEqual(len(ph["platform_search"]), 6)
        self.assertEqual(ph["platform_search"][:3], [("repotting day headingley", {"moment": "repotting day", "place": "headingley"}),
                                                     ("repotting day chapel allerton", {"moment": "repotting day", "place": "chapel allerton"}),
                                                     ("repotting day kirkstall", {"moment": "repotting day", "place": "kirkstall"})],
                         "the first phrases spread over every place")
        self.assertEqual(ph["keyword"], [], "a template without a place or the city is dropped: no market marker")
        self.assertIn(('"vlog" "kirkstall"', {"format": "vlog", "place": "kirkstall"}), ph["keyword_post"])

    def test_calendar_moments_join_in_their_month_only(self):
        self.assertFalse(any("christmas" in p for p, _ in sm.axes_phrases(AXES_CFG, "2026-10-30")["platform_search"]))
        self.assertIn("christmas cactus headingley", [p for p, _ in sm.axes_phrases(AXES_CFG, "2026-12-03")["platform_search"]])

    def test_lanes_add_generated_phrases_after_the_clients_own(self):
        lanes = sm.lanes(AXES_CFG, "2026-10-30")
        self.assertEqual(lanes["keyword_post"][0], "houseplant care uk")
        self.assertEqual(len(lanes["keyword_post"]), 1 + 6)
        self.assertEqual(sm.lanes({"lanes": {"keyword_post": ["a"]}}, "2026-10-30"), {"keyword_post": ["a"]}, "no lists: the lanes as they are")

    def test_generation_is_capped_per_lane(self):
        cfg = dict(AXES_CFG, search={"max_generated_per_lane": 4})
        self.assertEqual(len(sm.axes_phrases(cfg, "2026-10-30")["platform_search"]), 4)

    def test_explore_rotates_places_and_winners_spread_to_their_neighbours(self):
        pool = [("platform_search", p, None) for p, _ in sm.axes_phrases(AXES_CFG, "2026-10-30")["platform_search"]]
        m = sm.Memory()
        r = sm.plan(AXES_CFG, pool, {"platform": 3}, m, "2026-10-30", "leafly")
        self.assertEqual(sorted(p["axes"]["place"] for p in r["searches"]), ["chapel allerton", "headingley", "kirkstall"], "one run, every place")
        self.assertIn("never tried, from the client file's lists", r["searches"][0]["why"])
        d, res = fake_run(r["searches"], {"repotting day kirkstall": (30, 20, 8)})
        sm.record(m, "2026-10-30", r["searches"], d, res, AXES_CFG)
        r2 = sm.plan(AXES_CFG, pool, {"platform": 4}, m, "2026-10-31", "leafly")
        new = [p for p in r2["searches"] if p["bucket"] == "explore"]
        self.assertEqual(new[0]["text"], "first plant kirkstall", "the untried search that shares the winning place goes first")
        self.assertIn("prior", new[0]["why"])


class Recent(unittest.TestCase):
    def test_a_tried_search_comes_back_as_posted_this_week(self):
        pool = [("keyword_post", 'site:x.example "plants"', None), ("platform_search", "plants", None)]
        m = sm.Memory()
        r = sm.plan(CFG, pool, {"serper": 1, "platform": 1}, m, "2026-10-30", "leafly")
        d, res = fake_run(r["searches"], {'site:x.example "plants"': (10, 6, 2), "plants": (30, 10, 3)})
        sm.record(m, "2026-10-30", r["searches"], d, res, CFG)
        r2 = sm.plan(CFG, pool, {"serper": 4, "platform": 2}, m, "2026-10-31", "leafly")
        texts_ = [p["text"] for p in r2["searches"]]
        rt = 'site:x.example "plants" ' + sm.RECENT
        self.assertIn(rt, texts_)
        self.assertNotIn("plants " + sm.RECENT, texts_, "the platform's own search has no date filter here")
        p = next(p for p in r2["searches"] if p["text"] == rt)
        self.assertEqual((p["page"], p["recent"]), (1, True))
        self.assertIn("posted this week", p["why"])
        self.assertEqual(sm.split_recent(rt), ('site:x.example "plants"', True))
        self.assertEqual(sm.split_recent("plants"), ("plants", False))

    def test_a_worn_recent_search_rests_a_week_not_a_month(self):
        pool = [("keyword_post", 'site:x.example "plants"', None)]
        rt = 'site:x.example "plants" ' + sm.RECENT
        m = sm.Memory()
        for day in ("2026-10-01", "2026-10-02", "2026-10-03"):
            r = sm.plan(CFG, pool, {"serper": 2}, m, day, "leafly")
            d, res = fake_run(r["searches"], {rt: (10, 0, 0)})
            sm.record(m, day, r["searches"], d, res, CFG)
        self.assertEqual(m.rows()[("keyword_post", rt)]["status"], "paused")
        self.assertNotIn(rt, [p["text"] for p in sm.plan(CFG, pool, {"serper": 2}, m, "2026-10-05", "leafly")["searches"] if p["bucket"] != "tail"])
        back = [p for p in sm.plan(CFG, pool, {"serper": 2}, m, "2026-10-11", "leafly")["searches"] if p["text"] == rt]
        self.assertTrue(back and back[0]["revived"], "back after 7 days")

    def test_recent_can_be_switched_off(self):
        self.assertEqual(sm.recent_lanes({"search_axes": {"recent": False}}), ())
        self.assertEqual(sm.recent_lanes({"search_axes": {"recent": {"lanes": ["keyword"]}}}), ("keyword",))


class Outcomes(unittest.TestCase):
    def run_once(self, m):
        pool = [("keyword_post", 'site:x.example "plants"', None), ("keyword_post", 'site:x.example "pots"', None)]
        r = sm.plan(CFG, pool, {"serper": 2}, m, "2026-10-01", "leafly")
        r["searches"] = [p for p in r["searches"] if p["page"] == 1]
        d, res = fake_run(r["searches"], {'site:x.example "plants"': (5, 4, 4), 'site:x.example "pots"': (5, 2, 2)})
        sm.record(m, "2026-10-01", r["searches"], d, res, CFG)
        return {"date": "2026-10-01", "discovery": d, "results": res}

    def test_hubspot_outcomes_credit_the_search_that_found_the_creator(self):
        m = sm.Memory()
        run = self.run_once(m)
        plants = [h for h, c in run["discovery"]["candidates"].items() if c["queries"][0][1] == 'site:x.example "plants"']
        pots = [h for h, c in run["discovery"]["candidates"].items() if c["queries"][0][1] == 'site:x.example "pots"']
        contacts = [{"handles": {"tiktok": "@" + plants[0].upper()}, "status": "Negotiating"},
                    {"handles": {"tiktok": [plants[1]]}, "status": "New"},
                    {"handles": {"tiktok": pots[0]}, "status": "Archived", "history": {"reason": "Not a persona fit"}},
                    {"handles": {"instagram": pots[1]}, "status": "Active"}]
        tot = sm.outcomes(m, "tiktok", [run], contacts, "2026-10-20", CFG)
        self.assertEqual((tot["advanced"], tot["worked"], tot["rejected"]), (3, 1, 1))
        rows = m.rows()
        p1 = rows[("keyword_post", 'site:x.example "plants"')]["runs"][0]
        p2 = rows[("keyword_post", 'site:x.example "pots"')]["runs"][0]
        self.assertEqual((p1["advanced"], p1["worked"], p1["rejected"]), (2, 1, 0))
        self.assertEqual((p2["advanced"], p2["worked"], p2["rejected"]), (1, 0, 1))
        self.assertGreater(sm.score(rows[("keyword_post", 'site:x.example "plants"')]["runs"], "2026-10-20"),
                           sm.score(rows[("keyword_post", 'site:x.example "pots"')]["runs"], "2026-10-20") + 30, "a creator who worked lifts the search")
        self.assertEqual(sm.outcomes(m, "tiktok", [run], contacts, "2026-10-20", CFG)["pages"], 0, "the same outcomes twice change nothing")

    def test_outcomes_are_saved_and_hold_no_handle(self):
        home = tempfile.mkdtemp()
        m = memory(home)
        run = self.run_once(m)
        h = next(iter(run["discovery"]["candidates"]))
        m2 = memory(home)
        sm.outcomes(m2, "tiktok", [run], [{"handles": {"tiktok": h}, "status": "Contacted"}], "2026-10-02", CFG)
        self.assertIsNone(m2.save("2026-10-02"))
        rows = memory(home).rows()
        self.assertEqual(sum((r.get("worked") or 0) for row in rows.values() for r in row["runs"]), 1)
        with open(m.store.path("leafly", "x", "trusted"), encoding="utf-8") as f:
            self.assertNotIn(h, f.read())

    def test_pages_from_before_the_memory_get_their_outcomes(self):
        m = sm.Memory()
        pool = [("keyword_post", 'site:x.example "plants"', None)]
        m.seed_from_log(pool, [('site:x.example "plants"', "2026-09-01T10:00:00Z", 10)])
        disc = {"candidates": {"old1": {"entry_posts": [{"lane": "keyword_post", "query": 'site:x.example "plants"'}]}}}
        run = {"date": "2026-09-01", "discovery": disc, "results": [{"handle": "old1", "lane": "review"}]}
        sm.outcomes(m, "tiktok", [run], [{"handles": {"tiktok": "old1"}, "status": "Active"}], "2026-10-01", CFG)
        self.assertGreater(sm.score(m.rows()[("keyword_post", 'site:x.example "plants"')]["runs"], "2026-10-01"), 30)

    def test_youtube_creators_join_by_their_handle_through_the_channel_id(self):
        m = sm.Memory()
        m.add("keyword", "plants vlog", today="2026-10-01")
        m.page("keyword", "plants vlog", "2026-10-01", "2026-10-01", 1, 1, 1, 1, "x")
        run = {"date": "2026-10-01", "discovery": {"candidates": {"UCa": {"queries": [["keyword", "plants vlog", 1]]}}},
               "results": [{"handle": "plantfolk", "channel_id": "UCa", "lane": "review"}]}
        tot = sm.outcomes(m, "youtube", [run], [{"handles": {"youtube": "@PlantFolk"}, "status": "Contacted"}], "2026-10-05", CFG)
        self.assertEqual((tot["advanced"], tot["worked"]), (1, 1))

    def test_load_runs_reads_the_out_folder_and_skips_half_written_runs(self):
        import json as _json
        d = tempfile.mkdtemp()
        for day, ok in (("2026-10-01", True), ("2026-10-02", False), ("2026-01-01", True), ("notes", True)):
            os.makedirs(os.path.join(d, day))
            with open(os.path.join(d, day, "discovery.json"), "w") as f:
                _json.dump({"candidates": {}}, f)
            if ok:
                with open(os.path.join(d, day, "results.json"), "w") as f:
                    _json.dump({"results": []}, f)
        self.assertEqual([r["date"] for r in sm.load_runs(d, "2026-10-05", 120)], ["2026-10-01"])


class OutcomeValues(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(sm.verdict({"status": "Negotiating"}), "worked")
        self.assertEqual(sm.verdict({"status": "Disqualified"}), "rejected")
        self.assertEqual(sm.verdict({"status": "Paused", "history": {"reason": "Wrong location"}}), "rejected")
        self.assertIsNone(sm.verdict({"status": "New"}))

    def test_client_names_its_own_statuses(self):
        cfg = {"search": {"outcomes": {"worked": ["Reached out", "Live"], "rejected": ["Not a fit"]}}}
        self.assertEqual(sm.verdict({"status": "Live"}, cfg), "worked")
        self.assertEqual(sm.verdict({"status": "Not a fit"}, cfg), "rejected")
        self.assertIsNone(sm.verdict({"status": "Negotiating"}, cfg), "a replaced list drops the defaults")
        self.assertEqual(sm.verdict({"status": "Paused", "history": {"reason": "Failed screen"}}, cfg), "rejected",
                         "fit reasons not set keep their defaults")

    def test_empty_list_turns_a_level_off(self):
        cfg = {"search": {"outcomes": {"rejected": [], "fit_reasons": []}}}
        self.assertIsNone(sm.verdict({"status": "Disqualified"}, cfg))


if __name__ == "__main__":
    unittest.main()
