"""Search memory: every search the engine has run, with its history, and the run's plan drawn from it.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

A search used to be a line in the client file, run the same way every run and read to page 1 only. Here a
search is a record: lane, text, where it came from, the page it has reached, and what every run got out of
it. plan() spends the run's search budget on that record:

- about 60% on the best searches by score, continuing on the next page (Serper pages 2 to 5);
- about 30% on searches never tried, from the client file's pools, so there is always exploration;
- about 10% on the long tail: a random pick from paused and low-scoring searches, so a search written off
  on a bad day gets another chance;
- competitor searches get a fixed slice (6 a run, cycling through the brand list) so a long competitor list
  can never crowd out the creator searches; partnership ads the same, 2 a run.

A search whose last two pages were under 10% new is paused, not deleted: it comes back after 30 days at
page 1, because new creators appear. Budget left when the pools run dry goes to a second page of the best
searches, and the plan says how much stayed unused, so the operator knows the pools need phrases.

Scores run on four levels, per page read: new creators found (1), creators who passed the free gates (3), and what
happened next in HubSpot, joined every run from the snapshot the run reads (outcomes()): reached HubSpot (10), moved
past New by an operator (30), rejected by an operator for fit (-15). Finds fade with a 30-day half-life, outcomes
with 90 days. Only counts are stored; the handles that join a search to a contact stay in the engine's out/ folder.

Rotation, so the searches do not wear out (docs/adaptive-search-plan.md): the client file's `search_axes` lists
(places, moments, formats, audiences, calendar moments by month) combine through each lane's templates into
hundreds of searches (axes_phrases(), lanes()); every phrase must name a place or the city. Exploration takes the
untried ones round-robin over places, best prior first, where a prior is what the searches sharing a place, moment
or format have scored, so winners spread to their neighbours. A search already tried comes back as its "posted this
week" version on Google and YouTube (RECENT), page 1, resting 7 days when it stops yielding.

On YouTube the paged group is YouTube's own keyless search: page 2 is results 26 to 50 of the same search
(results_per_search a page), free, and the seed lanes plan themselves (engine/seeds.py) and are recorded here
through fixed(), so they are scored and shown but never chosen by plan().

Where it lives: behind a storage interface (load and save, nothing else), because the runs will move off a
laptop to a scheduled runner and every machine must read and write the same memory.

    supabase   Postgres through Supabase's REST API (PostgREST), plain HTTPS, no client library.
               SUPABASE_URL and SUPABASE_SERVICE_KEY from the environment or .env, like the other keys.
               Tables and the save function: supabase/migrations/0001_search_memory.sql.
    files      JSON lines under <CREATOR_SOURCING_HOME>/search/<client>/<platform>[-<motion>].jsonl when the
               Supabase keys are not set (and in tests). Text, append-only, no personal data.

Rules the storage keeps: the memory holds searches, pages, counts, scores and statuses, never a handle,
email or bio, and never a cap or a gate. A run writes once, at the end, in one batch keyed by run id (the
run date for this client, platform and motion), so saving a run twice never double-counts and a run that
dies midway leaves the memory untouched. Safe mode: when the memory cannot be read, the run still plans from
the client file's lanes and says so loudly in the digest; when a save fails, the run's result waits in a
local file and is saved on the next run. The engine builds the pool (its lanes as (lane, text, brand) like
plan_queries always did), asks plan() for the run, runs it with the page each search was given, and calls
record() with discovery.json and the results. ledger_md() is the digest's search ledger.
"""
import hashlib
import json
import os
import random
from datetime import date

try:
    import fcntl
except ImportError:  # Windows: no file locks
    fcntl = None

DEFAULTS = {
    "exploit": 0.6,             # share of the budget for the best searches, next page
    "explore": 0.3,             # share for searches never tried
    "tail": 0.1,                # share for a random pick from paused and low-scoring searches
    "competitor_per_run": 6,    # competitor searches a run, cycling through the brand list
    "ads_per_run": 2,           # partnership-ad searches a run (Instagram), cycling the same way
    "max_page": 5,              # the last Serper page a search is read to before it pauses
    "pages_per_run": 2,         # at most this many pages of one search in one run (budget left over)
    "pause_days": 30,           # a paused search comes back after this long, at page 1
    "pause_below_new": 0.10,    # two pages in a row under this share of new creators pause a search
    "half_life_days": 30,       # a page's yield counts half as much after this long
    "passed_weight": 3,         # one creator who passed the free gates is worth this many found
    "low_yield_warning": 15,    # the digest warns when a run passes fewer new creators than this
    # what happened next, from the HubSpot snapshot every run reads (outcomes()): the deepest signal
    "advanced_weight": 10,      # a creator from this search reached HubSpot (Stage 5 advance or human review)
    "worked_weight": 30,        # an operator moved them past New (Contacted, Negotiating, Active)
    "rejected_weight": -15,     # an operator disqualified them or stopped them for fit: cancels the pass and the push
    "outcome_half_life_days": 90,  # outcomes arrive weeks later, so they fade slower than finds
    "outcome_days": 120,        # how far back outcomes are joined to the runs that found the creator
    # rotation: lists in the client file (search_axes) become searches; rested searches come back for recent posts
    "recent_pause_days": 7,     # a "posted this week" search that stopped yielding rests this long
    "max_generated_per_lane": 600,  # combinations generated per lane at most, in a fixed order
    "platform_per_run": 0,      # platform searches a run (ScrapeCreators credits); 0 = as many as the client file's own phrases
}
RECENT = "[past week]"          # marks the "posted this week" version of a search; the engine strips it and filters by date
RECENT_LANES = ("email_dork", "keyword_post", "keyword")  # lanes whose search can ask for recent posts (Google, YouTube)
FIT_REASONS = ("Not a persona fit", "Failed screen", "Wrong location", "Low performance")  # operator stop reasons that say "wrong creator"
WORKED = ("Contacted", "Negotiating", "Active")                  # partner statuses past New: an operator agreed and reached out
REJECTED = ("Disqualified",)                                     # partner statuses that say "not for us"
# which budget a lane spends: the platform's own search (ScrapeCreators credits) or Serper
PLATFORM_LANES = ("platform_search", "partnership_ad")
CYCLED = {"competitor_collab": "competitor_per_run", "partnership_ad": "ads_per_run"}
NOT_NEW = ("skip_seen", "skip_crm", "skip_existing_partner")   # result lanes that mean "already known"
PASSED = ("review", "auto")                                      # result lanes that mean "passed the free gates"
SOURCES = ("config", "generated", "operator", "seed")  # seed: searches another part of the engine plans (YouTube's seed lanes);
                                                       # recorded and scored here, never planned here
LABELS = {"serper": "serper", "platform": "platform"}  # how a budget group is named in the plan and the notes
SEARCH_FIELDS = ("lane", "text", "brand", "source", "created", "status", "status_since", "status_why", "page", "score", "last_run", "vetoed", "veto_why")
PAGE_FIELDS = ("lane", "text", "run_id", "date", "page", "results", "new", "passed", "advanced", "worked", "rejected", "why")
URL_ENV, KEY_ENV = "SUPABASE_URL", "SUPABASE_SERVICE_KEY"


