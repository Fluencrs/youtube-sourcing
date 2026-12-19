"""One creator, on demand: check a single handle or profile link, for example one dropped in a Slack channel.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core). Each engine's check_creator.py hands this module its own gate for one creator.

  1. Which creator: an @handle, a bare handle or a profile link. A link for another platform is not checked
     here; the answer says which engine to use.
  2. Has the client worked with them before? From the CRM snapshot (partner status, past deals, the last deal
     won, why it stopped, the re-approach decision and its date), the push ledger and the claims ledger.
     This part needs no network and comes first.
  3. The engine's own free gates on that one creator, under a time budget (default 50 seconds, so a reply
     lands in the thread within about a minute). Past the budget, the answer says what is still open.
  4. One reply: short plain text for a thread, plus the fields as JSON for a relay.

Read only: it never writes to the CRM, never drafts, never marks the creator seen, never sends anything.
"""
import json
import re
import threading
import time

from . import claims, crm_match, crm_push, identity

BUDGET_SECONDS = 50
PASS = ("review", "auto", "free_pass")
WORKED = ("Active", "Needs review")  # partner statuses that mean a current or recent partner


class NotThisPlatform(ValueError):
    def __init__(self, platform, handle):
        ValueError.__init__(self, "a %s profile: check it with the %s engine" % (identity.LABEL.get(platform, platform), identity.LABEL.get(platform, platform)))
        self.platform, self.handle = platform, handle


def parse_target(text, platform):
    """(platform, handle) for an @handle, a handle or a profile link. Raises NotThisPlatform for another
    platform's link and ValueError when nothing usable is there."""
    t = (text or "").strip().strip("<>").split("|", 1)[0].strip()  # Slack wraps links as <url|label>
    if not t:
        raise ValueError("no handle or profile link given")
    if platform == "youtube" and re.fullmatch(r"UC[A-Za-z0-9_-]{22}", t):  # a bare channel id keeps its case
        return platform, t
    if "/" in t or t.lower().startswith("http"):
        for p in identity.PLATFORMS:
            if p == "youtube":
                ch = re.search(r"youtube\.com/channel/(UC[A-Za-z0-9_-]{22})", t)
                if ch:
                    if p != platform:
                        raise NotThisPlatform(p, ch.group(1))
                    return p, ch.group(1)
            m = identity.URL_RX[p].search(t)
            if m:
                h = next(g for g in m.groups() if g).strip(".").lower()
                if p != platform:
                    raise NotThisPlatform(p, h)
                return p, h
        raise ValueError("not a TikTok, Instagram or YouTube profile link: %s" % t[:80])
    h = t.lstrip("@").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.\-]{2,40}", h):
        raise ValueError("not a handle: %s" % t[:80])
    return platform, h


def history(root, client, cfg, platform, handle, emails=(), today=None):
    """What the client's own records say about this creator. Needs no network.

    {"worked_before": True | False | None (no CRM snapshot), "in_crm", "decision", "summary", "contacts",
     "pushed": contact id or None, "drafted": [claims]}"""
    snap = crm_match.load(root, client)
    out = {"worked_before": None, "in_crm": None, "decision": None, "contacts": [], "pushed": None, "drafted": []}
    if snap:
        ix = crm_match.Index(snap, cfg, today)
        dec = ix.check({platform: handle}, list(emails))
        out.update(in_crm=bool(dec["review"]), decision=dec)
        worked = False
        for m in dec.get("matches") or []:
            c = ix.contacts.get(m["contact_id"], {})
            h = c.get("history") or {}
            try:
                deals = int(float(h.get("deals") or 0))
            except (TypeError, ValueError):
                deals = 0
            was = bool(h.get("last_deal_won")) or deals > 0 or (m.get("status") or "") in WORKED
            worked |= was
            out["contacts"].append({"contact_id": m["contact_id"], "url": m.get("url"), "name": m.get("name"), "status": m.get("status"),
                                    "matched_on": m.get("matched_on"), "deals": deals, "last_deal_won": h.get("last_deal_won"),
                                    "reason": h.get("reason"), "worked_with": was, "reapproach": m.get("reapproach")})
        out["worked_before"] = worked
    keys = [[platform, crm_match.norm_handle(platform, handle)]] + [["email", crm_match.norm_email(e)] for e in emails if crm_match.norm_email(e)]
    out["pushed"] = crm_push.Ledger(client).contact_for(keys)
    out["drafted"] = [a for a in claims.load(client) if a.get("platform") == platform and a.get("handle") == crm_match.norm_handle(platform, handle)]
    out["summary"] = _history_line(out)
    return out


