"""Vetting rules learned from live runs, kept word for word the same in the TikTok, Instagram and
YouTube engines. Each repo carries its own copy and imports nothing from the others.

  account_veto       accounts that are never creators: public office, unions, institutions, media,
                     company voice, all-ads accounts
  adviser_gate       regulated advisers, brokers and agents; a business behind one is never a creator
  journalist         journalists and broadcasters, who may not be allowed to take paid work
  brand_safety       per-category veto words (config `brand_safety`, `brand_safety_rx`)
  expat_place        a creator living outside the market: flagged, never rejected on that alone
  link_deals         referral, affiliate and code links on a link page
  affiliate_signal   referral and affiliate links as a brand-proof signal (a positive one)
  bait_rows          keyword-bait comments that trigger an automated DM, left out of the audience check

Every rule reads only text the creator wrote (display name, bio, link titles and addresses, captions).
"""
import re

from urllib.parse import urlparse

I = re.I | re.S

# ---------------- account types that are never creators ----------------

# Checked on the display name and the bio. Classes are kept narrow on purpose: a creator who talks
# about parliament or a university is fine; an account that is one is not.
ACCOUNT_VETO = [
    ("public_office", r"\bmember of parliament\b|\bMP for\b|\b(MSP|MEP|MLA|MS) for\b|\bcouncillor\b|\bmayor\b|parliament\.uk\b|\bshadow (chancellor|secretary|minister)\b"
                      r"|\bminister (for|of)\b|@(uklabour|conservatives|libdems|thegreenparty|thesnp|reformuk)\b|\bprospective (parliamentary )?candidate\b"),
    ("union_or_campaign", r"\btrade union\b|\bjoin (a|the|our) union\b|\bpromoted by\b.{0,80}\b(road|street|square|lane|avenue|[A-Z]{1,2}\d{1,2}[A-Z]? ?\d[A-Z]{2})\b"),
    ("institution", r"\bstudents'? union\b|\bstudent services\b|\b(city|county|borough|district|parish|town) council\b|\bnhs (trust|foundation)\b"
                    r"|\b(society|club)\b.{0,30}\b(uni|university|college)\b|\b(uni|university|college)('s)?\b.{0,30}\bsociet(y|ies)\b"),
    ("media", r"\bbreaking (news|stories)\b|\blive updates\b|\bpowered by (the )?\w+ (paper|times|news|media)\b|\bnewsroom\b|\bnews (you need|for (the )?\w+ers)\b|\bofficial (account|page) of\b"),
    ("company", r"\bjoin (for )?free today\b|\bdownload (the|our) app\b|\bdisclosures?:|\bwe help (you|u) (save|get|find|switch)\b"),
    ("promotion_account", r"\ball (of )?my content is #?(ad|ads|sponsored)\b"),
]
# The display name alone: an institution or a news page names itself as one.
NAME_VETO = [
    ("institution", r"\b(university|college|students'? union|council(?! tax)|society)\b"),
    ("media", r"\bnews(?!letter)"),
]
_VETO = [(k, re.compile(rx, I)) for k, rx in ACCOUNT_VETO]
_NAME_VETO = [(k, re.compile(rx, I)) for k, rx in NAME_VETO]


def account_veto(name, bio):
    """'class:matched words' when the account is an organisation, office or outlet, else None."""
    for k, rx in _NAME_VETO:
        m = rx.search(name or "")
        if m:
            return "%s:%s" % (k, m.group(0)[:40])
    blob = "%s\n%s" % (name or "", bio or "")
    for k, rx in _VETO:
        m = rx.search(blob)
        if m:
            return "%s:%s" % (k, m.group(0)[:40])
    return None


# ---------------- advisers, brokers, agents ----------------

ADVISER_RX = re.compile(r"\bmortgage (broker|adviser|advisor|advice|expert|specialist)s?\b|\bmortgages?\b.{0,40}\bprotection\b|\b(independent )?financial (adviser|advisor|planner)\b"
                        r"|\bIFA\b|\bwealth (manager|management)\b|\bfca[- ](regulated|authorised|authorized)\b|\b(insurance|protection) (broker|adviser|advisor)\b"
                        r"|\bestate agen(t|cy)\b|\breal estate\b|\brealtor\b|\bletting agen(t|cy)\b", I)
