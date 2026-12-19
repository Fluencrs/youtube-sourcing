"""Which accepted email is the contact, by size (Trusted). Offline, made-up addresses.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import contacts  # noqa: E402

with open(os.path.join(ROOT, "motions", "trusted.yml")) as f:
    TRUSTED = yaml.safe_load(f)["common"]

PERSONAL = {"email": "jo@plantcorner.example", "type": "personal", "accepted": True}
MANAGER = {"email": "plantcorner@talent-agency.example", "type": "management", "accepted": True}
UNVERIFIED_MANAGER = dict(MANAGER, accepted=False)


class Contacts(unittest.TestCase):
    def test_from_macro_up_the_manager_is_the_contact(self):
        for tier in ("macro", "mega"):
            contact, flag = contacts.prefer(TRUSTED, tier, [PERSONAL, MANAGER], PERSONAL)
            self.assertIs(contact, MANAGER)
            self.assertIsNone(flag)

    def test_a_manager_address_must_still_be_accepted(self):
        contact, flag = contacts.prefer(TRUSTED, "macro", [PERSONAL, UNVERIFIED_MANAGER], PERSONAL)
        self.assertIs(contact, PERSONAL)
        self.assertIn("no management contact was found", flag)

    def test_below_macro_the_ladder_choice_stands(self):
        for tier in ("nano", "micro", "mid"):
            self.assertEqual(contacts.prefer(TRUSTED, tier, [PERSONAL, MANAGER], PERSONAL), (PERSONAL, None))

    def test_macro_without_any_email_is_flagged_too(self):
        contact, flag = contacts.prefer(TRUSTED, "macro", [], None)
        self.assertIsNone(contact)
        self.assertIn("macro tier", flag)

    def test_a_motion_without_the_setting_changes_nothing(self):
        self.assertEqual(contacts.prefer({}, "mega", [PERSONAL, MANAGER], PERSONAL), (PERSONAL, None))


if __name__ == "__main__":
    unittest.main()
