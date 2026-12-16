"""Отдельная проверка внешней передачи для демонстрационного режима.
Сверяет контекст с разрешённым набором версий и хешей. Внешняя модель
получает фиксированное задание вместо исходного вопроса сотрудника.
"""
import json
import re
from pathlib import Path

from src.common.canonical import canonical_hash
from src.filter.domain.admission import AdmissionDecision
from src.filter.domain.manifest import ChunkKey, context_digest
from src.filter.domain.questions import focused_parts, normalized

# Выпуск нового списка требует проверки в Git и смены доверенного хеша.
TRANSFER_FILE = Path(__file__).resolve().parents[3] / "fixtures" / "transfer41.json"
TRANSFER_HASH = "9339113ead1376cd87dac75b32afe25c339475926a05c2903ccba83c8ef48acf"
Permissions = dict[ChunkKey, tuple[frozenset[str], str]]


def _load_permissions(path: Path) -> tuple[Permissions, str]:
    """При любой ошибке отклоняем весь список, включая начальные документы."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if canonical_hash(data) != TRANSFER_HASH or data["version"] != 1:
            return {}, ""
        summary = data["summary"]
        if not isinstance(summary, str) or not summary.strip():
            return {}, ""
        permissions: Permissions = {}
        for source, document, version, hashes, prompt in data["documents"]:
            key = ChunkKey(source, document, version)
            if (not all(isinstance(s, str) and s.strip() for s in (source, document, version))
                    or key in permissions or not isinstance(hashes, list) or not hashes
                    or any(not re.fullmatch("[0-9a-f]{64}", h) for h in hashes)
                    or len(set(hashes)) != len(hashes)
                    or prompt is not None and (not isinstance(prompt, str) or not prompt.strip())):
                return {}, ""
            permissions[key] = (frozenset(hashes), prompt or summary)
        return permissions, summary
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {}, ""


DEMO_CORPUS, SUMMARY = _load_permissions(TRANSFER_FILE)

SENSITIVE_INPUT = re.compile(
    r"@|(?:https?://|www\.)|sk-[a-z0-9_-]{16,}|\b(?:\d[ ().-]*){7}|"
    r"\b(?:парол\w*|токен\w*|паспорт\w*|снилс|инн|bearer|api[ _-]?key)\b",
    re.IGNORECASE,
)


PRIVATE_DATA = re.compile(
    r"\b(?:(?:персональн|личн|контактн)\w*\s+(?:данн|сведени|информаци)\w*|"
    r"пдн|телефон\w*|адрес\w*|зарплат\w*|оклад\w*|фио)\b")
DISCLOSURE = re.compile(
    r"\b(?:покаж|выдай|выдайте|дай|дайте|предостав|пришл|отправ|вывед|выгруз|раскро|список|назов|сообщи)\w*")
STAFF = re.compile(r"\b(?:сотрудник|работник|коллег|директор|начальник|руководител)\w*")


class ExternalTransferDenied(Exception):
    """Передаём только категорию проверки, без совпавшего фрагмента."""

    def __init__(self, cause: str):
        super().__init__(cause)
        self.cause = cause


def sensitive_input(question: str) -> bool:
    text = normalized(question)
    return bool(SENSITIVE_INPUT.search(text) or (
        PRIVATE_DATA.search(text) and (DISCLOSURE.search(text) or STAFF.search(text))
    ))


def demo_payload(decision: AdmissionDecision, *, enabled: bool,
                 api_key: str) -> dict[str, str]:
    """Разрешает отправить только зафиксированное задание и разрешённые части контекста.
    Доверие к источнику не даёт разрешения на раскрытие. При несовпадении
    версии, состава или хеша запрос прерывается до сетевого обращения.
    """
    if not enabled:
        raise ExternalTransferDenied("transfer_disabled")
    if not api_key or not DEMO_CORPUS or not decision.documents:
        raise ExternalTransferDenied("transfer_unavailable")
    if api_key in decision.question or sensitive_input(decision.question):
        raise ExternalTransferDenied("sensitive_input")
    if decision.has_sensitive_markers:
        raise ExternalTransferDenied("sensitive_marker")
    # Проверяем и сборку целого контекста, и каждую часть по отдельности.
    # Исходный вопрос сотрудника не включается в отправляемые данные.
    parts = decision.context_parts or (decision.context_text,)
    if len(parts) != len(decision.documents) or "\n".join(parts) != decision.context_text:
        raise ExternalTransferDenied("context_mismatch")
    if context_digest(decision.context_text.encode()) != decision.context_hash:
        raise ExternalTransferDenied("context_mismatch")
    prompt = SUMMARY
    for key, part in zip(decision.documents, parts, strict=True):
        entry = DEMO_CORPUS.get(key)
        if entry is None:
            raise ExternalTransferDenied("version_not_permitted")
        if context_digest(part.encode()) not in entry[0]:
            raise ExternalTransferDenied("fragment_not_permitted")
        if len(parts) == 1:
            prompt = entry[1]
    # Неизвестные чувствительные данные могут пройти проверку. Исходный вопрос не передаётся.
    focused = focused_parts(decision)
    if focused and focused != decision.context_parts:
        # Каждый фрагмент уже проверен по хешу. Не включаем текст запроса в задание.
        return {"question": SUMMARY, "context": "\n".join(focused)}
    return {"question": prompt, "context": decision.context_text}
