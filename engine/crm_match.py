"""Is this creator already in the CRM? Handles and emails checked against a snapshot of the CRM, before a run
spends anything on them and again before anything is pushed.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core). Reads a snapshot file only; it never calls the CRM and never writes to it.

One creator can have one email and three handles (they could not get the same name everywhere), or
several emails, one per account. So handles and emails are both keys, and the check looks for any of
them on any contact:

  net_new       no handle and no email on any contact: the only creators a push may create
  same_creator  every hit is on one contact and a handle and an email both match it: the handle is
                mapped to that email, so this is the creator HubSpot already has
  handle_only   a handle matches a contact, the email does not (or the creator or contact has none)
  email_only    an email matches a contact, no handle does: likely the same person on another account
  shared_email  the matching email is a management or agency address, or sits on several contacts:
                it proves nothing about the person
  conflict      hits on two or more contacts: the CRM may already hold a duplicate

A manager's or agency's address on a manager contact (Partner role Talent manager) never makes the
creator a duplicate: the decision stays as it would be without it and lists the manager contact under
"managers", so a push links the creator to it (Represents) instead of creating another.

Anything but net_new needs review: no contact is created, the vetting note goes on the matching
contact(s), and every match carries the link to the record and the field that matched, so the
operator can decide whether to vet the creator again.

Snapshot (crm/<client>/known.json), written by whoever reads the CRM (Claude through the HubSpot
connector, or the HubSpot adapter with the client's token):

  {"source": "hubspot", "taken": "2026-10-26T09:00:00Z", "record_url": "https://.../record/0-1/{id}",
   "contacts": [{"id": "123", "name": "Jo Fern", "emails": ["jo@plantcorner.example"],
                 "handles": {"tiktok": ["plantcorner"], "instagram": ["plant.corner"]},
                 "status": "Active", "track": "Trusted", "owner": "39256350", "role": "Creator",
                 "history": {"status_changed": "2026-09-01", "last_contacted": "2026-08-20T10:00:00Z"}}]}
"""
import json
import os
import re
from datetime import datetime, timezone

from . import identity

PLATFORMS = identity.PLATFORMS
# HubSpot contact properties per key: the client file can replace these (`crm.fields`), so another CRM
# layout or another client's HubSpot works with the same check.
FIELDS = {
    "emails": ["email", "hs_additional_emails", "work_email", "billing_email"],
    "handles": {p: ["handle_%s" % p] for p in PLATFORMS},
    "urls": {p: ["profile_url_%s" % p] for p in PLATFORMS},
    "status": "partner_status", "track": "creator_track", "owner": "hubspot_owner_id", "role": "partner_role",
    # history, for the re-approach decision. Not the last activity date: it counts notes, so the vetting notes
    # a push adds would keep restarting the clock.
    "reason": "partner_inactive_reason", "status_changed": "status_changed_date", "last_contacted": "notes_last_contacted",
    "last_deal_won": "recent_deal_close_date", "deals": "num_associated_deals", "live_deals": "live_deals",
    "reliability": "reliability_pct",
    # written by a push (engine/crm_push.py), never read by the checks
    "median_views": {p: ["median_views_%s" % p] for p in PLATFORMS},
    "draft_subject": "draft_first_email_subject", "draft_email": "draft_first_email",
}
HISTORY = ("reason", "status_changed", "last_contacted", "last_deal_won", "deals", "live_deals", "reliability")
MANAGER_ROLES = ["Talent manager"]  # partner roles whose contact is a manager's, not a creator's (`crm.manager_roles`)