# "I'm not a financial adviser", "this is not financial advice": a disclaimer, not a job title.
NEGATED_RX = re.compile(r"\b(not|isn'?t|aren'?t|never|no)\b[^.\n]{0,30}$", I)
# What turns an adviser into a business behind the account: a booking line, a phone number, a firm.
BUSINESS_RX = re.compile(r"\bbook (a|your) (free )?(call|consultation|appointment)\b|(?<![\d£$€.,])\+?\d[\d \-]{8,}\d(?![\d,])|\b(ltd|limited|llp)\b|\b\d+\+? (5[- ]star )?reviews\b"
                         r"|\bhelping (buyers|sellers|customers)\b", I)


def adviser(name, bio):
    """('adviser_business' | 'adviser_person', matched words) or None.

    A business (a booking line, a phone number, a firm) is never a creator. A named person who is a
    regulated adviser may be one; config `advisers` decides: flag (default) | reject | allow."""
    blob = "%s\n%s" % (name or "", bio or "")
    m = next((x for x in ADVISER_RX.finditer(blob) if not NEGATED_RX.search(blob[max(0, x.start() - 40): x.start()])), None)
    if not m:
        return None
    b = BUSINESS_RX.search(blob)
    return ("adviser_business", "%s + %s" % (m.group(0)[:30], b.group(0)[:20])) if b else ("adviser_person", m.group(0)[:40])


def adviser_gate(cfg, name, bio):
    """(reject_reason, flag) for the account; both None when it is not an adviser."""
    mode = (cfg.get("advisers") or "flag").lower()
    a = adviser(name, bio)
    if not a or mode == "allow":
        return None, None
    kind, words = a
    if kind == "adviser_business" or mode == "reject":
        return "%s:%s" % (kind, words), None
    return None, "regulated adviser or broker (%s): their own rules on endorsements may apply, and they may compete with the brand. Check before outreach" % words


# ---------------- journalists and broadcasters ----------------

JOURNO_RX = re.compile(r"\bjournalist\b|\bcolumnist\b|\bcorrespondent\b|\bbroadcaster\b|\bpresenter\b|\breporter\b|\b(money|consumer|finance|personal finance) (editor|expert)\b", I)
OUTLET_RX = re.compile(r"\bbbc\w*|\bitv\b|\blbc\b|\bsky news\b|\bchannel 4\b|\bfinancial times\b|\bthe (guardian|telegraph|times|sun|mirror|independent)\b|\bdaily mail\b|\bthe one show\b|\bpanorama\b|\bmorning live\b", I)


def journalist(name, bio):
    """A flag when the creator works in the media, else None. A role word is needed: 'as seen on the BBC' alone is not one."""
    blob = "%s\n%s" % (name or "", bio or "")
    m = JOURNO_RX.search(blob)
    if not m:
        return None
    outlets = sorted({o.group(0) for o in OUTLET_RX.finditer(blob)}, key=str.lower)
    return "journalist or broadcaster (%s%s): newsroom rules may rule out paid promotions. Check first; a PR or expert angle may fit better" % (
        m.group(0), ", " + ", ".join(outlets[:3]) if outlets else "")


# ---------------- brand safety ----------------

SAFETY_PRESETS = {
    "general": r"\bonlyfans\b|\bnsfw\b|\b18\+ only\b",
    "finance": r"\bsovereign (citizen|individual|empowerment)\b|\bfreem[ae]n on the land\b|\blawful (rebellion|excuse|notice)\b|\bstraw ?man\b|\bcommon law (court|notice)\b"
               r"|\b(don'?t|stop|never|refuse to) pay(ing)? (your )?council tax\b|\bcouncil tax is (illegal|unlawful|optional)\b|\bdebts? (is|are) (illegal|unenforceable)\b"
               r"|\bguaranteed (returns|profits?)\b|\b(forex|crypto) signals\b",
}


def safety_rx(cfg):
    """The veto words for this brand: the presets named in config `brand_safety` (default: general) plus `brand_safety_rx`."""
    parts = [SAFETY_PRESETS[p] for p in (cfg.get("brand_safety") or ["general"]) if p in SAFETY_PRESETS]
    if cfg.get("brand_safety_rx"):
        parts.append(re.sub(r"\s*\|\s*", "|", str(cfg.get("brand_safety_rx")).strip()))
    return re.compile("|".join(parts), I) if parts else None


