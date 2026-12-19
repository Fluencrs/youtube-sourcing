"""The replay check: the made-up run in tests/fixtures.py must give exactly the results in tests/golden/replay.json.

Any change that moves a verdict, score, tier, flag, contact or price note fails here. When the change is
deliberate, refresh the expected results with `python3 tests/fixtures.py --update` and review the diff.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fixtures  # noqa: E402


class ReplayCheck(unittest.TestCase):
    maxDiff = None

    def test_the_made_up_run_gives_the_expected_results(self):
        with open(fixtures.GOLDEN) as f:
            expected = json.load(f)
        got = json.loads(json.dumps(fixtures.run_all()))  # same types as the file
        moved = sorted(h for h in set(expected) | set(got) if expected.get(h) != got.get(h))
        if moved:
            lines = ["%s: %s -> %s" % (h, json.dumps(expected.get(h), sort_keys=True)[:300], json.dumps(got.get(h), sort_keys=True)[:300]) for h in moved]
            self.fail("the replay moved for %d creator(s); if deliberate, run python3 tests/fixtures.py --update\n%s" % (len(moved), "\n".join(lines)))


if __name__ == "__main__":
    unittest.main()
