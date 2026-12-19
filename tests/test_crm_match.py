"""Already in the CRM? Handles and emails against a CRM snapshot. Offline, made-up creators.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import crm_match  # noqa: E402

URL = "https://crm.example/record/{id}"
RECORDS = [
    {"id": 1, "properties": {"firstname": "Jo", "lastname": "Fern", "email": "jo.fern@gmail.com", "handle_instagram": "@Plant.Corner",
                             "partner_status": "Active", "creator_track": "Trusted"}},
    {"id": 2, "properties": {"firstname": "Sam", "email": "sam@moss.example", "handle_tiktok": "mossysam",
                             "profile_url_youtube": "https://www.youtube.com/@MossySamTV"}},
    {"id": 3, "properties": {"firstname": "Ali", "email": "talent@leafagency.example", "handle_tiktok": "ali_grows"}},
    {"id": 4, "properties": {"firstname": "Bo", "email": "talent@leafagency.example", "handle_tiktok": "bo_blooms"}},
    {"id": 5, "properties": {"firstname": "Test", "profile_url_tiktok": "https://tiktoktest.example", "handle_youtube": ""}},
]


def index():
    return crm_match.Index(crm_match.snapshot_from_records({}, RECORDS, URL))


class Snapshot(unittest.TestCase):
    def test_handles_and_urls_are_normalised_and_junk_links_dropped(self):
        snap = crm_match.snapshot_from_records({}, RECORDS, URL)
        by_id = {c["id"]: c for c in snap["contacts"]}
        self.assertEqual(by_id["1"]["handles"], {"instagram": ["plant.corner"]})
        self.assertEqual(by_id["2"]["handles"], {"tiktok": ["mossysam"], "youtube": ["mossysamtv"]})
        self.assertEqual(by_id["5"]["handles"], {})

    def test_property_names_cover_every_key(self):
        names = crm_match.property_names({})
        for n in ("email", "handle_tiktok", "profile_url_instagram", "partner_status"):
            self.assertIn(n, names)


class Matrix(unittest.TestCase):
    def test_nothing_known_is_net_new(self):
        d = index().check({"tiktok": "new_fern"}, ["new@fern.example"])
        self.assertEqual((d["result"], d["review"]), ("net_new", False))

    def test_handle_and_email_on_one_contact_is_the_same_creator(self):
        d = index().check({"instagram": "plant.corner"}, ["jo.fern@gmail.com"])
        self.assertEqual(d["result"], "same_creator")
        self.assertTrue(d["review"])
        self.assertEqual(d["matches"][0]["url"], "https://crm.example/record/1")

    def test_one_email_three_handles_finds_the_contact_by_email(self):
        # the creator could not get the same name on TikTok and YouTube; the email gives them away
        d = index().check({"tiktok": "plantcornerjo", "youtube": "PlantCornerTV"}, ["Jo.Fern+collabs@gmail.com"])
        self.assertEqual(d["result"], "email_only")
        self.assertEqual(d["matches"][0]["new_here"], ["TikTok @plantcornerjo", "YouTube @plantcornertv"])

    def test_a_known_handle_with_a_new_email_needs_review(self):
        d = index().check({"tiktok": "@MossySam"}, ["hello@mossysam.example"])
        self.assertEqual(d["result"], "handle_only")
        self.assertIn("hello@mossysam.example", d["matches"][0]["new_here"])

    def test_the_pre_run_check_needs_only_the_handle(self):
        self.assertEqual(index().known_handle("youtube", "https://www.youtube.com/@mossysamtv"), ["2"])
        self.assertEqual(index().known_handle("tiktok", "nobody_here"), [])

    def test_several_emails_one_known(self):
        d = index().check({"tiktok": "jo_on_tiktok"}, ["jo@other.example", "jofern@gmail.com"])
        self.assertEqual(d["result"], "email_only")

    def test_handle_on_one_contact_email_on_another_is_a_conflict(self):
        d = index().check({"tiktok": "mossysam"}, ["jo.fern@gmail.com"])
        self.assertEqual(d["result"], "conflict")
        self.assertEqual([m["contact_id"] for m in d["matches"]], ["1", "2"])

    def test_a_shared_management_email_proves_nothing(self):
        d = index().check({"tiktok": "cara_cacti"}, ["talent@leafagency.example"], management=["talent@leafagency.example"])
        self.assertEqual(d["result"], "conflict")  # two contacts carry it: listed for review, never merged
        one = crm_match.Index({"record_url": URL, "contacts": [{"id": "9", "emails": ["talent@leafagency.example"], "handles": {}}]})
        d = one.check({"tiktok": "cara_cacti"}, ["talent@leafagency.example"], management=["talent@leafagency.example"])
        self.assertEqual(d["result"], "shared_email")

    def test_the_note_links_every_match(self):
        lines = crm_match.note_lines(index().check({"tiktok": "mossysam"}, ["jo.fern@gmail.com"]))
        self.assertTrue(lines[0].startswith("**Already in the CRM: not created again (conflict).**"))
        self.assertTrue(lines[1].startswith("- **Re-approach:** review"))
        self.assertIn("https://crm.example/record/1", lines[2])
        self.assertIn("https://crm.example/record/2", lines[3])
        self.assertEqual(crm_match.note_lines(index().check({"tiktok": "brand_new"}, [])), [])


TODAY = date(2026, 10, 26)


def contact(status, **history):
    return {"id": "7", "status": status, "history": history}


class Reapproach(unittest.TestCase):
    def test_the_pipeline_and_partners_are_never_pitched(self):
        for status in ("New", "Contacted", "Negotiating", "Active", "Needs review", ""):
            self.assertEqual(crm_match.reapproach(contact(status, status_changed="2025-01-01"), today=TODAY)["action"], "skip", status)
        self.assertEqual(crm_match.reapproach(contact("On hold", live_deals="1", status_changed="2025-01-01"), today=TODAY)["action"], "skip")

    def test_the_cooldown_counts_from_status_changed(self):
        d = crm_match.reapproach(contact("Inactive – Influencer", reason="Unresponsive", status_changed="2026-06-01"), today=TODAY)
        self.assertEqual((d["action"], d["eligible_from"], d["story"]), ("wait", "2026-11-28", "no_reply"))
        d = crm_match.reapproach(contact("Inactive – Influencer", reason="Unresponsive", status_changed="2026-04-01"), today=TODAY)
        self.assertEqual(d["action"], "reapproach")

    def test_on_hold_waits_90_days(self):
        self.assertEqual(crm_match.reapproach(contact("On hold", status_changed="2026-08-10"), today=TODAY)["action"], "wait")
        self.assertEqual(crm_match.reapproach(contact("On hold", status_changed="2026-07-10"), today=TODAY)["action"], "reapproach")

    def test_recent_contact_holds_them_back(self):
        d = crm_match.reapproach(contact("On hold", status_changed="2026-01-01", last_contacted="2026-09-01T10:00:00Z"), today=TODAY)
        self.assertEqual((d["action"], d["eligible_from"]), ("wait", "2026-11-30"))

    def test_the_last_activity_date_is_ignored(self):
        # notes count as activity, so the agent's own vetting notes must never restart the clock
        d = crm_match.reapproach(contact("On hold", status_changed="2026-01-01", last_activity="2026-10-25"), today=TODAY)
        self.assertEqual(d["action"], "reapproach")
        self.assertNotIn("notes_last_updated", crm_match.property_names({}))
        self.assertIn("notes_last_contacted", crm_match.property_names({}))

    def test_a_completed_deal_with_no_reason_is_worked_before(self):
        d = crm_match.reapproach(contact("Inactive – Influencer", last_deal_won="1770000000000", status_changed="2026-02-01"), today=TODAY)
        self.assertEqual((d["action"], d["story"]), ("reapproach", "worked_before"))

    def test_no_date_means_a_person_decides(self):
        self.assertEqual(crm_match.reapproach(contact("On hold"), today=TODAY)["action"], "review")

    def test_the_client_file_can_add_rules_by_reason(self):
        cfg = {"crm": {"reapproach": {"reasons": {"Unreliable (missed quota etc.)": {"action": "never"}}, "cooldowns": {"On hold": 30}}}}
        d = crm_match.reapproach(contact("Inactive – Influencer", reason="Unreliable (missed quota etc.)", status_changed="2025-01-01"), cfg, TODAY)
        self.assertEqual(d["action"], "never")
        self.assertEqual(crm_match.reapproach(contact("On hold", status_changed="2026-09-20"), cfg, TODAY)["action"], "reapproach")
        self.assertEqual(crm_match.rules(cfg)["cooldowns"]["Inactive"], 180)  # the rest of the table stays

    def test_the_pre_run_check_lets_eligible_creators_through(self):
        snap = {"record_url": URL, "contacts": [
            {"id": "1", "handles": {"tiktok": ["fern_now"]}, "status": "Active", "history": {}},
            {"id": "2", "handles": {"tiktok": ["fern_then"]}, "status": "On hold", "history": {"status_changed": "2026-05-01"}},
            {"id": "3", "handles": {"tiktok": ["fern_soon"]}, "status": "On hold", "history": {"status_changed": "2026-10-01"}}]}
        ix = crm_match.Index(snap, today=TODAY)
        self.assertEqual(ix.pre_run("tiktok", "fern_now")[0], "skip")
        self.assertEqual(ix.pre_run("tiktok", "fern_then")[0], "reapproach")
        self.assertEqual(ix.pre_run("tiktok", "fern_soon")[0], "skip")
        self.assertEqual(ix.pre_run("tiktok", "someone_new"), ("new", None))


class Managers(unittest.TestCase):
    SNAP = {"record_url": URL, "contacts": [
        {"id": "20", "name": "Leaf Agency", "emails": ["talent@leafagency.example"], "handles": {}, "role": "Talent manager", "status": None},
        {"id": "21", "name": "Ali", "emails": ["ali@grows.example"], "handles": {"tiktok": ["ali_grows"]}, "role": "Creator", "status": "Active"}]}

    def test_a_manager_contact_never_makes_the_creator_a_duplicate(self):
        d = crm_match.Index(self.SNAP).check({"tiktok": "cara_cacti"}, ["talent@leafagency.example"])
        self.assertEqual((d["result"], d["review"]), ("net_new", False))
        self.assertEqual(d["managers"][0]["contact_id"], "20")

    def test_the_creator_check_still_runs_beside_the_manager(self):
        d = crm_match.Index(self.SNAP).check({"tiktok": "ali_grows"}, ["talent@leafagency.example"])
        self.assertEqual((d["result"], [m["contact_id"] for m in d["matches"]]), ("handle_only", ["21"]))
        self.assertEqual(d["managers"][0]["contact_id"], "20")

    def test_the_snapshot_reads_the_partner_role(self):
        snap = crm_match.snapshot_from_records({}, [{"id": 5, "properties": {"email": "a@b.example", "partner_role": "Talent manager"}}], URL)
        self.assertEqual(snap["contacts"][0]["role"], "Talent manager")


if __name__ == "__main__":
    unittest.main()
