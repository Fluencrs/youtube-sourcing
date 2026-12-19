"""The shared HTTP helper: every answer read to a cap, failures never raise. Offline: urlopen is replaced.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import io
import os
import sys
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.providers import http  # noqa: E402


class Answer:
    """A stand-in for urlopen's answer: a body, a status, headers, and every read size asked for."""

    def __init__(self, body, status=200, headers=None):
        self.fp, self.status, self.headers, self.asked = io.BytesIO(body), status, headers or {}, []

    def read(self, n=-1):
        self.asked.append(n)
        return self.fp.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def serve(answer, seen=None):
    def urlopen(req, timeout=None):
        if seen is not None:
            seen.append(req)
        if isinstance(answer, Exception):
            raise answer
        return answer
    return mock.patch.object(http.urllib.request, "urlopen", urlopen)


class Cap(unittest.TestCase):
    def test_an_answer_under_the_cap_is_read_whole(self):
        with serve(Answer(b'{"ok": 1}')):
            self.assertEqual(http.call("https://api.example/x", max_bytes=100), (200, {"ok": 1}))

    def test_an_answer_exactly_at_the_cap_is_read(self):
        body = b'"' + b"a" * 98 + b'"'
        with serve(Answer(body)):
            self.assertEqual(http.call("https://api.example/x", raw=True, max_bytes=100), (200, body.decode()))

    def test_an_answer_over_the_cap_is_a_failure_not_a_cut_off_json(self):
        body = b'{"rows": [' + b"1," * 200 + b"1]}"
        with serve(Answer(body)):
            status, out = http.call("https://api.example/x", max_bytes=100)
        self.assertEqual(status, 0)
        self.assertIn("cap", out["_error"])
        with serve(Answer(body)):
            self.assertEqual(http.call("https://api.example/x", raw=True, max_bytes=100), (0, ""))

    def test_never_reads_much_past_the_cap(self):
        a = Answer(b"x" * 10_000_000)
        with serve(a):
            http.call("https://api.example/x", raw=True, max_bytes=1000)
        self.assertLessEqual(sum(a.asked), 1001)

    def test_a_declared_length_over_the_cap_is_refused_before_reading(self):
        a = Answer(b"x" * 50, headers={"Content-Length": "5000"})
        with serve(a):
            self.assertEqual(http.call("https://api.example/x", raw=True, max_bytes=1000), (0, ""))
        self.assertEqual(a.asked, [])

    def test_the_default_cap_applies_when_a_call_names_none(self):
        with mock.patch.object(http, "MAX_BYTES", 10), serve(Answer(b'"' + b"a" * 20 + b'"')):
            self.assertEqual(http.call("https://api.example/x")[0], 0)

    def test_an_error_answer_is_read_to_its_own_cap_and_kept_short(self):
        err = urllib.error.HTTPError("https://api.example/x", 429, "slow down", {}, io.BytesIO(b"e" * 1_000_000))
        with serve(err):
            status, out = http.call("https://api.example/x")
        self.assertEqual(status, 429)
        self.assertEqual(len(out["_error"]), 300)

    def test_network_failures_never_raise(self):
        with serve(OSError("no route")):
            self.assertEqual(http.call("https://api.example/x"), (0, {"_error": "no route"}))


class Request(unittest.TestCase):
    def test_a_body_is_json_and_the_method_can_be_named(self):
        seen = []
        with serve(Answer(b"{}"), seen):
            http.call("https://api.example/x", body={"a": 1}, method="PATCH", headers={"Authorization": "Bearer t"})
        req = seen[0]
        self.assertEqual((req.get_method(), req.data, req.get_header("Content-type")), ("PATCH", b'{"a": 1}', "application/json"))
        self.assertEqual(req.get_header("Authorization"), "Bearer t")

    def test_get_and_post_stay_the_defaults(self):
        seen = []
        with serve(Answer(b"{}"), seen):
            http.call("https://api.example/x")
            http.call("https://api.example/x", body={})
        self.assertEqual([r.get_method() for r in seen], ["GET", "POST"])


if __name__ == "__main__":
    unittest.main()