# Re-approach: a known creator can be approached again once their partner status has been unchanged for the
# cooldown (counted from Status changed) and nobody has contacted them for last_contacted_days. Creators in
# the pipeline or current and past partners under review are never pitched. Uncalibrated defaults; a client
# file replaces any part under `crm.reapproach`, and can add a rule per stop reason (`reasons`:
# {"after_days": N, "action": "reapproach" | "review" | "never"}). Even a re-approach waits for a person
# before anything is sent or pushed.
REAPPROACH = {
    "working": ["New", "Contacted", "Negotiating", "Active", "Needs review"],  # in the pipeline or a partner: note only
    # partner status (by prefix) -> days since Status changed; Disqualified: turned down for fit, looked at again after a year
    "cooldowns": {"On hold": 90, "Archived": 90, "Inactive": 180, "Disqualified": 365},
    "last_contacted_days": 90,
    "reasons": {},
    "stories": {  # what the re-approach draft acknowledges, by stop reason
        "Unresponsive": "no_reply", "No capacity": "timing", "Exclusivity": "exclusivity", "Not interested": "declined",
        "Price too high": "price", "Not a persona fit": "fit", "Failed screen": "fit", "Wrong location": "location",
        "Low performance": "performance",
    },
}
ORDER = ("same_creator", "handle_only", "email_only", "shared_email", "conflict")


def norm_handle(platform, h):
    """A handle as the CRM and the engines both write it: no @, no profile URL, lower case."""
    h = (h or "").strip()
    if "/" in h:
        ch = re.search(r"youtube\.com/channel/(UC[A-Za-z0-9_-]{20,})", h) if platform == "youtube" else None
        m = identity.URL_RX[platform].search(h)
        if ch:
            h = ch.group(1)  # a channel id: matched against the channel id a run discovers
        elif not m:
            return None  # a link that is not this platform's profile
        else:
            h = next(g for g in m.groups() if g)
    return h.lstrip("@").strip().lower() or None


def norm_email(e):
    """Lower case, no +tag; Gmail ignores dots, so they are dropped there too."""
    e = (e or "").strip().lower()
    if "@" not in e:
        return None
    user, dom = e.rsplit("@", 1)
    user = user.split("+", 1)[0]
    if dom in ("gmail.com", "googlemail.com"):
        user, dom = user.replace(".", ""), "gmail.com"
    return "%s@%s" % (user, dom) if user else None


def fields(cfg):
    f = dict(FIELDS)
    f.update(((cfg or {}).get("crm") or {}).get("fields") or {})
    return f


def property_names(cfg):
    """Every CRM property the snapshot needs, for the read."""
    f = fields(cfg)
    names = list(f["emails"]) + [f["status"], f["track"], f["owner"], f["role"], "firstname", "lastname"] + [f[k] for k in HISTORY if f.get(k)]
    for p in PLATFORMS:
        names += f["handles"].get(p, []) + f["urls"].get(p, [])
    return list(dict.fromkeys(names))


def snapshot_from_records(cfg, records, record_url, source="hubspot"):
    """The snapshot from raw CRM records ({"id", "properties"}), as a CRM search returns them."""
    f = fields(cfg)
    out = []
    for r in records:
        pr = r.get("properties") or {}
        emails = []
        for k in f["emails"]:
            emails += [e for e in re.split(r"[;,\s]+", pr.get(k) or "") if "@" in e]
        handles = {}
        for p in PLATFORMS:
            for k in f["handles"].get(p, []) + f["urls"].get(p, []):
                h = norm_handle(p, pr.get(k))
                if h and h not in handles.get(p, []):
                    handles.setdefault(p, []).append(h)
        name = " ".join(x for x in (pr.get("firstname"), pr.get("lastname")) if x)
        out.append({"id": str(r["id"]), "name": name, "emails": list(dict.fromkeys(emails)), "handles": handles,
                    "status": pr.get(f["status"]), "track": pr.get(f["track"]), "owner": pr.get(f["owner"]), "role": pr.get(f["role"]),
                    "history": {k: pr.get(f[k]) for k in HISTORY if f.get(k) and pr.get(f[k]) not in (None, "")}})
    return {"source": source, "taken": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "record_url": record_url, "contacts": out}


def path(root, client):
    return os.path.join(root, "crm", client, "known.json")


def load(root, client):
    """The client's snapshot, or None when the run has no CRM to check against."""
    p = path(root, client)
    return json.load(open(p)) if os.path.exists(p) else None


