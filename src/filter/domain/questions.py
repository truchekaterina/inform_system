"""Локальная обработка вопросов. Используем только уже проверенные фрагменты."""
import re
import unicodedata

from src.filter.domain.admission import AdmissionDecision

_CORRECTIONS = {
    "ноутбк": "ноутбук", "ноутбукк": "ноутбук", "ноутбку": "ноутбук",
    "отпускк": "отпуск", "отгл": "отгул", "пропск": "пропуск",
    "пилитика": "политика", "паспрт": "паспорт", "паспотр": "паспорт",
    "парол": "пароль", "парль": "пароль", "парлоь": "пароль",
    "персоналные": "персональные", "даные": "данные",
}
_TARGETS = {
    "laptop": r"\bноутбук\w*",
    "monitor": r"\bмонитор(?:а|ы|ов|у|е|ом)?\b",
    "dayoff": r"\bотгул\w*|\b(?:взять|оформить|прошу|нужен)\s+выходной\b",
    "leave-rules": r"\bотпуск\w*",
    "minutes": r"\bпротокол\w*|\bитоги совещания",
    "projector": r"\bпроектор\w*",
    "printer": r"\bпринтер\w*",
    "lost": r"\b(?:потеря|утеря|утрат)\w*.*\bпропуск\w*",
}
_TIMING = re.compile(r"\b(?:когда|срок\w*|сколько (?:дней|ждать|времени|нужно)|как долго|за сколько|через сколько|предупред\w*)\b")
_LIMIT = re.compile(r"\b(?:лимит\w*|максимум|два|двух|второй|один|\d+|сколько (?:рабочих )?ноутбук\w*)\b")


def normalized(question: str) -> str:
    text = unicodedata.normalize("NFKC", question).casefold()
    return re.sub(r"\w+", lambda m: _CORRECTIONS.get(m[0], m[0]), text)


def target(question: str) -> str | None:
    if re.search(r"\b(?:сравн\w*|быстрее|разниц\w*|отлич\w*)\b", question):
        return None
    matches = [key for key, pattern in _TARGETS.items() if re.search(pattern, question)]
    return matches[0] if len(matches) == 1 else None


def search_text(question: str) -> str:
    """Уточняем только поисковый запрос, оригинал остаётся для проверки и истории."""
    q = normalized(question)
    if re.fullmatch(r"\s*(?:сколько(?: времени)?|как долго)\s+(?:делать|делают|делается|оформлять|оформляется|ждать)\s+пропуск[!?.\s]*", q):
        return "Какой срок оформления пропуска?"
    if target(q) == "dayoff" and "выходной" in q and "в выходной" not in q:
        return q.replace("выходной", "отгул")
    return q if q != question.casefold() else question


def focused_parts(decision: AdmissionDecision) -> tuple[str, ...]:
    """При однозначном запросе отсеиваем соседние документы той же темы."""
    q = normalized(decision.question)
    key = target(q)
    if not decision.context_parts:
        return ()
    parts = tuple(part for doc, part in zip(decision.documents, decision.context_parts, strict=True)
                  if doc.document == key)
    return parts or decision.context_parts


def direct_answer(decision: AdmissionDecision) -> str | None:
    """Извлекаем срок или лимит из текста, не угадывая отсутствующие значения."""
    parts = focused_parts(decision)
    if len(parts) != 1:
        return None
    text = parts[0]
    q = normalized(decision.question)
    key = target(q)
    if not key or not any(doc.document == key for doc in decision.documents):
        return None
    if key == "laptop" and not _TIMING.search(q) and _LIMIT.search(q):
        limit = re.search(r"На сотрудника выдаётся не более \d+ рабоч(?:его|их) ноутбук\w*\.", text)
        if limit:
            return limit[0]
    if not _TIMING.search(q) or re.search(r"\b(?:стоимость|стоит|цена|возврат\w*|вернуть|ремонт\w*|марка|модель)\b", q):
        return None
    match = re.search(r"Срок (исполнения|подачи до события) в календарных днях — (\d+)\.", text)
    if not match:
        return None
    days = int(match[2])
    unit = "календарных дней"
    if not 11 <= days % 100 <= 14:
        if days % 10 == 1:
            unit = "календарный день"
        elif days % 10 in (2, 3, 4):
            unit = "календарных дня"
    title = text.partition(".")[0]
    if not title or len(title) > 65 or "\n" in title:
        return None
    term = f"{days} {unit}"
    if match[1] == "исполнения":
        answer = f"{title} — {term}."
    else:
        answer = f"{title}. Подайте заявление за {term}."
    condition = re.search(r"Обязательное условие — [^.\n]+\.", text)
    return answer + (" " + condition[0] if condition else "")
