"""One creator, one cold email: a claims ledger per client, shared by every engine and every motion.

When stage 5 drafts a first email it claims the creator for the client: platform, handle, email, motion, owner,
date. Before drafting, it checks the ledger: the same person (the same handle on the same platform, or the same
email on any platform) already drafted for this client under another motion is held, with who drafted them,
under which motion and when. A deliberate second approach is the operator's call: `second_approach=True` on
that creator in the builder drafts it anyway, flagged.

The ledger lives in the client's own folder, `<CREATOR_SOURCING_HOME>/claims/<client>.jsonl`, next to the
client file: outside every repository, never committed. Append-only, one JSON line per claim, written under a
lock so two engines can draft at once.

    python -m engine.claims list <client>             what is claimed
    python -m engine.claims backfill <client>         claim the drafts already in this engine's crm/ folder

(Shared by the sourcing engines; synced from creator-sourcing-core.)
"""
import csv
import glob
import json
import os
import sys
from contextlib import contextmanager

from . import settings

try:
    import fcntl
except ImportError:  # Windows: no lock, the ledger is still append-only
    fcntl = None


def path(client):
    return os.path.join(settings.home(), "claims", "%s.jsonl" % client)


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


def load(client):
    """Every claim for this client, oldest first."""
    p = path(client)
    if not os.path.exists(p):
        return []
    out = []
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def _same(a, platform, handle, email):
    h, e = (handle or "").lower().lstrip("@"), (email or "").lower().strip()
    return (a.get("platform") == platform and a.get("handle") == h) or (e and a.get("email") == e)


def conflict(client, platform, handle, email, motion):
    """The first claim on this person for this client under another motion, or None."""
    return next((a for a in load(client) if _same(a, platform, handle, email) and a.get("motion") != motion), None)


def record(client, platform, handle, email, motion, owner="", run_date=""):
    """Claim a creator for this client under a motion. Claiming the same creator under the same motion again is a no-op."""
    h, e = (handle or "").lower().lstrip("@"), (email or "").lower().strip()
    p = path(client)
    with _locked(p):
        if any(a.get("platform") == platform and a.get("handle") == h and a.get("motion") == motion for a in load(client)):
            return False
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps({"platform": platform, "handle": h, "email": e, "motion": motion, "owner": owner, "date": run_date}, ensure_ascii=False) + "\n")
    return True


def describe(a):
    return "%s @%s under %s%s%s" % (a.get("platform"), a.get("handle"), a.get("motion"),
                                    " by %s" % a["owner"] if a.get("owner") else "", " on %s" % a["date"] if a.get("date") else "")


def gate(client, platform, motion, owner, run_date, handle, email, second_approach=False):
    """(draft, flag) for one creator about to be drafted. Records the claim when the draft goes ahead."""
    prior = conflict(client, platform, handle, email, motion)
    if prior and not second_approach:
        return False, ("Already drafted for this client: %s. One cold email per creator: held. Set second_approach=True in the "
                       "builder to draft a second approach anyway" % describe(prior))
    record(client, platform, handle, email, motion, owner, run_date)
    if prior:
        return True, "Second approach, on purpose: also drafted as %s" % describe(prior)
    return True, None


def backfill(client, root, platform):
    """Claim the drafts already written in this engine's crm/ folder for this client (Trusted and every motion),
    oldest run first, so the first approach keeps the claim. Returns (claimed, already)."""
    rows = []
    for p in [os.path.join(root, "crm", client, "contacts.csv")] + sorted(glob.glob(os.path.join(root, "crm", client, "*", "contacts.csv"))):
        if os.path.exists(p):
            rows += [r for r in csv.DictReader(open(p, encoding="utf-8")) if r.get("send_via")]
    rows.sort(key=lambda r: r.get("run_date") or "")
    claimed = already = 0
    for r in rows:
        if record(client, platform, r.get("handle"), r.get("email"), r.get("motion") or settings.DEFAULT_MOTION, r.get("owner") or "", r.get("run_date") or ""):
            claimed += 1
        else:
            already += 1
    return claimed, already


def main(argv):
    if len(argv) < 2 or argv[0] not in ("list", "backfill"):
        sys.exit(__doc__.split("\n\n")[3])
    client = argv[1]
    if argv[0] == "list":
        for a in load(client):
            print(describe(a) + (" | %s" % a["email"] if a.get("email") else ""))
        return
    from . import filters  # the engine's own platform name
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    claimed, already = backfill(client, root, filters.PLATFORM)
    print("claimed %d drafts for %s on %s (%d already claimed) -> %s" % (claimed, client, filters.PLATFORM, already, path(client)))


if __name__ == "__main__":
    main(sys.argv[1:])