def settings(cfg):
    """The module's numbers, with the client's `search:` section on top (none of them is a gate or a cap)."""
    s = dict(DEFAULTS)
    try:
        s.update({k: v for k, v in (cfg.get("search") or {}).items() if k in DEFAULTS})
    except AttributeError:
        pass
    return s


def group(lane):
    return "platform" if lane in PLATFORM_LANES else "serper"


def is_recent(text):
    return str(text).endswith(" " + RECENT)


def split_recent(text):
    """(the search as sent, recent?): the engine sends the text without the mark and asks for posts from the past week."""
    return (text[: -len(RECENT) - 1], True) if is_recent(text) else (text, False)


def paged(lane, text=""):
    """Only Serper lanes (and YouTube's own search) continue on a later page; the platform's own search, and a
    "posted this week" search, are read from their first page."""
    return group(lane) == "serper" and not is_recent(text)


def _day(s):
    return date.fromisoformat(str(s)[:10])


def decay(age_days, half_life):
    return 0.5 ** (max(0.0, float(age_days)) / float(half_life))


def score(runs, today, s=None):
    """What a search produced, per page read, decayed: new creators found, creators who passed the free gates, and
    what happened next in HubSpot (outcomes()): reached HubSpot, moved past New by an operator, or rejected by one.
    A page recorded before the memory existed (new unknown) counts as nothing: the search is known, not yet scored."""
    s = dict(DEFAULTS, **(s or {}))
    today = _day(today)
    total = 0.0
    for r in runs:
        age = (today - _day(r["date"])).days
        if r.get("new") is not None:
            total += decay(age, s["half_life_days"]) * ((r.get("new") or 0) + s["passed_weight"] * (r.get("passed") or 0))
        total += decay(age, s["outcome_half_life_days"]) * (s["advanced_weight"] * (r.get("advanced") or 0) + s["worked_weight"] * (r.get("worked") or 0)
                                                           + s["rejected_weight"] * (r.get("rejected") or 0))
    return round(total, 3)


# ---- the client file's lists: search_axes ----
AXES = ("place", "moment", "format", "audience")


def _flat(v):
    if isinstance(v, dict):
        return [x for vals in v.values() for x in (vals or [])]
    return list(v or [])


def axes_phrases(cfg, today=None):
    """{lane: [(phrase, {axis: value})]} from the client file's `search_axes`: lists of places, moments, formats and
    audiences, combined through each lane's templates ("{moment} {place}"). Calendar moments join the moments in their
    month. A phrase must name a place or the city (the market marker), or it is dropped. Fixed order, so every run and
    every machine builds the same pool; at most max_generated_per_lane per lane."""
    try:
        ax = cfg.get("search_axes") or {}
    except AttributeError:
        return {}
    if not ax or not ax.get("templates"):
        return {}
    s = settings(cfg)
    month = _day(today or date.today()).month
    vals = {"place": _flat(ax.get("places")), "format": _flat(ax.get("formats")), "audience": _flat(ax.get("audiences")),
            "moment": _flat(ax.get("moments")) + [m for k, ms in (ax.get("calendar") or {}).items() if int(k) == month for m in (ms or [])]}
    city = str(ax.get("city") or "").lower()
    markers = [x.lower() for x in vals["place"]] + ([city] if city else [])
    out = {}
    for lane, templates in (ax.get("templates") or {}).items():
        seen, rows = set(), []
        for tpl in templates or []:
            used = [a for a in AXES if "{%s}" % a in tpl]
            combos = [{}]
            for a in used:
                combos = [dict(c, **{a: v}) for c in combos for v in vals[a]]
            for c in combos:
                phrase = " ".join(tpl.format(**c).split())
                low = phrase.lower()
                if not phrase or low in seen or not any(m and m in low for m in markers):
                    continue
                seen.add(low)
                rows.append((phrase, c))
        # interleave so the first phrases of a lane already spread over every place, then cap
        by_place = {}
        for ph, c in rows:
            by_place.setdefault(c.get("place"), []).append((ph, c))
        mixed, i = [], 0
        while any(i < len(v) for v in by_place.values()):
            mixed += [v[i] for v in by_place.values() if i < len(v)]
            i += 1
        out[lane] = mixed[: s["max_generated_per_lane"]]
    return out


def lanes(cfg, today=None):
    """The client file's lanes with the generated phrases added after its own: what an engine's plan_queries builds its
    pool from. A client file without search_axes gets exactly its lanes back."""
    base = dict(cfg["lanes"] or {})
    for lane, rows in axes_phrases(cfg, today).items():
        own = list(base.get(lane) or []) if isinstance(base.get(lane), list) else []
        low = {str(x).lower() for x in own}
        base[lane] = own + [ph for ph, _ in rows if ph.lower() not in low]
    return base


def recent_lanes(cfg):
    try:
        r = (cfg.get("search_axes") or {}).get("recent")
    except AttributeError:
        r = None
    if r is False or r == "off":
        return ()
    if isinstance(r, dict) and r.get("lanes") is not None:
        return tuple(r["lanes"])
    return RECENT_LANES


# ---- storage: load and save, nothing else ----
class StoreError(Exception):
    pass


def _env(key):
    """The engines' key reader (.env or the environment); plain environment where the module runs alone."""
    try:
        from .providers.http import env
        return env(key)
    except Exception:
        return os.environ.get(key) or ""


