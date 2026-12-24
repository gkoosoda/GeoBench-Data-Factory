import hashlib
from pathlib import Path
from uuid import uuid4
import pymupdf as fitz
from PIL import Image
import io


def uid():
    return uuid4().hex


def ingest(root, stream, name):
    ext = Path(name).suffix.lower()
    if ext not in (".pdf", ".jpg", ".jpeg", ".png"):
        raise ValueError("Формат не поддерживается")
    key = uid()
    folder = root / key
    folder.mkdir(parents=True)
    path = folder / ("original" + ext)
    digest = hashlib.sha256()
    stream.seek(0)
    with path.open("xb") as out:
        while data := stream.read(1024**2):
            digest.update(data)
            out.write(data)
    with fitz.open(path) as doc:
        if doc.needs_pass or not len(doc):
            raise ValueError("Документ защищён или пуст")
        metadata = doc.metadata or {}
        pages = []
        for page in doc:
            text = page.get_text().strip()
            large = any(
                fitz.Rect(i["bbox"]).get_area() > 0.22 * page.rect.get_area()
                for i in page.get_image_info()
            )
            pages.append(
                dict(
                    number=page.number + 1,
                    layer=bool(text),
                    requires_ocr=large or len(text) < 12 or "�" in text,
                )
            )
    return (
        dict(
            id=key,
            name=Path(name).name,
            sha256=digest.hexdigest(),
            title=metadata.get("title") or Path(name).stem,
            author=metadata.get("author") or "",
            metadata=metadata,
            count=len(pages),
            file=path.relative_to(root).as_posix(),
        ),
        pages,
    )


def render(page, dpi=180):
    scale = min(dpi / 72, 6000 / max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(
        matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB
    )
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def original(path, n, dpi=180):
    with fitz.open(path) as doc:
        return render(doc[n - 1], dpi)
