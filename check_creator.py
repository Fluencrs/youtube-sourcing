"""Check one YouTube creator on demand: has the client worked with them before, and do they pass the gates.

  .venv/bin/python check_creator.py --brand <slug> <@handle, channel id or channel link> [--motion m] [--json] [--budget 50]

The CRM answer comes first and needs no network (crm/<client>/known.json, the push ledger, the claims ledger);
then this engine's own judgement runs on that one channel, the same as in a run: the channel record, the upload
history when the channel is in the band and the market, and every free gate. No search, no paid comment check;
API units come out of today's quota as in a run. A time budget keeps the reply within about a minute.
Read only: nothing is written to the CRM, nothing is drafted or marked seen, nothing is sent (engine/single.py).
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import phase1  # noqa: E402
from engine import filters, ledger, single  # noqa: E402
from engine.providers import yt  # noqa: E402


def gate_for(cfg):
    """gate_one(handle or channel id): the run's judgement on one channel, without the seen store."""
    def gate_one(handle):
        ledger.start_run(cfg.get("caps") or {}, None)
        yt.join_run()
        cid = handle if re.fullmatch(r"UC[\w-]{22}", handle) else yt.channel_id_for_handle(handle)
        if not cid:
            return {"handle": handle, "lane": "review_unverified", "reason": "channel_unreadable: no channel found for @%s" % handle}
        meta = yt.channel_record(cid)
        if meta.get("error"):
            return {"handle": handle, "channel_id": cid, "lane": "review_unverified", "reason": "channel_unreadable: %s" % meta["error"]}
        meta = dict(meta, handle=meta.get("handle") or (handle if handle != cid else None))
        band, subs = cfg["band"], meta.get("subs")
        out_of_market = meta.get("country") and meta["country"] not in cfg["geo"]["markets"] and cfg["geo"]["mode"] == "reject"
        videos = []
        if (subs is None or band["min_followers"] <= subs <= band["max_followers"]) and not out_of_market:  # history only where it can matter
            videos = yt.uploads(cid, cfg.get("history_posts", 50))["videos"]
        cand = {"channel_id": cid, "name": meta.get("name") or "", "lanes": ["single_check"], "entry_posts": [], "texts": [], "snippet_emails": [], "collab_hits": []}
        return phase1.judge(cfg, cand, meta, videos)
    return gate_one


if __name__ == "__main__":
    sys.exit(single.cli(ROOT, filters.PLATFORM, gate_for))