def _http(url, headers=None, body=None, timeout=30):
    """(status, json): the engines' HTTP helper, or the standard library where the module runs alone."""
    try:
        from .providers.http import call
        return call(url, headers, body, timeout=timeout)
    except ImportError:
        import urllib.error
        import urllib.request
        data = json.dumps(body).encode() if body is not None else None
        h = {"Accept": "application/json"}
        h.update(headers or {})
        if data:
            h["Content-Type"] = "application/json"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
                return r.status, json.loads(r.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as e:
            return e.code, {"_error": e.read().decode("utf-8", "replace")[:300]}
        except Exception as e:
            return 0, {"_error": str(e)[:300]}


HTTP = [_http]  # tests put a fake here


def _merge_search(old, new):
    """Two states of one search, from any order of saves: the furthest page, the latest run, the newest status."""
    if old is None:
        return dict(new)
    out = dict(old)
    for k in ("brand", "source", "created"):
        out[k] = out.get(k) or new.get(k)
    out["page"] = max(old.get("page") or 0, new.get("page") or 0)
    out["last_run"] = max(old.get("last_run") or "", new.get("last_run") or "") or None
    if (new.get("status_since") or "") >= (old.get("status_since") or ""):
        for k in ("status", "status_since", "status_why", "score"):
            out[k] = new.get(k)
    if new.get("vetoed"):
        out["vetoed"], out["veto_why"] = new["vetoed"], new.get("veto_why")
    return out


class FileStore:
    """JSON lines per client, platform and motion under the config home's search/ folder. Append-only: a save
    appends the run's search states and pages; a load folds them (merge rules above, the latest page row wins)."""

    def __init__(self, home):
        self.home = home

    def describe(self):
        return "files: %s" % os.path.join(self.home, "search")

    def path(self, client, platform, motion):
        name = platform if (motion or "trusted") == "trusted" else "%s-%s" % (platform, motion)
        return os.path.join(self.home, "search", client, name + ".jsonl")

    def load(self, client, platform, motion):
        p = self.path(client, platform, motion)
        searches, pages = {}, {}
        if not os.path.exists(p):
            return {"searches": [], "pages": []}
        with open(p, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    raise StoreError("%s line %d is not JSON" % (p, n))
                if o.get("t") == "search":
                    k = (o["lane"], o["text"])
                    searches[k] = _merge_search(searches.get(k), o)
                elif o.get("t") == "page":
                    pages[(o["lane"], o["text"], o.get("run_id"), o.get("page"))] = o
        return {"searches": [{k: v for k, v in d.items() if k != "t"} for d in searches.values()],
                "pages": [{k: v for k, v in d.items() if k != "t"} for d in pages.values()]}

    def save(self, client, platform, motion, run):
        p = self.path(client, platform, motion)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        lines = [json.dumps(dict(d, t="search"), ensure_ascii=False, sort_keys=True) for d in run["searches"]]
        lines += [json.dumps(dict(d, t="page"), ensure_ascii=False, sort_keys=True) for d in run["pages"]]
        with open(p + ".lock", "a") as lk:
            if fcntl:
                fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                with open(p, "a", encoding="utf-8") as f:
                    f.write("".join(l + "\n" for l in lines))
            finally:
                if fcntl:
                    fcntl.flock(lk, fcntl.LOCK_UN)


class SupabaseStore:
    """Supabase's REST API (PostgREST) over plain HTTPS. The service key is sent as a header and never printed.
    load() reads the two tables; save() calls the save_search_run function from the migration, one transaction."""

    def __init__(self, url, key):
        self.url, self.key = url.rstrip("/"), key

    def describe(self):
        host = self.url.split("//")[-1].split("/")[0]
        return "supabase: %s (tables searches, search_pages)" % host

    def _headers(self, extra=None):
        h = {"apikey": self.key, "Authorization": "Bearer %s" % self.key}
        h.update(extra or {})
        return h

    def _get(self, table, client, platform, motion):
        q = "%s/rest/v1/%s?select=*&client=eq.%s&platform=eq.%s&motion=eq.%s" % (self.url, table, _q(client), _q(platform), _q(motion or "trusted"))
        status, body = HTTP[0](q, self._headers(), None)
        if status != 200 or not isinstance(body, list):
            raise StoreError("supabase %s: http %s %s" % (table, status, (body or {}).get("_error", "") if isinstance(body, dict) else ""))
        return body

    def load(self, client, platform, motion):
        return {"searches": [{k: r.get(k) for k in SEARCH_FIELDS} for r in self._get("searches", client, platform, motion)],
                "pages": [{k: r.get(k) for k in PAGE_FIELDS} for r in self._get("search_pages", client, platform, motion)]}

    def save(self, client, platform, motion, run):
        body = {"p_client": client, "p_platform": platform, "p_motion": motion or "trusted", "p_run_id": run["run_id"],
                "p_searches": run["searches"], "p_pages": run["pages"]}
        status, out = HTTP[0](self.url + "/rest/v1/rpc/save_search_run", self._headers({"Prefer": "return=minimal"}), body)
        if status not in (200, 201, 204):
            raise StoreError("supabase save_search_run: http %s %s" % (status, (out or {}).get("_error", "") if isinstance(out, dict) else ""))


def _q(v):
    import urllib.parse
    return urllib.parse.quote(str(v), safe="")


def store(home=None):
    """The backend: Supabase when its keys are set, otherwise files under the config home."""
    url, key = _env(URL_ENV), _env(KEY_ENV)
    if url and key:
        return SupabaseStore(url, key)
    return FileStore(home or os.getcwd())


def describe_store(home=None):
    """For doctor.py: which backend is active, and the keys' presence (never their values)."""
    url, key = _env(URL_ENV), _env(KEY_ENV)
    if url and key:
        return store(home).describe()
    missing = [k for k, v in ((URL_ENV, url), (KEY_ENV, key)) if not v]
    return "%s (%s not set; set both for Supabase)" % (FileStore(home or os.getcwd()).describe(), " and ".join(missing))


def memory_files(home, client=None):
    """[(path, client, platform, motion)] for every memory file under <home>/search/, optionally for one client."""
    out, base = [], os.path.join(home, "search")
    for c in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        if client and c != client or not os.path.isdir(os.path.join(base, c)):
            continue
        for name in sorted(os.listdir(os.path.join(base, c))):
            if name.endswith(".jsonl"):
                platform, _, motion = name[:-len(".jsonl")].partition("-")
                out.append((os.path.join(base, c, name), c, platform, motion or "trusted"))
    return out


def import_files(home, dest, client=None, dry_run=False):
    """Copy the files backend into another store (Supabase), once, when its keys arrive: every search's folded
    state and every page read, one save per file. Each page keeps its own run id and the save function merges
    searches by the same rules as the files, so importing twice changes nothing. The files are left as they are.
    -> [{"file", "client", "platform", "motion", "searches", "pages", "runs", "error"}]"""
    src, report = FileStore(home), []
    for path, c, platform, motion in memory_files(home, client):
        r = {"file": path, "client": c, "platform": platform, "motion": motion, "error": None}
        try:
            data = src.load(c, platform, motion)
            r.update(searches=len(data["searches"]), pages=len(data["pages"]),
                     runs=len({p.get("run_id") for p in data["pages"]}))
            if not dry_run and (data["searches"] or data["pages"]):
                dest.save(c, platform, motion, {"run_id": "import", "searches": data["searches"], "pages": data["pages"]})
        except StoreError as e:
            r["error"] = str(e)
        report.append(r)
    return report


# ---- the memory of one client, platform and motion ----
class Memory:
    """The searches of one client, platform and motion, read from the store at the start of the run and written back
    once at the end. Without a store it lives in this process only (dry runs with --no-state, tests)."""

    def __init__(self, store=None, client="", platform="", motion="trusted", pending_path=None):
        self.store, self.client, self.platform, self.motion = store, client, platform, motion or "trusted"
        self.pending_path = pending_path
        self.searches = {}      # (lane, text) -> search dict with "runs" (pages read, oldest first)
        self.problem = None     # safe mode: why the memory could not be read
        self.notes = []
        self.touched = set()    # searches changed this run, written by save()
        self.pages = []         # pages read this run
        if store is not None:
            self.open()

    def open(self):
        """Saves still waiting from earlier runs first, then the memory itself. Never raises."""
        self._retry_pending()
        try:
            data = self.store.load(self.client, self.platform, self.motion)
        except Exception as e:
            self.problem = "SEARCH MEMORY UNREADABLE (%s): this run plans from the client file's lanes only and is saved locally for the next run" % str(e)[:160]
            return
        for d in data["searches"]:
            d = dict(d)
            d["runs"] = []
            self.searches[(d["lane"], d["text"])] = d
        for pg in sorted(data["pages"], key=lambda r: (str(r.get("date") or ""), r.get("page") or 0)):
            row = self.searches.get((pg["lane"], pg["text"]))
            if row is not None:
                row["runs"].append(dict(pg))

    def _retry_pending(self):
        if not self.pending_path or not os.path.exists(self.pending_path):
            return
        try:
            with open(self.pending_path, encoding="utf-8") as f:
                runs = [json.loads(l) for l in f if l.strip()]
            for run in runs:
                self.store.save(self.client, self.platform, self.motion, run)
            os.remove(self.pending_path)
            self.notes.append("%d earlier run%s saved to the search memory now" % (len(runs), "" if len(runs) == 1 else "s"))
        except Exception as e:
            self.notes.append("earlier runs still waiting to be saved (%s)" % str(e)[:120])

    def close(self):
        pass

    def fresh(self):
        return not self.searches and not self.problem

    # ---- reading ----
    def rows(self):
        return {k: dict(v, runs=list(v["runs"])) for k, v in self.searches.items()}

    def run_dates(self, limit=6):
        ds = sorted({r["date"] for v in self.searches.values() for r in v["runs"]}, reverse=True)
        return ds[:limit]

    # ---- writing (in memory until save) ----
    def _row(self, lane, text):
        return self.searches.get((lane, text))

    def add(self, lane, text, brand=None, source="config", today=None):
        if (lane, text) in self.searches:
            return self.searches[(lane, text)]
        today = str(today or date.today())
        d = {"lane": lane, "text": text, "brand": brand, "source": source, "created": today, "status": "active", "status_since": today,
             "status_why": None, "page": 0, "score": 0.0, "last_run": None, "vetoed": None, "veto_why": None, "runs": []}
        self.searches[(lane, text)] = d
        self.touched.add((lane, text))
        return d

    def set_status(self, lane, text, status, today, why):
        d = self._row(lane, text)
        d.update(status=status, status_since=str(today), status_why=why)
        self.touched.add((lane, text))

    def veto(self, lane, text, why, today=None):
        """The operator's no: the search is never planned again. Remembered."""
        today = str(today or date.today())
        d = self.add(lane, text, source="operator", today=today)
        d.update(vetoed=today, veto_why=why, status="retired", status_since=today, status_why="vetoed")
        self.touched.add((lane, text))
        if self.store is not None:
            self.save("veto-%s" % today)

    def seed_from_log(self, pool, entries):
        """The first run with a memory: the engine's old query log (state/<key>.db `queries`: text, ts, hits) says
        which pool searches were already read to page 1, so the run continues at page 2 instead of starting over.
        Their yield is unknown (new=None), so they are known, not scored."""
        by_text = {}
        for text, ts, hits in entries:
            by_text.setdefault(text, []).append((str(ts)[:10], hits or 0))
        n = 0
        for lane, text, brand in pool:
            if text not in by_text:
                continue
            d = self.add(lane, text, brand, "config", min(x[0] for x in by_text[text]))
            for day, hits in by_text[text]:
                self.page(lane, text, day, day, 1, hits, None, None, "before the search memory")
            d["page"], d["last_run"] = 1, max(x[0] for x in by_text[text])
            n += 1
        return n

    def begin_run(self, picks, today):
        """The planned searches exist, revived ones are active again. Counts come with record()."""
        for p in picks:
            self.add(p["lane"], p["text"], p.get("brand"), p.get("source") or "config", today)
            if p.get("revived"):
                self.set_status(p["lane"], p["text"], "active", today, "revived after the pause")
                self._row(p["lane"], p["text"])["page"] = 0

    def page(self, lane, text, run_id, today, page, results, new, passed, why):
        """One page read this run."""
        d = self._row(lane, text)
        row = {"lane": lane, "text": text, "run_id": str(run_id), "date": str(today), "page": page, "results": results, "new": new, "passed": passed,
               "advanced": None, "worked": None, "rejected": None, "why": why}
        d["runs"] = [r for r in d["runs"] if not (r.get("run_id") == row["run_id"] and r.get("page") == page)] + [row]
        if paged(lane, text):
            d["page"] = max(d.get("page") or 0, page)
        d["last_run"] = max(d.get("last_run") or "", str(today))
        self.touched.add((lane, text))
        self.pages.append(row)

    def outcome(self, lane, text, run_id, page, advanced, worked, rejected):
        """What happened next to the creators one earlier page found (outcomes()). Saved with this run; the same counts
        twice change nothing. Returns True when something changed."""
        d = self._row(lane, text)
        if d is None:
            return False
        for r in d["runs"]:
            if r.get("run_id") == str(run_id) and r.get("page") == page:
                new = (advanced, worked, rejected)
                if (r.get("advanced"), r.get("worked"), r.get("rejected")) == new:
                    return False
                r.update(advanced=advanced, worked=worked, rejected=rejected)
                self.pages = [p for p in self.pages if not (p["lane"] == lane and p["text"] == text and p["run_id"] == r["run_id"] and p["page"] == page)] + [r]
                self.touched.add((lane, text))
                return True
        return False

    def save(self, run_id):
        """Once, at the end of the run: the searches touched and the pages read, keyed by the run id so a second save of
        the same run replaces rather than adds. On failure the run waits in the pending file for the next run.
        Returns None when saved, else the reason."""
        if self.store is None:
            return None
        run = {"run_id": str(run_id), "searches": [{k: self.searches[key].get(k) for k in SEARCH_FIELDS} for key in sorted(self.touched)],
               "pages": [p for p in self.pages if p["run_id"] == str(run_id)] + [p for p in self.pages if p["run_id"] != str(run_id)]}
        if not run["searches"] and not run["pages"]:
            return None
        if self.problem is None:
            try:
                self.store.save(self.client, self.platform, self.motion, run)
                self.touched, self.pages = set(), []
                return None
            except Exception as e:
                why = str(e)[:160]
        else:
            why = "memory was unreadable at the start of the run"
        if self.pending_path:
            os.makedirs(os.path.dirname(self.pending_path), exist_ok=True)
            with open(self.pending_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(run, ensure_ascii=False) + "\n")
            return "search memory not saved (%s): kept in %s, saved on the next run" % (why, self.pending_path)
        return "search memory not saved (%s)" % why


# ---- the plan ----
def _rng(run_key, today):
    """The same plan for the dry run and the run that follows it on the same day."""
    h = hashlib.sha256(("%s|%s" % (run_key, today)).encode("utf-8")).hexdigest()
    return random.Random(int(h[:12], 16))


def _candidates(pool, rows, today, s, recent=(), axes_of=None):
    """Every search the plan may choose from: the pool (the client file's lanes and its generated phrases, in order),
    the memory's generated or operator searches, and the "posted this week" version of every search already tried in a
    lane that can filter by date. Vetoed ones never. Paused ones past their pause are offered as revived."""
    today = _day(today)
    items, seen = [], set()
    order = 0
    axes_of = axes_of or {}

    def item(lane, text, brand, row):
        d = {"lane": lane, "text": text, "brand": brand, "order": order, "source": (row or {}).get("source") or "config",
             "status": (row or {}).get("status") or "active", "status_since": (row or {}).get("status_since"),
             "page": (row or {}).get("page") or 0, "runs": (row or {}).get("runs") or [], "last_run": (row or {}).get("last_run"),
             "revived": False, "recent": is_recent(text), "axes": axes_of.get((lane, split_recent(text)[0])) or {}}
        d["tried"] = bool(d["runs"])
        d["score"] = score(d["runs"], today, s)
        rest = s["recent_pause_days"] if d["recent"] else s["pause_days"]
        if d["status"] == "paused" and d["status_since"] and (today - _day(d["status_since"])).days >= rest:
            d.update(status="active", revived=True, page=0)
        return d
    for lane, text, brand in pool:
        if (lane, text) in seen:
            continue
        seen.add((lane, text))
        row = rows.get((lane, text))
        if row and row.get("vetoed"):
            continue
        items.append(item(lane, text, brand, row))
        order += 1
    for (lane, text), row in rows.items():
        if (lane, text) in seen or row.get("vetoed") or row.get("source") in ("config", "seed"):
            continue  # a config phrase the operator removed from the client file is not planned any more; seed searches plan themselves
        seen.add((lane, text))
        items.append(item(lane, text, row.get("brand"), row))
        order += 1
    # a search already tried comes back as "posted this week": a rested search sees the creators who posted since
    for it in list(items):
        if it["lane"] in recent and not it["recent"] and it["tried"] and it["source"] != "seed":
            rt = "%s %s" % (it["text"], RECENT)
            if (it["lane"], rt) in seen:
                continue
            row = rows.get((it["lane"], rt))
            if row and row.get("vetoed"):
                continue
            seen.add((it["lane"], rt))
            v = item(it["lane"], rt, it["brand"], row)
            v["base_score"] = it["score"]
            items.append(v)
            order += 1
    return items


def _priors(items):
    """What each list value has earned so far: the mean score of the tried searches that use it (a place, a moment, a
    format). An untried search's prior is the mean of its values' scores, so winners spread to their neighbours."""
    by = {}
    for it in items:
        if it["tried"] and not it["recent"]:
            for a, v in it["axes"].items():
                by.setdefault((a, v), []).append(it["score"])
    mean = {k: sum(v) / len(v) for k, v in by.items()}
    for it in items:
        if it.get("base_score") is not None and not it["tried"]:
            it["prior"] = it["base_score"]
            continue
        vs = [mean[(a, v)] for a, v in it["axes"].items() if (a, v) in mean]
        it["prior"] = round(sum(vs) / len(vs), 3) if vs else 0.0
    return mean


def _explore_order(never):
    """Untried searches, best prior first, spread round-robin over places so one run tries many neighbourhoods and
    every place gets its turn: within a place the best prior goes first, then file order."""
    groups = {}
    for it in sorted(never, key=lambda i: (-i.get("prior", 0.0), i["order"])):
        groups.setdefault(it["axes"].get("place"), []).append(it)
    keys = sorted(groups, key=lambda k: (-groups[k][0].get("prior", 0.0), groups[k][0]["order"]))
    out, i = [], 0
    while any(i < len(groups[k]) for k in keys):
        out += [groups[k][i] for k in keys if i < len(groups[k])]
        i += 1
    return out


def _axes_of(cfg, pool, today):
    """{(lane, text): axes} for the pool's generated searches: a pool text carries its phrase as written (an engine
    wraps it in site: and quotes), so the longest phrase of that lane found in the text is the one."""
    ph = axes_phrases(cfg, today)
    out = {}
    for lane, text, _ in pool:
        best = None
        for phrase, c in ph.get(lane) or []:
            if phrase in text and (best is None or len(phrase) > len(best[0])):
                best = (phrase, c)
        if best:
            out[(lane, text)] = best[1]
    return out


def _pick(it, page, why, bucket):
    return {"lane": it["lane"], "text": it["text"], "brand": it["brand"], "page": page, "why": why, "bucket": bucket,
            "source": it["source"], "score": it["score"], "revived": it["revived"], "group": group(it["lane"]), "recent": it.get("recent", False),
            "axes": it.get("axes") or {}}


def _next_page(it, s):
    if not paged(it["lane"], it["text"]):
        return 1
    return 1 if it["revived"] or it["page"] >= s["max_page"] else it["page"] + 1


def _split(n, s):
    """Whole slots for the three buckets; rounding leftovers go to exploration."""
    exploit = int(round(n * s["exploit"]))
    tail = int(round(n * s["tail"]))
    explore = max(0, n - exploit - tail)
    return exploit, explore, tail


def plan(cfg, pool, budget, memory=None, today=None, run_key="", labels=None):
    """The run's searches, in the order to run them, each with the page to read and why it was chosen.

    pool:   [(lane, text, brand)] from the client file, as the engine's plan_queries always built it
    budget: {"serper": searches this run may spend on paged search, "platform": on the platform's own search}.
            "serper" is the paged group: Serper on TikTok and Instagram, YouTube's own search on YouTube, where a
            page is the next results_per_search results of the same search.
    labels: how the groups are named in the plan and its notes, e.g. {"serper": "youtube search"}
    Returns {"searches": [{lane, text, brand, page, why, bucket, ...}], "unused": {group: n}, "notes": [..]}.
    Reads the memory, writes nothing: the dry run and the run see the same plan."""
    labels = dict(LABELS, **(labels or {}))
    s = settings(cfg)
    today = str(today or date.today())
    rows = memory.rows() if memory else {}
    items = _candidates(pool, rows, today, s, recent_lanes(cfg), _axes_of(cfg, pool, today))
    _priors(items)
    rng = _rng(run_key, today)
    out, unused, notes = [], {}, []
    for grp in ("serper", "platform"):
        n = int(budget.get(grp) or 0)
        cand = [i for i in items if group(i["lane"]) == grp]
        if not cand or n <= 0:
            unused[grp] = n if cand else 0
            continue
        picks, taken = [], set()
        # the fixed slices: competitor searches and partnership ads cycle through the brand list
        for lane, key in CYCLED.items():
            cyc = [i for i in cand if i["lane"] == lane and i["status"] == "active"]
            if not cyc:
                continue
            cyc.sort(key=lambda i: (i["last_run"] or "", i["order"]))  # never run first, then the longest ago
            k = min(s[key], n - len(picks), len(cyc))
            for j, it in enumerate(cyc[:k]):
                why = "%s %d of %d in the cycle, %s" % (lane.replace("_", " "), j + 1, len(cyc), "never run" if not it["last_run"] else "last run %s" % it["last_run"])
                picks.append(_pick(it, _next_page(it, s), why, "cycle"))
                taken.add((it["lane"], it["text"]))
        rest = [i for i in cand if i["lane"] not in CYCLED and (i["lane"], i["text"]) not in taken]
        slots = n - len(picks)
        exploit_n, explore_n, tail_n = _split(slots, s)
        tried = sorted([i for i in rest if i["tried"] and i["status"] == "active"], key=lambda i: (-i["score"], i["last_run"] or "", i["order"]))
        never = _explore_order([i for i in rest if not i["tried"] and i["status"] == "active"])
        chosen = []
        for rank, it in enumerate(tried[:exploit_n], 1):
            why = "best by score (#%d, %.1f), %s" % (rank, it["score"], "posted this week again" if it["recent"] else
                                                       "page %d next" % _next_page(it, s) if paged(it["lane"], it["text"]) else "the platform's search again")
            if it["revived"]:
                why = "revived after %d days paused, page 1 again" % s["pause_days"]
            chosen.append(_pick(it, _next_page(it, s), why, "exploit"))
        for it in never[:explore_n]:
            chosen.append(_pick(it, 1, _why_new(it), "explore"))
        used = {(p["lane"], p["text"]) for p in chosen}
        low = tried[len(tried) // 2:] if len(tried) > 1 else []
        tail_pool = [i for i in rest if (i["status"] == "paused" or i in low) and (i["lane"], i["text"]) not in used]
        for it in rng.sample(tail_pool, min(tail_n, len(tail_pool))):
            why = ("long tail: paused since %s (%s), another chance" % (it["status_since"], rows.get((it["lane"], it["text"]), {}).get("status_why") or "low yield")
                   if it["status"] == "paused" else "long tail: low score (%.1f), another chance" % it["score"])
            chosen.append(_pick(it, _next_page(it, s), why, "tail"))
        # slots left (a bucket ran dry): more never-tried, then more of the best, then a second page of the best
        used = {(p["lane"], p["text"]) for p in chosen}
        left = slots - len(chosen)
        for it in [i for i in never if (i["lane"], i["text"]) not in used][:max(0, left)]:
            chosen.append(_pick(it, 1, _why_new(it) + " (budget left over)", "explore"))
        used = {(p["lane"], p["text"]) for p in chosen}
        left = slots - len(chosen)
        for it in [i for i in tried if (i["lane"], i["text"]) not in used][:max(0, left)]:
            chosen.append(_pick(it, _next_page(it, s), "best by score (%.1f), budget left over" % it["score"], "exploit"))
        left = slots - len(chosen)
        if left > 0 and grp == "serper":
            extra = [p for p in chosen if paged(p["lane"], p["text"]) and p["page"] + 1 <= s["max_page"]]
            for p in extra[:left]:
                if s["pages_per_run"] >= 2:
                    chosen.append(dict(p, page=p["page"] + 1, why="page %d too: budget left over" % (p["page"] + 1), bucket="extra"))
        left = slots - len(chosen)
        unused[grp] = max(0, left)
        if left > 0:
            notes.append("%d %s search%s unused: every search in the pools is planned; add phrases to the client file" % (left, labels[grp], "" if left == 1 else "es"))
        out += picks + chosen
    paused_n = sum(1 for i in items if i["status"] == "paused")
    if paused_n:
        notes.append("%d search%s paused (low yield), back after %d days" % (paused_n, "" if paused_n == 1 else "es", s["pause_days"]))
    return {"searches": out, "unused": unused, "notes": notes, "settings": s, "labels": labels}


def _why_new(it):
    if it["recent"]:
        return "posted this week: a search already tried, asked again for recent posts (base score %.1f)" % it.get("prior", 0.0)
    if it["axes"]:
        parts = ", ".join("%s %s" % (a, v) for a, v in sorted(it["axes"].items()))
        return "never tried, from the client file's lists (%s)%s" % (parts, ", prior %.1f from searches that share them" % it["prior"] if it.get("prior") else "")
    return "never tried, from the client file"


def fixed(queries, why, source="seed"):
    """Searches planned elsewhere in the engine (YouTube's seed lanes rotate through the operator's imported top
    videos and creators): [(lane, text, brand)] as plan picks at page 1, so record() scores them and the ledger
    shows them. Append them to plan()'s searches; plan() never chooses them itself."""
    return [{"lane": lane, "text": text, "brand": brand, "page": 1, "why": why, "bucket": "seed", "source": source, "score": 0.0,
             "revived": False, "group": "seed"} for lane, text, brand in queries]


# ---- after the run ----
def _found(discovery):
    """{(lane, text, page): [handles]} from discovery.json. Candidates carry `queries` ([lane, text, page] each);
    older discovery files only name the query on entry posts and competitor hits, page 1."""
    out = {}
    for h, cand in (discovery.get("candidates") or {}).items():
        keys = set()
        for q in cand.get("queries") or []:
            keys.add((q[0], q[1], int(q[2] or 1)))
        if not keys:
            for p in (cand.get("entry_posts") or []) + (cand.get("collab_hits") or []):
                if p.get("query"):
                    keys.add((p.get("lane") or ("competitor_collab" if p.get("brand") else ""), p["query"], 1))
        for k in keys:
            out.setdefault(k, []).append(h)
    return out


def record(memory, today, planned, discovery, results, cfg=None):
    """After discovery and the free gates: every page read gets its counts (results, new, passed), every search
    its page, score and status. A search whose last two pages were under 10% new is paused for 30 days; a search
    read to the last page too. Then the memory is saved once, keyed by the run date. Returns what the digest shows."""
    s = settings(cfg)
    today = str(today)
    lane_of = {}
    for r in results or []:  # a creator is keyed by handle, or by channel id on YouTube (discovery's key)
        for k in (r.get("handle"), r.get("channel_id")):
            if k:
                lane_of[k] = r.get("lane")
    found = _found(discovery)
    hits = {}
    for q in discovery.get("queries") or []:
        hits[(q["lane"], q["query"], int(q.get("page") or 1))] = q
    memory.begin_run(planned, today)
    events, rows_out = [], []
    for p in planned:
        key = (p["lane"], p["text"], p["page"])
        q = hits.get(key)
        if q is None or q.get("error"):
            rows_out.append(dict(p, results=None, new=None, passed=None, skipped=q.get("error") if q else "not run"))
            continue
        handles = found.get(key, [])
        new = [h for h in handles if lane_of.get(h) not in NOT_NEW]
        passed = [h for h in new if lane_of.get(h) in PASSED]
        memory.page(p["lane"], p["text"], today, today, p["page"], q.get("hits") or 0, len(new), len(passed), p.get("why"))
        rows_out.append(dict(p, results=q.get("hits") or 0, new=len(new), passed=len(passed)))
    # scores and statuses, from the whole history
    for key, row in memory.searches.items():
        if not row["runs"] or row.get("vetoed"):
            continue
        row["score"] = score(row["runs"], today, s)
        mine = [r for r in row["runs"] if r["date"] == today]
        if not mine:
            continue
        memory.touched.add(key)
        if row["status"] == "paused":  # a long-tail pick that yielded again is back for good
            if any(r["results"] and (r["new"] or 0) / float(r["results"]) >= s["pause_below_new"] for r in mine):
                memory.set_status(row["lane"], row["text"], "active", today, "revived on yield")
                events.append({"what": "revived", "lane": row["lane"], "text": row["text"], "why": "yielded again from the long tail"})
            continue
        if row["status"] != "active":
            continue
        why = None
        last2 = [r for r in row["runs"] if r.get("new") is not None][-2:]
        if len(last2) == 2 and all(((r["new"] or 0) / float(r["results"])) < s["pause_below_new"] if r["results"] else True for r in last2):
            why = "two pages in a row under %d%% new" % round(100 * s["pause_below_new"])
        elif paged(row["lane"], row["text"]) and (row["page"] or 0) >= s["max_page"]:
            why = "read to page %d" % s["max_page"]
        if why:
            memory.set_status(row["lane"], row["text"], "paused", today, why)
            events.append({"what": "paused", "lane": row["lane"], "text": row["text"], "why": why})
    for p in planned:
        if p.get("revived"):
            events.append({"what": "revived", "lane": p["lane"], "text": p["text"], "why": "paused %d days" % s["pause_days"]})
    save_problem = memory.save(today)
    new_total = sum(r.get("new") or 0 for r in rows_out)
    passed_total = sum(1 for r in results or [] if r.get("lane") in PASSED)
    return {"date": today, "searches": rows_out, "events": events, "new": new_total, "passed": passed_total,
            "warning": warning(passed_total, results, discovery, s, run_key_label(cfg)), "memory_problem": memory.problem,
            "save_problem": save_problem, "store": memory.store.describe() if memory.store is not None else "in memory", "notes": list(memory.notes)}


# ---- what happened next: HubSpot outcomes ----
def _norm_handle(h):
    return str(h or "").strip().lstrip("@").lower().rstrip("._")


def crm_index(contacts, platform):
    """{handle: contact} from the HubSpot snapshot (crm/<client>/known.json `contacts`) for one platform."""
    idx = {}
    for c in contacts or []:
        hs = (c.get("handles") or {}).get(platform)
        for h in (hs if isinstance(hs, list) else [hs]):
            if h:
                idx[_norm_handle(h)] = c
    return idx


def outcome_values(cfg=None):
    """(worked, rejected, fit_reasons): the CRM values that score a search. Defaults above; a client whose CRM names
    its statuses differently sets them in the client file, e.g. search: {outcomes: {worked: [Reached out, Live],
    rejected: [Not a fit], fit_reasons: [Wrong niche]}}. A list replaces the default, a missing one keeps it."""
    try:
        o = ((cfg or {}).get("search") or {}).get("outcomes") or {}
    except AttributeError:
        o = {}
    pick = lambda k, d: tuple(str(x) for x in o[k]) if isinstance(o.get(k), (list, tuple)) else d
    return pick("worked", WORKED), pick("rejected", REJECTED), pick("fit_reasons", FIT_REASONS)


def verdict(contact, cfg=None):
    """What the operators decided about a creator in HubSpot: worked (moved past New), rejected (disqualified or
    stopped for fit), or None (still New, or stopped for a reason that says nothing about the creator)."""
    worked, rejected, fit = outcome_values(cfg)
    status = str(contact.get("status") or "")
    reason = str((contact.get("history") or {}).get("reason") or "")
    if (rejected and status.startswith(rejected)) or any(reason.startswith(r) for r in fit):
        return "rejected"
    if (worked and status.startswith(worked)) or (contact.get("history") or {}).get("last_contacted"):
        return "worked"
    return None


def outcomes(memory, platform, runs, contacts, today=None, cfg=None):
    """Join what happened in HubSpot to the searches that found each creator. runs: [{"date", "discovery", "results"}]
    from the engine's out/ folder (discovery.json and results.json, which stay on the machine); contacts: the snapshot's
    contacts. For every page an earlier run read, the creators it found who passed the free gates and are now in HubSpot
    count as advanced, those an operator moved past New as worked, those an operator disqualified or stopped for fit as
    rejected. Only these counts go into the memory, never a handle. Recomputed every run, so it is safe to repeat.
    Returns {"pages", "advanced", "worked", "rejected"}."""
    idx = crm_index(contacts, platform)
    tot = {"pages": 0, "advanced": 0, "worked": 0, "rejected": 0}
    if not idx:
        return tot
    for run in runs or []:
        res = {}
        for r in run.get("results") or []:
            for k in (r.get("handle"), r.get("channel_id")):
                if k:
                    res[k] = r
        counts = {}
        for key, handles in _found(run.get("discovery") or {}).items():
            c = counts.setdefault(key, [0, 0, 0])
            for h in handles:
                r = res.get(h)
                if not r or r.get("lane") not in PASSED:
                    continue
                contact = idx.get(_norm_handle(r.get("handle"))) or idx.get(_norm_handle(h))
                if not contact:
                    continue
                c[0] += 1
                v = verdict(contact, cfg)
                if v == "worked":
                    c[1] += 1
                elif v == "rejected":
                    c[2] += 1
        for (lane, text, page), (a, w, rj) in counts.items():
            if memory.outcome(lane, text, str(run["date"]), page, a, w, rj):
                tot["pages"] += 1
            tot["advanced"] += a
            tot["worked"] += w
            tot["rejected"] += rj
    return tot


def load_runs(out_key_dir, today=None, days=120):
    """The engine's earlier runs for one client and motion, newest last: [{"date", "discovery", "results"}] from
    out/<key>/<date>/ within `days`. Unreadable or half-written runs are skipped."""
    import json as _json
    today = _day(today or date.today())
    out = []
    if not os.path.isdir(out_key_dir):
        return out
    for d in sorted(os.listdir(out_key_dir)):
        try:
            day = _day(d)
        except ValueError:
            continue
        if (today - day).days > days or day > today:
            continue
        try:
            with open(os.path.join(out_key_dir, d, "discovery.json"), encoding="utf-8") as f:
                disc = _json.load(f)
            with open(os.path.join(out_key_dir, d, "results.json"), encoding="utf-8") as f:
                res = _json.load(f).get("results") or []
        except (OSError, ValueError):
            continue
        out.append({"date": str(day), "discovery": disc, "results": res})
    return out


def crm_contacts(engine_root, client):
    """The HubSpot snapshot's contacts (crm/<client>/known.json), or [] when there is none."""
    import json as _json
    p = os.path.join(engine_root, "crm", client, "known.json")
    try:
        with open(p, encoding="utf-8") as f:
            return (_json.load(f) or {}).get("contacts") or []
    except (OSError, ValueError):
        return []


def run_key_label(cfg):
    try:
        return cfg.get("client") or ""
    except AttributeError:
        return ""


def warning(passed, results, discovery, s=None, label=""):
    """The plain line at the top of the digest when a run passes too few new creators, with the likely cause."""
    s = s or DEFAULTS
    if passed >= s["low_yield_warning"]:
        return None
    n = len(results or [])
    seen = sum(1 for r in results or [] if r.get("lane") in NOT_NEW)
    capped = sum(1 for q in discovery.get("queries") or [] if q.get("error") == "cap")
    empty = sum(1 for q in discovery.get("queries") or [] if not q.get("error") and not q.get("hits"))
    cause = []
    if n and seen / float(n) >= 0.5:
        cause.append("%d of %d results were creators already seen or in the CRM: the searches are worn out" % (seen, n))
    if capped:
        cause.append("%d searches were refused by the credit cap" % capped)
    if empty:
        cause.append("%d searches returned nothing" % empty)
    if not cause:
        cause.append("the free gates rejected most of what the searches found")
    return "LOW YIELD: this run passed %d new creator%s%s, under %d. Likely cause: %s." % (
        passed, "" if passed == 1 else "s", " for %s" % label if label else "", s["low_yield_warning"], "; ".join(cause))


# ---- the digest's search ledger ----
def ledger_md(memory, today, cfg=None, warn=None, problems=()):
    """Markdown lines: the warning, yield per lane (this run and the five before), every search this run with
    what happened to it, and what was paused or revived."""
    s = settings(cfg)
    today = str(today)
    rows = memory.rows()
    dates = memory.run_dates(6)
    prev = [d for d in dates if d != today][:5]
    L = ["## Search ledger", ""]
    if warn:
        L += ["**%s**" % warn, ""]
    for pr in [memory.problem] + list(problems or []):
        if pr:
            L += ["**%s**" % pr, ""]
    L += ["Stored in %s." % (memory.store.describe() if memory.store is not None else "this process only (no store)"), ""]
    lanes = {}
    for row in rows.values():
        for r in row["runs"]:
            which = "now" if r["date"] == today else ("prev" if r["date"] in prev else None)
            if not which:
                continue
            d = lanes.setdefault(row["lane"], {"now": [0, 0, 0, 0], "prev": [0, 0, 0, 0]})[which]
            d[0] += 1
            d[1] += r.get("results") or 0
            d[2] += r.get("new") or 0
            d[3] += r.get("passed") or 0
    L += ["Yield per lane: pages read, results, new creators, passed the free gates. This run, then the %d run%s before it%s." % (
        len(prev), "" if len(prev) == 1 else "s", " (%s)" % ", ".join(prev) if prev else ""), "",
          "| Lane | This run | Previous runs |", "|---|---|---|"]
    for lane in sorted(lanes, key=lambda l: -lanes[l]["now"][3]):
        a, b = lanes[lane]["now"], lanes[lane]["prev"]
        L.append("| %s | %d pages, %d results, %d new, %d passed | %d pages, %d results, %d new, %d passed |" % (lane, a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3]))
    L += ["", "| Search | Lane | Page | Results | New | Passed | Score | Status | Chosen because |", "|---|---|---|---|---|---|---|---|---|"]
    this_run = []
    for row in rows.values():
        for r in row["runs"]:
            if r["date"] == today:
                this_run.append((row, r))
    this_run.sort(key=lambda t: (-(t[1].get("passed") or 0), -(t[1].get("new") or 0), t[0]["lane"], t[0]["text"]))
    for row, r in this_run:
        status = row["status"] + (" (%s)" % row["status_why"] if row["status"] != "active" and row.get("status_why") else "")
        L.append("| %s | %s | %s | %s | %s | %s | %.1f | %s | %s |" % (row["text"].replace("|", "\\|"), row["lane"], r["page"], r.get("results") or 0,
                 r.get("new") or 0, r.get("passed") or 0, score(row["runs"], today, s), status, (r.get("why") or "").replace("|", "\\|")))
    oc = {}
    for row in rows.values():
        for r in row["runs"]:
            o = oc.setdefault(row["lane"], [0, 0, 0])
            o[0] += r.get("advanced") or 0
            o[1] += r.get("worked") or 0
            o[2] += r.get("rejected") or 0
    if any(sum(v) for v in oc.values()):
        L += ["", "What happened next in HubSpot, every run so far: creators who reached HubSpot, moved past New by an operator, rejected by one.", "",
              "| Lane | In HubSpot | Worked | Rejected |", "|---|---|---|---|"]
        for lane in sorted(oc, key=lambda l: (-oc[l][1], -oc[l][0])):
            if sum(oc[lane]):
                L.append("| %s | %d | %d | %d |" % (lane, oc[lane][0], oc[lane][1], oc[lane][2]))
    if cfg is not None:
        items = _candidates([], rows, today, s, (), _axes_of(cfg, [(r["lane"], r["text"], r.get("brand")) for r in rows.values()], today))
        means = _priors(items)
        best = sorted(((v, a, m) for (a, v), m in means.items()), key=lambda t: -t[2])
        if best:
            L += ["", "- Best list values so far (mean score of their searches): %s" % ", ".join("%s %s %.1f" % (a, v, m) for v, a, m in best[:6])]
    paused = [row for row in rows.values() if row["status"] == "paused" and row["status_since"] == today]
    revived = [row for row in rows.values() if (row.get("status_why") or "").startswith("revived") and row["status_since"] == today]
    L.append("")
    L.append("- Paused after this run: %s" % (", ".join("%s (%s)" % (r["text"], r["status_why"]) for r in paused) or "none"))
    L.append("- Revived this run: %s" % (", ".join(r["text"] for r in revived) or "none"))
    still = [row for row in rows.values() if row["status"] == "paused" and row["status_since"] != today]
    if still:
        L.append("- Still paused: %d, each back %d days after it paused" % (len(still), s["pause_days"]))
    ever = sum(1 for row in rows.values() if row["runs"])
    L.append("- Searches with a history: %d; a search scores a point per new creator, %d per pass, %d per creator in HubSpot, %d per one an operator moved past New, %d per one an operator rejected" % (
        ever, s["passed_weight"], s["advanced_weight"], s["worked_weight"], s["rejected_weight"]))
    return L


def plan_lines(result, budget):
    """The dry run's print: every search with its page and why, the budget used, and the notes."""
    L = []
    by = {}
    for p in result["searches"]:
        by[p["lane"]] = by.get(p["lane"], 0) + 1
    L.append("query plan: %s" % dict(by))
    for p in result["searches"]:
        L.append("  %-17s p%d  %-70s  <- %s" % (p["lane"], p["page"], p["text"][:70], p["why"]))
    labels = dict(LABELS, **(result.get("labels") or {}))
    parts = []
    for g in ("serper", "platform"):
        if g in budget or any(p["group"] == g for p in result["searches"]):
            parts.append("%s %d of budget %d" % (labels[g], sum(1 for p in result["searches"] if p["group"] == g), budget.get(g) or 0))
    seeds_n = sum(1 for p in result["searches"] if p["group"] == "seed")
    if seeds_n:
        parts.append("seed lanes %d (planned by the seeds)" % seeds_n)
    L.append("searches planned: %s" % " | ".join(parts))
    for n in result["notes"]:
        L.append("note: %s" % n)
    return L
