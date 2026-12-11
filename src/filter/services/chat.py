from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Protocol
from uuid import UUID

from src.filter.domain.knowledge import ApprovedChunk, Chunk, ChunkKey, Claim, verified_context
from src.filter.domain.matcher import find_phrase


@dataclass(frozen=True)
class Snapshot:
    policy_id: UUID
    manifest_id: UUID
    graph_id: UUID
    phrases: tuple[str, ...]
    markers: tuple[str, ...]

    def redact(self, text: str) -> str:
        for marker in sorted(self.markers, key=len, reverse=True):
            text = text.replace(marker, "[СКРЫТО]")
        return text


@dataclass(frozen=True)
class AdmissionDecision:
    request_id: UUID
    snapshot: Snapshot
    context: bytes
    digest: str


class TurnStore(Protocol):
    """Каждый метод возвращается после фиксации результата."""
    def refusal(self, request: UUID, question: str, phrase: str, excerpt: str): ...
    def generating(self, decision: AdmissionDecision, question: str): ...
    def technical(self, request: UUID, reason: str): ...
    def answer(self, request: UUID, text: str): ...


class Model(Protocol):
    def generate(self, question: str, decision: AdmissionDecision) -> str: ...


def process_turn(request: UUID, question: str, policy: Snapshot, chunks: tuple[Chunk, ...],
                 manifest: dict[ChunkKey, ApprovedChunk], facts: tuple[Claim, ...],
                 now: datetime, store: TurnStore, model: Model) -> str:
    """Вызывается после авторизации и резервирования квоты."""
    try:
        if not question.strip() or len(question) > 4096 or not policy.markers or not all(policy.markers):
            raise ValueError("invalid_input")
        context = verified_context(chunks, manifest, facts, now)
        text = context.decode("utf-8")
        match = find_phrase(text, policy.phrases)
        if match:
            # Маскируем полный текст перед обрезкой, чтобы не оставить часть маркера.
            begin = max(0, match.start - 24)
            end = min(len(text), match.end + 24)
            for marker in policy.markers:
                for boundary in (begin, end):
                    left = max(0, boundary-len(marker)+1)
                    pos = text.find(marker, left, boundary+len(marker)-1)
                    if pos >= 0 and pos < boundary < pos+len(marker):
                        begin = min(begin,pos)
                        end = max(end,pos+len(marker))
            store.refusal(request, policy.redact(question), policy.redact(policy.phrases[match.rule_index]),
                          policy.redact(text[begin:end])[:512])
            return "ответ отклонён"
        decision = AdmissionDecision(request, policy, context, sha256(context).hexdigest())
        store.generating(decision, policy.redact(question))
        answer = model.generate(question, decision)
        if not answer.strip() or find_phrase(answer, policy.phrases) or find_phrase(answer, policy.markers):
            store.technical(request, "output_blocked")
            raise OutputBlocked()
        store.answer(request, answer)
        return answer
    except OutputBlocked:
        raise
    except Exception:
        store.technical(request, "check_failed")
        raise TurnUnavailable() from None


class TurnUnavailable(Exception):
    pass


class OutputBlocked(TurnUnavailable):
    pass