class Index:
    """Contacts by handle per platform and by email, with every contact a key appears on."""

    def __init__(self, snap, cfg=None, today=None):
        self.snap = snap or {"contacts": []}
        self.cfg, self.today = cfg or {}, today
        self.contacts = {c["id"]: c for c in self.snap["contacts"]}
        roles = ((self.cfg.get("crm") or {}).get("manager_roles")) or MANAGER_ROLES
        self.handle, self.email, self.manager_email = {}, {}, {}
        for c in self.snap["contacts"]:
            for p, h in _pairs(c.get("handles")):
                self.handle.setdefault((p, h), set()).add(c["id"])
            book = self.manager_email if c.get("role") in roles else self.email  # a manager's address is never the creator's
            for e in c.get("emails") or []:
                e = norm_email(e)
                if e:
                    book.setdefault(e, set()).add(c["id"])

    def url(self, cid):
        u = self.snap.get("record_url") or ""
        return u.replace("{id}", cid) if u else ""

    def known_handle(self, platform, handle):
        """The pre-run check: contact ids holding this handle (cheap, before any lookup)."""
        return sorted(self.handle.get((platform, norm_handle(platform, handle)), ()))

    def pre_run(self, platform, handle):
        """The handle check before any lookup: ("new" | "reapproach" | "skip", decision or None).
        A known creator past their cooldown goes on to be vetted again; everyone else known stops here."""
        ids = self.known_handle(platform, handle)
        if not ids:
            return "new", None
        if len(ids) > 1:
            return "skip", {"action": "review", "why": "the handle sits on %d contacts" % len(ids)}
        d = reapproach(self.contacts[ids[0]], self.cfg, self.today)
        return ("reapproach" if d["action"] in ("reapproach", "review") else "skip"), d

    def check(self, handles, emails=(), management=()):
        """The decision for one creator. handles: {platform: handle or [handles]}; emails: every address found for them;
        management: those of them that are a manager's or agency's address."""
        mgmt = {norm_email(e) for e in management}
        hits = {}  # contact id -> list of (kind, label)
        for p, h in _pairs(handles):
            for cid in self.known_handle(p, h):
                hits.setdefault(cid, []).append(("handle", "%s handle @%s" % (identity.LABEL.get(p, p), h)))
        shared, managers = False, []
        for e in emails or ():
            ne = norm_email(e)
            for cid in sorted(self.manager_email.get(ne, ())):  # listed for the push to link, never a creator match
                c = self.contacts.get(cid, {})
                managers.append({"contact_id": cid, "url": self.url(cid), "name": c.get("name") or "", "email": e})
            ids = self.email.get(ne, ())
            if ids and (ne in mgmt or len(ids) > 1):
                shared = True
            for cid in ids:
                hits.setdefault(cid, []).append(("email", "email %s%s" % (e, " (management address)" if ne in mgmt else "")))
        if not hits:
            return {"result": "net_new", "review": False, "matches": [], "managers": managers,
                    "why": "no handle or email of this creator is in the CRM" + (" (their manager is)" if managers else "")}
        if len(hits) > 1:
            result, why = "conflict", "handles or emails of this creator sit on %d different contacts: the CRM may already hold a duplicate" % len(hits)
        else:
            kinds = {k for k, _ in next(iter(hits.values()))}
            if shared and kinds == {"email"}:
                result, why = "shared_email", "only a shared or management email matches: it proves nothing about the person"
            elif kinds == {"handle", "email"}:
                result, why = "same_creator", "a handle and an email both match one contact: this creator is already in the CRM"
            elif kinds == {"handle"}:
                result, why = "handle_only", "a handle matches, the email does not: same account, check the address on the contact"
            else:
                result, why = "email_only", "the email matches, no handle does: likely the same person on another account"
        matches = []
        for cid, on in sorted(hits.items()):
            c = self.contacts.get(cid, {})
            matches.append({"contact_id": cid, "url": self.url(cid), "name": c.get("name") or "", "status": c.get("status"),
                            "track": c.get("track"), "owner": c.get("owner"), "matched_on": [label for _, label in on],
                            "new_here": _new_here(c, handles, emails), "reapproach": reapproach(c, self.cfg, self.today)})
        one = matches[0]["reapproach"] if result not in ("conflict", "shared_email") else {"action": "review", "why": why, "story": None}
        return {"result": result, "review": True, "matches": matches, "managers": managers, "why": why, "reapproach": one}