def brand_safety(cfg, text):
    rx = safety_rx(cfg)
    m = rx.search(text or "") if rx else None
    return "brand_safety:%s" % m.group(0)[:40] if m else None


# ---------------- geography ----------------

# Added to the built-in out-of-market vocabulary (UK and Ireland market). Countries that UK creators
# name as their heritage are left out on purpose; cities and currencies say where someone lives.
EXTRA_OUT = (r"\bthailand\b|\bbangkok\b|\bphuket\b|\bchiang mai\b|\bcnx\b|\bbali\b|\bindonesia\b|\bdubai\b|\babu dhabi\b|\buae\b|\bmumbai\b|\bdelhi\b|\bbangalore\b"
             r"|\bbengaluru\b|\bhyderabad\b|₹|\bsingapore\b|\bhong kong\b|\bmanila\b|\bphilippines\b|\bnew zealand\b|\bauckland\b|\bperth,? (wa|western australia)\b"
             r"|\bbrisbane\b|\badelaide\b|\bqueensland\b|\bnsw\b|\bvancouver\b|\bmontreal\b|\bcalgary\b|\bontario\b|\bjohannesburg\b|\bcape town\b|\blagos\b|\bnairobi\b"
             r"|\baccra\b|\bmalaysia\b|\bkuala lumpur\b|\bvietnam\b|\btokyo\b|\bmexico\b|\ba\$\d|\bau\$|\bnz\$")
EXPAT_RX = re.compile(r"\b(expat|ex-pat|living in|live in|based in|moved to|relocated to|life in|making (a )?home in|now in|calling\b.{0,15}\bhome)\b", I)
FLAG_PAIR_RX = re.compile("([\U0001F1E6-\U0001F1FF]{2}) ?(?:in|→|->|➡️?|✈️?) ?([\U0001F1E6-\U0001F1FF]{2})")


def expat_place(cfg, text):
    """Where a creator says they live when that is outside the market ('expat in Thailand', '🇬🇧 in 🇹🇭').

    A relocated creator's audience is often still the home market, so this is a flag, not a reject."""
    t = text or ""
    for m in FLAG_PAIR_RX.finditer(t):
        a, b = m.group(1), m.group(2)
        if a in cfg.home_flags and b not in cfg.home_flags:
            return b
    for m in EXPAT_RX.finditer(t):
        near = cfg.out_rx.search(t[m.end(): m.end() + 40])
        if near:
            return near.group(0)
    return None


# ---------------- link pages: referral, affiliate and code links ----------------

REFERRAL_RX = re.compile(r"\brefer(ral)?s?\b|\binvite\b|sign[- ]?up bonus|\bfree (share|shares|stock|£|\$|€|\d)|\bget £\d|\bcash ?back\b|\baffiliate\b|\bmy link\b"
                         r"|\bjoin (me )?(on|using)\b|\bwelcome bonus\b|\bbonus\b.{0,15}\b(when you|for joining)\b", I)
REFERRAL_URL_RX = re.compile(r"[?&](ref|referral|referrer|invite|inviter|aff|affid|affiliate|promo|code|tag)=|/(r|ref|refer|referral|invite|invites|i|join)/|/referral\b|^refer\.|\.app\.link$", I)
CODE_RX = re.compile(r"\bcode\b|% ?off|discount|\b[A-Z]{3,}\d{1,2}\b")


def host(url):
    u = url or ""
    try:
        h = urlparse(u if "://" in u else "https://" + u).netloc.lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def link_deals(links):
    """links = [{title, url}]. Counts code links and referral or affiliate links (by title or address)."""
    codes, refs = 0, 0
    for x in links:
        t, u = str(x.get("title") or ""), str(x.get("url") or "")
        if CODE_RX.search(t):
            codes += 1
        elif REFERRAL_RX.search(t) or REFERRAL_URL_RX.search(u) or REFERRAL_URL_RX.search(host(u)):
            refs += 1
    return codes, refs


def brand_haystack(link_page):
    """Link titles plus link addresses, so 'rootsy.app' is matched even when the title never names Rootsy."""
    lp = link_page or {}
    hosts = [re.sub(r"[-.]", " ", h) for h in lp.get("hosts") or []]
    return " | ".join((lp.get("titles") or []) + hosts + (lp.get("hosts") or []))


