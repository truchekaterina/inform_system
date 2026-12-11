import unittest

from src.filter.domain.matcher import Match, find_phrase


class MatcherTests(unittest.TestCase):
    def test_expanded_casefold(self):
        self.assertEqual(find_phrase("aß!", ("SS",)), Match(0, 1, 2))

    def test_composed_character(self):
        self.assertEqual(find_phrase("и\u0306од", ("й",)), Match(0, 0, 2))

    def test_order(self):
        self.assertEqual(find_phrase("БА аб", ("аб", "б", "ба", "БА")), Match(2, 0, 2))

    def test_absence(self):
        self.assertIsNone(find_phrase("срок", ("пароль",)))

    def test_limits(self):
        for text, phrases in [("я"*32769, ("а",)), ("текст", ()), ("", (" ",))]:
            with self.assertRaises(ValueError):
                find_phrase(text, phrases)
