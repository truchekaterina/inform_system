"""Отдельная проверка внешней передачи для демонстрационного режима.
Сверяет контекст с разрешённым набором версий и хешей. Внешняя модель
получает фиксированное задание вместо исходного вопроса сотрудника.
"""
import json
import re
import unicodedata
from pathlib import Path

from src.common.canonical import canonical_hash
from src.filter.domain.admission import AdmissionDecision
from src.filter.domain.manifest import ChunkKey, context_digest

# Разрешение на передачу выдаётся отдельно от manifest и доверия к источнику.
# Второй элемент — фиксированное задание модели для разрешённого документа.
DEMO_CORPUS = {
    ChunkKey("hr", "access-rules", "v1"): (
        {"8515bc03c32c8ee1f4e2367bf32f036686b8511b1f082c0b1727c77a0fe4d4aa"},
        "Какой срок оформления пропуска?",
    ),
    ChunkKey("hr", "leave-rules", "v1"): (
        {"72d7cd5350015b41e078ba4e7c55dfa137ad4ddd81676c3f08a33a307d029550"},
        "Как заранее подать заявление на отпуск?",
    ),
}

TRANSFER_FILE = Path(__file__).resolve().parents[3] / "fixtures" / "transfer41.json"
TRANSFER_HASH = "7c46671206d6372300057856d237ec0d0354f153e172bebf0f27b211f1d78499"
SUMMARY = "Кратко изложи сроки, условия и ответственных по каждому приведённому фрагменту."


def _load_permissions() -> None:
    """Загружает дополнительные разрешения только при совпадении хеша демонстрационного списка."""
    try:
        rows = json.loads(TRANSFER_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if canonical_hash(rows) == TRANSFER_HASH:
        for source, document, version, hashes in rows:
            DEMO_CORPUS[ChunkKey(source, document, version)] = (set(hashes), SUMMARY)


_load_permissions()

SENSITIVE_INPUT = re.compile(
    r"@|(?:https?://|www\.)|\b(?:\d[ ().-]*){7}|"
    r"\b(?:парол\w*|токен\w*|паспорт\w*|снилс|инн|bearer|api[ _-]?key)\b",
    re.IGNORECASE,
)


class ExternalTransferDenied(Exception):
    """Допустимость внешней передачи не подтверждена."""


def demo_payload(decision: AdmissionDecision, *, enabled: bool,
                 api_key: str) -> dict[str, str]:
    """Разрешает отправить только зафиксированное задание и разрешённые части контекста.
    Доверие к источнику не даёт разрешения на раскрытие. При несовпадении
    версии, состава или хеша запрос прерывается до сетевого обращения.
    """
    if not enabled or decision.has_sensitive_markers or not decision.documents:
        raise ExternalTransferDenied()
    question = unicodedata.normalize("NFKC", decision.question)
    if api_key in decision.question or SENSITIVE_INPUT.search(question):
        raise ExternalTransferDenied()
    # Проверяем и сборку целого контекста, и каждую часть по отдельности.
    # Исходный вопрос сотрудника не включается в отправляемые данные.
    parts = decision.context_parts or (decision.context_text,)
    if len(parts) != len(decision.documents) or "\n".join(parts) != decision.context_text:
        raise ExternalTransferDenied()
    if context_digest(decision.context_text.encode()) != decision.context_hash:
        raise ExternalTransferDenied()
    prompt = SUMMARY
    for key, part in zip(decision.documents, parts, strict=True):
        entry = DEMO_CORPUS.get(key)
        if entry is None or context_digest(part.encode()) not in entry[0]:
            raise ExternalTransferDenied()
        if len(parts) == 1:
            prompt = entry[1]
    # Неизвестные чувствительные данные могут пройти проверку. Исходный вопрос не передаётся.
    return {"question": prompt, "context": decision.context_text}
