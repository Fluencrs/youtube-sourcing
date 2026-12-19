"""check_creator.py: the one-creator check runs this engine's real judgement and replies in one short message.
Offline: the made-up channels of tests/fixtures.py stand in for YouTube.

    python3 -m unittest discover -s tests -v
"""
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fixtures  # noqa: E402

import check_creator  # noqa: E402
from engine import emails, filters, settings, single  # noqa: E402
from engine.providers import yt  # noqa: E402

CID = "UC%s" % ("x" * 22)


@contextmanager
def offline(handle):
    """The network replaced by the fixture's answers for this channel; a link page cannot be read."""
    c = fixtures.CREATORS[handle]
    with mock.patch.object(yt, "join_run", lambda: ""), mock.patch.object(yt, "channel_id_for_handle", lambda h: CID if h == handle else None), \
            mock.patch.object(yt, "channel_record", lambda cid: dict(copy.deepcopy(c["meta"]), error=None, channel_id=cid)), \
            mock.patch.object(yt, "uploads", lambda cid, n=50: {"videos": copy.deepcopy(c["videos"])[:n]}), \
            mock.patch.object(check_creator.phase1, "call", lambda *a, **k: (0, "")), mock.patch.object(check_creator.phase1, "pace", lambda: None), \
            mock.patch.object(emails.serper, "available", lambda: False):
        yield


class CheckCreator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = fixtures.config()

    def setUp(self):
        self.home = tempfile.mkdtemp()  # an empty config home: no claims or push ledger from this machine
        self._env = mock.patch.dict(os.environ, {settings.HOME_ENV: self.home})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    def check(self, handle, text=None):
        with offline(handle):
            return single.check(fixtures.ROOT, "leafly-single-check", self.cfg, "youtube", text or "@" + handle, check_creator.gate_for(self.cfg))

    def test_the_same_verdict_as_a_run(self):
        for h in sorted(fixtures.CREATORS)[:6]:
            out = self.check(h)
            self.assertTrue(out["finished"], h)
            self.assertEqual(out["result"]["lane"], fixtures.run(h, self.cfg)["lane"], h)

    def test_a_passing_and_a_failing_channel(self):
        passing = next(h for h in sorted(fixtures.CREATORS) if fixtures.run(h, self.cfg)["lane"] in ("review", "auto"))
        failing = next(h for h in sorted(fixtures.CREATORS) if fixtures.run(h, self.cfg)["lane"] == "reject")
        self.assertIn("Passes the free checks", self.check(passing)["reply"])
        self.assertIn("(YouTube)", self.check(passing)["reply"])
        self.assertIn("Does not pass:", self.check(failing)["reply"])

    def test_a_channel_link_by_id_skips_the_handle_lookup(self):
        h = sorted(fixtures.CREATORS)[0]
        with offline(h), mock.patch.object(yt, "channel_id_for_handle", lambda x: self.fail("looked up a handle")):
            out = single.check(fixtures.ROOT, "leafly-single-check", self.cfg, "youtube", "https://www.youtube.com/channel/%s" % CID, check_creator.gate_for(self.cfg))
        self.assertTrue(out["finished"])

    def test_an_unknown_handle_is_unreadable_not_rejected(self):
        h = sorted(fixtures.CREATORS)[0]
        with offline(h):
            out = single.check(fixtures.ROOT, "leafly-single-check", self.cfg, "youtube", "@nobody_here", check_creator.gate_for(self.cfg))
        self.assertEqual(out["result"]["lane"], "review_unverified")
        self.assertIn("Could not be read", out["reply"])

    def test_the_command_prints_the_reply_or_json(self):
        h = sorted(fixtures.CREATORS)[0]
        buf = io.StringIO()
        with offline(h), mock.patch.object(filters, "load", lambda *a: self.cfg), mock.patch("sys.stdout", buf):
            self.assertEqual(single.cli(fixtures.ROOT, "youtube", check_creator.gate_for, ["--brand", "leafly", "@" + h, "--json"]), 0)
        self.assertTrue(json.loads(buf.getvalue())["finished"])


if __name__ == "__main__":
    unittest.main()
