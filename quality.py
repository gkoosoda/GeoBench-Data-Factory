import re
from copy import deepcopy
from layout import VISUAL
from recognition import block

STATUSES = ["processed", "needs_review", "approved", "rejected"]


def assess(blocks, info):
    issues = []
    if info.get("warning"):
        issues.append(info["warning"])
    if not any(b["text"].strip() for b in blocks):
        issues.append("Текст не найден")
        if not blocks:
            blocks.append(block("", [0, 0, 1, 1]))
    if info["engine"] == "Windows":
        issues.append("Windows OCR не сообщает уверенность")
    seen = set()
    for b in blocks:
        text = b["text"]
        warnings = b["warnings"]
        if b["confidence"] is not None and b["confidence"] < 78:
            warnings.append("Низкая уверенность")
        if re.search(r"[�□■]|[\x00-\x08]|\?{2,}", text):
            warnings.append("Подозрительные символы")
        if re.search(r"\d[OoОоIlЗз]\d|\d[.,]{2,}\d|\d+[.,]\d+[.,]\d+", text):
            warnings.append("Проверьте число")
        for line in text.lower().splitlines():
            if line.strip() in seen and len(line.strip()) > 5:
                warnings.append("Повтор строки")
            seen.add(line.strip())
        if b["type"] in VISUAL:
            warnings.append("Сверьте фрагмент с изображением")
        if b["type"] == "table":
            rows = b["rows"]
            if (
                len(rows) < 2
                or len({len(r) for r in rows}) != 1
                or any("" in r for r in rows)
            ):
                warnings.append("Возможно, таблица неполная")
        if warnings:
            b["status"] = "needs_review"
            issues.extend(warnings)
    if sum(len(b["text"]) for b in blocks) < 40:
        issues.append("Мало текста, возможны пропуски")
    return list(dict.fromkeys(issues))


def edit(page, changes, status, note):
    result = deepcopy(page)
    for b in result["blocks"]:
        if b["id"] in changes:
            b.update(changes[b["id"]])
            if b["type"] == "table":
                b["rows"] = [s.split("\t") for s in b["text"].splitlines()]
            else:
                b.pop("rows", None)
            if b["type"] != "formula":
                b.pop("math", None)
    if status == "approved" and any(
        b["status"] in ("needs_review", "rejected") for b in result["blocks"]
    ):
        raise ValueError("Сначала проверьте отмеченные блоки")
    result.update(status=status, note=note)
    return result


def missing_regions(image, blocks):
    """Locate substantial ink outside detected blocks in a reduced page mask."""
    import cv2
    import numpy as np

    w = 1000
    h = max(1, round(image.height * w / image.width))
    gray = cv2.resize(
        np.asarray(image.convert("L")), (w, h), interpolation=cv2.INTER_AREA
    )
    mask = (gray < 155).astype("uint8")
    for b in blocks:
        x, y, X, Y = np.rint(np.array(b["bbox"]) * [w, h, w, h]).astype(int)
        mask[max(0, y - 4) : Y + 4, max(0, x - 4) : X + 4] = 0
    joined = cv2.dilate(mask, np.ones((7, 18), np.uint8))
    regions = []
    for x, y, a, b, area in cv2.connectedComponentsWithStats(joined)[2][1:]:
        if a > 65 and b > 12 and area > 900 and mask[y : y + b, x : x + a].sum() > 150:
            r = block(
                "",
                [int(x) / w, int(y) / h, int(x + a) / w, int(y + b) / h],
                kind="figure",
            )
            r["warnings"] = ["Возможен пропуск текста или рисунка"]
            regions.append(r)
    return regions[:12]
