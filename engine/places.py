"""Which city a creator is in, as a field: the city, its country and where the creator said it.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core). The market check (filters.geo_signal, geo.require_place) only says that a target
place was named; this names which one, so a CRM can fill a city and a country without reading the note.

Cities come from the client file (`geo.places`, a city per key with its country and words) or, without
it, from the built-in table below, narrowed to the client's markets:

  geo:
    places:
      Plantville: {country: GB, rx: '\\bplantville\\b|\\bfern street\\b'}

The bio and the display name decide on their own, as in the market check. Otherwise the city named in the
most posts wins, leaving out posts about a trip. Reads only text the creator wrote.
"""
import re

# Words for each city: its name, the neighbourhoods and local words creators use. Order breaks ties.
CITIES = [
    ("London", "GB", r"\blondon(er|ers)?\b|\blondres\b|\bshoreditch\b|\bhackney\b|\bbrixton\b|\bpeckham\b|\bclapham\b|\bislington\b|\bcamden\b"
                     r"|\bnotting hill\b|\bdalston\b|\bwalthamstow\b|\bcroydon\b|\bwimbledon\b|\b(east|south|north|west) london\b|\btfl\b|\bthe tube\b|\boyster card\b"),
    ("New York", "US", r"\bnew york(er|ers)?\b|\bnyc\b|\bmanhattan\b|\bbrooklyn\b|\bqueens\b|\bthe bronx\b|\bstaten island\b|\bharlem\b|\bwilliamsburg\b"
                       r"|\bbushwick\b|\bastoria\b|\bupper (east|west) side\b|\blower east side\b|\bthe mta\b"),
    ("Paris", "FR", r"\bparis\b|\bparisienne?s?\b|\bparisian\b|\bparigot\b|\bpaname\b|\ble marais\b|\bmontmartre\b|\bcanal saint[- ]martin\b|\bbelleville\b"
                    r"|\bpigalle\b|\boberkampf\b|\bbatignolles\b|\bmontparnasse\b|\bm[ée]nilmontant\b"),
    ("Manchester", "GB", r"\bmanchester\b|\bmanc\b|\bsalford\b|\bstockport\b"),
    ("Birmingham", "GB", r"\bbirmingham\b|\bbrum(mie)?\b"),
    ("Glasgow", "GB", r"\bglasgow\b"),
    ("Edinburgh", "GB", r"\bedinburgh\b"),
    ("Leeds", "GB", r"\bleeds\b"),
    ("Liverpool", "GB", r"\bliverpool\b|\bscouse\b"),
    ("Bristol", "GB", r"\bbristol\b"),
    ("Brighton", "GB", r"\bbrighton\b"),
    ("Newcastle", "GB", r"\bnewcastle\b|\bgeordie\b"),
    ("Sheffield", "GB", r"\bsheffield\b"),
    ("Nottingham", "GB", r"\bnottingham\b"),
    ("Cardiff", "GB", r"\bcardiff\b"),
    ("Belfast", "GB", r"\bbelfast\b"),
    ("Dublin", "IE", r"\bdublin\b"),
    ("Berlin", "DE", r"\bberlin(er)?\b|\bkreuzberg\b|\bneuk[öo]lln\b|\bprenzlauer berg\b|\bfriedrichshain\b"),
    ("Munich", "DE", r"\bmunich\b|\bm[üu]nchen\b"),
    ("Hamburg", "DE", r"\bhamburg\b"),
    ("Vienna", "AT", r"\bvienna\b|\bwien\b"),
    ("Amsterdam", "NL", r"\bamsterdam\b"),
    ("Madrid", "ES", r"\bmadrid\b"),
    ("Barcelona", "ES", r"\bbarcelona\b"),
    ("Lyon", "FR", r"\blyon\b"),
    ("Los Angeles", "US", r"\blos angeles\b|\bhollywood\b|\bsanta monica\b|\bsilver lake\b"),
    ("Chicago", "US", r"\bchicago\b"),
    ("San Francisco", "US", r"\bsan francisco\b|\bthe bay area\b"),
    ("Toronto", "CA", r"\btoronto\b|\bthe 6ix\b"),
    ("Sydney", "AU", r"\bsydney\b|\bbondi\b"),
    ("Melbourne", "AU", r"\bmelbourne\b"),
]

