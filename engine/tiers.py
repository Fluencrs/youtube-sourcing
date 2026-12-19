"""Size tiers: which tier a creator is by followers, and which tier their views support.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core). The table lives in the motion file (`tier_table`), the tiers a client works with
in `tiers`; a client file can change both.

A creator is priced at the highest tier whose view floor their median organic views meet, never above
their follower tier: 45,000 followers with a 2,100 median is micro by followers, priced as nano. Only a
median under the lowest floor fails the view gate (`min_median_views`, unchanged). Views are never capped.
"""

ORDER = ("nano", "micro", "mid", "macro", "mega")


def table(cfg):
    """[(name, row)] in size order, from the settings' tier_table."""
    t = cfg.get("tier_table") or {}
    return [(n, t[n]) for n in ORDER if n in t]


def by_followers(cfg, followers):
    """The tier a follower count falls in, or None (unknown, or outside every tier)."""
    if followers is None:
        return None
    for name, row in table(cfg):
        lo, hi = row.get("min_followers") or 0, row.get("max_followers")
        if followers >= lo and (hi is None or followers < hi):
            return name
    return None


def by_views(cfg, median):
    """The highest tier whose view floor the median meets, or None (under every floor, or not verified)."""
    if median is None:
        return None
    best = None
    for name, row in table(cfg):
        if median >= (row.get("floor") or 0):
            best = name
    return best


def assign(cfg, followers, median):
    """{"followers": tier, "views": tier, "priced": tier, "floor": the follower tier's floor, "note": str or None}."""
    ft, vt = by_followers(cfg, followers), by_views(cfg, median)
    rows = dict(table(cfg))
    floor = (rows.get(ft) or {}).get("floor")
    if ft is None:
        return {"followers": None, "views": vt, "priced": None, "floor": None, "note": None}
    if median is None:
        return {"followers": ft, "views": None, "priced": ft, "floor": floor,
                "note": "%s by followers; views not verified, so the price tier is by followers only" % ft}
    priced = ft if vt is None or ORDER.index(vt) >= ORDER.index(ft) else vt
    note = None
    if priced != ft:
        note = "%s by followers (%s), views at %s level (median %s, %s floor %s): price as %s" % (
            ft, format(followers, ","), priced, format(median, ","), ft, format(floor, ","), priced)
    return {"followers": ft, "views": vt, "priced": priced, "floor": floor, "note": note}


def band(cfg_tiers, tier_table):
    """{min_followers, max_followers} spanning the chosen tiers, for a client that set tiers but no band."""
    rows = [tier_table[n] for n in ORDER if n in (cfg_tiers or []) and n in (tier_table or {})]
    if not rows:
        return None
    return {"min_followers": min(r.get("min_followers") or 0 for r in rows), "max_followers": max(r.get("max_followers") or 0 for r in rows)}
