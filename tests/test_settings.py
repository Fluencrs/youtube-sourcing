"""The settings stack: client file, platform sections, old configs. Offline, made-up data.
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

from engine import filters, settings  # noqa: E402


def write(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        yaml.safe_dump(doc, f)


class Stack(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.root = tempfile.mkdtemp()
        self.saved = os.environ.get(settings.HOME_ENV)
        os.environ[settings.HOME_ENV] = self.home
        self.p = filters.PLATFORM
        self.other = next(x for x in settings.PLATFORMS if x != self.p)

    def tearDown(self):
        if self.saved is None:
            os.environ.pop(settings.HOME_ENV, None)
        else:
            os.environ[settings.HOME_ENV] = self.saved

    def test_platform_section_wins_and_dicts_merge(self):
        write(settings.client_path("leafly"), {"client": "leafly", "company": "Leafly Pots", "band": {"min_followers": 1000, "max_followers": 100000},
                                               "geo": {"markets": ["GB"]},
                                               "platforms": {self.p: {"band": {"max_followers": 250000}, "lanes": {"a": [1]}},
                                                             self.other: {"lanes": {"b": [2]}}}})
        d = settings.load(self.root, "leafly", self.p)
        self.assertEqual(d["band"], {"min_followers": 1000, "max_followers": 250000})
        self.assertEqual(d["lanes"], {"a": [1]})
        self.assertNotIn("platforms", d)
        where = {k: src for k, _, src in settings.explain(self.root, "leafly", self.p)}
        self.assertEqual(where["band.max_followers"], "client file, %s" % self.p)
        self.assertEqual(where["band.min_followers"], "client file")

    def test_the_client_file_wins_over_an_old_config(self):
        write(settings.legacy_path(self.root, "leafly"), {"company": "Old"})
        self.assertEqual(settings.load(self.root, "leafly", self.p)["company"], "Old")
        write(settings.client_path("leafly"), {"company": "New", "platforms": {self.p: {}}})
        self.assertEqual(settings.load(self.root, "leafly", self.p)["company"], "New")
        self.assertEqual(settings.source(self.root, "leafly", self.p), settings.client_path("leafly"))

    def test_lists_replace_and_todos_are_found(self):
        write(settings.client_path("leafly"), {"brand_terms": ["TODO"], "geo": {"markets": ["GB", "IE"]},
                                               "platforms": {self.p: {"geo": {"markets": ["GB"]}, "core_rx": "TODO"}}})
        d = settings.load(self.root, "leafly", self.p)
        self.assertEqual(d["geo"]["markets"], ["GB"])
        self.assertEqual(sorted(settings.todos(d)), ["brand_terms", "core_rx"])

    def test_no_settings_at_all_is_a_clear_error(self):
        with self.assertRaises(FileNotFoundError):
            settings.load(self.root, "nobody", self.p)

    def test_clients_lists_only_those_set_up_for_this_platform(self):
        write(settings.client_path("here"), {"platforms": {self.p: {}}})
        write(settings.client_path("elsewhere"), {"platforms": {self.other: {}}})
        os.makedirs(os.path.join(self.root, "config"))
        write(settings.legacy_path(self.root, "oldbrand"), {"company": "Old"})
        self.assertEqual(settings.brands(self.root, self.p), ["here", "oldbrand"])

    def test_a_client_is_set_up_once_and_each_platform_adds_only_its_part(self):
        tpl = {"company": "Leafly Pots", "core_rx": "TODO", "geo": {"markets": ["TODO"], "audience_target": {"min_share": 0.5}},
               "band": {"min_followers": 1000}, "lanes": {"x": ["TODO"]}}
        doc, added = settings.scaffold(tpl, self.p, "leafly")
        self.assertTrue(added)
        doc["core_rx"] = "repot|care guide"  # filled once, for every platform
        doc2, added2 = settings.scaffold(dict(tpl, core_rx="TODO"), self.other, "leafly", doc)
        self.assertTrue(added2)
        self.assertEqual(doc2["core_rx"], "repot|care guide")
        self.assertEqual(doc2["platforms"][self.other]["geo"], {"audience_target": {"min_share": 0.5}})
        self.assertEqual(doc2["geo"], {"markets": ["TODO"]})
        _, again = settings.scaffold(tpl, self.p, "leafly", doc2)
        self.assertFalse(again)

    def test_trusted_is_the_default_motion_and_sits_under_the_client_file(self):
        write(os.path.join(self.root, "motions", "trusted.yml"), {"common": {"saturated_deals": 8},
                                                                  "platforms": {self.p: {"band": {"min_followers": 1000, "max_followers": 100000}}}})
        write(settings.client_path("leafly"), {"company": "Leafly Pots", "platforms": {self.p: {"band": {"max_followers": 50000}}},
                                               "overrides": {"trusted": {"saturated_deals": 6}}})
        d = settings.load(self.root, "leafly", self.p)
        self.assertEqual(d["band"], {"min_followers": 1000, "max_followers": 50000})
        self.assertEqual(d["saturated_deals"], 6)
        where = {k: src for k, _, src in settings.explain(self.root, "leafly", self.p)}
        self.assertEqual(where["band.min_followers"], "motion trusted, %s" % self.p)
        self.assertEqual(where["saturated_deals"], "client override trusted")

    def test_an_unknown_motion_is_a_clear_error(self):
        write(settings.client_path("leafly"), {"platforms": {self.p: {}}})
        with self.assertRaises(FileNotFoundError):
            settings.load(self.root, "leafly", self.p, "ugc")

    def test_trusted_runs_keep_their_paths_and_other_motions_get_their_own(self):
        self.assertEqual(settings.run_key("leafly"), "leafly")
        self.assertEqual(settings.run_key("leafly", "trusted"), "leafly")
        self.assertEqual(settings.run_key("leafly", "ugc"), "leafly/ugc")
        self.assertEqual(settings.parse_key("leafly/ugc"), ("leafly", "ugc"))
        self.assertEqual(settings.parse_key("leafly"), ("leafly", "trusted"))

    def test_a_new_client_takes_its_motion_settings_from_the_motion_file(self):
        with open(os.path.join(ROOT, "config", "_template.yml")) as f:
            tpl = dict(yaml.safe_load(f), company="Leafly Pots", website="https://example.com")
        if settings.DEFAULT_MOTION not in settings.motions(ROOT):
            self.skipTest("no motion files in this engine")
        doc, _ = settings.scaffold(tpl, self.p, "leafly", skip=settings.MOTION_KEYS)
        self.assertFalse(set(settings.MOTION_KEYS) & set(doc["platforms"][self.p]))
        write(settings.client_path("leafly"), doc)
        d = settings.load(ROOT, "leafly", self.p)
        for k, v in tpl.items():  # what the engine's template says, motion settings included ...
            if k != "band":
                self.assertEqual(d.get(k), v, k)
        from engine import tiers  # ... except the size band: a new client's band is the span of its tiers (phase 3.1)
        self.assertEqual(d["band"], tiers.band(d["tiers"], d["tier_table"]))

    def test_every_motion_sets_every_number_the_engine_needs(self):
        """A new client takes its motion-owned settings from the motion file, so each motion must set every one
        Trusted sets, on each platform it is available on."""
        def own(name):
            with open(os.path.join(ROOT, "motions", name + ".yml")) as f:
                m = yaml.safe_load(f)
            return m, set(m.get("common") or {}) | set((m.get("platforms") or {}).get(self.p) or {})
        _, trusted = own(settings.DEFAULT_MOTION)
        for name in settings.motions(ROOT):
            m, keys = own(name)
            if m.get("available_on") and self.p not in m["available_on"]:
                continue
            missing = sorted((trusted & set(settings.MOTION_KEYS)) - keys - {"price_anchor", "management_first_from"})
            self.assertEqual(missing, [], "motions/%s.yml lacks %s on %s" % (name, missing, self.p))

    def test_seeding_is_not_offered_on_youtube(self):
        write(settings.client_path("leafly"), {"platforms": {self.p: {}}})
        if self.p == "youtube" and "seeding" in settings.motions(ROOT):
            with self.assertRaises(ValueError):
                settings.load(ROOT, "leafly", self.p, "seeding")

    def test_blank_canvas_is_not_offered_on_youtube(self):
        write(settings.client_path("leafly"), {"platforms": {self.p: {}}})
        if self.p == "youtube" and "blank_canvas" in settings.motions(ROOT):
            with self.assertRaises(ValueError):
                settings.load(ROOT, "leafly", self.p, "blank_canvas")

    def test_ugc_is_not_offered_on_youtube_yet(self):
        write(settings.client_path("leafly"), {"platforms": {self.p: {}}})
        if self.p == "youtube" and "ugc" in settings.motions(ROOT):
            with self.assertRaises(ValueError):
                settings.load(ROOT, "leafly", self.p, "ugc")

    def test_blank_canvas_runs_keep_their_own_files(self):
        self.assertEqual(settings.run_key("leafly", "blank_canvas"), "leafly/blank_canvas")

    def test_filters_load_builds_the_engine_config(self):
        with open(os.path.join(ROOT, "config", "_template.yml")) as f:
            tpl = yaml.safe_load(f)
        doc, _ = settings.scaffold(dict(tpl, company="Leafly Pots"), self.p, "leafly")
        doc["platforms"][self.p]["band"] = dict(doc["platforms"][self.p].get("band") or {}, min_followers=5)
        write(settings.client_path("leafly"), doc)
        c = filters.load(ROOT, "leafly")
        self.assertEqual((c.raw["company"], c.raw["band"]["min_followers"]), ("Leafly Pots", 5))


if __name__ == "__main__":
    unittest.main()
