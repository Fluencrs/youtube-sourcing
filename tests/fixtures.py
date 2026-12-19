"""A made-up run for the tests: one houseplant brand and channels built to hit each gate. Offline.

Every channel's YouTube answers (the channel record and its uploads) are invented here and judged by the
real gates, with no network. tests/test_replay_check.py runs them all and compares the outcome with
tests/golden/replay.json; after a deliberate change, refresh it with

    python3 tests/fixtures.py --update

and the pull request diff shows exactly which verdicts, scores, tiers and flags moved.
"""
import json
import os
import sys
import tempfile
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import phase1  # noqa: E402
from engine import emails, filters, settings  # noqa: E402

GOLDEN = os.path.join(ROOT, "tests", "golden", "replay.json")
DAY = 86400


def config():
    """The made-up brand's settings: the engine's template filled in, through the real settings stack (Trusted)."""
    with open(os.path.join(ROOT, "config", "_template.yml")) as f:
        tpl = yaml.safe_load(f)
    doc, _ = settings.scaffold(dict(tpl, company="Leafly Pots", website="https://leafly.example"), filters.PLATFORM, "leafly",
                               skip=settings.MOTION_KEYS)
    doc.update(brand_terms=["leafly"], brand_handles=["leaflypots"], existing_partners=[],
               direct_competitors=[{"name": "Rootsy", "terms": ["rootsy"], "handles": ["rootsy"], "edge": "price"}],
               indirect_competitors=[{"name": "Soilbox", "terms": ["soilbox"], "handles": ["soilbox"]}],
               core_rx="repot|care guide|how to|propagat", domain_rx="plant|houseplant|monstera|pothos", off_hard_rx="zzzz_never",
               tiers=["nano", "micro", "mid", "macro", "mega"])
    doc["geo"] = dict(doc.get("geo") or {}, mode="reject", markets=["GB"], market_langs=["en"], home_markers_rx=None, out_markers_rx=None)
    p = doc["platforms"][filters.PLATFORM]
    p.update(format_focus="longform_first", lanes={"keyword": ["houseplant care uk"]})
    p["seeds"] = dict(p.get("seeds") or {}, suffix="uk")
    p["geo"] = {k: v for k, v in (p.get("geo") or {}).items() if k != "audience_target"}
    home = tempfile.mkdtemp()
    saved = os.environ.get(settings.HOME_ENV)
    os.environ[settings.HOME_ENV] = home
    os.makedirs(os.path.join(home, "clients"))
    with open(settings.client_path("leafly"), "w") as f:
        yaml.safe_dump(doc, f)
    try:
        cfg = filters.load(ROOT, "leafly")
    finally:
        if saved is None:
            os.environ.pop(settings.HOME_ENV, None)
        else:
            os.environ[settings.HOME_ENV] = saved
    cfg.seed_ids, cfg.seed_profiles = {}, None
    return cfg


def uploads(n=14, views=5000, comments=40, likes=250, title="How to repot my monstera and the soil that works for this houseplant",
            desc="", last_days=3, ads=None):
    """n long-form uploads, newest first; ads = {index: (title, description, views)} for sponsored ones."""
    now = time.time()
    out = []
    for i in range(n):
        t, d, v = "%s part %d" % (title, i), desc, views + 37 * i
        if ads and i in ads:
            t, d, v = ads[i]
        out.append({"id": "vid%03d" % i, "url": "https://www.youtube.com/watch?v=vid%03d" % i, "caption": t, "description": d,
                    "views": v, "likes": likes, "comments": comments, "ts": now - (last_days + 3 * i) * DAY - 3600, "is_short": False})
    return out


def channel(name="Plant Corner", about="Houseplant care from my flat in Leeds, UK.", subs=20000, handle=None):
    return {"name": name, "handle": handle, "subs": subs, "description": about, "country": None}


