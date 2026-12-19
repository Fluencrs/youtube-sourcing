"""The settings stack: what every stage of an engine reads instead of one brand config file.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core).

One **client sourcing configuration** per client, read by every engine:

    <home>/clients/<client>.yml        home = $CREATOR_SOURCING_HOME, default ~/creator-sourcing

The home is usually a clone of the client's own private config repo on their GitHub. The file has a
section that applies on every platform and one section per platform:

    client: acme
    company: Acme
    geo: {markets: [GB], ...}          # shared by every platform
    platforms:
      tiktok:    {lanes: {...}, caps: {...}}
      youtube:   {format_focus: longform_first, ...}
    overrides:
      <motion>:  {...}                 # the few values a client changes for one motion

Every run is a motion (`--motion`, default `trusted`). A Trusted run keeps its files where runs always
lived (out/<client>/<date>); any other motion uses out/<client>/<motion>/<date> (run_key()).

Layers, lowest first; a later layer wins, dictionaries merge key by key, everything else replaces:

    1. motions/<motion>.yml in the engine: `common`, then `platforms.<platform>`   (when a motion is named)
    2. the client file, without `platforms` and `overrides`
    3. the client file's `platforms.<platform>`
    4. the client file's `overrides.<motion>`, then `overrides.<motion>.platforms.<platform>`

Defaults that are not in any layer stay in the engine's code, as before. With no client file, an
engine reads its old `config/<client>.yml` unchanged.
"""
import copy
import os

import yaml

HOME_ENV = "CREATOR_SOURCING_HOME"
PLATFORMS = ("tiktok", "instagram", "youtube")
SECTIONS = ("platforms", "overrides")
DEFAULT_MOTION = "trusted"
# The settings that say what a good creator is for a motion. A new client takes them from the motion
# file; a client file only carries them when the client changes one.
MOTION_KEYS = ("band", "tiers", "tier_table", "sponsored_underperform", "price_anchor", "management_first_from", "usage_rights", "dormancy_days", "min_median_views", "target_views", "max_promo_share", "saturated_deals", "heavy_link_page",
               "highlights_bonus_from", "min_median_likes", "ad_proof_days", "weights", "require_email", "gifted_check", "first_email",
               "posting_bonus_terms", "plays_floor", "relevance_soft_with_email",
               "canvas", "canvas_young_days", "canvas_min_posts_month", "canvas_strong_posts_month",
               "canvas_dedicated_share", "canvas_dedicated_max_posts", "canvas_max_followers_own", "canvas_local_share", "canvas_ugc",
               "ugc_motion")


def run_key(client, motion=None):
    """The name a run's files go under: the client for Trusted (where runs always lived), else <client>/<motion>.
    out/<key>/<date>, crm/<key>, stage5/<key>, state/<key>.db"""
    motion = motion or DEFAULT_MOTION
    return client if motion == DEFAULT_MOTION else "%s/%s" % (client, motion)


def parse_key(key):
    """(client, motion) from a run key."""
    client, _, motion = key.partition("/")
    return client, motion or DEFAULT_MOTION


def motions(root):
    """The motions this engine has (motions/<motion>.yml)."""
    d = os.path.join(root, "motions")
    return sorted(f[:-4] for f in os.listdir(d) if f.endswith(".yml")) if os.path.isdir(d) else []


def home():
    return os.path.abspath(os.path.expanduser(os.environ.get(HOME_ENV) or "~/creator-sourcing"))


def client_path(client):
    return os.path.join(home(), "clients", "%s.yml" % client)


def legacy_path(root, client):
    return os.path.join(root, "config", "%s.yml" % client)


def _read(path):
    with open(path) as f:
        return yaml.safe_load(f) or {}


