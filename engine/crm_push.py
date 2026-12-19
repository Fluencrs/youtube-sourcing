"""Push a run's vetted creators into the client's CRM (HubSpot), once, after Stage 5. Nothing is ever sent.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core). Off unless the client file turns it on:

  crm:
    push:
      enabled: true          # the push may write to the CRM (scripts/crm_push.py --apply)
      auto: false            # true: the Stage 5 builder pushes right after writing the notes
      verdicts: [advance, human-review]
      status: New
      owners: {"Alex Example": "12345"}                      # the run owner's name -> CRM owner id
      routing: [{track: Trusted, market: GB, owner: "678"}]  # first match wins, before `owners`
      default_owner: "999"
      tracks: {trusted: Trusted, seeding: Seeding, blank_canvas: Blank canvas, ugc: UGC}

What it does, per creator with a pushed verdict:

1. Every key the run knows for them: this platform's handle, every account the identity store verified as
   theirs (also_on, never a possible match), every email found except management addresses.
2. Already pushed by any engine (the push ledger), in the CRM snapshot, or found by a live search of the CRM
   on any of those keys (on every platform)? Then they are matched, not created again.
3. A new creator: one contact, status New, owner, track, handle and profile link per verified platform,
   median views, email, draft subject and draft first email, and the vetting note attached.
4. A creator already in the CRM: one note on that contact, no new record. Status and owner are never changed.
   The draft goes in the note only when they are due for a re-approach (engine/crm_match.py cooldowns),
   marked for review. Empty handle, link and median-views fields for a platform the contact lacks are filled
   only when the match is certain (the same account, or one we created); nothing is ever overwritten.
   Shared management addresses and conflicts between contacts are listed for a person; nothing is written.
5. Written once: the push ledger (<CREATOR_SOURCING_HOME>/crm-push/<client>.jsonl, append-only, locked,
   shared by every engine) gets a pending line before each write and a done line after. A pending contact
   with no done line is never created again on its own: it is adopted when the CRM shows it, else held for a
   person. Every note carries its reference, and the contact's notes are checked for it before writing.
6. Never sent: the CRM client allows only contact search, create and update, note create and read, and the
   contact's note associations. Any other call (email, sequences, conversations) is refused in code.

The token comes from the environment only (HUBSPOT_PUSH_TOKEN: a private app with contact and note write).
"""
import hashlib
import html
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from . import crm_match, identity, settings
from .providers import http

try:
    import fcntl
except ImportError:  # Windows: no lock, the ledger is still append-only
    fcntl = None

API = "https://api.hubapi.com"
TOKEN_ENV = "HUBSPOT_PUSH_TOKEN"
NOTE_TO_CONTACT = 202  # HubSpot's own association type: note to contact
DEFAULTS = {"enabled": False, "auto": False, "verdicts": ["advance", "human-review"], "status": "New", "owners": {}, "routing": [],
            "default_owner": None, "tracks": {"trusted": "Trusted", "seeding": "Seeding", "blank_canvas": "Blank canvas", "ugc": "UGC"}}
# the only calls the push may make: reads, contact create/update, notes. Nothing that sends.
ALLOWED = [
    ("POST", re.compile(r"^/crm/v3/objects/contacts/search$")),
    ("POST", re.compile(r"^/crm/v3/objects/contacts$")),
    ("PATCH", re.compile(r"^/crm/v3/objects/contacts/\d+$")),
    ("POST", re.compile(r"^/crm/v3/objects/notes$")),
    ("POST", re.compile(r"^/crm/v3/objects/notes/batch/read$")),
    ("GET", re.compile(r"^/crm/v4/objects/contacts/\d+/associations/notes$")),
]
DRAFT_HEADING = "## OUTREACH DRAFT - NOT SENT"
REF = "Creator sourcing push, ref %s"


class Refused(Exception):
    """A CRM call outside ALLOWED."""


class CrmError(Exception):
    pass


class Exists(Exception):
    def __init__(self, contact_id):
        Exception.__init__(self, "contact exists: %s" % contact_id)
        self.contact_id = contact_id


