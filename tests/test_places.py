"""The city and country as fields, from text the creator wrote. Offline, made-up creators.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import places  # noqa: E402

UK_US_FR = {"geo": {"markets": ["GB", "US", "FR"]}}
OWN = {"geo": {"markets": ["GB"], "places": {"Plantville": {"country": "GB", "rx": r"\bplantville\b|\bfern street\b"}}}}


class Places(unittest.TestCase):
    def test_the_bio_decides_on_its_own(self):
        p = places.place_of(UK_US_FR, "Jo", "houseplants and slow living | brooklyn", ["a day in London", "London again"])
        self.assertEqual((p["city"], p["country"], p["where"], p["confirmed"]), ("New York", "US", "bio", True))

    def test_posts_need_two_mentions_to_confirm(self):
        one = places.place_of(UK_US_FR, "Jo", "plant mum", ["repotting in hackney"])
        self.assertEqual((one["city"], one["confirmed"]), ("London", False))
        two = places.place_of(UK_US_FR, "Jo", "plant mum", ["repotting in hackney", "london plant market haul"])
        self.assertEqual((two["city"], two["where"], two["hits"], two["confirmed"]), ("London", "posts", 2, True))

    def test_a_trip_is_not_where_they_live(self):
        p = places.place_of(UK_US_FR, "Jo", "plant mum", ["my first trip to Paris", "weekend in paris", "tourist in paris"])
        self.assertIsNone(p)

    def test_most_posts_win_and_the_other_city_is_listed(self):
        p = places.place_of(UK_US_FR, "Jo", "", ["nyc plant shop", "brooklyn balcony", "paris flower market"])
        self.assertEqual((p["city"], p["also"]), ("New York", ["Paris"]))

    def test_a_country_without_a_city(self):
        p = places.place_of(UK_US_FR, "Jo", "UGC creator based in the UK", [])
        self.assertEqual((p["city"], p["country"], p["confirmed"]), (None, "GB", True))
        self.assertEqual(places.describe(p), "GB (bio, no city)")

    def test_the_channel_country_is_the_last_resort(self):
        p = places.place_of(UK_US_FR, "Jo", "", [], channel_country="gb")
        self.assertEqual((p["city"], p["country"], p["where"]), (None, "GB", "channel"))

    def test_cities_outside_the_markets_are_ignored(self):
        self.assertIsNone(places.place_of(UK_US_FR, "Jo", "plants in berlin", []))

    def test_the_client_file_can_name_its_own_places(self):
        p = places.place_of(OWN, "Jo", "fern street, plantville", [])
        self.assertEqual((p["city"], p["country"]), ("Plantville", "GB"))
        self.assertIsNone(places.place_of(OWN, "Jo", "london", []))

    def test_crm_fields_leave_an_unconfirmed_city_empty(self):
        weak = places.place_of(UK_US_FR, "Jo", "", ["repotting in hackney"])
        self.assertEqual(places.crm_fields(weak), {"city": "", "country": "GB", "place_source": "London, GB (1 post, unconfirmed)"})
        self.assertEqual(places.crm_fields(None), {"city": "", "country": "", "place_source": ""})

    def test_of_record_reads_a_saved_handoff(self):
        r = {"name": "Jo", "bio": "plant mum", "recent_videos": [{"caption": "clapham common picnic"}], "entry_posts": [{"caption": "london plant swap"}]}
        self.assertEqual(places.of_record(UK_US_FR, r)["city"], "London")


if __name__ == "__main__":
    unittest.main()
