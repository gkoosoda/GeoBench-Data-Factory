import json
import os
import platform
import subprocess
import tempfile
from pathlib import Path
from collections import defaultdict
import cv2
import numpy as np
import pymupdf as fitz
from PIL import Image
from ingestion import uid, render


def block(text, box, confidence=None, kind="paragraph"):
    return dict(
        id=uid(),
        text=text,
        bbox=list(box),
        confidence=confidence,
        type=kind,
        status="processed",
        warnings=[],
    )


def normalize(rect, page):
    r = fitz.Rect(rect) * page.rotation_matrix
    return [
        v / (page.rect.width if i % 2 == 0 else page.rect.height)
        for i, v in enumerate(r)
    ]


def preprocess(image, rotation, binary):
    gray = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    # Estimate the residual angle from mostly horizontal or vertical strokes.
    small = cv2.resize(gray, (1000, max(1, int(h * 1000 / w))))
    lines = cv2.HoughLinesP(
        cv2.Canny(small, 60, 160), 1, np.pi / 720, 60, minLineLength=60, maxLineGap=14
    )
    angles = []
    for x, y, X, Y in ([] if lines is None else lines[:, 0]):
        a = (np.degrees(np.arctan2(Y - y, X - x)) + 45) % 90 - 45
        if abs(a) < 9:
            angles.append(a)
    angle = float(np.median(angles)) if angles else 0
    W, H = (h, w) if rotation % 180 else (w, h)
    factor = min(3950 / max(W, H), max(1, 1800 / W))
    W, H = int(W * factor), int(H * factor)
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle - rotation, factor)
    matrix[:, 2] += [(W - w) / 2, (H - h) / 2]
    gray = cv2.warpAffine(gray, matrix, (W, H), flags=cv2.INTER_CUBIC, borderValue=255)
    gray = cv2.createCLAHE(2, (8, 8)).apply(cv2.medianBlur(gray, 3))
    if binary:
        gray = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 51, 13
        )
    inverse = cv2.invertAffineTransform(matrix)

    def back(box):
        x, y, X, Y = box
        points = (
            np.array([[x, y, 1], [X, y, 1], [x, Y, 1], [X, Y, 1]]) @ inverse.T / [w, h]
        )
        return np.clip([*points.min(0), *points.max(0)], 0, 1).tolist()

    return Image.fromarray(gray), back


def union(boxes):
    a = np.array(boxes).reshape(-1, 4)
    return [*a.min(0)[:2], *a.max(0)[2:]]


def windows(image, lang):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "page.png"
        image.convert("RGB").save(path)
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(Path(__file__).with_name("windows.ps1")),
                str(path),
                lang,
            ],
            capture_output=True,
            timeout=100,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf8", "replace")[:700])
        for line in result.stdout.decode("utf-8-sig").splitlines():
            row = json.loads(line)
            yield row["text"], union(row["boxes"]), None


def tess():
    import pytesseract as t

    exe = Path(
        os.getenv("TESSERACT_EXE", r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    )
    if exe.is_file():
        t.pytesseract.tesseract_cmd = str(exe)
    return t


def tesseract(image, lang):
    t = tess()
    d = t.image_to_data(image, lang=lang, output_type=t.Output.DICT, timeout=180)
    groups = defaultdict(list)
    for i, s in enumerate(d["text"]):
        if s.strip():
            groups[tuple(d[k][i] for k in ("block_num", "par_num", "line_num"))].append(
                i
            )
    for indices in groups.values():
        boxes = []
        for i in indices:
            x, y = d["left"][i], d["top"][i]
            boxes.append([x, y, x + d["width"][i], y + d["height"][i]])
        yield " ".join(d["text"][i] for i in indices), union(boxes), float(
            np.mean([float(d["conf"][i]) for i in indices])
        )


ENGINES = {"Windows": windows, "Tesseract": tesseract}


def recognize(page, engine, lang, rotation=0, binary=False, dpi=300):
    image = render(page, dpi)
    info = dict(
        engine=engine,
        language=lang,
        dpi=dpi,
        rotation=rotation,
        binary=binary,
        pymupdf=fitz.VersionBind,
        opencv=cv2.__version__,
    )
    if engine == "PDF":
        blocks = [
            block(b[4].strip().replace("\xa0", " "), normalize(b[:4], page))
            for b in page.get_text("blocks", sort=True)
            if b[6] == 0 and b[4].strip()
        ]
        return image, blocks, info
    if engine == "Tesseract":
        info["version"] = str(tess().get_tesseract_version())
        if rotation == "auto":
            try:
                rotation = tess().image_to_osd(
                    image, output_type=tess().Output.DICT, timeout=60
                )["rotate"]
            except tess().TesseractError:
                rotation = 0
                info["warning"] = "Ориентация не определена"
    else:
        info["version"] = platform.version()
    info["rotation"] = rotation
    prepared, back = preprocess(image, rotation, binary)
    blocks = [
        block(s, back(box), conf) for s, box, conf in ENGINES[engine](prepared, lang)
    ]
    return image, blocks, info