def _history_line(h):
    if h["worked_before"] is None:
        base = "Worked with before: unknown (no CRM snapshot to check against)"
    elif h["worked_before"]:
        c = next(x for x in h["contacts"] if x["worked_with"])
        bits = ["status %s" % c["status"] if c.get("status") else None, "%d deal(s)" % c["deals"] if c.get("deals") else None,
                "last deal won %s" % str(c["last_deal_won"])[:10] if c.get("last_deal_won") else None]
        base = "Worked with before: yes (%s)" % ", ".join(b for b in bits if b)
    elif h["in_crm"]:
        c = h["contacts"][0] if h["contacts"] else {}
        bits = ["status %s" % c["status"] if c.get("status") else "no status", "stopped: %s" % c["reason"] if c.get("reason") else None]
        base = "Worked with before: no, but already in the CRM (%s)" % ", ".join(b for b in bits if b)
    else:
        base = "Worked with before: no, not in the CRM"
    ra = ((h.get("decision") or {}).get("reapproach")) or {}
    if h.get("in_crm") and ra.get("action"):
        base += ". Re-approach: %s%s" % (ra["action"], " from %s" % ra["eligible_from"] if ra.get("eligible_from") and ra["action"] == "wait" else "")
    if h.get("pushed") and not h.get("in_crm"):
        base += ". Pushed to the CRM by an earlier run (contact %s)" % h["pushed"]
    if h.get("drafted"):
        a = h["drafted"][-1]
        base += ". Already drafted for this client under %s on %s" % (a.get("motion"), a.get("date") or "an earlier run")
    return base


def within(seconds, fn, *args):
    """(result, finished): fn(*args) in a worker thread, waited for at most `seconds`. An unfinished check
    keeps running in the background only until the process exits; its result is not used."""
    box = {}

    def work():
        try:
            box["out"] = fn(*args)
        except Exception as e:  # one bad handle never crashes the reply
            box["out"] = {"lane": "error", "reason": str(e)[:160]}
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    return box.get("out"), not t.is_alive()


def verdict_line(rec, finished):
    if not finished:
        return "Not finished within the time budget: the free checks are still open. Run it again, or in the next full run"
    lane, reason = rec.get("lane"), rec.get("reason") or ""
    if lane in PASS:
        return "Passes the free checks%s" % (", score %s" % rec["score"] if rec.get("score") is not None else "")
    if lane == crm_match.SKIP_LANE:
        return "Not vetted again: already in the CRM"
    if lane in ("review_unverified", "error") or "unreadable" in reason:
        return "Could not be read (%s): try again later" % (reason.split(":")[0] or lane)
    if lane == "parked_no_email":
        return "Parked: no accepted email (this motion needs one)"
    if lane and lane.startswith("skip_"):
        return "Skipped: %s" % reason
    return "Does not pass: %s" % reason


def facts(rec):
    s = rec.get("stats") or {}
    out = []
    if s.get("median_views_organic") is not None:
        out.append("median views %s" % format(int(s["median_views_organic"]), ","))
    if rec.get("followers") is not None:
        out.append("%s followers" % format(int(rec["followers"]), ","))
    if rec.get("lane") in PASS:
        out.append("email found" if rec.get("email") else "no public email")
    return out


