"""Sponsored posts below the organic median: a price note for Trusted, the old penalty elsewhere. Offline.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import pricing  # noqa: E402

with open(os.path.join(ROOT, "motions", "trusted.yml")) as f:
    TRUSTED = yaml.safe_load(f)["common"]


def pv(paid_n, paid, organic, measure="views"):
    return {"paid_n": paid_n, "organic_n": 20, "paid_median": paid, "organic_median": organic, "ratio": round(paid / organic, 2), "measure": measure}


class Pricing(unittest.TestCase):
    def test_trusted_never_penalizes(self):
        self.assertFalse(pricing.penalize(TRUSTED))
        self.assertTrue(pricing.penalize({}))  # a motion that does not say keeps the old penalty

    def test_a_clear_pattern_anchors_to_the_sponsored_median(self):
        flag, note = pricing.sponsored(TRUSTED, pv(4, 2000, 6000))
        self.assertIn("normal when they are not boosted", flag)
        self.assertIn("anchor the rate to the sponsored median (2,000 views, against 6,000 organic, over 4 sponsored posts)", note)

    def test_too_few_sponsored_posts_give_no_anchor(self):
        flag, note = pricing.sponsored(TRUSTED, pv(2, 2000, 6000))
        self.assertIn("too few for a price anchor", flag)
        self.assertIsNone(note)

    def test_sponsored_posts_doing_fine_need_nothing(self):
        self.assertEqual(pricing.sponsored(TRUSTED, pv(5, 5000, 6000)), (None, None))

    def test_compared_on_likes_the_note_gives_a_share_not_an_anchor(self):
        _, note = pricing.sponsored(TRUSTED, pv(6, 48, 142, measure="likes"))
        self.assertIn("about 34% of the likes", note)
        self.assertNotIn("anchor the rate to the sponsored median", note)

    def test_the_penalty_mode_keeps_the_old_behaviour(self):
        self.assertEqual(pricing.sponsored({"sponsored_underperform": "penalty"}, pv(4, 2000, 6000)), (None, None))


if __name__ == "__main__":
    unittest.main()