def _date(v):
    """A CRM date or datetime (ISO text or epoch milliseconds) as a date, or None."""
    if v in (None, ""):
        return None
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            return datetime.fromtimestamp(int(v) / 1000, timezone.utc).date()
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")[:25]).date()
    except ValueError:
        return None


def rules(cfg):
    r = {k: (dict(v) if isinstance(v, dict) else v) for k, v in REAPPROACH.items()}
    own = ((cfg or {}).get("crm") or {}).get("reapproach") or {}
    for k, v in own.items():
        r[k] = dict(r[k], **v) if isinstance(r.get(k), dict) and isinstance(v, dict) else v  # tables merge key by key
    return r


def reapproach(contact, cfg=None, today=None):
    """May this known creator be approached again, and when? {"action", "why", "story", "eligible_from",
    "status_changed", "last_contacted", "reason"}. action: skip (in the pipeline, a partner, or a live deal),
    wait (cooldown not over, or contacted recently), reapproach, review (a person decides), never.
    story tells the draft what happened before (worked_before, no_reply, timing, exclusivity, declined, price,
    fit, location, performance, spoke_before)."""
    from datetime import date, timedelta
    today = today or date.today()
    R, h = rules(cfg), contact.get("history") or {}
    status, reason = contact.get("status") or "", h.get("reason")
    changed, contacted = _date(h.get("status_changed")), _date(h.get("last_contacted"))
    story = R["stories"].get(reason) or ("worked_before" if not reason and _date(h.get("last_deal_won")) else "spoke_before")
    base = {"reason": reason, "story": story, "status_changed": changed.isoformat() if changed else None,
            "last_contacted": contacted.isoformat() if contacted else None}
    try:
        live = float(h.get("live_deals") or 0) > 0
    except (TypeError, ValueError):
        live = False
    if live or not status or status in R["working"]:
        return dict(base, action="skip", story=None, eligible_from=None,
                    why="never pitched: %s" % ("a live deal" if live else "status %s" % status if status else "no partner status (treated as New)"))
    prefix = next((p for p in sorted(R["cooldowns"], key=len, reverse=True) if status.startswith(p)), None)
    if prefix is None:
        return dict(base, action="review", eligible_from=None, why="status '%s' has no cooldown rule" % status)
    days, action, src = R["cooldowns"][prefix], "reapproach", "status '%s'" % status
    own = R["reasons"].get(reason) if reason else None
    if own:
        days, action, src = own.get("after_days", days), own.get("action", action), "%s, reason '%s'" % (src, reason)
    if action == "never":
        return dict(base, action="never", story=None, eligible_from=None, why="never re-approached: %s" % src)
    if not changed:
        return dict(base, action="review", eligible_from=None, why="%s, but no Status changed date to count from" % src)
    due = changed + timedelta(days=days or 0)
    lc_days = R["last_contacted_days"]
    if contacted and contacted + timedelta(days=lc_days) > due:
        due = contacted + timedelta(days=lc_days)
    if today < due:
        return dict(base, action="wait", eligible_from=due.isoformat(),
                    why="%s: %d days from Status changed %s%s, eligible from %s" % (
                        src, days, changed.isoformat(), " and last contacted %s" % contacted.isoformat() if contacted else "", due.isoformat()))
    return dict(base, action=action, eligible_from=due.isoformat(),
                why="%s: %d days since Status changed (cooldown %d), %s" % (
                    src, (today - changed).days, days, "last contacted %d days ago" % (today - contacted).days if contacted else "never contacted"))


def _pairs(handles):
    """(platform, handle) pairs from {platform: handle or [handles]}, normalised."""
    for p, hs in (handles or {}).items():
        for h in hs if isinstance(hs, (list, tuple)) else [hs]:
            h = norm_handle(p, h)
            if h:
                yield p, h


def _new_here(contact, handles, emails):
    """What the run found that the contact does not have yet: handles on other platforms, other emails."""
    have_h = set(_pairs(contact.get("handles")))
    have_e = {norm_email(e) for e in contact.get("emails") or []}
    out = ["%s @%s" % (identity.LABEL.get(p, p), h) for p, h in _pairs(handles) if (p, h) not in have_h]
    out += [e for e in emails or () if norm_email(e) not in have_e]
    return out


