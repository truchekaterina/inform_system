from datetime import datetime, timedelta, timezone
from hashlib import sha256
import unittest
from unittest.mock import Mock
from uuid import uuid4

from src.filter.domain.knowledge import ApprovedChunk, Chunk, ChunkKey, Claim
from src.filter.services.chat import Snapshot, TurnUnavailable, process_turn


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.policy = Snapshot(uuid4(),uuid4(),uuid4(),("ключ",),("SECRET",))
        self.fact = Claim("access","employee","deadline_days",3,"day")
        self.store, self.model = Mock(), Mock()
        self.model.generate.return_value = "Срок 3 дня."

    def run_turn(self, text, trusted=True):
        chunk = Chunk(ChunkKey("s","d","v","1"),text,sha256(text.encode()).hexdigest(),(self.fact,))
        entry = ApprovedChunk(chunk.digest,chunk.claims,trusted,self.now,self.now+timedelta(days=1))
        return process_turn(uuid4(),"Вопрос",self.policy,(chunk,),{chunk.key:entry},(self.fact,),
                            self.now,self.store,self.model)

    def test_allowed(self):
        self.assertEqual(self.run_turn("Три дня"), "Срок 3 дня.")
        decision = self.model.generate.call_args.args[1]
        self.assertEqual(decision.context, "Три дня".encode())
        self.store.answer.assert_called_once()

    def test_refusal(self):
        self.assertEqual(self.run_turn("ключ SECRET"),"ответ отклонён")
        self.assertNotIn("SECRET", str(self.store.refusal.call_args))
        self.model.generate.assert_not_called()

    def test_untrusted(self):
        with self.assertRaises(TurnUnavailable):
            self.run_turn("Три дня",False)
        self.model.generate.assert_not_called()

    def test_no_commit(self):
        self.store.generating.side_effect = RuntimeError()
        with self.assertRaises(TurnUnavailable):
            self.run_turn("Три дня")
        self.model.generate.assert_not_called()

    def test_output(self):
        self.model.generate.return_value = "SECRET"
        with self.assertRaises(TurnUnavailable):
            self.run_turn("Три дня")
        self.store.answer.assert_not_called()
        self.store.refusal.assert_not_called()
