"""Generate a small synthetic Russian sample without importing user data."""

import io
import tempfile
from pathlib import Path
import pymupdf as fitz
from library import Library
from exporter import package


def example(dest):
    with tempfile.TemporaryDirectory() as tmp, fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_font(fontname="Local", fontfile="C:/Windows/Fonts/arial.ttf")

        def line(x, y, s, size=13):
            page.insert_text(
                (x, y), s, fontname="Local", fontsize=size, color=(0.05, 0.21, 0.28)
            )

        line(48, 70, "Глава 1. Открытая пористость", 23)
        line(48, 125, "Образец песчаника имеет объём 100 см³.")
        line(48, 150, "Объём сообщающихся пор составляет 18 см³.")
        line(48, 210, "φ = Vпор / Vобр = 0,18", 19)
        line(48, 290, "Таблица 1. Объёмы образца и открытых пор")
        for x in (48, 310, 540):
            page.draw_line((x, 310), (x, 430))
        for y in (310, 350, 390, 430):
            page.draw_line((48, y), (540, y))
        for i, (a, b) in enumerate(
            [("Параметр", "Объём, см³"), ("Образец", "100"), ("Открытые поры", "18")]
        ):
            line(60, 335 + i * 40, a)
            line(325, 335 + i * 40, b)
        pdf.set_metadata(
            {"title": "Пористость песчаника", "author": "GeoBench · учебный пример"}
        )
        lib = Library(Path(tmp) / "data")
        try:
            d = lib.add(io.BytesIO(pdf.tobytes()), "sample.pdf")
            lib.process(d, 1)
            package(lib, d, [1], root=dest)
        finally:
            lib.db.close()


if __name__ == "__main__":
    example(Path("example"))