def note_lines(decision):
    """The lines a vetting note opens with when the creator is already in the CRM."""
    if not decision or not decision.get("review"):
        return []
    L = ["**Already in the CRM: not created again (%s).** %s." % (decision["result"].replace("_", " "), decision["why"][0].upper() + decision["why"][1:])]
    ra = decision.get("reapproach") or {}
    if ra.get("action"):
        L.append("- **Re-approach:** %s - %s" % (ra["action"], ra.get("why") or ""))
    for m in decision.get("managers") or []:
        L.append("- Manager contact: %s%s (%s): link with Represents, never a match on its own" % (m["name"] or m["contact_id"], " (%s)" % m["url"] if m["url"] else "", m["email"]))
    for m in decision["matches"]:
        L.append("- %s%s - matched on %s%s%s" % (m["name"] or "contact %s" % m["contact_id"], " (%s)" % m["url"] if m["url"] else "",
                                                ", ".join(m["matched_on"]), "; status %s" % m["status"] if m.get("status") else "",
                                                "; new in this run: %s" % ", ".join(m["new_here"]) if m["new_here"] else ""))
    return L


# ---------------- inside a run ----------------

DEFAULT_MAX_AGE_HOURS = 12
SKIP_LANE = "skip_crm"


def age_hours(snap, now=None):
    t = _date_time(snap.get("taken")) if snap else None
    if not t:
        return None
    return ((now or datetime.now(timezone.utc)) - t).total_seconds() / 3600.0


