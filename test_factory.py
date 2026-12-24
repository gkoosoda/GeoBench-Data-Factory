import io
import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont
from ingestion import ingest, original


def sample():
    img = Image.new("RGB", (1200, 500), "white")
    ImageDraw.Draw(img).text(
        (50, 100),
        "Reservoir pressure 125 MPa",
        font=ImageFont.truetype("arial.ttf", 64),
        fill="black",
    )
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf


def book():
    with fitz.open() as d:
        p = d.new_page()
        p.insert_text((50, 60), "Chapter 1. Reservoir physics", fontsize=18)
        p.insert_text((50, 140), "Pressure measurement in a well.")
        p.insert_text((50, 220), "P = F / A")
        p = d.new_page(width=600, height=250)
        p.insert_image(p.rect, stream=sample().getvalue())
        return io.BytesIO(d.tobytes())


def test_import(tmp_path):
    buf = book()
    doc, pages = ingest(tmp_path, buf, "book.pdf")
    assert (tmp_path / doc["file"]).read_bytes() == buf.getvalue()
    assert [p["requires_ocr"] for p in pages] == [False, True]
    img, _ = ingest(tmp_path, sample(), "scan.png")
    assert original(tmp_path / img["file"], 1).width > 500


import os
import json
import zipfile
import pytest
from library import Library
from exporter import package
from quality import edit, assess
from recognition import block
from geobench import validate


@pytest.fixture
def library(tmp_path):
    lib = Library(tmp_path / "data")
    d = lib.add(book(), "Reservoir.pdf")
    lib.process(d, 1)
    yield lib, d
    lib.db.close()


def test_structure(library):
    lib, d = library
    p = lib.page(d, 1)
    assert p["info"]["engine"] == "PDF"
    b = p["blocks"][-1]
    assert b["type"] == "formula" and b["status"] == "needs_review"
    assert (lib.root / b["image"]).is_file()
    assert all(0 <= v <= 1 for v in b["bbox"])
    assert lib.chapters(d)[0]["end"] == 2
    lib.chapter(d, "manual", 1, 1, "section")
    assert len(lib.chapters(d)) == 2


def test_history(library):
    lib, d = library
    p = lib.page(d, 1)
    b = p["blocks"][1]
    q = edit(p, {b["id"]: dict(text="Corrected text")}, "needs_review", "note")
    lib.save(d, q)
    assert list(lib.search(d, "corrected")) == [(1, "Corrected text")]
    lib.process(d, 1)
    history = lib.rows("SELECT data FROM processingHistory ORDER BY rowid")
    assert (
        len(history) == 3
        and "Corrected" in history[1]["data"]
        and "Pressure" in history[0]["data"]
    )
    assert "library.sqlite" in zipfile.ZipFile(lib.backup()).namelist()


def test_package(library):
    lib, d = library
    root = package(lib, d, [1])
    with zipfile.ZipFile(root / "part-001.zip") as z:
        assert "Pressure" in z.read("source.md").decode()
        assert "source_page" in z.read("CHATGPT_PROMPT.md").decode()
        assert "Pressure" in fitz.open(stream=z.read("source.pdf"))[0].get_text()
        p = json.loads(z.read("source.json"))["pages"][0]
        assert d["id"] in p["source"] and p["blocks"][0]["page"] == 1
        assert p["image"] in z.namelist() and p["blocks"][-1]["image"] in z.namelist()
        assert json.loads(z.read("manifest.json"))["warnings"]


def test_quality():
    b = block("12O3 1234\n12O3 1234", [0, 0, 1, 1], 22)
    assert len(assess([b], {"engine": "Tesseract"})) >= 3


def test_table(library):
    lib, _ = library
    with fitz.open() as pdf:
        p = pdf.new_page()
        for x in (50, 150, 250):
            p.draw_line((x, 50), (x, 150))
        for y in (50, 100, 150):
            p.draw_line((50, y), (250, y))
        p.insert_text((70, 80), "Permeability")
        p.insert_image((50, 300, 350, 425), stream=sample().getvalue())
        d = lib.add(io.BytesIO(pdf.tobytes()), "table.pdf")
    blocks = lib.process(d, 1, "PDF")["blocks"]
    assert (
        next(b for b in blocks if b["type"] == "table")["rows"][0][0] == "Permeability"
    )
    assert any(b["type"] == "figure" for b in blocks)


def test_jsonl(library):
    lib, d = library
    data = dict(
        id="test",
        category="physics",
        difficulty="easy",
        type="numerical",
        question="test",
        expected_answer=dict(value=1, unit="Pa", quantity="pressure"),
        reference_formula="P=F/A",
        tolerance=0,
        solution_steps=["test"],
        assumptions=["test"],
        source="test",
        metadata=dict(
            source_document=d["id"],
            source_page=1,
            source_quote="Pressure",
            chapter="1",
            topic="physics",
        ),
    )
    raw = json.dumps(data).encode()
    path = validate(lib, d, raw)
    assert json.loads(path.read_text(encoding="utf8"))["metadata"]["unit"] == "Pa"
    for bad in (
        raw + b"\n" + raw,
        raw.replace(b"Pressure", b"missing"),
        raw.replace(b"numerical", b"unknown"),
    ):
        with pytest.raises(ValueError):
            validate(lib, d, bad)


@pytest.mark.skipif(
    os.getenv("WINDOWS_OCR_TEST") != "1", reason="requires Windows English OCR"
)
def test_scan_and_split(library):
    lib, d = library
    p = lib.process(d, 2, lang="en-US")
    assert "125" in p["blocks"][0]["text"]
    root = package(lib, d, [1, 2], limit=0.03, all_images=True)
    assert len(list(root.glob("*.zip"))) == 2


def test_interface(library, monkeypatch):
    from streamlit.testing.v1 import AppTest

    lib, d = library
    monkeypatch.setenv("FACTORY_DATA", str(lib.root))
    app = AppTest.from_file("main.py", default_timeout=60).run()
    assert not app.exception and not app.error
    for tab in [
        "Documents",
        "OCR Review",
        "Library",
        "Prepare for ChatGPT",
        "GeoBench JSONL",
    ]:
        app.sidebar.radio[0].set_value(tab).run()
        assert not app.exception and not app.error, (tab, app.error)
        if tab == "OCR Review":
            app.text_area[1].set_value("Edited")
            next(b for b in app.button if "Сохранить версию" in b.label).click().run()
            assert list(lib.search(d, "Edited"))

        if tab == "Prepare for ChatGPT":
            next(t for t in app.text_input if "Дополнительные" in t.label).set_value(
                "1"
            )
            next(b for b in app.button if "Подготовить пакет" in b.label).click().run()
            assert not app.error and not app.exception, [e.value for e in app.error]
            assert lib.rows("SELECT * FROM exportJobs")


@pytest.mark.skipif(
    os.getenv("WINDOWS_OCR_TEST") != "1", reason="requires Windows Russian OCR"
)
def test_russian_scan(library):
    lib, _ = library
    img = Image.new("RGB", (1200, 500), "white")
    ImageDraw.Draw(img).text(
        (50, 100),
        "Пористость породы 18 %",
        font=ImageFont.truetype("arial.ttf", 65),
        fill="black",
    )
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    d = lib.add(buf, "скан.jpeg")
    p = lib.process(d, 1, lang="ru")
    assert "пористость" in p["blocks"][0]["text"].lower()


def test_missing_region():
    from quality import missing_regions

    assert missing_regions(Image.open(io.BytesIO(sample().getvalue())), [])