def merge(base, top):
    """base updated by top: dictionaries merge key by key, any other value replaces."""
    out = copy.deepcopy(base)
    for k, v in (top or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def layers(root, client, platform, motion=None):
    """[(source label, dict)] lowest first, for this client, platform and motion."""
    if platform not in PLATFORMS:
        raise ValueError("unknown platform %r" % platform)
    if motion is None and DEFAULT_MOTION in motions(root):
        motion = DEFAULT_MOTION  # every run is a motion; Trusted when none is named
    out = []
    if motion:
        mp = os.path.join(root, "motions", "%s.yml" % motion)
        if not os.path.exists(mp):
            raise FileNotFoundError("no motion %r in this engine (motions/%s.yml)" % (motion, motion))
        m = _read(mp)
        if m.get("available_on") and platform not in m["available_on"]:
            raise ValueError("the %s motion is not available on %s (motions/%s.yml: available_on %s)" % (motion, platform, motion, ", ".join(m["available_on"])))
        out.append(("motion %s" % motion, m.get("common") or {}))
        out.append(("motion %s, %s" % (motion, platform), (m.get("platforms") or {}).get(platform) or {}))
    cp = client_path(client)
    if os.path.exists(cp):
        c = _read(cp)
        out.append(("client file", {k: v for k, v in c.items() if k not in SECTIONS}))
        out.append(("client file, %s" % platform, (c.get("platforms") or {}).get(platform) or {}))
        if motion:
            ov = (c.get("overrides") or {}).get(motion) or {}
            out.append(("client override %s" % motion, {k: v for k, v in ov.items() if k != "platforms"}))
            out.append(("client override %s, %s" % (motion, platform), (ov.get("platforms") or {}).get(platform) or {}))
    else:
        lp = legacy_path(root, client)
        if not os.path.exists(lp):
            raise FileNotFoundError("no client file %s and no config/%s.yml" % (cp, client))
        out.append(("config/%s.yml" % client, _read(lp)))
    return out


def load(root, client, platform, motion=None):
    """The resolved settings for this client on this platform (and motion)."""
    d = {}
    for _, layer in layers(root, client, platform, motion):
        d = merge(d, layer)
    if "band" not in d and d.get("tiers") and d.get("tier_table"):  # no band of its own: the span of the chosen tiers
        from . import tiers
        b = tiers.band(d["tiers"], d["tier_table"])
        if b:
            d["band"] = b
    return d


def source(root, client, platform, motion=None):
    """Where the settings come from: the client file's path, or 'config/<client>.yml'."""
    return client_path(client) if os.path.exists(client_path(client)) else "config/%s.yml" % client


def explain(root, client, platform, motion=None):
    """[(dotted key, value, the layer that set it)] for every resolved value."""
    seen = {}

    def walk(d, label, prefix=""):
        for k, v in d.items():
            key = prefix + str(k)
            if isinstance(v, dict) and v:
                walk(v, label, key + ".")
            else:
                seen[key] = (v, label)
    for label, layer in layers(root, client, platform, motion):
        walk(layer, label)
    return [(k, v, label) for k, (v, label) in sorted(seen.items())]


def todos(d, prefix=""):
    """Dotted keys whose value still holds a TODO placeholder."""
    out = []
    for k, v in (d or {}).items():
        key = prefix + str(k)
        if isinstance(v, dict):
            out += todos(v, key + ".")
        elif isinstance(v, list):
            if any(isinstance(x, (str, dict)) and "TODO" in str(x) for x in v):
                out.append(key)
        elif isinstance(v, str) and "TODO" in v:
            out.append(key)
    return out


# What belongs to the brand, the same on every platform. Everything else (bands, floors, searches, caps,
# platform wording) is tuned per engine and lives under `platforms.<platform>`.
BRAND_KEYS = ("company", "website", "brand_terms", "brand_handles", "existing_partners", "direct_competitors", "indirect_competitors",
              "regulated", "advisers", "brand_safety", "brand_safety_rx", "core_rx", "domain_rx", "off_hard_rx", "off_soft_rx",
              "corporate_names", "outreach", "product_rx", "seeding", "ugc")
GEO_BRAND_KEYS = ("mode", "markets", "market_langs", "home_markers_rx", "out_markers_rx", "require_place", "places", "search_place")


def scaffold(template, platform, client, existing=None, skip=()):
    """A client file with this platform added: brand settings from the engine's template where the file has
    none yet, and the template's platform settings as `platforms.<platform>`, leaving out the keys in `skip`
    (the motion-owned settings, when the engine has motion files). Returns (doc, added)."""
    doc = copy.deepcopy(existing) if existing else {"client": client}
    for k in BRAND_KEYS:
        if k in template and k not in doc:
            doc[k] = copy.deepcopy(template[k])
    tgeo = template.get("geo") or {}
    geo = doc.setdefault("geo", {})
    for k in GEO_BRAND_KEYS:
        if k in tgeo and k not in geo:
            geo[k] = copy.deepcopy(tgeo[k])
    plats = doc.setdefault("platforms", {})
    if platform in plats:
        return doc, False
    part = {k: copy.deepcopy(v) for k, v in template.items() if k not in BRAND_KEYS and k != "geo" and k not in skip}
    pgeo = {k: copy.deepcopy(v) for k, v in tgeo.items() if k not in GEO_BRAND_KEYS}
    if pgeo:
        part["geo"] = pgeo
    plats[platform] = part
    return doc, True


def clients(platform=None):
    """Client names that have a client file in the home; with a platform, only those set up for it."""
    d = os.path.join(home(), "clients")
    names = sorted(f[:-4] for f in os.listdir(d) if f.endswith(".yml") and not f.startswith("_")) if os.path.isdir(d) else []
    if platform:
        names = [n for n in names if platform in (_read(client_path(n)).get("platforms") or {})]
    return names


def brands(root, platform):
    """Every client this engine can run: client files set up for the platform, plus old config/<client>.yml files."""
    cdir = os.path.join(root, "config")
    old = [f[:-4] for f in os.listdir(cdir) if f.endswith(".yml") and not f.startswith("_")] if os.path.isdir(cdir) else []
    return sorted(set(old) | set(clients(platform)))
