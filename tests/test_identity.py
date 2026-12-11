from base64 import b32encode
from datetime import datetime, timezone
import unittest

from src.filter.services.identity import PASSWORDS, password_matches, token_pair, verified_step


class IdentityTests(unittest.TestCase):
    def test_rfc_vector(self):
        secret = b32encode(b"12345678901234567890").decode()
        now = datetime.fromtimestamp(59, timezone.utc)
        self.assertEqual(verified_step(secret, "287082", now), 1)
        self.assertIsNone(verified_step(secret, "111111", now))

    def test_hashes(self):
        encoded = PASSWORDS.hash("учебный")
        self.assertTrue(password_matches(encoded,"учебный"))
        self.assertFalse(password_matches(encoded,"другой"))
        self.assertNotEqual(token_pair(), token_pair())
