import re
import cv2
import numpy as np
from recognition import block, normalize, fitz

TYPES = ["paragraph", "chapter", "section", "formula", "table", "figure", "caption"]
VISUAL = {"formula", "table", "figure"}


def classify(text):
    if re.match(r"^(глава|chapter|часть|part)\b", text, re.I):
        return "chapter"
    if re.match(r"^(рис\.|рисунок|fig\.|figure|табл\.|таблица|table)\s*\d", text, re.I):
        return "caption"
    if re.match(r"^(?:§|раздел|section|\d+\.\d+\.?\s)", text, re.I) and len(text) < 180:
        return "section"
    if re.search(r"[=≈≠∑∫√±≤≥∂∇∞∏^]|[α-ωΑ-Ω]\s*[-+*/]|[A-Za-z]\s*/\s*[A-Za-z]", text):
        return "formula"
    if text.count("|") >= 2 or "\t" in text:
        return "table"
    return "paragraph"


def crop(image, b):
    x, y, X, Y = b["bbox"]
    w, h = image.size
    return image.crop(
        (
            max(0, int(x * w) - 8),
            max(0, int(y * h) - 8),
            min(w, int(X * w) + 9),
            min(h, int(Y * h) + 9),
        )
    )


def layout(page, image, blocks, native):
    for b in blocks:
        b["type"] = classify(b["text"])
    if native and page.parent.is_pdf:
        for table in page.find_tables().tables:
            rows = [[cell or "" for cell in row] for row in table.extract()]
            rect = normalize(table.bbox, page)
            blocks[:] = [
                b
                for b in blocks
                if not fitz.Rect(rect).contains(
                    fitz.Point(
                        (b["bbox"][0] + b["bbox"][2]) / 2,
                        (b["bbox"][1] + b["bbox"][3]) / 2,
                    )
                )
            ]
            blocks.append(
                block("\n".join("\t".join(r) for r in rows), rect, kind="table")
            )
    for im in page.get_image_info():
        rect = normalize(im["bbox"], page)
        if 0.003 < fitz.Rect(rect).get_area() < 0.8:
            blocks.append(block("", rect, kind="figure"))
    if not native:
        gray = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2GRAY)
        h, w = gray.shape
        mask = cv2.threshold(gray, 165, 255, cv2.THRESH_BINARY_INV)[1]

        def lines(x, y):
            return cv2.morphologyEx(
                mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (x, y))
            )

        horizontal, vertical = lines(max(30, w // 20), 1), lines(1, max(30, h // 24))
        for c in cv2.findContours(
            horizontal | vertical, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )[0]:
            x, y, a, b = cv2.boundingRect(c)
            if 0.015 < a * b / (w * h) < 0.85:
                joints = (horizontal & vertical)[y : y + b, x : x + a]
                kind = "table" if cv2.connectedComponents(joints)[0] > 6 else "figure"
                blocks.append(
                    block("", [x / w, y / h, (x + a) / w, (y + b) / h], kind=kind)
                )
    blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    for b in blocks:
        if b["type"] in VISUAL:
            candidates = [c for c in blocks if c["type"] == "caption"]
            if candidates:

                def gap(c):
                    return min(
                        abs(b["bbox"][1] - c["bbox"][3]),
                        abs(c["bbox"][1] - b["bbox"][3]),
                    )

                c = min(candidates, key=gap)
                if gap(c) < 0.18:
                    b["caption_id"] = c["id"]
        if b["type"] == "table":
            b["rows"] = [s.split("\t") for s in b["text"].splitlines()]
    return blocks
