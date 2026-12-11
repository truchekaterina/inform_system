from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import unittest

from src.filter.domain.knowledge import ApprovedChunk, Chunk, ChunkKey, Claim, verified_context


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.fact = Claim("access", "employee", "deadline_days", 3, "day")
        data = "Срок 3 дня"
        self.chunk = Chunk(ChunkKey("a", "b", "v1", "1"), data,
                           sha256(data.encode()).hexdigest(), (self.fact,))
        self.manifest = {self.chunk.key: ApprovedChunk(self.chunk.digest, (self.fact,), True,
                                                      self.now, self.now + timedelta(days=1))}

    def check(self, chunks, facts):
        return verified_context(chunks, self.manifest, facts, self.now)

    def test_duplicates(self):
        self.assertEqual(self.check((self.chunk, self.chunk), (self.fact,)), self.chunk.text.encode())

    def test_tampering(self):
        for chunk in [replace(self.chunk, text="10"), replace(self.chunk, claims=()),
                      replace(self.chunk, key=replace(self.chunk.key, version="v0"))]:
            with self.assertRaisesRegex(ValueError, "provenance_invalid"):
                self.check((self.chunk, chunk), (self.fact,))

    def test_conflict(self):
        with self.assertRaisesRegex(ValueError, "knowledge_conflict"):
            self.check((self.chunk,), (self.fact, replace(self.fact, value=10)))

    def test_different_scope(self):
        with self.assertRaisesRegex(ValueError, "unverifiable"):
            self.check((self.chunk,), (replace(self.fact, scope="admin"),))