# Countries named outright, for creators who give a country and no city. Checked in the bio and name only:
# a caption saying "UK" is too often about something else.
COUNTRIES = [
    ("GB", r"\buk\b|\bunited kingdom\b|\bengland\b|\bscotland\b|\bwales\b|\bnorthern ireland\b|\bbritish\b|\bbritain\b|\U0001F1EC\U0001F1E7"),
    ("IE", r"\bireland\b|\birish\b|\U0001F1EE\U0001F1EA"),
    ("US", r"\busa\b|\bunited states\b|\U0001F1FA\U0001F1F8"),
    ("FR", r"\bfrance\b|\bfran[cç]aise?\b|\U0001F1EB\U0001F1F7"),
    ("DE", r"\bgermany\b|\bdeutschland\b|\U0001F1E9\U0001F1EA"),
    ("AT", r"\baustria\b|\b[öo]sterreich\b|\U0001F1E6\U0001F1F9"),
    ("NL", r"\bnetherlands\b|\bnederland\b|\U0001F1F3\U0001F1F1"),
    ("ES", r"\bspain\b|\bespa[ñn]a\b|\U0001F1EA\U0001F1F8"),
    ("CA", r"\bcanada\b|\U0001F1E8\U0001F1E6"),
    ("AU", r"\baustralia\b|\U0001F1E6\U0001F1FA"),
]
COUNTRY_RX = [(cc, re.compile(rx, re.I)) for cc, rx in COUNTRIES]

# A post about a trip names a city the creator does not live in (same words as the canvas local check).
VISITOR_RX = re.compile(r"\b(?:first|my)\s+(?:\w+\s+)?(?:trip|visit|time in)\b|\bvisiting\b|\bvacation\b|\bholiday in\b|\blanding in\b"
                        r"|\bjet ?lag\b|\bday trip\b|\bweekend in\b|\btravel(?:l?ing)? to\b|\btourist\b|\bitinerary\b", re.I)

# A city counts as confirmed from the bio or name, or from at least this many posts. One passing mention is
# reported (the reviewer sees it) but not confirmed, so a CRM never fills a city from it.
MIN_POSTS = 2


def table(cfg):
    """[(city, country, compiled rx)]: the client's `geo.places`, else the built-in cities in the client's markets."""
    geo = cfg.get("geo") or {}
    own = geo.get("places") or {}
    if own:
        return [(city, (row.get("country") or "").upper() or None, re.compile(row["rx"], re.I)) for city, row in own.items() if row.get("rx")]
    markets = {m.upper() for m in geo.get("markets") or []}
    return [(city, cc, re.compile(rx, re.I)) for city, cc, rx in CITIES if not markets or cc in markets]


def place_of(cfg, name="", bio="", captions=(), channel_country=None):
    """{"city", "country", "where", "hits", "also", "confirmed"} for where the creator is, or None.

    where: "bio" (bio or display name, which decides on its own), "posts" (hits = posts naming the city),
    or "channel" (no city; the country set on the account, YouTube). city is None when only a country is
    known. also lists other cities named in the same place, so a reviewer sees a split. confirmed is False
    for a city from a single post: shown in the note, never written to a CRM city field.
    """
    rows = table(cfg)
    who = " ".join(t for t in (name, bio) if t)
    found = sorted((-len(rx.findall(who)), i) for i, (_, _, rx) in enumerate(rows) if rx.search(who))
    where = "bio"
    if not found:
        posts = [c for c in captions if c and not VISITOR_RX.search(c)]
        found = sorted((-n, i) for i, n in ((i, sum(1 for c in posts if rx.search(c))) for i, (_, _, rx) in enumerate(rows)) if n)
        where = "posts"
    if found:
        n, i = found[0]
        city, cc, _ = rows[i]
        return {"city": city, "country": cc, "where": where, "hits": -n, "also": [rows[j][0] for _, j in found[1:]],
                "confirmed": where == "bio" or -n >= MIN_POSTS}
    cc = next((cc for cc, rx in COUNTRY_RX if rx.search(who)), None)
    if cc:
        return {"city": None, "country": cc, "where": "bio", "hits": 1, "also": [], "confirmed": True}
    if channel_country:
        return {"city": None, "country": channel_country.upper(), "where": "channel", "hits": 1, "also": [], "confirmed": True}
    return None


def describe(place):
    """One line for the note: 'London, GB (bio)', 'London, GB (3 posts; also Paris)', 'GB (bio, no city)'."""
    if not place:
        return "not named"
    if place["where"] == "posts":
        src = "%d post%s%s" % (place["hits"], "" if place["hits"] == 1 else "s", "" if place["confirmed"] else ", unconfirmed")
    else:
        src = place["where"]
    if not place.get("city"):
        return "%s (%s, no city)" % (place["country"], src)
    also = "; also %s" % ", ".join(place["also"]) if place.get("also") else ""
    return "%s%s (%s%s)" % (place["city"], ", " + place["country"] if place.get("country") else "", src, also)


def of_record(cfg, r):
    """place_of from a saved handoff record: name, bio, recent and entry post captions, the account's country."""
    caps = [v.get("caption") or "" for v in r.get("recent_videos") or []] + [x.get("caption") or "" for x in r.get("entry_posts") or []]
    return place_of(cfg, r.get("name") or "", r.get("bio") or "", caps, r.get("country"))


def crm_fields(place):
    """The CRM columns: city only when confirmed, country whenever known, and how it was found."""
    return {"city": place["city"] if place and place["city"] and place["confirmed"] else "",
            "country": (place or {}).get("country") or "", "place_source": describe(place) if place else ""}
