import unittest

from buddy_zones import aggregate_buddyinfo, aggregate_buddy_zones, parse_buddy_zones


class TestBuddyZones(unittest.TestCase):
    def test_parse_and_aggregate_multiple_zones_and_nodes(self):
        text = (
            "Node 0, zone DMA 1 2 3 4 5 6 7 8 9 10 11\n"
            "Node 0, zone DMA32 2 3 4 5 6 7 8 9 10 20 30\n"
            "Node 1, zone Normal 3 4 5 6 7 8 9 10 11 12 13\n"
        )
        zones = parse_buddy_zones(text)
        self.assertEqual(zones[(0, "DMA32")][9:], [20, 30])
        self.assertEqual(
            aggregate_buddy_zones(zones),
            [6, 9, 12, 15, 18, 21, 24, 27, 30, 42, 54],
        )
        self.assertEqual(aggregate_buddyinfo(text), [6, 9, 12, 15, 18, 21, 24, 27, 30, 42, 54])

    def test_malformed_negative_duplicate_or_inconsistent_rows_fail_closed(self):
        bad_inputs = (
            "Node 0, zone Normal 1 2 -1\n",
            "Node x, zone Normal 1 2 3\n",
            "Node 0, zone Normal 1 2\nNode 0, zone Normal 1 2\n",
            "Node 0, zone DMA 1 2\nNode 0, zone Normal 1 2 3\n",
            "Node 0, zone Normal malformed\n",
        )
        for text in bad_inputs:
            with self.subTest(text=text):
                self.assertIsNone(aggregate_buddyinfo(text))

    def test_empty_and_invalid_aggregates_fail_closed(self):
        self.assertIsNone(parse_buddy_zones(""))
        self.assertIsNone(aggregate_buddy_zones({}))
        self.assertIsNone(aggregate_buddy_zones({(0, "Normal"): [1, True]}))


if __name__ == "__main__":
    unittest.main()
