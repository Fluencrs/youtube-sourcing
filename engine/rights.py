"""Usage rights (Trusted): the right to run a creator's content as an ad from their account.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core). The wording lives in the motion file (`usage_rights`): the platform's name for
it and the one draft sentence per platform, and how to handle it per size tier for the vetting note.
A client file can change the wording, or switch it off with `usage_rights: {off: true}`.
"""


def usage_rights(cfg, platform, tier):
    """{"name", "line" (for the draft), "note" (for the vetting note)} or None when off or not set up."""
    ur = cfg.get("usage_rights") or {}
    if not ur or ur.get("off"):
        return None
    name = (ur.get("name") or {}).get(platform)
    line = (ur.get("line") or {}).get(platform)
    how = (ur.get("by_tier") or {}).get(tier or "")
    if not (name or line):
        return None
    note = "%s%s" % (name or "usage rights", (": " + how) if how else "")
    return {"name": name, "line": line, "note": note}
