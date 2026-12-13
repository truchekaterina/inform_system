"""Разбор TXT, PDF и DOCX. Проверяем извлечение текста и отказ при недопустимом вводе."""
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from src.filter.adapters.document_text import MAX_UPLOAD, ImportFailure, extract, read_upload


def pdf(blank=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    if not blank:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 10 100 Td (Policy) Tj ET")
        page[NameObject("/Contents")] = stream
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def docx(extra=None):
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml",
                         '<Types><Override PartName="/word/document.xml" ContentType="application/'
                         'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr("_rels/.rels", '<Relationships><Relationship Target="word/document.xml" '
                         'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                         'officeDocument"/></Relationships>')
        archive.writestr("word/document.xml",
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
                         '2006/main"><w:body><w:p><w:r><w:t>Регламент</w:t></w:r></w:p>'
                         '</w:body></w:document>')
        if extra:
            archive.writestr(*extra)
    return out.getvalue()


@pytest.mark.parametrize(("name", "content", "expected"), [
    ("guide.pdf", pdf(), "Policy"), ("guide.DOCX", docx(), "Регламент"),
    ("порядок.txt", "Текст".encode("utf-8-sig"), "Текст"),
])
def test_read_upload(name, content, expected):
    assert read_upload(name, content).strip() == expected


@pytest.mark.parametrize(("name", "content"), [
    ("../a.txt", b"test"), ("a.exe", b"hello"), ("a.txt", b"MZ123"),
    ("a.pdf", b"%PDF-1.4\n%%EOF"), ("a.docx", b"PK\x03\x04"),
    ("a.txt", b" "), ("a.txt", b"\xff"), ("a.txt", b"x\x00y"),
    ("a.txt", b"x" * (MAX_UPLOAD + 1)), ("a.txt", "а".encode() * 8193),
    ("a.docx", docx(("word/vbaProject.bin", b"test"))),
    ("a.docx", docx(("extra", b"a" * (16 << 20)))),
    ("a.pdf", docx()), ("a.txt", pdf()),
])
def test_invalid(name, content):
    with pytest.raises(ImportFailure):
        extract(name, content)


def test_scan():
    with pytest.raises(ImportFailure, match="OCR"):
        read_upload("scan.pdf", pdf(blank=True))
