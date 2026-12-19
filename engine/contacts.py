"""Which accepted email is the contact, by size (Trusted).

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core). The email ladder accepts addresses in the order it finds them. From the tier in
`management_first_from` (motion file; Trusted: macro) and up, a creator almost always works through a
manager, so an accepted management address becomes the contact, and a creator without one is flagged.
Below that tier the ladder's choice stands. Followers decide the tier, not views.
"""
from . import tiers

NO_MANAGER = ("%s tier: creators this size almost always work through a manager, and no management contact was found. "
              "Look for one (link page, about page, agency) before outreach")


def prefer(cfg, follower_tier, found, best):
    """(contact, flag): the accepted email to use for a creator of this follower tier, and a flag or None."""
    start = cfg.get("management_first_from")
    if not start or follower_tier not in tiers.ORDER or start not in tiers.ORDER:
        return best, None
    if tiers.ORDER.index(follower_tier) < tiers.ORDER.index(start):
        return best, None
    manager = next((f for f in found or [] if f.get("accepted") and f.get("type") == "management"), None)
    if manager:
        return manager, None
    return best, NO_MANAGER % follower_tier
