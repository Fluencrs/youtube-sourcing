"""Email first, never email only: every drafted creator gets the email draft. Offline, made-up data.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import filters, stage5  # noqa: E402

L = dict(hi="Hey {n},", hi_anon="Hey there,", intro="I'm Sam from Leafly Pots.", bridge="Have you heard of Leafly Pots?", vp="Self-watering pots.",
         why="Why I'm reaching out: a paid collab that fits {c}.", rate="Happy to share ideas and a rate.", exclusivity="Any exclusivity with {b}?",
         close="No rush.", ps="PS - a starter pot on us.", subj="{h} x Leafly Pots || Paid Partnership", dm_ask="Open to ideas for {c}?",
         dm_close="No rush :)", unfilled="nothing")
PAIN = {"main": ("Repotting is messy.", "Leafly makes it clean.")}


def creator(email):
    r = {"handle": "plantcorner", "url": "https://example.com/plantcorner", "followers": 20000, "lanes": ["keyword"], "stats": {},
         "relationships": [], "flags": [], "domain_share": 1.0, "domain_share_history": 1.0, "score": 70}
    if email:
        r.update(email=email, email_meta={"type": "personal", "step": "bio", "source": "bio"})
    c = {"verdict": "advance", "why": "fits", "geo": "UK", "first": "Jo", "obs": "Loved the repotting video.", "pain": "main", "cfit": "your plant care series", "flags": []}
    return r, c


class Drafts(unittest.TestCase):
    def note(self, email):
        r, c = creator(email)
        return stage5.note("leafly", r, c, L, PAIN, "2026-01-01")

    def test_with_an_email_the_email_draft_is_addressed_to_it(self):
        md, text = self.note("jo@plantcorner.example")
        self.assertIn("Send via: email to jo@plantcorner.example", md)
        self.assertIn("Subject: @plantcorner x Leafly Pots", md)
        self.assertNotIn("NO EMAIL FOUND", md)
        self.assertIn("Loved the repotting video.", text)

    def test_without_an_email_the_same_email_draft_is_marked_needs_sourcing(self):
        md, text = self.note(None)
        self.assertIn("NO EMAIL FOUND - needs sourcing", md)
        self.assertIn("Subject: @plantcorner x Leafly Pots", md)
        self.assertEqual(text, self.note("jo@plantcorner.example")[1])  # the very same email text, ready for a sequence

    def test_the_dm_fallback_only_where_dms_exist(self):
        md, _ = self.note(None)
        if filters.PLATFORM == "youtube":
            self.assertIn("YouTube has no DMs", md)
            self.assertNotIn("fallback - only when no email", md)
        else:
            self.assertIn("DM fallback - only when no email can be found", md)

    def test_held_and_rejected_creators_get_no_draft(self):
        r, c = creator(None)
        for v in ("hold", "reject"):
            md, text = stage5.note("leafly", r, dict(c, verdict=v), L, PAIN, "2026-01-01")
            self.assertIsNone(text)
            self.assertNotIn("OUTREACH DRAFT", md)


class Rights(unittest.TestCase):
    """Usage rights come from the motion file through the client's settings."""

    def setUp(self):
        import tempfile
        from engine import settings
        self.settings = settings
        self.home = tempfile.mkdtemp()
        self.saved = os.environ.get(settings.HOME_ENV)
        os.environ[settings.HOME_ENV] = self.home
        self.client({})

    def tearDown(self):
        if self.saved is None:
            os.environ.pop(self.settings.HOME_ENV, None)
        else:
            os.environ[self.settings.HOME_ENV] = self.saved

    def client(self, extra):
        import yaml
        os.makedirs(os.path.join(self.home, "clients"), exist_ok=True)
        with open(self.settings.client_path("leafly"), "w") as f:
            yaml.safe_dump(dict({"company": "Leafly Pots", "platforms": {filters.PLATFORM: {}}}, **extra), f)

    def note(self, followers=20000, L_extra=None):
        r, c = creator("jo@plantcorner.example")
        r["followers"] = followers
        return stage5.note("leafly", r, c, dict(L, **(L_extra or {})), PAIN, "2026-01-01")

    def test_rights_stay_out_of_the_first_email_and_the_note_scales_by_tier(self):
        name = {"tiktok": "Spark Ads", "instagram": "partnership ad", "youtube": "ad rights"}[filters.PLATFORM]
        md, text = self.note(20000)
        self.assertNotIn("Scope would usually include", text)  # raised in the negotiation, not the first email
        self.assertIn("**Usage rights:** %s" % name, md)
        self.assertIn("inside the fee", md)
        md, _ = self.note(400000)
        self.assertIn("with the manager", md)

    def test_a_client_can_add_a_first_email_sentence(self):
        self.client({"usage_rights": {"line": {filters.PLATFORM: "We'd also love the option to boost it."}}})
        _, text = self.note()
        self.assertIn("Happy to share ideas and a rate.\n\nWe'd also love the option to boost it.", text)

    def test_a_client_can_switch_it_off(self):
        self.client({"usage_rights": {"off": True}})
        md, text = self.note()
        self.assertNotIn("**Usage rights:**", md)

    def test_a_builders_own_line_wins(self):
        _, text = self.note(L_extra={"rights": "We'd love to boost it too."})
        self.assertIn("We'd love to boost it too.", text)
        self.assertNotIn("Scope would usually include", text)



