import io

import pytest
from reportlab.pdfgen.canvas import Canvas

from agent_runtime.ingestion.errors import IngestError
from agent_runtime.ingestion.text import CHUNK_CHARS, parse_pdf, parse_text
from search_service.tokenizer import tokenize


def pdf_bytes(*pages: str) -> bytes:
    out = io.BytesIO()
    canvas = Canvas(out)
    for text in pages:
        canvas.drawString(72, 700, text)
        canvas.showPage()
    canvas.save()
    return out.getvalue()


def write(tmp_path, content: bytes):
    path = tmp_path / "original"
    path.write_bytes(content)
    return path


def test_pdf_chunks_know_their_page(tmp_path):
    chunks, details = parse_pdf(write(tmp_path, pdf_bytes("first", "", "third fact")), 200)
    assert [(c.location, c.content) for c in chunks] == [
        ("page 1", "first"),
        ("page 3", "third fact"),
    ]
    assert details == {"pages": 3, "pages_without_text": [2]}


def test_scanned_and_oversized_pdfs_are_refused_with_a_reason(tmp_path):
    with pytest.raises(IngestError, match="OCR"):
        parse_pdf(write(tmp_path, pdf_bytes("")), 200)
    with pytest.raises(IngestError, match="limit is 1"):
        parse_pdf(write(tmp_path, pdf_bytes("a", "b")), 1)


def test_text_chunks_cover_every_line_and_report_true_line_numbers(tmp_path):
    lines = [f"fact number {i} about the company" for i in range(1, 201)]
    chunks, _ = parse_text(write(tmp_path, "\n".join(lines).encode()))
    covered = set()
    for chunk in chunks:
        first, last = map(int, chunk.location.removeprefix("lines ").split("-"))
        assert chunk.content == "\n".join(lines[first - 1 : last])
        assert len(chunk.content) <= CHUNK_CHARS + 50
        covered.update(range(first, last + 1))
    assert covered == set(range(1, 201))
    assert len(chunks) > 1


def test_one_very_long_line_is_split(tmp_path):
    chunks, _ = parse_text(write(tmp_path, b"x" * (CHUNK_CHARS * 3)))
    assert sum(len(c.content) for c in chunks) == CHUNK_CHARS * 3
    assert {c.location for c in chunks} == {"line 1"}


def test_old_thai_encoding_is_read(tmp_path):
    chunks, _ = parse_text(write(tmp_path, "ลาพักร้อน".encode("cp874")))
    assert chunks[0].content == "ลาพักร้อน"


def test_thai_and_english_are_split_into_searchable_words():
    assert "ลาป่วย" in tokenize("พนักงานลาป่วยได้กี่วัน")
    assert tokenize("Laptops, please") == tokenize("laptop please")
