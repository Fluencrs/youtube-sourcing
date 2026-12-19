"""Cross-platform creator identity: one person is one creator, reported once with every verified handle.

Kept word for word the same in the TikTok, Instagram and YouTube engines; each repo carries its own
copy and imports nothing from the others.

Standalone, each engine keeps its own store (state/identities.db) and still records the other
accounts a creator links to from their own profile. Point several engines at one store (environment
CREATOR_IDENTITY_STORE, or config `identity_store`) and they also recognise each other's creators.
SQLite in WAL mode with a busy timeout: engines running at the same time wait for each other, they
do not overwrite each other.

Two accounts are the same creator only when the creator says so:
  1. one profile links to the other (bio, link page, about links)
  2. the same email address is published on both
  3. the same link page or website is on both
  4. the same handle on both, with an email address in that handle's name on either
A matching display name or handle alone is a possible match, listed for a person to confirm, never merged.
"""
import json
import os
import re
import sqlite3
import time

PLATFORMS = ("tiktok", "instagram", "youtube")
LABEL = {"tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube"}
URL = {"tiktok": "https://www.tiktok.com/@%s", "instagram": "https://www.instagram.com/%s/", "youtube": "https://www.youtube.com/@%s"}
URL_RX = {
    "tiktok": re.compile(r"tiktok\.com/@([A-Za-z0-9_.]{2,24})", re.I),
    "instagram": re.compile(r"instagram\.com/(?!p/|reel/|reels/|stories/|explore/|accounts/|tv/)([A-Za-z0-9_.]{2,30})", re.I),
    "youtube": re.compile(r"youtube\.com/(?:@([A-Za-z0-9_.\-]{2,40})|c/([A-Za-z0-9_.\-]{2,40})|user/([A-Za-z0-9_.\-]{2,40}))", re.I),
}
TEXT_RX = {  # "TikTok: mia_plants", "IG @name", "YouTube - @name"
    "tiktok": re.compile(r"\b(?:tiktok|tik tok)\s*(?:[:\-|]\s*|@)@?([A-Za-z0-9_.]{2,24})", re.I),
    "instagram": re.compile(r"\b(?:instagram|insta|ig)\s*(?:[:\-|]\s*|@)@?([A-Za-z0-9_.]{2,30})", re.I),
    "youtube": re.compile(r"\b(?:youtube|yt)\s*(?:[:\-|]\s*|@)@?([A-Za-z0-9_.\-]{2,40})", re.I),
}
SOCIAL_HOSTS = ("tiktok.com", "instagram.com", "youtube.com", "youtu.be", "facebook.com", "x.com", "twitter.com", "threads.net", "pinterest.", "snapchat.com", "spotify.com", "apple.com", "amazon.")
EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def _h(x):
    return (x or "").strip().strip(".").lower()


def linked_accounts(platform, rec):
    """{platform: handle} for the creator's accounts on the other platforms, from their own words and links."""
    texts = [rec.get("bio") or "", rec.get("name") or ""]
    urls = [rec.get("bio_link") or ""] + list((rec.get("link_page") or {}).get("urls") or []) + list(rec.get("about_links") or [])
    out = {}
    for p in PLATFORMS:
        if p == platform:
            continue
        for u in urls + texts:
            m = URL_RX[p].search(u or "")
            if m:
                out[p] = _h(next(g for g in m.groups() if g))
                break
        if p not in out:
            for t in texts:
                m = TEXT_RX[p].search(t)
                if m and not EMAIL_RX.search(t[max(0, m.start() - 30): m.end() + 30]):
                    out[p] = _h(m.group(1))
                    break
    return out


def norm_link(url):
    """A creator's own link page or website, normalised. Social profiles are not one."""
    u = (url or "").strip().lower()
    u = re.sub(r"^[a-z]+:/+", "", u)
    u = re.sub(r"^www\.", "", u).split("?")[0].split("#")[0].rstrip("/")
    if not u or any(s in u for s in SOCIAL_HOSTS):
        return None
    return u


