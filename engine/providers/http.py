"""Env loading and a small HTTP helper shared by the providers. Standard library only.

Shared by the TikTok, Instagram and YouTube engines; kept word for word the same in each (synced from
creator-sourcing-core).

Every answer is read to a cap (MAX_BYTES, or max_bytes per call). A bigger answer is a failure like a
timeout: (0, {"_error": ...}), or (0, "") for raw text, never a half-read page or a cut-off JSON. A
declared Content-Length over the cap is refused before anything is read.
"""
import json
import os
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SLEEP = 1.2  # seconds between keyless calls; the rate-limit courtesy, do not remove
MAX_BYTES = 8 * 1024 * 1024  # the most any one answer may be; a page or JSON over it is a failed call
ERROR_BYTES = 64 * 1024  # the most read of an error answer (only its start is kept)
CHUNK = 64 * 1024
_last = [0.0]
_env = {}


def env(key):
    if not _env:
        p = os.path.join(ROOT, ".env")
        if os.path.exists(p):
            for line in open(p):
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    _env[k.strip()] = v.strip().strip('"').strip("'")
        _env.setdefault("_loaded", "1")
    return os.environ.get(key) or _env.get(key) or ""


def pace():
    wait = SLEEP - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()


class TooLarge(Exception):
    pass


def read_capped(resp, limit):
    """At most `limit` bytes of an answer's body. Raises TooLarge when there is more (or the answer says so)."""
    try:
        declared = int((getattr(resp, "headers", None) or {}).get("Content-Length") or 0)
    except (TypeError, ValueError):
        declared = 0
    if declared > limit:
        raise TooLarge("response of %d bytes is over the %d-byte cap" % (declared, limit))
    buf, n = [], 0
    while n <= limit:
        chunk = resp.read(min(CHUNK, limit + 1 - n))
        if not chunk:
            break
        buf.append(chunk)
        n += len(chunk)
    if n > limit:
        raise TooLarge("response over the %d-byte cap" % limit)
    return b"".join(buf)


def call(url, headers=None, body=None, timeout=60, raw=False, method=None, max_bytes=None):
    """Returns (status, json-or-text). Network and HTTP failures never raise. method: GET or POST by default
    (POST when there is a body), or PATCH, PUT, DELETE. max_bytes: this call's cap (default MAX_BYTES)."""
    limit = max_bytes or MAX_BYTES
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": BROWSER_UA, "Accept": "*/*" if raw else "application/json"}
    h.update(headers or {})
    if data:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = read_capped(r, limit).decode("utf-8", "replace")
            return r.status, (txt if raw else json.loads(txt or "{}"))
    except urllib.error.HTTPError as e:
        try:
            err = e.read(ERROR_BYTES).decode("utf-8", "replace")[:300]
        except Exception:
            err = ""
        return e.code, ("" if raw else {"_error": err})
    except Exception as e:  # timeouts, DNS, bad JSON, an answer over the cap
        return 0, ("" if raw else {"_error": str(e)[:300]})