def allowed(method, path):
    p = path.split("?", 1)[0]
    return any(m == method and rx.match(p) for m, rx in ALLOWED)


def options(cfg):
    o = dict(DEFAULTS)
    own = (((cfg or {}).get("crm") or {}).get("push")) or {}
    for k, v in own.items():
        o[k] = dict(o[k], **v) if isinstance(o.get(k), dict) and isinstance(v, dict) else v
    return o


# ---------------- the CRM client ----------------

class HubSpot:
    """The few HubSpot calls a push needs. call: http.call or a stand-in with the same shape (tests)."""

    def __init__(self, token, call=None, sleep=None, retries=3):
        self.token, self.call, self.sleep, self.retries = token, call or http.call, sleep or (lambda s: time.sleep(s)), retries
        self.log = []

    def _req(self, method, path, body=None):
        if not allowed(method, path):
            raise Refused("%s %s is not a call the push may make" % (method, path))
        for attempt in range(self.retries + 1):
            self.log.append((method, path))
            status, out = self.call(API + path, headers={"Authorization": "Bearer " + self.token}, body=body, method=method, timeout=30)
            if status == 429 and attempt < self.retries:  # rate limited: nothing was done, wait and ask again
                self.sleep(2 ** attempt)
                continue
            return status, out if isinstance(out, dict) else {}
        return status, out if isinstance(out, dict) else {}

    def search(self, groups, properties):
        """Contacts matching any of the filter groups (5 per request, HubSpot's limit)."""
        out = {}
        for i in range(0, len(groups), 5):
            body = {"filterGroups": groups[i:i + 5], "properties": properties, "limit": 100}
            status, page = self._req("POST", "/crm/v3/objects/contacts/search", body)
            if status != 200:
                raise CrmError("contact search failed (HTTP %s): %s" % (status, (page or {}).get("_error", "")[:160]))
            for r in page.get("results") or []:
                out[str(r["id"])] = r
        return list(out.values())

    def create_contact(self, properties):
        status, out = self._req("POST", "/crm/v3/objects/contacts", {"properties": properties})
        if status == 409:
            m = re.search(r"Existing ID:\s*(\d+)", (out or {}).get("_error", "") + json.dumps(out))
            if m:
                raise Exists(m.group(1))
        if status not in (200, 201) or not out.get("id"):
            raise CrmError("contact create failed (HTTP %s): %s" % (status, (out or {}).get("_error", "")[:160]))
        return str(out["id"])

    def update_contact(self, contact_id, properties):
        status, out = self._req("PATCH", "/crm/v3/objects/contacts/%s" % contact_id, {"properties": properties})
        if status != 200:
            raise CrmError("contact update failed (HTTP %s): %s" % (status, (out or {}).get("_error", "")[:160]))

    def create_note(self, contact_id, body_html, when_ms):
        body = {"properties": {"hs_note_body": body_html, "hs_timestamp": str(when_ms)},
                "associations": [{"to": {"id": str(contact_id)}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": NOTE_TO_CONTACT}]}]}
        status, out = self._req("POST", "/crm/v3/objects/notes", body)
        if status not in (200, 201) or not out.get("id"):
            raise CrmError("note create failed (HTTP %s): %s" % (status, (out or {}).get("_error", "")[:160]))
        return str(out["id"])

    def note_bodies(self, contact_id):
        status, out = self._req("GET", "/crm/v4/objects/contacts/%s/associations/notes" % contact_id)
        if status != 200:
            raise CrmError("reading the contact's notes failed (HTTP %s)" % status)
        ids = [str(r.get("toObjectId")) for r in out.get("results") or [] if r.get("toObjectId")]
        bodies = []
        for i in range(0, len(ids), 100):
            status, page = self._req("POST", "/crm/v3/objects/notes/batch/read", {"inputs": [{"id": x} for x in ids[i:i + 100]], "properties": ["hs_note_body"]})
            if status != 200:
                raise CrmError("reading the contact's notes failed (HTTP %s)" % status)
            bodies += [((r.get("properties") or {}).get("hs_note_body") or "") for r in page.get("results") or []]
        return bodies


# ---------------- the push ledger ----------------

def ledger_path(client):
    return os.path.join(settings.home(), "crm-push", "%s.jsonl" % client)


@contextmanager
def _locked(p):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".lock", "a") as lk:
        if fcntl:
            fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(lk, fcntl.LOCK_UN)


class Ledger:
    """What every engine has pushed for this client. Contacts by key and by every creator key; notes by reference."""

    def __init__(self, client):
        self.path = ledger_path(client)
        self.rows = []
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        self.rows.append(json.loads(line))
                    except ValueError:
                        continue

    def write(self, **row):
        row.setdefault("at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        with _locked(self.path):
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.rows.append(row)

    def contact_for(self, keys):
        """The CRM contact id a done contact line or link line holds for any of these keys, or None."""
        want = {tuple(k) for k in keys}
        for r in reversed(self.rows):
            if r.get("kind") in ("contact", "link") and r.get("state") == "done" and r.get("contact_id") and want & {tuple(k) for k in r.get("keys") or []}:
                return r["contact_id"]
        return None

    def pending_contact(self, key):
        states = [r.get("state") for r in self.rows if r.get("kind") == "contact" and r.get("key") == key]
        return bool(states) and states[-1] == "pending"

    def note_done(self, ref):
        return any(r.get("kind") == "note" and r.get("ref") == ref and r.get("state") == "done" for r in self.rows)

    def created_on(self, key, run_date):
        """True when this contact was created by the push of this run (a re-run picks up its unwritten note)."""
        return any(r.get("kind") == "contact" and r.get("key") == key and r.get("state") == "done" and r.get("date") == run_date for r in self.rows)


# ---------------- building the push ----------------

def creator_keys(platform, rec, c):
    """[(platform, handle)...] + [("email", address)...]: every key of this creator the run is sure of."""
    keys = [(platform, crm_match.norm_handle(platform, rec.get("handle")))]
    if platform == "youtube" and rec.get("channel_id"):
        keys.append(("youtube", crm_match.norm_handle("youtube", rec["channel_id"])))
    for x in (c.get("also_on") if c.get("also_on") is not None else rec.get("also_on")) or []:
        h = crm_match.norm_handle(x.get("platform"), x.get("handle")) if x.get("platform") in identity.PLATFORMS else None
        if h:
            keys.append((x["platform"], h))
    for e in emails(rec, management=False):
        keys.append(("email", crm_match.norm_email(e)))
    return [list(k) for k in dict.fromkeys(k for k in keys if k[1])]


def emails(rec, management=None):
    """Accepted emails found for a creator; management=False leaves out managers' and agencies' addresses."""
    out = []
    for e in rec.get("emails_found") or []:
        if e.get("accepted") and e.get("email") and (management is None or (e.get("type") == "management") == management):
            out.append(e["email"])
    if rec.get("email") and rec["email"] not in out and (management is None or ((rec.get("email_meta") or {}).get("type") == "management") == management):
        out.append(rec["email"])
    return out


def search_groups(f, keys):
    groups = []
    for kind, v in keys:
        if kind == "email":
            for i, prop in enumerate(f["emails"]):
                groups.append({"filters": [{"propertyName": prop, "operator": "EQ" if i == 0 else "CONTAINS_TOKEN", "value": v}]})
        else:
            for prop in f["handles"].get(kind, []):
                groups.append({"filters": [{"propertyName": prop, "operator": "EQ", "value": v}]})
            if kind in identity.URL:
                for prop in f["urls"].get(kind, []):
                    groups.append({"filters": [{"propertyName": prop, "operator": "EQ", "value": identity.URL[kind] % v}]})
    return groups


def owner_for(opts, track, market, run_owner):
    for r in opts.get("routing") or []:
        if (not r.get("track") or r["track"] == track) and (not r.get("market") or str(r["market"]).upper() == (market or "").upper()):
            return str(r["owner"])
    o = (opts.get("owners") or {}).get(run_owner or "") or opts.get("default_owner")
    return str(o) if o else None


def market_of(cfg, c):
    pl = c.get("place") or {}
    return pl.get("country") or ((cfg.get("geo") or {}).get("markets") or [None])[0]


def note_html(md, ref):
    """The vetting note as HTML for the CRM: paragraphs, list items, bold. Text only, escaped."""
    out = []
    for line in md.strip().splitlines():
        t = html.escape(line.strip())
        t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
        if not t:
            continue
        if t.startswith("#"):
            out.append("<p><strong>%s</strong></p>" % t.lstrip("#").strip())
        elif t.startswith("- "):
            out.append("<p>&bull; %s</p>" % t[2:])
        else:
            out.append("<p>%s</p>" % t)
    out.append("<p>%s</p>" % (REF % ref))
    return "".join(out)


def split_draft(md):
    """(vetting part, draft part or "") of a Stage 5 note."""
    i = md.find(DRAFT_HEADING)
    return (md, "") if i < 0 else (md[:i].rstrip() + "\n", md[i:])


def draft_subject(md):
    m = re.search(r"^Subject: (.+)$", split_draft(md)[1], re.M)
    return m.group(1).strip() if m else ""


def ref_for(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


class Push:
    """One run's push: plan() decides what happens to every creator, run(apply) does it."""

    def __init__(self, root, brand, run_date, cfg, platform, hub=None, today=None, now=None):
        self.root, self.brand, self.date, self.cfg, self.platform = root, brand, run_date, cfg or {}, platform
        self.client, self.motion = settings.parse_key(brand)
        self.hub, self.now = hub, now
        self.opts = options(self.cfg)
        self.f = crm_match.fields(self.cfg)
        self.snap = crm_match.load(root, self.client)
        self.today = today
        self.ledger = Ledger(self.client)
        self.items, self.problems, self.live = [], [], {}
        d = os.path.join(root, "out", brand, run_date)
        self.stage5 = _read_json(os.path.join(d, "stage5.json"))
        ho = _read_json(os.path.join(d, "handoff.json")) or {}
        self.handoff = {r["handle"]: r for r in ho.get("handoff") or []}
        self.run_owner = ho.get("owner") or ""
        self.track = (self.opts.get("tracks") or {}).get(self.motion) or self.motion

    # ---- checks before anything ----
    def check(self, apply):
        p = []
        if apply and not self.opts.get("enabled"):
            p.append("the client file does not turn the push on (crm.push.enabled)")
        if not self.stage5:
            p.append("no stage5.json for %s on %s: run Stage 5 first" % (self.brand, self.date))
        if not self.snap:
            p.append("no CRM snapshot at %s: read the CRM first (scripts/crm_snapshot.py)" % crm_match.path(self.root, self.client))
        else:
            age, limit = crm_match.age_hours(self.snap, self.now), ((self.cfg.get("crm") or {}).get("max_age_hours") or crm_match.DEFAULT_MAX_AGE_HOURS)
            if age is None or age > limit:
                p.append("the CRM snapshot is %s old (limit %dh): read the CRM again" % ("of unknown age" if age is None else "%.0fh" % age, limit))
        if apply and self.hub is None:
            p.append("%s is not set (a private app token with contact and note write, in your shell only)" % TOKEN_ENV)
        self.problems = p
        return p

    def creators(self):
        want = set(self.opts.get("verdicts") or [])
        for c in (self.stage5 or {}).get("creators") or []:
            if c.get("verdict") in want and c["handle"] in self.handoff:
                yield c, self.handoff[c["handle"]]

    def _note_md(self, handle):
        p = os.path.join(self.root, "crm", self.brand, "notes", "%s.md" % handle)
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as f:
            return f.read()

    # ---- the plan ----
    def plan(self):
        """Decide every creator; nothing is written. Each item: handle, action, why, contact, decision."""
        self.items = []
        props = crm_match.property_names(self.cfg) + [x for p in identity.PLATFORMS for x in self.f["median_views"].get(p, [])]
        owners_missing = []
        for c, r in self.creators():
            keys = creator_keys(self.platform, r, c)
            handles = {}
            for k, v in keys:
                if k != "email":
                    handles.setdefault(k, []).append(v)
            found = [v for k, v in keys if k == "email"]
            mgmt = emails(r, management=True)
            live = []
            if self.hub is not None:
                live = self.hub.search(search_groups(self.f, keys + [["email", crm_match.norm_email(e)] for e in mgmt]), props)
                for x in live:
                    self.live[str(x["id"])] = x
            snap = dict(self.snap or {"contacts": []})
            fresh = crm_match.snapshot_from_records(self.cfg, live, (self.snap or {}).get("record_url", ""))["contacts"]
            ids = {x["id"] for x in fresh}
            snap["contacts"] = [x for x in snap.get("contacts") or [] if x["id"] not in ids] + fresh
            dec = crm_match.Index(snap, self.cfg, self.today).check(handles, found + mgmt, mgmt)
            ours = self.ledger.contact_for(keys)
            key = "contact:%s:%s" % (self.platform, keys[0][1])
            md = self._note_md(c["handle"])
            item = {"handle": c["handle"], "verdict": c["verdict"], "keys": keys, "key": key, "decision": dec, "record": r, "creator": c, "md": md}
            if not md:
                item.update(action="skip", why="no vetting note in crm/%s/notes/" % self.brand)
            elif ours:
                known = next((m for m in dec.get("matches") or [] if m["contact_id"] == ours), None)
                ra = (known or {}).get("reapproach") or {}
                item.update(action="note", contact=ours, certain=True, draft=ra.get("action") == "reapproach", resume=self.ledger.created_on(key, self.date),
                            why="already pushed (contact %s): the same creator, matched on %s" % (ours, ", ".join("%s %s" % tuple(k) for k in keys)))
            elif dec["result"] == "net_new":
                if self.ledger.pending_contact(key):
                    item.update(action="hold", why="an earlier push started creating this contact and did not finish, and the CRM does not show it yet: check the CRM, then push again")
                else:
                    owner = owner_for(self.opts, self.track, market_of(self.cfg, c), self.run_owner)
                    if not owner:
                        owners_missing.append(c["handle"])
                    item.update(action="create", owner=owner, why=dec["why"])
            elif dec["result"] in ("conflict", "shared_email"):
                item.update(action="review", why=dec["why"], contacts=[m["contact_id"] for m in dec["matches"]])
            else:
                m = dec["matches"][0]
                ra = m.get("reapproach") or {}
                adopt = self.ledger.pending_contact(key) and m["contact_id"] in self.live
                item.update(action="note", contact=m["contact_id"], certain=adopt or dec["result"] in ("same_creator", "handle_only"),
                            draft=ra.get("action") == "reapproach", adopt=adopt,
                            why="%s; re-approach: %s - %s" % (dec["why"], ra.get("action"), ra.get("why") or ""))
            self.items.append(item)
        if owners_missing:
            self.problems.append("no CRM owner for track %s and run owner %r (crm.push.routing, owners or default_owner): %s" % (
                self.track, self.run_owner, ", ".join(owners_missing)))
        return self.items

    # ---- writing ----
    def _contact_props(self, item, owner):
        r, c, f = item["record"], item["creator"], self.f
        props = {f["status"]: self.opts.get("status") or "New", f["track"]: self.track, f["owner"]: owner}
        props.update(self._platform_props(item))
        # a manager's or agency's address is never the creator's own: it can sit on many creators (it stays in the note)
        mgr = {crm_match.norm_email(m["email"]) for m in item["decision"].get("managers") or []} | {crm_match.norm_email(e) for e in emails(r, management=True)}
        own = next((e for e in emails(r, management=False) if crm_match.norm_email(e) not in mgr), None)
        if own:
            props[f["emails"][0]] = own
        if c.get("draft"):
            props[f["draft_email"]] = c["draft"]
            props[f["draft_subject"]] = draft_subject(item["md"])
        return {k: v for k, v in props.items() if k and v not in (None, "")}

    def _platform_props(self, item):
        """Handle, profile link and median views for every platform this creator is verified on."""
        r, f, out = item["record"], self.f, {}
        views = (r.get("stats") or {}).get("median_views_organic")
        for k, v in item["keys"]:
            if k == "email" or k not in identity.PLATFORMS or (k == "youtube" and re.fullmatch(r"uc[a-z0-9_-]{22}", v)):  # a channel id is no handle
                continue
            for prop in f["handles"].get(k, [])[:1]:
                out.setdefault(prop, v)
            for prop in f["urls"].get(k, [])[:1]:
                out.setdefault(prop, r.get("url") if k == self.platform and r.get("url") else identity.URL[k] % v)
        for prop in f["median_views"].get(self.platform, [])[:1]:
            if views is not None:
                out[prop] = str(views)
        return out

    def _fill_empty(self, item):
        """Handle, link and median views for a platform the contact has no handle on yet: from a certain match only,
        only when the CRM was read live, and only into empty fields."""
        cur = (self.live.get(str(item["contact"])) or {}).get("properties")
        if not item.get("certain") or cur is None:
            return {}
        new = [p for p in identity.PLATFORMS if not any(cur.get(h) for h in self.f["handles"].get(p, []))]
        mine = {x for p in new for k in ("handles", "urls", "median_views") for x in self.f[k].get(p, [])}
        return {k: v for k, v in self._platform_props(item).items() if k in mine and cur.get(k) in (None, "")}

    def _existing_md(self, item):
        vet, draft = split_draft(item["md"])
        dec = item["decision"]
        head = ["Found again by the %s sourcing run on %s (%s). Not created again: %s." % (
            identity.LABEL.get(self.platform, self.platform), self.date, self.motion, item["why"])]
        if item.get("draft") and draft:
            return "\n".join(head + ["Due for a re-approach: the draft below is for review, nothing was sent.", ""]) + vet + "\n" + draft
        return "\n".join(head + ["No draft: %s." % ("in a cooldown or never re-approached" if dec.get("review") else "already in the pipeline"), ""]) + vet

    def _note(self, contact_id, md, item):
        ref = ref_for(self.client, self.platform, item["handle"], self.motion, self.date, contact_id)
        if self.ledger.note_done(ref):
            return "already written"
        self.ledger.write(kind="note", ref=ref, state="pending", contact_id=contact_id, handle=item["handle"], platform=self.platform, date=self.date)
        if not item.get("created_now") and any((REF % ref) in b for b in self.hub.note_bodies(contact_id)):
            self.ledger.write(kind="note", ref=ref, state="done", contact_id=contact_id, note_id=None, found=True)
            return "already on the contact"
        when = int((self.now or datetime.now(timezone.utc)).timestamp() * 1000)
        nid = self.hub.create_note(contact_id, note_html(md, ref), when)
        self.ledger.write(kind="note", ref=ref, state="done", contact_id=contact_id, note_id=nid)
        return "written"

    def run(self, apply=False):
        """Plan, and with apply write it. Returns the report. Stops before any write on a problem."""
        self.check(apply)
        if not self.problems or not apply:
            try:
                self.plan()
            except CrmError as e:
                self.problems.append(str(e))
        if apply and not self.problems:
            for item in self.items:
                try:
                    self._do(item)
                except (CrmError, Refused) as e:
                    item.update(result="failed", error=str(e))
        return self.report(apply)

    def _do(self, item):
        a = item["action"]
        if a == "create" and self.ledger.contact_for(item["keys"]):  # an earlier creator in this push was the same person
            item.update(action="note", contact=self.ledger.contact_for(item["keys"]), certain=True, draft=False,
                        why="the same creator as one created earlier in this push (a shared handle or email)")
            a = "note"
        if a == "create":
            self.ledger.write(kind="contact", key=item["key"], state="pending", keys=item["keys"], handle=item["handle"], platform=self.platform, date=self.date)
            try:
                cid = self.hub.create_contact(self._contact_props(item, item["owner"]))
                item.update(contact=cid, created_now=True, result="created")
                self.ledger.write(kind="contact", key=item["key"], state="done", contact_id=cid, keys=item["keys"], date=self.date)
                item["note"] = self._note(cid, item["md"], item)
            except Exists as e:  # the CRM had them after all (a search index can lag): matched, not created
                self.ledger.write(kind="link", key=item["key"], state="done", contact_id=e.contact_id, keys=item["keys"])
                item.update(action="note", contact=e.contact_id, certain=False, draft=False, result="matched on create",
                            why="the CRM already holds this email (contact %s)" % e.contact_id)
                item["note"] = self._note(e.contact_id, self._existing_md(item), item)
        elif a == "note":
            cid = item["contact"]
            if item.get("resume"):  # this run created the contact; only its note may be missing
                item.update(result="resumed")
                item["note"] = self._note(cid, item["md"], item)
                return
            if item.get("adopt"):  # the earlier push did create it: finish that one
                self.ledger.write(kind="contact", key=item["key"], state="done", contact_id=cid, keys=item["keys"], date=self.date, adopted=True)
                item.update(created_now=False, result="adopted")
                item["note"] = self._note(cid, item["md"], item)
                return
            fill = self._fill_empty(item)
            if fill:
                self.hub.update_contact(cid, fill)
            if not self.ledger.contact_for(item["keys"]) or fill:
                self.ledger.write(kind="link", key=item["key"], state="done", contact_id=cid, keys=item["keys"])
            item.update(result="noted", filled=sorted(fill))
            item["note"] = self._note(cid, self._existing_md(item), item)
        else:
            item["result"] = a

    def report(self, apply):
        url = (self.snap or {}).get("record_url") or ""
        rows = []
        for it in self.items:
            cid = it.get("contact")
            rows.append({"handle": it["handle"], "verdict": it["verdict"], "action": it["action"], "result": it.get("result") or ("planned" if not apply else it["action"]),
                         "contact": cid, "url": url.replace("{id}", str(cid)) if url and cid else "", "why": it.get("why"), "draft_in_note": bool(it.get("draft")),
                         "filled": it.get("filled") or [], "note": it.get("note"), "error": it.get("error"), "contacts": it.get("contacts") or []})
        counts = {}
        for r in rows:
            counts[r["result"]] = counts.get(r["result"], 0) + 1
        return {"brand": self.brand, "date": self.date, "platform": self.platform, "applied": bool(apply and not self.problems), "problems": self.problems,
                "counts": counts, "creators": rows, "calls": list(self.hub.log) if self.hub is not None else []}


def _read_json(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_report(root, brand, rep):
    p = os.path.join(root, "crm", brand, "push_%s.json" % rep["date"])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, ensure_ascii=False)
    return p


def lines(rep):
    L = ["== CRM push %s (%s, %s): %s" % (rep["brand"], rep["platform"], rep["date"], "written" if rep["applied"] else "plan only, nothing written")]
    L += ["  STOP: %s" % p for p in rep["problems"]]
    L.append("  " + ", ".join("%s %d" % kv for kv in sorted(rep["counts"].items())) if rep["counts"] else "  no creators to push")
    for r in rep["creators"]:
        L.append("  @%-24s %-8s %-18s %s%s" % (r["handle"], r["action"], r["result"], r["url"] or r["contact"] or "", " | " + r["error"] if r.get("error") else ""))
    return L


def push(root, brand, run_date, cfg, platform, apply=False, token=None, call=None, today=None, now=None):
    """The push for one run. The token comes from the environment unless given (tests)."""
    token = token if token is not None else os.environ.get(TOKEN_ENV, "")
    hub = HubSpot(token, call=call) if token else None
    rep = Push(root, brand, run_date, cfg, platform, hub, today, now).run(apply)
    if not rep["problems"]:
        rep["report_path"] = save_report(root, brand, rep)
    return rep


def auto(root, brand, run_date, cfg, platform):
    """Called by the Stage 5 builder: pushes when the client file sets crm.push.enabled and crm.push.auto."""
    o = options(cfg)
    if not (o.get("enabled") and o.get("auto")):
        return None
    rep = push(root, brand, run_date, cfg, platform, apply=True)
    for line in lines(rep):
        print(line)
    return rep
