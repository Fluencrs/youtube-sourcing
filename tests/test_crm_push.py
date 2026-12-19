"""The CRM push: vetted creators into the CRM once, matched across platforms, cooldowns kept, nothing sent.
Offline: a fake CRM in memory stands in for HubSpot. Made-up creators and addresses.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import crm_match, crm_push, settings  # noqa: E402

NOW = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
TODAY = date(2026, 11, 20)
RUN = "2026-11-20"
URL = "https://crm.example/record/{id}"
PUSH_ON = {"crm": {"push": {"enabled": True, "owners": {"Alex Example": "501"}}}, "geo": {"markets": ["GB"]}}


class FakeCRM:
    """Contacts and notes in memory, answering the HubSpot calls the push makes, shaped like http.call."""

    def __init__(self, contacts=None):
        self.contacts = {str(c["id"]): {"id": str(c["id"]), "properties": dict(c["properties"])} for c in contacts or []}
        self.notes, self.assoc, self.calls, self.headers, self.next_id = {}, {}, [], [], 9000
        self.fail_once = set()  # paths that fail with HTTP 500 the next time
        self.rate_limit = 0

    def _id(self):
        self.next_id += 1
        return str(self.next_id)

    def __call__(self, url, headers=None, body=None, method=None, timeout=None):
        path = url.replace(crm_push.API, "")
        self.calls.append((method or ("POST" if body is not None else "GET"), path, body))
        self.headers.append(headers or {})
        if self.rate_limit:
            self.rate_limit -= 1
            return 429, {"_error": "slow down"}
        for p in list(self.fail_once):
            if re.match(p, path):
                self.fail_once.discard(p)
                return 500, {"_error": "server error"}
        if path == "/crm/v3/objects/contacts/search":
            out = [c for c in self.contacts.values() if any(all(self._match(c, f) for f in g["filters"]) for g in body["filterGroups"])]
            return 200, {"results": [{"id": c["id"], "properties": dict(c["properties"])} for c in out]}
        if path == "/crm/v3/objects/contacts" and method == "POST":
            e = (body["properties"].get("email") or "").lower()
            dup = next((c for c in self.contacts.values() if e and (c["properties"].get("email") or "").lower() == e), None)
            if dup:
                return 409, {"_error": '{"status":"error","message":"Contact already exists. Existing ID: %s"}' % dup["id"]}
            cid = self._id()
            self.contacts[cid] = {"id": cid, "properties": dict(body["properties"])}
            return 201, {"id": cid}
        m = re.match(r"^/crm/v3/objects/contacts/(\d+)$", path)
        if m and method == "PATCH":
            self.contacts[m.group(1)]["properties"].update(body["properties"])
            return 200, {"id": m.group(1)}
        if path == "/crm/v3/objects/notes":
            nid = self._id()
            self.notes[nid] = body["properties"]["hs_note_body"]
            for a in body["associations"]:
                self.assoc.setdefault(a["to"]["id"], []).append(nid)
            return 201, {"id": nid}
        m = re.match(r"^/crm/v4/objects/contacts/(\d+)/associations/notes$", path)
        if m:
            return 200, {"results": [{"toObjectId": n} for n in self.assoc.get(m.group(1), [])]}
        if path == "/crm/v3/objects/notes/batch/read":
            return 200, {"results": [{"id": i["id"], "properties": {"hs_note_body": self.notes[i["id"]]}} for i in body["inputs"] if i["id"] in self.notes]}
        return 404, {"_error": "not found"}

    @staticmethod
    def _match(c, f):
        v = (c["properties"].get(f["propertyName"]) or "").lower()
        want = f["value"].lower()
        return v == want if f["operator"] == "EQ" else want in re.split(r"[;,\s]+", v)

    def writes(self):
        return [(m, p) for m, p, _ in self.calls if (m, p) != ("POST", "/crm/v3/objects/contacts/search") and m != "GET" and not p.endswith("batch/read")]

    def notes_on(self, cid):
        return [self.notes[n] for n in self.assoc.get(cid, [])]


def creator(handle, verdict="advance", email=None, mgmt=None, also_on=None, views=4200, draft="Hey there,\n\nA made-up draft."):
    found = ([{"email": email, "accepted": True, "type": "personal"}] if email else []) + ([{"email": mgmt, "accepted": True, "type": "management"}] if mgmt else [])
    rec = {"handle": handle, "url": "https://www.tiktok.com/@%s" % handle, "email": email or mgmt, "emails_found": found,
           "email_meta": {"type": "management" if mgmt and not email else "personal"}, "stats": {"median_views_organic": views}, "also_on": also_on or []}
    c = {"handle": handle, "verdict": verdict, "draft": draft if verdict in ("advance", "human-review") else None, "also_on": also_on or [],
         "place": {"city": "Leeds", "country": "GB"}}
    return rec, c


def note_md(handle, draft=True):
    md = "# @%s - ADVANCE\n\n## Vetting note\n\n- **Verdict:** advance\n- **Why:** made-up reasons.\n" % handle
    if draft:
        md += "\n## OUTREACH DRAFT - NOT SENT\n\nSend via: email\nSubject: @%s x Leafly || Paid Partnership\nUnfilled: x\n\nHey there,\n\nA made-up draft.\n" % handle
    return md


class Base(unittest.TestCase):
    platform = "tiktok"

    def setUp(self):
        self.root, self.home = tempfile.mkdtemp(), tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {settings.HOME_ENV: self.home})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.home, ignore_errors=True)

    def stage(self, creators, brand="leafly", run=RUN, owner="Alex Example", snapshot=None, hours_old=1):
        d = os.path.join(self.root, "out", brand, run)
        os.makedirs(d, exist_ok=True)
        json.dump({"brand": brand, "owner": owner, "handoff": [r for r, _ in creators]}, open(os.path.join(d, "handoff.json"), "w"))
        json.dump({"brand": brand, "date": run, "creators": [c for _, c in creators]}, open(os.path.join(d, "stage5.json"), "w"))
        nd = os.path.join(self.root, "crm", brand, "notes")
        os.makedirs(nd, exist_ok=True)
        for _, c in creators:
            open(os.path.join(nd, "%s.md" % c["handle"]), "w").write(note_md(c["handle"], bool(c.get("draft"))))
        p = crm_match.path(self.root, settings.parse_key(brand)[0])
        os.makedirs(os.path.dirname(p), exist_ok=True)
        json.dump({"source": "hubspot", "taken": (NOW - timedelta(hours=hours_old)).strftime("%Y-%m-%dT%H:%M:%SZ"), "record_url": URL,
                   "contacts": snapshot or []}, open(p, "w"))

    def push(self, crm, cfg=None, apply=True, brand="leafly", run=RUN, platform=None, token="t"):
        return crm_push.push(self.root, brand, run, cfg or PUSH_ON, platform or self.platform, apply=apply, token=token, call=crm, today=TODAY, now=NOW)


class NewCreators(Base):
    def test_a_new_creator_lands_as_new_with_everything_and_one_note(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example")])
        crm = FakeCRM()
        rep = self.push(crm)
        self.assertEqual(rep["counts"], {"created": 1})
        (cid, c), = crm.contacts.items()
        p = c["properties"]
        self.assertEqual((p["partner_status"], p["creator_track"], p["hubspot_owner_id"]), ("New", "Trusted", "501"))
        self.assertEqual((p["handle_tiktok"], p["profile_url_tiktok"], p["median_views_tiktok"], p["email"]),
                         ("plantcorner", "https://www.tiktok.com/@plantcorner", "4200", "jo@plantcorner.example"))
        self.assertEqual(p["draft_first_email_subject"], "@plantcorner x Leafly || Paid Partnership")
        self.assertIn("A made-up draft.", p["draft_first_email"])
        notes = crm.notes_on(cid)
        self.assertEqual(len(notes), 1)
        self.assertIn("<strong>Verdict:</strong> advance", notes[0])
        self.assertIn("Creator sourcing push, ref", notes[0])
        self.assertTrue(os.path.exists(rep["report_path"]))

    def test_a_second_push_of_the_same_run_writes_nothing(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example"), creator("mossysam")])
        crm = FakeCRM()
        self.push(crm)
        before = len(crm.writes())
        rep = self.push(crm)
        self.assertEqual(len(crm.writes()), before, "a re-run must not write")
        self.assertEqual(len(crm.contacts), 2)
        self.assertEqual(sum(len(v) for v in crm.assoc.values()), 2)
        self.assertEqual({r["note"] for r in rep["creators"]}, {"already written"})

    def test_hold_and_reject_stay_local(self):
        self.stage([creator("a_hold", verdict="hold"), creator("a_reject", verdict="reject"), creator("a_review", verdict="human-review")])
        crm = FakeCRM()
        rep = self.push(crm)
        self.assertEqual([r["handle"] for r in rep["creators"]], ["a_review"])
        self.assertEqual(len(crm.contacts), 1)

    def test_owner_routing_by_track_and_market_comes_first(self):
        cfg = {"crm": {"push": {"enabled": True, "owners": {"Alex Example": "501"}, "routing": [{"track": "Trusted", "market": "GB", "owner": "777"}]}}}
        self.stage([creator("plantcorner")])
        crm = FakeCRM()
        self.push(crm, cfg)
        self.assertEqual(next(iter(crm.contacts.values()))["properties"]["hubspot_owner_id"], "777")

    def test_no_owner_stops_the_push_before_any_write(self):
        self.stage([creator("plantcorner")], owner="Someone Else")
        crm = FakeCRM()
        rep = self.push(crm)
        self.assertTrue(any("no CRM owner" in p for p in rep["problems"]))
        self.assertEqual(crm.writes(), [])
        self.assertFalse(rep["applied"])

    def test_a_manager_address_on_a_manager_contact_is_not_the_creators_email(self):
        snap = [{"id": "40", "name": "Leaf Agency", "emails": ["talent@leafagency.example"], "handles": {}, "role": "Talent manager", "status": None, "history": {}}]
        self.stage([creator("ali_grows", mgmt="talent@leafagency.example")], snapshot=snap)
        crm = FakeCRM()
        rep = self.push(crm)
        self.assertEqual(rep["counts"], {"created": 1})
        self.assertNotIn("email", next(iter(crm.contacts.values()))["properties"])

    def test_two_creators_with_one_agency_address_are_two_contacts_without_it(self):
        self.stage([creator("ali_grows", mgmt="talent@leafagency.example"), creator("bo_grows", mgmt="talent@leafagency.example")])
        crm = FakeCRM()
        rep = self.push(crm)
        self.assertEqual(rep["counts"], {"created": 2})
        self.assertFalse(any("email" in c["properties"] for c in crm.contacts.values()))

    def test_a_creator_the_crm_already_holds_by_email_is_matched_on_create(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example")])
        crm = FakeCRM([{"id": 70, "properties": {"email": "jo@plantcorner.example"}}])
        with mock.patch.object(crm_push.HubSpot, "search", lambda self, g, p: []):  # a search index that has not caught up yet
            rep = self.push(crm)
        self.assertEqual(len(crm.contacts), 1)
        self.assertEqual(rep["creators"][0]["result"], "matched on create")
        self.assertEqual(len(crm.notes_on("70")), 1)


class Existing(Base):
    def snap(self, status, **history):
        return [{"id": "11", "name": "Jo Fern", "emails": ["jo@plantcorner.example"], "handles": {"tiktok": ["plantcorner"]}, "status": status, "history": history}]

    def run_one(self, status, **history):
        self.stage([creator("plantcorner", email="jo@plantcorner.example")], snapshot=self.snap(status, **history))
        live = {"email": "jo@plantcorner.example", "handle_tiktok": "plantcorner", "partner_status": status, "hubspot_owner_id": "3"}
        live.update({crm_match.FIELDS[k]: v for k, v in history.items()})  # the live search reads the same history
        crm = FakeCRM([{"id": 11, "properties": live}])
        rep = self.push(crm)
        return crm, rep

    def test_a_creator_in_a_cooldown_gets_a_note_without_a_draft_and_nothing_else_changes(self):
        crm, rep = self.run_one("On hold", status_changed="2026-10-01")
        self.assertEqual(len(crm.contacts), 1)
        self.assertEqual(crm.contacts["11"]["properties"]["partner_status"], "On hold")
        self.assertEqual(crm.contacts["11"]["properties"]["hubspot_owner_id"], "3")
        note, = crm.notes_on("11")
        self.assertIn("Not created again", note)
        self.assertNotIn("A made-up draft", note)
        self.assertNotIn(("PATCH", "/crm/v3/objects/contacts/11"), crm.writes())
        self.assertFalse(rep["creators"][0]["draft_in_note"])

    def test_a_creator_due_for_a_reapproach_gets_the_draft_for_review(self):
        crm, rep = self.run_one("Inactive", status_changed="2026-01-10", reason="No capacity")
        note, = crm.notes_on("11")
        self.assertIn("Due for a re-approach: the draft below is for review, nothing was sent.", note)
        self.assertIn("A made-up draft", note)
        self.assertEqual(crm.contacts["11"]["properties"]["partner_status"], "Inactive")

    def test_never_and_in_the_pipeline_get_no_draft(self):
        cfg_never = {"crm": dict(PUSH_ON["crm"], reapproach={"reasons": {"Unreliable": {"action": "never"}}})}
        self.stage([creator("plantcorner", email="jo@plantcorner.example")], snapshot=self.snap("Inactive", status_changed="2025-01-01", reason="Unreliable"))
        crm = FakeCRM()
        self.push(crm, cfg_never)
        self.assertNotIn("A made-up draft", crm.notes_on("11")[0])
        for status in ("New", "Active"):
            os.remove(crm_push.ledger_path("leafly"))  # a fresh CRM each time, so a fresh ledger
            crm, _ = self.run_one(status)
            self.assertNotIn("A made-up draft", crm.notes_on("11")[0])

    def test_disqualified_waits_a_year_from_status_changed(self):
        self.assertEqual(crm_match.reapproach({"status": "Disqualified", "history": {"status_changed": "2026-03-01"}}, today=TODAY)["action"], "wait")
        self.assertEqual(crm_match.reapproach({"status": "Disqualified", "history": {"status_changed": "2025-10-01"}}, today=TODAY)["action"], "reapproach")
        crm, rep = self.run_one("Disqualified", status_changed="2026-06-01")
        self.assertEqual(len(crm.contacts), 1)
        self.assertNotIn("A made-up draft", crm.notes_on("11")[0])

    def test_five_known_creators_create_no_new_records(self):
        snap, live, cs = [], [], []
        for i in range(5):
            h, e = "known_%d" % i, "known%d@example.com" % i
            snap.append({"id": str(20 + i), "name": "", "emails": [e], "handles": {"tiktok": [h]}, "status": "Active", "history": {}})
            live.append({"id": 20 + i, "properties": {"email": e, "handle_tiktok": h, "partner_status": "Active"}})
            cs.append(creator(h, email=e))
        self.stage(cs, snapshot=snap)
        crm = FakeCRM(live)
        rep = self.push(crm)
        self.assertEqual(len(crm.contacts), 5)
        self.assertNotIn(("POST", "/crm/v3/objects/contacts"), crm.writes())
        self.assertEqual(rep["counts"], {"noted": 5})

    def test_a_contact_made_since_the_snapshot_is_found_by_the_live_search(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example")])  # an empty snapshot
        crm = FakeCRM([{"id": 12, "properties": {"handle_tiktok": "plantcorner", "partner_status": "New"}}])
        rep = self.push(crm)
        self.assertEqual(len(crm.contacts), 1)
        self.assertEqual(rep["creators"][0]["contact"], "12")

    def test_conflicts_and_shared_addresses_are_left_for_a_person(self):
        snap = [{"id": "1", "name": "", "emails": [], "handles": {"tiktok": ["plantcorner"]}, "status": "Active", "history": {}},
                {"id": "2", "name": "", "emails": ["jo@plantcorner.example"], "handles": {}, "status": "Active", "history": {}}]
        self.stage([creator("plantcorner", email="jo@plantcorner.example")], snapshot=snap)
        crm = FakeCRM()
        rep = self.push(crm)
        self.assertEqual(rep["creators"][0]["action"], "review")
        self.assertEqual(crm.writes(), [])


class CrossPlatform(Base):
    def test_the_same_creator_on_instagram_is_matched_not_created_again(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example")])
        crm = FakeCRM()
        self.push(crm)
        (cid, _), = crm.contacts.items()
        # the Instagram engine's run, later: the creator links back to their TikTok
        tt = [{"platform": "tiktok", "handle": "plantcorner", "label": "TikTok", "how": "profile link", "screened": True}]
        rec, c = creator("plant.corner", also_on=tt, views=9100)
        rec["url"] = "https://www.instagram.com/plant.corner/"
        shutil.rmtree(os.path.join(self.root, "out"))
        self.stage([(rec, c)], run="2026-11-21")
        rep = self.push(crm, run="2026-11-21", platform="instagram")
        self.assertEqual(len(crm.contacts), 1)
        self.assertEqual(rep["creators"][0]["contact"], cid)
        p = crm.contacts[cid]["properties"]
        self.assertEqual((p["handle_instagram"], p["median_views_instagram"], p["median_views_tiktok"]), ("plant.corner", "9100", "4200"))
        self.assertEqual(len(crm.notes_on(cid)), 2)
        self.assertIn("Found again by the Instagram sourcing run", crm.notes_on(cid)[1])

    def test_a_verified_link_pushed_by_another_engine_is_found_in_the_ledger(self):
        ig = [{"platform": "instagram", "handle": "plant.corner", "label": "Instagram", "how": "profile link", "screened": False}]
        self.stage([creator("plantcorner", also_on=ig)])
        crm = FakeCRM()
        self.push(crm)
        (cid, c), = crm.contacts.items()
        self.assertEqual(c["properties"]["handle_instagram"], "plant.corner")
        with mock.patch.object(crm_push.HubSpot, "search", lambda self, g, p: []):  # neither snapshot nor search knows it yet
            rec, cr = creator("plant.corner")
            shutil.rmtree(os.path.join(self.root, "out"))
            self.stage([(rec, cr)], run="2026-11-21")
            rep = self.push(crm, run="2026-11-21", platform="instagram")
        self.assertEqual(len(crm.contacts), 1)
        self.assertEqual(rep["creators"][0]["contact"], cid)

    def test_an_email_only_match_gets_a_note_but_no_fields_filled(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example")])
        crm = FakeCRM([{"id": 30, "properties": {"email": "jo@plantcorner.example", "handle_instagram": "plant.corner", "partner_status": "New"}}])
        rep = self.push(crm)
        self.assertEqual(rep["creators"][0]["action"], "note")
        self.assertNotIn("handle_tiktok", crm.contacts["30"]["properties"])
        self.assertEqual(len(crm.notes_on("30")), 1)

    def test_two_creators_of_one_batch_sharing_a_key_land_on_one_contact(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example"), creator("plantcorner2", email="jo@plantcorner.example")])
        crm = FakeCRM()
        self.push(crm)
        self.assertEqual(len(crm.contacts), 1)
        yt = [{"platform": "youtube", "handle": "plantcornertv", "label": "YouTube", "how": "profile link", "screened": False}]
        shutil.rmtree(os.path.join(self.root, "out"))
        self.stage([creator("fern_a", also_on=yt), creator("fern_b", also_on=yt)], run="2026-11-22")  # no email: only the ledger can tell
        rep = self.push(crm, run="2026-11-22")
        self.assertEqual(len(crm.contacts), 2)
        self.assertEqual([r["result"] for r in rep["creators"]], ["created", "noted"])


class Safety(Base):
    def test_only_reads_contacts_and_notes_may_be_called(self):
        for m, p in [("POST", "/marketing/v3/transactional/single-email/send"), ("POST", "/automation/v4/sequences/enrollments"),
                     ("POST", "/conversations/v3/conversations/threads/1/messages"), ("DELETE", "/crm/v3/objects/contacts/1"),
                     ("POST", "/crm/v3/objects/emails"), ("POST", "/crm/v3/objects/contacts/batch/archive")]:
            self.assertFalse(crm_push.allowed(m, p), p)
            with self.assertRaises(crm_push.Refused):
                crm_push.HubSpot("t", call=FakeCRM())._req(m, p)

    def test_every_call_a_push_makes_is_an_allowed_one(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example"), creator("mossysam")])
        crm = FakeCRM()
        self.push(crm)
        self.push(crm)
        self.assertTrue(crm.calls)
        self.assertTrue(all(crm_push.allowed(m, p) for m, p, _ in crm.calls))

    def test_the_push_stays_off_until_the_client_file_turns_it_on(self):
        self.stage([creator("plantcorner")])
        crm = FakeCRM()
        rep = self.push(crm, {"crm": {"push": {"owners": {"Alex Example": "1"}}}})
        self.assertIn("crm.push.enabled", rep["problems"][0])
        self.assertEqual(crm.writes(), [])

    def test_a_stale_or_missing_snapshot_stops_it(self):
        self.stage([creator("plantcorner")], hours_old=30)
        crm = FakeCRM()
        rep = self.push(crm)
        self.assertIn("30h old", " ".join(rep["problems"]))
        os.remove(crm_match.path(self.root, "leafly"))
        rep = self.push(crm)
        self.assertIn("no CRM snapshot", " ".join(rep["problems"]))
        self.assertEqual(crm.writes(), [])

    def test_without_a_token_it_only_plans(self):
        self.stage([creator("plantcorner")])
        rep = self.push(None, apply=False, token="")
        self.assertEqual(rep["creators"][0]["result"], "planned")
        self.assertEqual(rep["calls"], [])
        rep = self.push(None, apply=True, token="")
        self.assertIn(crm_push.TOKEN_ENV, " ".join(rep["problems"]))

    def test_the_token_is_read_from_the_environment_only(self):
        self.stage([creator("plantcorner")])
        crm = FakeCRM()
        with mock.patch.dict(os.environ, {crm_push.TOKEN_ENV: "env-token"}):
            crm_push.push(self.root, "leafly", RUN, PUSH_ON, "tiktok", apply=False, call=crm, today=TODAY, now=NOW)
        self.assertTrue(crm.headers)
        self.assertEqual({h["Authorization"] for h in crm.headers}, {"Bearer env-token"})

    def test_a_rate_limit_is_waited_out(self):
        self.stage([creator("plantcorner")])
        crm = FakeCRM()
        crm.rate_limit = 2
        with mock.patch.object(crm_push.time, "sleep", lambda s: None):
            rep = crm_push.push(self.root, "leafly", RUN, PUSH_ON, "tiktok", apply=True, token="t",
                                call=crm, today=TODAY, now=NOW)
        self.assertEqual(rep["counts"], {"created": 1})


class Crash(Base):
    def test_a_note_that_failed_is_written_on_the_next_push_and_the_contact_is_not_made_twice(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example")])
        crm = FakeCRM()
        crm.fail_once.add(r"^/crm/v3/objects/notes$")
        rep = self.push(crm)
        self.assertEqual(rep["creators"][0]["result"], "failed")
        self.assertEqual(len(crm.contacts), 1)
        rep = self.push(crm)
        self.assertEqual(rep["creators"][0]["result"], "resumed")
        self.assertEqual(len(crm.contacts), 1)
        self.assertEqual(sum(len(v) for v in crm.assoc.values()), 1)

    def test_a_contact_started_but_not_recorded_is_adopted_when_the_crm_shows_it(self):
        self.stage([creator("plantcorner")])
        led = crm_push.Ledger("leafly")
        led.write(kind="contact", key="contact:tiktok:plantcorner", state="pending", keys=[["tiktok", "plantcorner"]])
        crm = FakeCRM([{"id": 55, "properties": {"handle_tiktok": "plantcorner", "partner_status": "New"}}])
        rep = self.push(crm)
        self.assertEqual((rep["creators"][0]["result"], len(crm.contacts)), ("adopted", 1))
        self.assertEqual(len(crm.notes_on("55")), 1)
        self.assertIn("A made-up draft", crm.notes_on("55")[0])

    def test_a_contact_started_but_not_seen_in_the_crm_is_held_not_created_again(self):
        self.stage([creator("plantcorner")])
        crm_push.Ledger("leafly").write(kind="contact", key="contact:tiktok:plantcorner", state="pending", keys=[["tiktok", "plantcorner"]])
        crm = FakeCRM()
        rep = self.push(crm)
        self.assertEqual(rep["creators"][0]["result"], "hold")
        self.assertEqual(crm.contacts, {})

    def test_a_note_already_on_the_contact_is_not_written_again_when_the_ledger_lost_it(self):
        self.stage([creator("plantcorner", email="jo@plantcorner.example")])
        crm = FakeCRM()
        self.push(crm)
        os.remove(crm_push.ledger_path("leafly"))  # the ledger is gone; the CRM still has everything
        rep = self.push(crm)
        self.assertEqual(len(crm.contacts), 1)
        self.assertEqual(rep["creators"][0]["note"], "already on the contact")
        self.assertEqual(len(crm.notes_on(next(iter(crm.contacts)))), 1)


@unittest.skipUnless(os.path.exists(os.path.join(ROOT, "scripts", "crm_push.py")), "no scripts/crm_push.py in this public copy")
class Command(Base):
    def script(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("crm_push_script", os.path.join(ROOT, "scripts", "crm_push.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_the_command_plans_by_default_and_writes_only_with_apply(self):
        mod = self.script()
        self.stage([creator("plantcorner")])
        crm = FakeCRM()
        real = crm_push.push
        go = lambda *a, **k: real(*a, **dict(k, token="t", call=crm, today=TODAY, now=NOW))
        with mock.patch.object(mod, "ROOT", self.root), mock.patch.object(mod.settings, "load", lambda *a: PUSH_ON), \
                mock.patch.object(mod.crm_push, "push", go), mock.patch("builtins.print"):
            self.assertEqual(mod.main(["leafly", "--date", RUN]), 0)
            self.assertEqual(crm.contacts, {})
            self.assertEqual(mod.main(["leafly", "--date", RUN, "--apply"]), 0)
        self.assertEqual(len(crm.contacts), 1)


if __name__ == "__main__":
    unittest.main()