class SeedingDraft(unittest.TestCase):
    """The gifting first email (motions/seeding.yml), with the client's gift, form and bonus filled in."""

    def setUp(self):
        import tempfile
        from engine import settings
        self.settings = settings
        if "seeding" not in settings.motions(ROOT) or filters.PLATFORM == "youtube":
            self.skipTest("Seeding is not offered on this platform")
        self.home = tempfile.mkdtemp()
        self.saved = os.environ.get(settings.HOME_ENV)
        os.environ[settings.HOME_ENV] = self.home

    def tearDown(self):
        if self.saved is None:
            os.environ.pop(self.settings.HOME_ENV, None)
        else:
            os.environ[self.settings.HOME_ENV] = self.saved

    def client(self, seeding):
        import yaml
        os.makedirs(os.path.join(self.home, "clients"), exist_ok=True)
        with open(self.settings.client_path("leafly"), "w") as f:
            yaml.safe_dump({"company": "Leafly Pots", "website": "https://www.leafly.example", "outreach": {"vp": "Self-watering pots."},
                            "seeding": seeding, "platforms": {filters.PLATFORM: {}}}, f)

    def note(self):
        r, c = creator("jo@plantcorner.example")
        return stage5.note("leafly/seeding", r, c, {}, {}, "2026-01-01")

    def test_the_approved_email_with_the_clients_details(self):
        self.client({"gift": "a set of our self-watering pots", "onboarding_form": "https://leafly.example/creators",
                     "posting_bonus": {"amount": 25, "currency": "USD"}})
        md, text = self.note()
        self.assertIn("Subject: @plantcorner x Leafly Pots || Can we send you something?", md)
        for line in ("Hey Jo,", "Have you heard of Leafly Pots: leafly.example? Self-watering pots.",
                     "I'd love to send you a set of our self-watering pots to try, no strings attached: there's no pressure to post",
                     "I'm {{OPERATOR_NAME}} from Leafly Pots' creator partnerships team.",
                     "there's a small posting bonus on your first post to help get you started",
                     "your own affiliate link from day one", "It can also be the start of a fixed paid collab with us further down the line.",
                     "this short form (https://leafly.example/creators) sets up your link and takes your address, so we can send it to you in the post",
                     "It also explains how the posting bonus works",
                     "No rush either way - just let me know. :)"):
            self.assertIn(line, text)
        self.assertNotIn("!", text)
        self.assertNotIn("Scope would usually include", text)
        self.assertNotIn("$25", text)  # the amount and the terms live in the onboarding form
        self.assertNotIn("exclusivity", text)

    def test_the_exclusivity_question_when_the_builder_asks_it(self):
        self.client({"gift": "a set of our self-watering pots"})
        r, c = creator("jo@plantcorner.example")
        c["ask_exclusivity"] = "Rootsy"
        _, text = stage5.note("leafly/seeding", r, c, {}, {}, "2026-01-01")
        self.assertIn("One quick question: I can see you work with Rootsy. If there's an exclusivity in place, just let me know and I'll work around it.", text)
        self.assertLess(text.index("Rootsy"), text.index("No rush either way"))

    def test_an_observation_with_braces_goes_in_as_written(self):
        self.client({"gift": "a set of our self-watering pots"})
        r, c = creator("jo@plantcorner.example")
        c["obs"] = "Your caption {said} it best"
        _, text = stage5.note("leafly/seeding", r, c, {}, {}, "2026-01-01")
        self.assertIn("Your caption {said} it best", text)

    def test_what_the_client_has_not_set_up_stays_a_placeholder(self):
        self.client({})
        _, text = self.note()
        for token in ("{{GIFT}}", "{{ONBOARDING_FORM}}"):
            self.assertIn(token, text)


@unittest.skipUnless(os.path.exists(os.path.join(ROOT, "engine", "seeding.py")), "the seeding motion is not in this public copy")
class SeedingKeepsOffNiche(unittest.TestCase):
    """Seeding keeps a weak niche match that shows an email; Trusted never does."""

    def test_an_email_in_view_keeps_a_weak_match_under_seeding_only(self):
        from engine import seeding
        on = {"relevance_soft_with_email": True}
        self.assertTrue(seeding.keep_off_niche(on, ["Plant mum in Leeds. hi@jo.example"]))
        self.assertTrue(seeding.keep_off_niche(on, ["Plant mum in Leeds."], [{"email": "hi@jo.example"}]))
        self.assertIsNone(seeding.keep_off_niche(on, ["Plant mum in Leeds."]))
        self.assertIsNone(seeding.keep_off_niche({}, ["hi@jo.example"]))

    def test_possessive(self):
        from engine import seeding
        self.assertEqual((seeding.possessive("Leafly Pots"), seeding.possessive("Rootsy")), ("Leafly Pots'", "Rootsy's"))


if __name__ == "__main__":
    unittest.main()