def _date_time(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


class RunGate:
    """The CRM check inside a run, read only. before() runs on a discovered handle before any lookup;
    after() on a creator who passed every free gate, with every email found, before the paid deep check.
    A creator already in the CRM leaves the run in lane skip_crm, unless they are due for a re-approach:
    then they go on, flagged, with the decision on the record. Without a snapshot it does nothing, unless the
    client file sets crm.required, in which case problem() stops the run."""

    def __init__(self, root, client, cfg, platform, today=None, now=None):
        self.cfg, self.platform = cfg or {}, platform
        self.settings = (self.cfg.get("crm") or {})
        self.snap = load(root, client)
        self.path = path(root, client)
        self.now = now
        self.ix = Index(self.snap, self.cfg, today) if self.snap else None
        self.found, self.due = [], {}

    def problem(self):
        """Why the run must not start, or None. Only when the client file sets crm.required."""
        if not self.settings.get("required"):
            return None
        if not self.snap:
            return "no CRM snapshot at %s: read the CRM first (scripts/crm_snapshot.py), then run again" % self.path
        age, limit = age_hours(self.snap, self.now), self.settings.get("max_age_hours", DEFAULT_MAX_AGE_HOURS)
        if age is None or age > limit:
            return "the CRM snapshot is %s old (limit %dh): read the CRM again (scripts/crm_snapshot.py)" % (
                "of unknown age" if age is None else "%.0fh" % age, limit)
        return None

    def status(self):
        if not self.ix:
            return "CRM check off (no snapshot)"
        return "CRM check on: %d contacts, snapshot %s (%.1fh old)" % (len(self.ix.contacts), self.snap.get("taken"), age_hours(self.snap, self.now) or 0)

    def _row(self, handle, decision, stage):
        m = (decision.get("matches") or [{}])[0] if decision.get("matches") else {}
        ra = decision.get("reapproach") or {}
        self.found.append({"handle": handle, "stage": stage, "result": decision.get("result"), "matched_on": m.get("matched_on"),
                           "contact": m.get("url") or m.get("contact_id"), "status": m.get("status"),
                           "reapproach": ra.get("action"), "eligible_from": ra.get("eligible_from"), "why": decision.get("why")})

    def _skip(self, base, decision, stage):
        self._row(base.get("handle"), decision, stage)
        m = (decision.get("matches") or [{}])[0] if decision.get("matches") else {}
        ra = decision.get("reapproach") or {}
        reason = "in_crm:%s, %s%s; %s" % (decision.get("result"), ", ".join(m.get("matched_on") or []) or "handle",
                                          " (%s)" % m["url"] if m.get("url") else "", ra.get("why") or decision.get("why"))
        return dict(base, lane=SKIP_LANE, reason=reason, crm=decision)

    def before(self, cand, snippet_emails=()):
        """A skip record for a discovered handle (and any email seen in the search results) already in the
        CRM, or None to go on. A creator due for a re-approach goes on; after() flags them."""
        if not self.ix:
            return None
        h = cand.get("handle")
        emails = [e.get("email") if isinstance(e, dict) else e for e in snippet_emails or ()]
        dec = self.ix.check({self.platform: h}, [e for e in emails if e])
        if not dec["review"]:
            return None
        if self._all_due(dec):
            self.due[h] = dec
            return None
        return self._skip({"handle": h, "lanes": sorted(set(cand.get("lanes") or []))}, dec, "discovery")

    def _all_due(self, dec):
        """Every matched contact may be approached again (shared management emails prove nothing, so they pass)."""
        if dec["result"] == "shared_email":
            return True
        return all((m.get("reapproach") or {}).get("action") in ("reapproach", "review") for m in dec.get("matches") or [])

    def after(self, rec, extra_handles=None, lanes=("review", "auto")):
        """rec after the free gates: unchanged, flagged as due for a re-approach, or moved to skip_crm.
        lanes: the lanes still going on (Instagram also checks its free passers before the paid profile call)."""
        if not self.ix or rec.get("lane") not in lanes:
            return rec
        handles = {self.platform: [rec.get("handle")]}
        for p, h in (extra_handles or {}).items():
            if h:
                handles.setdefault(p, []).append(h)
        found = [e.get("email") for e in rec.get("emails_found") or [] if e.get("accepted") and e.get("email")]
        if rec.get("email") and rec["email"] not in found:
            found.append(rec["email"])
        mgmt = [e.get("email") for e in rec.get("emails_found") or [] if e.get("type") == "management"]
        dec = self.ix.check(handles, found, mgmt)
        if not dec["review"]:
            if dec.get("managers"):  # their manager already has a contact: link to it, don't create another
                flag = "manager already in the CRM: %s (link the creator to it with Represents)" % ", ".join(m["url"] or m["contact_id"] for m in dec["managers"])
                return dict(rec, crm=dec, flags=list(rec.get("flags") or []) + [flag])
            return rec
        if dec["result"] == "shared_email":
            self._row(rec.get("handle"), dec, "shared")
            flag = "shares a management address with %s (another contact in the CRM): not the same person on that alone, check before outreach" % (
                ", ".join(m.get("url") or m.get("contact_id") for m in dec["matches"]))
            return dict(rec, crm=dec, flags=list(rec.get("flags") or []) + [flag])
        if self._all_due(dec):
            self._row(rec.get("handle"), dec, "reapproach")
            flag = "already in the CRM (%s): %s" % (dec["result"].replace("_", " "), "; ".join(
                "%s%s" % (m.get("url") or m.get("contact_id"), ", %s" % (m.get("reapproach") or {}).get("why") if m.get("reapproach") else "") for m in dec["matches"]))
            return dict(rec, crm=dec, flags=list(rec.get("flags") or []) + [flag])
        return self._skip(rec, dec, "free gates")

    def summary(self):
        skipped = [r for r in self.found if r["stage"] in ("discovery", "free gates")]
        return {"checked": bool(self.ix), "snapshot": (self.snap or {}).get("taken"), "skipped": len(skipped),
                "reapproach": sum(1 for r in self.found if r["stage"] == "reapproach"),
                "shared_email": sum(1 for r in self.found if r["stage"] == "shared"), "found": self.found}

    def log_lines(self):
        s = self.summary()
        if not s["checked"]:
            return []
        L = ["== already in the CRM: %d skipped, %d due for a re-approach, %d sharing a management address" % (s["skipped"], s["reapproach"], s["shared_email"])]
        for r in self.found:
            L.append("  @%-24s %-12s %-10s %-8s %s" % (r["handle"], r["result"], r["stage"], (r["reapproach"] or "") if r["stage"] != "shared" else "", r["contact"] or ""))
        return L
