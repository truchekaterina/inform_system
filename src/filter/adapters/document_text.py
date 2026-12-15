"""Извлекает текст PDF, DOCX и TXT в дочернем процессе с ограничением времени.
Файл передаётся по стандартному вводу. Адаптер не записывает версии в БД
и не решает, можно ли доверять извлечённому тексту.
"""
import logging
import re
import subprocess
import sys
import unicodedata
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from defusedxml.ElementTree import fromstring

from src.filter.domain.limits import MAX_DOCUMENT_BYTES, MAX_UPLOAD, format_bytes

MAX_UNPACKED = 16 * 1024 * 1024
MAX_PAGES = 60
PARSE_TIMEOUT = 15
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ImportFailure(ValueError):
    """Описывает отказ импорта в форме, пригодной для сообщения оператору."""
    pass


def _check_size(text: str) -> None:
    if len(text.encode("utf-8")) > MAX_DOCUMENT_BYTES:
        raise ImportFailure(f"Извлечённый текст превышает {format_bytes(MAX_DOCUMENT_BYTES)}.")


def _docx(data: bytes) -> str:
    """Ограничивает распаковку архива и проверяет структуру пакета до извлечения текста.
    Читает основной XML документа без запуска вложенных объектов.
    """
    if not data.startswith(b"PK\x03\x04"):
        raise ImportFailure("Файл не является DOCX.")
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        names = {item.filename for item in entries}
        if (len(entries) > 512 or len(names) != len(entries)
                or sum(item.file_size for item in entries) > MAX_UNPACKED):
            raise ImportFailure("Превышены ограничения распаковки DOCX или есть дубликаты.")
        for item in entries:
            name = item.filename.lower()
            if (item.flag_bits & 1 or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or name.startswith("/") or "\\" in name or ".." in name.split("/")
                    or "vbaproject" in name or name.endswith((".exe", ".dll", ".js", ".bat"))
                    or name.startswith(("word/embeddings/", "word/activex/"))):
                raise ImportFailure("Недопустимый объект в DOCX.")
        if archive.testzip() is not None:
            raise ImportFailure("Повреждён архив DOCX.")
        types = fromstring(archive.read("[Content_Types].xml"), forbid_dtd=True)
        if not any(node.get("PartName") == "/word/document.xml" and node.get("ContentType")
                   == "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
                   for node in types):
            raise ImportFailure("Неподдерживаемый тип документа Word.")
        links = fromstring(archive.read("_rels/.rels"), forbid_dtd=True)
        if not any(link.get("Type", "").endswith("/officeDocument")
                   and link.get("Target") in ("word/document.xml", "/word/document.xml")
                   and link.get("TargetMode", "Internal") == "Internal" for link in links):
            raise ImportFailure("Неверная структура DOCX.")
        root = fromstring(archive.read("word/document.xml"), forbid_dtd=True)
    body = root.find(WORD + "body")
    if root.tag != WORD + "document" or body is None:
        raise ImportFailure("В DOCX нет основного документа.")
    lines = []
    for paragraph in body.iter(WORD + "p"):
        pieces = []
        for node in paragraph.iter():
            if node.tag == WORD + "t":
                pieces.append(node.text or "")
            elif node.tag in (WORD + "br", WORD + "tab", WORD + "cr"):
                pieces.append(" " if node.tag == WORD + "tab" else "\n")
        lines.append("".join(pieces))
    return "\n".join(lines)


def _pdf(data: bytes) -> str:
    """Извлекает текст по страницам. Зашифрованный файл или страница без текста
    прерывают импорт, чтобы оператор не утвердил неполную версию.
    """
    from pypdf import PdfReader

    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise ImportFailure("Некорректный PDF.")
    with PdfReader(BytesIO(data), strict=True) as reader:
        if reader.is_encrypted:
            raise ImportFailure("Зашифрованный PDF не поддерживается.")
        if len(reader.pages) > MAX_PAGES:
            raise ImportFailure("Допускается не более 60 страниц PDF.")
        result = []
        size = 0
        for page in reader.pages:
            text = page.extract_text()
            if not text.strip():
                raise ImportFailure("Страница PDF без извлекаемого текста. OCR не поддерживается.")
            size += len(text.encode("utf-8")) + int(bool(result))
            if size > MAX_DOCUMENT_BYTES:
                raise ImportFailure("Извлечённый текст превышает лимит документа.")
            result.append(text)
        return "\n".join(result)


def extract(name: str, data: bytes) -> str:
    """Проверяет имя и размер, разбирает выбранный формат и проверяет итоговый текст.
    Недопустимый ввод преобразуется в ошибку импорта.
    """
    if not data or len(data) > MAX_UPLOAD:
        raise ImportFailure(f"Файл пуст или превышает {format_bytes(MAX_UPLOAD)}.")
    if not re.fullmatch(r"[\w ()-][\w ().-]{0,150}\.(pdf|docx|txt)", name, re.I):
        raise ImportFailure("Укажите имя без пути с расширением PDF, DOCX или TXT.")
    ext = name.rsplit(".", 1)[1].lower()
    try:
        if ext == "txt":
            text = data.decode("utf-8-sig")
            if text.lstrip().startswith(("%PDF-", "MZ", "PK\x03\x04", "#!", "\x7fELF")):
                raise ImportFailure("Ожидается текстовый файл UTF-8.")
        else:
            text = _pdf(data) if ext == "pdf" else _docx(data)
        if not text.strip():
            raise ImportFailure("В файле нет текста.")
        if any(c not in "\r\n\t" and unicodedata.category(c) in ("Cc", "Cs") or c == "\ufffd"
               for c in text):
            raise ImportFailure("Недопустимые символы в тексте.")
        _check_size(text)
        return text
    except ImportFailure:
        raise
    except Exception:  # noqa: BLE001 - ошибки парсеров не должны раскрывать содержимое
        raise ImportFailure("Повреждённый документ или неверная кодировка. Для TXT нужен UTF-8.") from None


def read_upload(name: str, data: bytes) -> str:
    """Парсер работает отдельно от CLI, с ограничением времени и без параметров подключения."""
    if len(data) > MAX_UPLOAD:
        raise ImportFailure(f"Размер файла превышает {format_bytes(MAX_UPLOAD)}.")
    try:
        # run убивает и дожидается дочернего процесса по тайм-ауту. Запускаем
        # текущий Python без оболочки, передаём имя отдельным аргументом.
        result = subprocess.run([sys.executable, "-B", "-m", "src.filter.adapters.document_text", name],
                                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=PARSE_TIMEOUT, env={}, close_fds=True)
    except subprocess.TimeoutExpired:
        raise ImportFailure("Превышено время разбора файла.") from None
    except (OSError, ValueError):
        raise ImportFailure("Не удалось запустить процесс разбора.") from None
    # При сигнале, OOM или аварии stdout может содержать часть документа.
    if result.returncode == 2:
        raise ImportFailure(result.stdout.decode("utf-8", errors="replace"))
    if result.returncode or not 0 < len(result.stdout) <= MAX_DOCUMENT_BYTES:
        raise ImportFailure("Не удалось безопасно разобрать документ.")
    return result.stdout.decode()



if __name__ == "__main__":
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (384 << 20, 384 << 20))
    logging.disable(logging.CRITICAL)
    try:
        sys.stdout.buffer.write(extract(sys.argv[1], sys.stdin.buffer.read(MAX_UPLOAD + 1)).encode())
    except ImportFailure as error:
        sys.stdout.buffer.write(str(error).encode())
        sys.exit(2)