ADS = {i: ("Repotting with my favourite soil", "This video is sponsored by Soilbox. Use code PLANT10.", 1500) for i in (1, 3, 5, 7)}
CREATORS = {
    "plain_micro": dict(meta=channel(about="Houseplant care from my flat in Leeds, UK. hello@plaincorner.example"), videos=uploads()),
    "micro_priced_nano": dict(meta=channel(subs=45000, about="Houseplant care in Leeds, UK. jo@nanoviews.example"), videos=uploads(views=2100)),
    "mid_priced_micro": dict(meta=channel(subs=150000, about="Houseplant care in Leeds, UK. mid@midviews.example"), videos=uploads(views=8000)),
    "institution": dict(meta=channel(name="Leeds University Plant Society"), videos=uploads()),
    "adviser_business": dict(meta=channel(about="Mortgage broker in Leeds, UK. Book a free call today."), videos=uploads()),
    "journalist": dict(meta=channel(about="Gardening presenter on the BBC. Houseplant care from Leeds, UK."), videos=uploads()),
    "brand_safety": dict(meta=channel(about="Houseplant care from Leeds, UK. Link to my OnlyFans below."), videos=uploads()),
    "expat": dict(meta=channel(about="UK plant mum, living in Bangkok now. Houseplant care in a tiny flat."), videos=uploads()),
    "dormant": dict(meta=channel(), videos=uploads(last_days=150)),
    "low_views": dict(meta=channel(), videos=uploads(views=600)),
    "sponsored_pattern": dict(meta=channel(about="Houseplant care, Leeds UK. sam@sponsored.example"), videos=uploads(ads=ADS)),
    "macro_with_manager": dict(meta=channel(subs=400000, about="Houseplant care, Leeds UK. me@bigplants.example | mgmt: bigplants@talent-agency.example"),
                               videos=uploads(views=90000, comments=400, likes=5000)),
    "macro_no_manager": dict(meta=channel(subs=400000, about="Houseplant care, Leeds UK. me@nomanager.example"),
                             videos=uploads(views=90000, comments=400, likes=5000)),
    "no_email": dict(meta=channel(), videos=uploads()),
    "competitor_work": dict(meta=channel(about="Houseplant care, Leeds UK. kim@rivals.example"),
                            videos=uploads(ads={i: ("My new pots", "This video is sponsored by Rootsy.", 4800) for i in (0, 2, 4, 6)})),
    "own_brand_partner": dict(meta=channel(), videos=uploads(ads={0: ("My new pots", "This video is sponsored by Leafly.", 5000)})),
    "off_topic": dict(meta=channel(about="Car reviews from Leeds, UK."), videos=uploads(title="Track day in my hatchback and the new exhaust")),
}


def run(handle, cfg=None):
    """The real YouTube judgement on one made-up channel: its record and uploads come from the fixture."""
    c = CREATORS[handle]
    saved = emails.serper.available
    emails.serper.available = lambda: False
    try:
        cand = {"channel_id": "UC" + handle, "name": c["meta"]["name"], "lanes": ["keyword"], "entry_posts": [], "texts": ["How to repot a monstera"],
                "snippet_emails": [], "collab_hits": []}
        meta = dict(c["meta"], handle=c["meta"].get("handle") or handle)
        return phase1.judge(cfg or config(), cand, meta, json.loads(json.dumps(c["videos"])), fetch_links=False)
    finally:
        emails.serper.available = saved


def outcome(rec):
    """What the replay check compares: the verdict and everything that ranks or explains it."""
    st = rec.get("stats") or {}
    return {k: v for k, v in {
        "lane": rec["lane"], "reason": rec["reason"], "score": rec.get("score"), "score_why": rec.get("score_why"),
        "flags": rec.get("flags"), "email": rec.get("email"), "email_type": (rec.get("email_meta") or {}).get("type"),
        "tier": rec.get("tier"), "price_note": rec.get("price_note"), "bucket": rec.get("bucket"),
        "median_views": st.get("median_views_organic"), "geo": (rec.get("geo") or {}).get("verdict"),
    }.items() if v is not None}


def run_all():
    cfg = config()
    return {h: outcome(run(h, cfg)) for h in sorted(CREATORS)}


if __name__ == "__main__":
    if "--update" in sys.argv:
        os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
        with open(GOLDEN, "w") as f:
            json.dump(run_all(), f, indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")
        print("wrote", os.path.relpath(GOLDEN, ROOT))
    else:
        print(json.dumps(run_all(), indent=1, sort_keys=True, ensure_ascii=False))
