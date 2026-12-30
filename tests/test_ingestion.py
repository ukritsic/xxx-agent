import io
from datetime import datetime

import openpyxl
import pandas as pd
import pytest
from reportlab.pdfgen.canvas import Canvas

from agent_runtime.ingestion.errors import IngestError
from agent_runtime.ingestion.spreadsheet import describe_csv, describe_excel
from agent_runtime.ingestion.text import CHUNK_CHARS, parse_pdf, parse_text
from search_service.tokenizer import tokenize
from shared.tables import RowFilter, find_rows
from tests.conftest import sales_xlsx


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


def workbook(tmp_path, *rows):
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "original"
    book.save(path)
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


def rows_pandas_reads(tmp_path, sheet) -> pd.DataFrame:
    """Runs the load call exactly as the model would, in the folder that holds the file."""
    code = sheet["read_with"].replace("'original'", repr(str(tmp_path / "original")))
    return eval(code, {"pd": pd})  # our own generated text


def test_excel_total_row_is_not_counted_twice(tmp_path):
    [sheet] = describe_excel(write(tmp_path, sales_xlsx()), "original")["sheets"]
    assert (sheet["sheet"], sheet["row_count"], sheet["total_rows"]) == ("Sales", 4, [6])
    assert [c["type"] for c in sheet["columns"]] == ["date", "text", "text", "number", "number"]
    df = rows_pandas_reads(tmp_path, sheet)
    assert (len(df), df["Amount (THB)"].sum()) == (4, 155000)


def test_excel_with_title_rows_thai_headers_and_blank_rows(tmp_path):
    rows = [["รายงานยอดขาย"], [], ["สาขา", "ยอดขาย (บาท)"], ["ลำปาง", 10.5], [], ["น่าน", 2]]
    rows += [["รวม", 12.5]]
    [sheet] = describe_excel(workbook(tmp_path, *rows), "original")["sheets"]
    assert (sheet["header_row"], sheet["row_count"], sheet["total_rows"]) == (3, 2, [7])
    df = rows_pandas_reads(tmp_path, sheet)
    assert list(df.columns) == [c["name"] for c in sheet["columns"]] == ["สาขา", "ยอดขาย (บาท)"]
    assert (len(df), df["ยอดขาย (บาท)"].sum()) == (2, 12.5)


def test_column_names_match_pandas_when_headers_repeat_or_are_blank(tmp_path):
    path = workbook(tmp_path, ["a", "a", None, "b"], [1, 2, 3, 4], [5, 6, 7, 8])
    [sheet] = describe_excel(path, "original")["sheets"]
    assert list(rows_pandas_reads(tmp_path, sheet).columns) == [c["name"] for c in sheet["columns"]]


@pytest.mark.parametrize(
    ("text", "encoding"),
    [
        ("Sales report\n\nbranch,amount\nBangkok,10\n\nน่าน,2.5\nTotal,12.5\n", "utf-8"),
        ("branch;amount\nBangkok;10\nน่าน;2.5\nTotal;12.5\n", "cp874"),
        ('branch,amount\n"Bang\nkok",10\nน่าน,2.5\nTotal,12.5\n', "utf-8-sig"),
        ("branch\tamount\nBangkok\t10\nน่าน\t2.5\nTotal\t12.5\n", "utf-16"),
    ],
    ids=["title and blank rows", "old Thai encoding", "line break in a cell", "utf-16 tabs"],
)
def test_csv(tmp_path, text, encoding):
    [sheet] = describe_csv(write(tmp_path, text.encode(encoding)), "original")["sheets"]
    df = rows_pandas_reads(tmp_path, sheet)
    assert list(df.columns) == ["branch", "amount"] and sheet["row_count"] == len(df) == 2
    assert df["amount"].sum() == 12.5


def test_formula_without_a_saved_result_is_refused(tmp_path):
    path = workbook(tmp_path, ["a", "b"], [1, "=A2*2"])
    with pytest.raises(IngestError, match="B2.*formula"):
        describe_excel(path, "original")


@pytest.mark.parametrize(
    ("column", "op", "values", "ids"),
    [
        ("Decision", "is", ["rejected"], "2 4"),
        ("Decision", "is", ["Approved", "Pending"], "1 3"),
        ("Decision", "is not", ["Approved"], "2 4"),
        ("Decision", "contains", ["ject"], "2 4"),
        ("Note", "is", [""], "1 2 4"),
        ("Note", "is not", [""], "3"),
        ("Days", "is", ["6"], "1 4"),
        ("Days", "more than", [2], "1 3 4"),
        ("Days", "less than", ["1,000"], "1 2 3 4"),
        ("First day", "is", ["2026-01-05"], "1"),
        ("First day", "contains", ["2026-02"], "2 3"),
        ("First day", "at most", ["2026-01"], "1"),
        ("First day", "more than", ["2026-02"], "4"),
        ("Decision", "more than", [2], ""),  # text has no order here
    ],
)
@pytest.mark.parametrize("is_csv", [False, True])
def test_rows_are_filtered_by_what_the_cells_mean(tmp_path, column, op, values, ids, is_csv):
    rows = [
        ["Leave"],
        ["ID", "First day", "Days", "Decision", "Note"],
        ["1", datetime(2026, 1, 5), 6, "Approved", None],
        ["2", datetime(2026, 2, 3), 2, "Rejected", " "],
        ["3", datetime(2026, 2, 28), 4, "approved ", "late"],
        ["4", datetime(2026, 3, 1), 6, "Rejected", None],
        ["Total", None, 18, None, None],
    ]
    if is_csv:
        text = "\n".join(
            ",".join("" if c is None else str(c).replace(" 00:00:00", "") for c in r) for r in rows
        )
        path = write(tmp_path, text.encode())
    else:
        path = workbook(tmp_path, *rows)
    wanted = [RowFilter(column=column, op=op, values=values)]
    found = find_rows(path, is_csv, None if is_csv else "Sheet", 2, wanted, 10)
    assert (" ".join(row[0] for row in found.rows), found.total) == (ids, 4)
    assert found.matching == len(found.rows)