def link_page_brand_flags(cfg, link_page):
    """(own_brand_name or None, flags, {brand: kind}) for tracked brands found on the link page."""
    hay = brand_haystack(link_page)
    own, flags, found = None, [], {}
    for b in cfg.brands:
        if not (b["rx"] and b["rx"].search(hay)):
            continue
        found[b["name"]] = b["kind"]
        if b["kind"] == "own":
            own = b["name"]
        elif b["kind"] == "direct":
            flags.append("link page carries a live link or code for %s (direct competitor): check exclusivity" % b["name"])
        else:
            flags.append("link page carries a link or code for %s (indirect competitor): used to commission deals and likely open to something complementary" % b["name"])
    return own, flags, found


def affiliate_signal(rec):
    """(value 0-1, label) for brand proof from referral, affiliate and code links. A positive signal:
    the creator already earns commission from brands they like. Indirect competitors among them read as
    openness to something complementary; a direct competitor is the exclusivity check elsewhere."""
    lp = rec.get("link_page") or {}
    n = (lp.get("referrals") or 0) + (lp.get("codes") or 0) + len(rec.get("affiliate_lines") or [])
    if not n:
        return 0.0, None
    brands = rec.get("link_page_brands") or {}
    ind = sorted([b for b, k in brands.items() if k == "indirect"] + [b for b in rec.get("affiliate_brands") or [] if b not in brands])
    if ind:
        return 0.55, "runs %d referral, affiliate or code link(s), including %s: used to commission deals, likely open to something complementary" % (n, ", ".join(ind[:3]))
    return 0.5, "runs %d referral, affiliate or code link(s): used to commission deals" % n


def saturation(cfg, rec):
    """A flag when the link page is packed with deals (config `saturated_deals`, default 8)."""
    lp = rec.get("link_page") or {}
    deals = (lp.get("referrals") or 0) + (lp.get("codes") or 0)
    if deals >= cfg.get("saturated_deals", 8):
        return deals, "link page carries %d deal, code or referral links: promotes many brands, so the audience may be saturated and rates may be high" % deals
    return deals, None


# ---------------- comments ----------------

_NORM = re.compile(r"[^A-Za-z0-9 ]+")


def bait_rows(texts):
    """Indexes of keyword-bait comments: one or two words typed to trigger an automated DM ('BUDGET',
    'save', 'link please'). A comment is bait when its words repeat across the sample, or when it is a
    single word in capitals."""
    norm = [" ".join(_NORM.sub(" ", t or "").split()).lower() for t in texts]
    counts = {}
    for n in norm:
        if n:
            counts[n] = counts.get(n, 0) + 1
    out = set()
    total = len(texts) or 1
    for i, (t, n) in enumerate(zip(texts, norm)):
        words = n.split()
        if not words or len(words) > 2:
            continue
        repeated = counts[n] >= 3 or (counts[n] >= 2 and counts[n] / total >= 0.15)
        caps_word = len(words) == 1 and len(words[0]) >= 3 and (t or "").strip().strip("!.?").isupper()
        if repeated or caps_word:
            out.add(i)
    return out


def bait_flag(texture):
    t = texture or {}
    read, bait = t.get("read") or 0, t.get("bait") or 0
    if read and bait / read >= 0.4:
        return "%d of %d comments read are keyword replies that trigger an automated DM: real audience quality could not be judged from them" % (bait, read)
    return None


def standing_affiliate_lines(descriptions, share=0.4):
    """Referral, affiliate and code lines a creator repeats in most video descriptions (YouTube's standing
    boilerplate: 'Get a free share with my <broker> link ...'). These are the creator's own deals,
    a positive signal, never a sponsorship."""
    descs = [d for d in descriptions if d]
    if len(descs) < 3:
        return []
    counts = {}
    for d in descs:
        seen = set()
        for line in d.splitlines():
            ln = line.strip()
            if not ln or ln.lower() in seen:
                continue
            urls = re.findall(r"https?://\S+", ln)
            if REFERRAL_RX.search(ln) or CODE_RX.search(ln) or any(REFERRAL_URL_RX.search(u) for u in urls):
                seen.add(ln.lower())
                counts[ln.lower()] = counts.get(ln.lower(), 0) + 1
    return sorted([ln for ln, n in counts.items() if n / len(descs) >= share], key=lambda x: -counts[x])[:8]
