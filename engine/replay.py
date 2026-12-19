"""Record what a run fetched, so a later replay of the gates never goes back to the network.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core).

During a run, phase1 wraps the functions that fetch data (profiles, video lists, link pages, paid
lookups) with a Recorder. Every answer is stored by the call that produced it, and saved next to the
results as calls.json.gz. A replay (regate.py) then patches the same functions with a Player that
answers from that file: same inputs, same answers, no network, no credits. A call the run never made
is answered with None, which the gates already treat as unreadable, and is counted as a miss.

  rec = replay.Recorder()
  rec.wrap(keyless, ["profile", "videos", "fetch"])
  ...run the gates...
  rec.save(os.path.join(out_dir, "calls.json.gz"))

  player = replay.Player.load(os.path.join(out_dir, "calls.json.gz"))
  if player:
      player.patch(keyless, ["profile", "videos", "fetch"], on_miss={"fetch": (0, "")})
"""
import functools
import gzip
import json
import os

FILE = "calls.json.gz"


def _key(mod, name, args, kwargs):
    try:
        a = json.dumps([list(args), kwargs], sort_keys=True, default=repr)
    except (TypeError, ValueError):
        a = repr((args, sorted(kwargs.items())))
    return "%s.%s %s" % (getattr(mod, "__name__", "?").rsplit(".", 1)[-1], name, a)


class Recorder:
    def __init__(self):
        self.calls = {}

    def wrap(self, mod, names):
        for name in names:
            fn = getattr(mod, name, None)
            if fn is None or getattr(fn, "_recorded", False):
                continue

            @functools.wraps(fn)
            def rec(*args, _fn=fn, _name=name, **kwargs):
                out = _fn(*args, **kwargs)
                try:
                    json.dumps(out)
                    self.calls[_key(mod, _name, args, kwargs)] = out
                except (TypeError, ValueError):
                    pass  # an answer that cannot be stored is simply re-fetched in a live re-gate
                return out
            rec._recorded = True
            setattr(mod, name, rec)

    def save(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump({"version": 1, "calls": self.calls}, f, ensure_ascii=False)
        return len(self.calls)


class Player:
    def __init__(self, calls):
        self.calls, self.hits, self.misses = calls, 0, 0

    @classmethod
    def load(cls, path):
        if not os.path.exists(path):
            return None
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return cls(json.load(f)["calls"])

    def patch(self, mod, names, on_miss=None):
        """on_miss: {function name: answer} for calls the run never made, shaped like that function's own
        failure (a page fetch fails as (0, ""), not None). Every other miss answers None."""
        on_miss = on_miss or {}
        for name in names:
            if getattr(mod, name, None) is None:
                continue

            def play(*args, _name=name, **kwargs):
                k = _key(mod, _name, args, kwargs)
                if k in self.calls:
                    self.hits += 1
                    return self.calls[k]  # a tuple comes back as a list: indexing and unpacking work the same
                self.misses += 1
                return on_miss.get(_name)
            setattr(mod, name, play)

    def summary(self):
        return "replayed %d recorded calls, %d not in the recording" % (self.hits, self.misses)