def reply(platform, handle, hist, rec, finished, seconds):
    label = identity.LABEL.get(platform, platform)
    url = identity.URL[platform] % handle if not (platform == "youtube" and handle.startswith("UC")) else "https://www.youtube.com/channel/%s" % handle
    L = ["@%s (%s) %s" % (rec.get("handle") if rec and rec.get("handle") and not str(rec.get("handle")).startswith("UC") else handle, label, url),
         verdict_line(rec or {}, finished) + (" (%s)" % ", ".join(facts(rec)) if rec and finished and facts(rec) else "") + "."]
    flags = [f for f in (rec or {}).get("flags") or [] if f][:3] if finished else []
    for f in flags:
        L.append("- %s" % f)
    L.append(hist["summary"] + ".")
    for c in hist["contacts"][:2]:
        if c.get("url"):
            L.append("CRM: %s" % c["url"])
    L.append("Checked in %ds. Nothing was written to the CRM and nothing was sent." % round(seconds))
    return "\n".join(L)


def check(root, client, cfg, platform, text, gate_one, budget=BUDGET_SECONDS, today=None, clock=time.monotonic):
    """The whole one-creator check. gate_one(handle) -> the engine's record for that creator after its free
    gates. Returns {"ok", "platform", "handle", "history", "result", "finished", "reply", "seconds"}."""
    t0 = clock()
    try:
        platform, handle = parse_target(text, platform)
    except NotThisPlatform as e:
        return {"ok": False, "platform": e.platform, "handle": e.handle, "reply": "%s: not checked here, %s." % (text.strip(), e), "seconds": 0}
    except ValueError as e:
        return {"ok": False, "platform": platform, "handle": None, "reply": "Not checked: %s." % e, "seconds": 0}
    hist = history(root, client, cfg, platform, handle, today=today)
    rec, finished = within(max(1, budget - (clock() - t0)), gate_one, handle)
    rec = rec or {}
    if finished and rec.get("emails_found"):  # the emails the gates found can show an older contact under another handle
        found = [e["email"] for e in rec["emails_found"] if e.get("accepted") and e.get("email")]
        if found:
            hist = history(root, client, cfg, platform, handle, found, today)
    seconds = clock() - t0
    out = {"ok": True, "platform": platform, "handle": handle, "history": _plain(hist), "finished": finished, "seconds": round(seconds, 1),
           "result": {k: rec.get(k) for k in ("lane", "reason", "score", "followers", "email", "flags")} if finished else None}
    out["result_stats"] = (rec.get("stats") or {}).get("median_views_organic") if finished else None
    out["reply"] = reply(platform, handle, hist, rec if finished else None, finished, seconds)
    return out


def _plain(h):
    return json.loads(json.dumps({k: v for k, v in h.items() if k != "decision"}, default=str))


def cli(root, platform, gate_for, argv=None):
    """The check_creator.py command for an engine. gate_for(cfg) -> gate_one(handle)."""
    import argparse
    from . import settings
    ap = argparse.ArgumentParser(description="Check one creator: worked with before, and this engine's free gates. Read only.")
    ap.add_argument("--brand", required=True)
    ap.add_argument("target", help="an @handle or a profile link")
    ap.add_argument("--motion", default=settings.DEFAULT_MOTION)
    ap.add_argument("--budget", type=float, default=BUDGET_SECONDS, help="seconds before the reply goes out with what is known")
    ap.add_argument("--json", action="store_true", help="the reply and the fields as JSON, for a relay")
    a = ap.parse_args(argv)
    client = settings.parse_key(a.brand)[0]
    from . import filters
    cfg = filters.load(root, a.brand, a.motion)
    out = check(root, client, cfg, platform, a.target, gate_for(cfg), a.budget)
    print(json.dumps(out, indent=1, ensure_ascii=False) if a.json else out["reply"])
    return 0 if out["ok"] else 2

