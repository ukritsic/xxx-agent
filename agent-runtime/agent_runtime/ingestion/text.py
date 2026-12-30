"""PDF and plain text: extract, then split into chunks that remember where they came from."""

import re
import threading
from pathlib import Path

import pypdfium2 as pdfium

from agent_runtime.ingestion.errors import IngestError
from shared import tables
from shared.search import Chunk

CHUNK_CHARS = 900
OVERLAP_CHARS = 150

_pdfium_lock = threading.Lock()  # PDFium is not thread-safe


def parse_pdf(path: Path, max_pages: int) -> tuple[list[Chunk], dict]:
    with _pdfium_lock:
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as exc:
            raise IngestError("The PDF is damaged or password protected.") from exc
        try:
            if len(pdf) > max_pages:
                raise IngestError(f"The PDF has {len(pdf)} pages. The limit is {max_pages}.")
            pages = [page.get_textpage().get_text_bounded() for page in pdf]
        finally:
            pdf.close()

    chunks: list[Chunk] = []
    empty = []
    for number, text in enumerate(pages, 1):
        lines = _clean(text)
        if not any(lines):
            empty.append(number)
            continue
        # Chunks never cross a page, so a citation is always exactly one page.
        chunks += [Chunk(location=f"page {number}", content=body) for _, _, body in _split(lines)]
    if not chunks:
        raise IngestError("No text found. This looks like a scanned PDF, which needs OCR.")
    return chunks, {"pages": len(pages), "pages_without_text": empty}


def parse_text(path: Path) -> tuple[list[Chunk], dict]:
    lines = _clean(decode(path.read_bytes())[0])
    chunks = [
        Chunk(location=f"line {a}" if a == b else f"lines {a}-{b}", content=body)
        for a, b, body in _split(lines)
    ]
    if not chunks:
        raise IngestError("The file is empty.")
    return chunks, {"lines": len(lines)}


def read_page(path: Path, number: int) -> list[str]:
    """The lines of one page, 1-based, cleaned the same way as for search."""
    with _pdfium_lock:
        pdf = pdfium.PdfDocument(path)
        try:
            text = pdf[number - 1].get_textpage().get_text_bounded()
        finally:
            pdf.close()
    return _clean(text)


def read_lines(path: Path, first: int, last: int) -> list[str]:
    """Lines `first` to `last`, 1-based and inclusive."""
    return _clean(decode(path.read_bytes())[0])[max(first, 1) - 1 : last]


def decode(raw: bytes) -> tuple[str, str]:
    """The text, and the name of its encoding."""
    try:
        return tables.decode(raw)
    except tables.NotText as exc:
        raise IngestError("This is not a plain text file.") from exc


def _clean(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return [re.sub(r"[^\S\n]+", " ", line).strip() for line in text.split("\n")]


def _split(lines: list[str]) -> list[tuple[int, int, str]]:
    """Pack whole lines into chunks. Returns (first line, last line, text), 1-based."""
    pieces = [
        (number, line[i : i + CHUNK_CHARS])
        for number, line in enumerate(lines, 1)
        for i in range(0, len(line), CHUNK_CHARS)
    ]
    out: list[tuple[int, int, str]] = []
    current: list[tuple[int, str]] = []
    size = 0
    for piece in pieces:
        if current and size + len(piece[1]) > CHUNK_CHARS:
            out.append(_join(current))
            # Repeat the last lines so a fact split across two chunks is whole in one.
            tail: list[tuple[int, str]] = []
            while current and sum(len(t) for _, t in tail) + len(current[-1][1]) <= OVERLAP_CHARS:
                tail.insert(0, current.pop())
            current, size = tail, sum(len(t) for _, t in tail)
        current.append(piece)
        size += len(piece[1])
    if current:
        out.append(_join(current))
    return out


def _join(pieces: list[tuple[int, str]]) -> tuple[int, int, str]:
    return pieces[0][0], pieces[-1][0], "\n".join(text for _, text in pieces)
