"""Sponsored posts that get fewer views than organic ones: a price argument, not a warning (Trusted).

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core). Sponsored posts often sit below a creator's organic median simply because nobody
boosted them, so for Trusted this is normal. On a clear pattern (`price_anchor`: at least `min_paid`
sponsored posts at under `max_ratio` of the organic median) the rate can anchor to the sponsored median.

`sponsored_underperform` in the motion file decides: `price_note` (Trusted), or `penalty` (the old
score penalty and warning, the default for a motion that does not set it).
"""


def mode(cfg):
    return (cfg.get("sponsored_underperform") or "penalty").lower()


def penalize(cfg):
    """True when an underperforming sponsored record should still cost score points."""
    return mode(cfg) == "penalty"


def sponsored(cfg, pv):
    """(flag, price_note) for a paid_vs_organic record in price_note mode; (None, None) otherwise or when
    sponsored posts do not underperform."""
    if mode(cfg) != "price_note" or not pv or pv.get("ratio") is None:
        return None, None
    pa = cfg.get("price_anchor") or {}
    min_paid, max_ratio = pa.get("min_paid", 3), pa.get("max_ratio", 0.6)
    if pv["ratio"] >= max_ratio:
        return None, None
    measure = pv.get("measure") or "views"
    flag = "sponsored posts get %d%% of the %s of organic ones (%d seen): normal when they are not boosted" % (round(100 * pv["ratio"]), measure, pv["paid_n"])
    if pv["paid_n"] < min_paid:
        return flag + "; too few for a price anchor", None
    if measure == "views":
        note = "anchor the rate to the sponsored median (%s views, against %s organic, over %d sponsored posts) rather than the organic one" % (
            format(pv["paid_median"], ","), format(pv["organic_median"], ","), pv["paid_n"])
    else:  # compared on likes (views not read for these posts): a share, not a views anchor
        note = "sponsored posts get about %d%% of the %s of organic ones (over %d sponsored posts; views not read): price the sponsored reach at about that share of the organic rate" % (
            round(100 * pv["ratio"]), measure, pv["paid_n"])
    return flag + "; a clear pattern, see the price note", note