def emails_of(rec):
    out = {e.lower() for e in EMAIL_RX.findall(" ".join([rec.get("email") or "", rec.get("bio") or ""]))}
    for f in rec.get("emails_found") or []:
        if isinstance(f, dict) and f.get("email"):
            out.add(f["email"].lower())
    return sorted(out)


def _squash(x):
    return re.sub(r"[^a-z0-9]", "", (x or "").lower())


def _norm_name(n):
    n = re.sub(r"[|•·\-–—:,].*$", "", n or "")
    return re.sub(r"[^a-z]", "", n.lower())


# ---------------- the store ----------------

def store_path(cfg, root):
    return os.environ.get("CREATOR_IDENTITY_STORE") or (cfg.get("identity_store") if cfg else None) or os.path.join(root, "state", "identities.db")


def conn(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    c = sqlite3.connect(path, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=30000")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS accounts (platform TEXT, handle TEXT, name TEXT, url TEXT, followers INTEGER, emails TEXT, link TEXT,
        links TEXT, brand TEXT, lane TEXT, first_seen TEXT, last_seen TEXT, PRIMARY KEY (platform, handle));
    CREATE TABLE IF NOT EXISTS edges (a TEXT, b TEXT, how TEXT, seen TEXT, PRIMARY KEY (a, b, how));
    """)
    return c


def _key(platform, handle):
    return "%s:%s" % (platform, _h(handle))


def register(c, platform, rec, brand, lane, today=None):
    """Record a screened account and the accounts it links to. Safe to repeat; nothing is overwritten
    with less than it had."""
    today = today or time.strftime("%Y-%m-%d")
    h = _h(rec["handle"])
    links = linked_accounts(platform, rec)
    row = c.execute("SELECT emails, links, first_seen FROM accounts WHERE platform=? AND handle=?", (platform, h)).fetchone()
    emails = sorted(set(emails_of(rec)) | set(json.loads(row[0]) if row and row[0] else []))
    all_links = dict(json.loads(row[1]) if row and row[1] else {}, **links)
    with c:
        c.execute("""INSERT INTO accounts VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(platform, handle) DO UPDATE SET
                     name=excluded.name, url=excluded.url, followers=COALESCE(excluded.followers, followers), emails=excluded.emails,
                     link=COALESCE(excluded.link, link), links=excluded.links, brand=excluded.brand,
                     lane=CASE WHEN excluded.lane='linked_only' THEN lane ELSE excluded.lane END, last_seen=excluded.last_seen""",
                  (platform, h, rec.get("name"), rec.get("url") or URL[platform] % h, rec.get("followers"), json.dumps(emails),
                   norm_link(rec.get("bio_link")), json.dumps(all_links), brand, lane, row[2] if row else today, today))
        for p, other in links.items():
            c.execute("INSERT OR IGNORE INTO accounts (platform, handle, url, lane, brand, first_seen, last_seen, links, emails) VALUES (?,?,?,?,?,?,?,?,?)",
                      (p, other, URL[p] % other, "linked_only", brand, today, today, "{}", "[]"))
            c.execute("INSERT OR IGNORE INTO edges VALUES (?,?,?,?)", (_key(platform, h), _key(p, other), "profile link", today))
        for e in emails:
            for p2, h2 in c.execute("SELECT platform, handle FROM accounts WHERE platform != ? AND emails LIKE ?", (platform, '%"' + e + '"%')).fetchall():
                c.execute("INSERT OR IGNORE INTO edges VALUES (?,?,?,?)", (_key(platform, h), _key(p2, h2), "same email", today))
        lk = norm_link(rec.get("bio_link"))
        if lk:
            for p2, h2 in c.execute("SELECT platform, handle FROM accounts WHERE platform != ? AND link = ?", (platform, lk)).fetchall():
                c.execute("INSERT OR IGNORE INTO edges VALUES (?,?,?,?)", (_key(platform, h), _key(p2, h2), "same link page", today))
        for p2, h2, em2 in c.execute("SELECT platform, handle, emails FROM accounts WHERE platform != ? AND handle = ? AND lane != 'linked_only'", (platform, h)).fetchall():
            if any(_squash(h) in _squash(e) for e in emails + json.loads(em2 or "[]")):
                c.execute("INSERT OR IGNORE INTO edges VALUES (?,?,?,?)", (_key(platform, h), _key(p2, h2), "same handle, email in that name", today))
        for p2, h2, lj in c.execute("SELECT platform, handle, links FROM accounts WHERE platform != ? AND links LIKE ?", (platform, '%"' + platform + '": "' + h + '"%')).fetchall():
            c.execute("INSERT OR IGNORE INTO edges VALUES (?,?,?,?)", (_key(p2, h2), _key(platform, h), "profile link", today))


def cluster(c, platform, handle):
    """Every account verified as the same creator, with how each link was made."""
    start = _key(platform, handle)
    seen, todo, how = {start}, [start], {}
    while todo:
        k = todo.pop()
        for a, b, hw in c.execute("SELECT a, b, how FROM edges WHERE a=? OR b=?", (k, k)).fetchall():
            o = b if a == k else a
            if o not in seen:
                seen.add(o)
                todo.append(o)
                how[o] = hw
    return sorted(seen), how


def resolve(c, platform, rec, run_started=None):
    """The creator's identity, the other accounts verified as theirs, and possible matches to confirm."""
    h = _h(rec["handle"])
    keys, how = cluster(c, platform, h)
    also = []
    for k in keys:
        p, hh = k.split(":", 1)
        if p == platform and hh == h:
            continue
        row = c.execute("SELECT url, followers, lane, brand, first_seen, name FROM accounts WHERE platform=? AND handle=?", (p, hh)).fetchone() or (URL.get(p, "%s") % hh, None, "linked_only", None, None, None)
        also.append({"platform": p, "label": LABEL.get(p, p), "handle": hh, "url": row[0], "followers": row[1], "lane": row[2], "brand": row[3],
                     "first_seen": row[4], "how": how.get(k, "linked"), "screened": row[2] not in (None, "linked_only"),
                     "known_before": bool(row[4] and run_started and row[4] < run_started and row[2] not in (None, "linked_only"))})
    possible = []
    nn = _norm_name(rec.get("name"))
    for p2, h2, n2, u2 in c.execute("SELECT platform, handle, name, url FROM accounts WHERE platform != ? AND lane != 'linked_only'", (platform,)).fetchall():
        if _key(p2, h2) in keys:
            continue
        if _squash(h2) == _squash(h) and len(_squash(h)) >= 5:
            possible.append({"platform": p2, "label": LABEL.get(p2, p2), "handle": h2, "url": u2, "why": "same handle"})
        elif len(nn) >= 6 and _norm_name(n2) == nn:
            possible.append({"platform": p2, "label": LABEL.get(p2, p2), "handle": h2, "url": u2, "why": "same display name"})
    return {"id": "creator:" + keys[0], "also_on": also, "possible": possible}


def flags(res, platform=None):
    """Plain-language flags for the vetting note."""
    out = []
    for a in res["also_on"]:
        if a["platform"] == platform and not a["screened"]:
            out.append("a second %s account, @%s (%s): not screened yet" % (a["label"], a["handle"], a["how"]))
        elif a["known_before"]:
            out.append("already in your pipeline as %s @%s (since %s, %s): the same creator, not a new one" % (a["label"], a["handle"], a["first_seen"], a["how"]))
        elif a["screened"]:
            out.append("same creator as %s @%s (%s): report and approach once" % (a["label"], a["handle"], a["how"]))
        else:
            out.append("also on %s as @%s (%s): not screened there yet" % (a["label"], a["handle"], a["how"]))
    for p in res["possible"]:
        out.append("possible match: %s @%s has the %s but is not linked by the creator. Confirm before merging" % (p["label"], p["handle"], p["why"]))
    return out


def linked_candidates(c, platform):
    """Accounts on this platform that creators linked to from another platform and that were never screened here."""
    return [r[0] for r in c.execute("SELECT handle FROM accounts WHERE platform=? AND lane='linked_only'", (platform,)).fetchall()]
