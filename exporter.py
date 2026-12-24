import json
from pathlib import Path
from library import fitz, uid, now
from layout import VISUAL
import shutil
import zipfile
import io


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf8")


def pdf_page(pdf, lib, d, p):
    image = lib.image(d, p["number"], 140)
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=85)
    page = pdf.new_page(width=image.width / 2, height=image.height / 2)
    page.insert_image(page.rect, stream=buf.getvalue())
    font = fitz.Font(fontfile="C:/Windows/Fonts/arial.ttf")
    page.insert_font(fontname="ArialLocal", fontbuffer=font.buffer)
    for b in p["blocks"]:
        if b["status"] == "rejected":
            continue
        x, y, X, Y = [
            v * (page.rect.width if i % 2 == 0 else page.rect.height)
            for i, v in enumerate(b["bbox"])
        ]
        lines = b["text"].expandtabs().splitlines()
        for i, s in enumerate(lines):
            height = max(1, (Y - y) / len(lines))
            size = min(
                height * 0.75, max(1, X - x) / max(1, font.text_length(s, fontsize=1))
            )
            page.insert_text(
                (x, y + height * (i + 0.8)),
                s,
                fontname="ArialLocal",
                fontsize=size,
                render_mode=3,
            )


def materials(lib, d, numbers, out, formats, all_images):
    out.mkdir(exist_ok=True, parents=True)
    chapters = [
        c for c in lib.chapters(d) if any(c["start"] <= n <= c["end"] for n in numbers)
    ]
    book = {k: v for k, v in d.items() if k != "file"}
    data = dict(
        document=book,
        chapters=chapters,
        pages=[],
        coordinates="0..1, left top right bottom, original page",
    )
    lines = [f"# {d['title']}", f"Автор: {d['author']}", f"Документ ID: {d['id']}"]
    warnings = []
    with fitz.open() as pdf:
        last = None
        for n in numbers:
            p = lib.page(d, n)
            if "revision" not in p:
                raise ValueError(f"Стр. {n} ещё не обработана")
            active = [c["title"] for c in chapters if c["start"] <= n <= c["end"]]
            if active != last:
                lines.extend("## " + title for title in active)
                last = active
            p.update(chapters=active, source=f"geobench://{d['id']}/page/{n}")
            lines.append(f"### Страница {n} · {p['status']}")
            if p["status"] != "approved" or any(
                b["status"] in ("needs_review", "rejected") for b in p["blocks"]
            ):
                msg = f"Стр. {n} · {p['status']} " + " / ".join(
                    filter(None, p["warnings"] + [p["note"]])
                )
                warnings.append(msg)
                lines.append("> " + msg)
            if all_images or any(b["type"] in VISUAL for b in p["blocks"]):
                rel = f"pages/{n:05}.png"
                (out / "pages").mkdir(exist_ok=True)
                lib.image(d, n).save(out / rel)
                p["image"] = rel
                lines.append(f"[Оригинал страницы {n}]({rel})")
            for seq, b in enumerate(p["blocks"], 1):
                kind = b["type"]
                if kind in VISUAL:
                    folder = {
                        "formula": "formulas",
                        "table": "tables",
                        "figure": "figures",
                    }[kind]
                    (out / folder).mkdir(exist_ok=True)
                    rel = f"{folder}/p{n}_{seq}.png"
                    shutil.copyfile(lib.root / b["image"], out / rel)
                    b["image"] = rel
                    label = {
                        "formula": "Формула",
                        "table": "Таблица",
                        "figure": "Рисунок",
                    }[kind]
                    lines.extend(
                        [
                            f"#### {label} {b['id']} · стр. {n} · {b['status']}",
                            f"![{label}]({rel})",
                        ]
                    )
                else:
                    b.pop("image", None)
                if b["status"] == "rejected":
                    lines.append("[Отклонено при проверке]")
                    continue
                if kind in ("formula", "table"):
                    lines.append("~~~\n" + b["text"] + "\n~~~")
                elif b["text"] and b["text"] not in active:
                    lines.append(b["text"])
                if b.get("math"):
                    lines.append("$$\n" + b["math"] + "\n$$")
            data["pages"].append(p)
            if "pdf" in formats:
                pdf_page(pdf, lib, d, p)
        if "pdf" in formats:
            pdf.subset_fonts()
            pdf.save(out / "source.pdf", garbage=4, deflate=True)
    if "json" in formats:
        write_json(out / "source.json", data)
    for ext in ("md", "txt"):
        if ext in formats:
            (out / ("source." + ext)).write_text(
                "\n\n".join(s.lstrip("# ") if ext == "txt" else s for s in lines),
                encoding="utf8",
            )
    return chapters, warnings


def package(
    lib,
    d,
    numbers,
    formats=("md", "json", "txt", "pdf", "zip"),
    limit=25,
    cap=30,
    all_images=False,
    root=None,
):
    numbers = sorted(set(numbers))
    if (
        not numbers
        or not set(formats) & {"md", "json", "txt", "pdf"}
        or cap < 1
        or limit <= 0
    ):
        raise ValueError("Выберите страницы, текстовый формат и положительные лимиты")
    key = uid()[:16]
    base = Path(root) if root else lib.root / "exports" / key
    base.mkdir(parents=True, exist_ok=False)
    prompt = (
        Path(__file__).with_name("prompt.md").read_text(encoding="utf8").format(**d)
    )
    starts = {c["start"] for c in lib.chapters(d) if c["kind"] == "chapter"}
    parts = []

    def build(group):
        folder = base / f"part-{len(parts)+1:03}"
        chapters, warnings = materials(lib, d, group, folder, formats, all_images)
        (folder / "CHATGPT_PROMPT.md").write_text(prompt, encoding="utf8")
        files = sorted(
            f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file()
        )
        size = sum((folder / f).stat().st_size for f in files)
        if len(group) == 1 and size > limit * 2**20 - 8192:
            warnings.append(
                "Одна страница может превышать лимит. Проверьте размер файлов."
            )
        write_json(
            folder / "manifest.json",
            dict(
                title=d["title"],
                document=d["id"],
                pages=group,
                count=len(group),
                chapters=chapters,
                files=files + ["manifest.json"],
                images=[f for f in files if f.endswith(".png")],
                texts=[f for f in files if not f.endswith(".png")],
                warnings=warnings,
            ),
        )
        size += (folder / "manifest.json").stat().st_size
        if size > limit * 2**20 and len(group) > 1:
            shutil.rmtree(folder)
            mid = len(group) // 2
            build(group[:mid])
            build(group[mid:])
            return
        if "zip" in formats:
            shutil.make_archive(str(folder), "zip", folder)
        parts.append(folder)

    group = []
    for n in numbers:
        if group and (len(group) >= cap or n in starts):
            build(group)
            group = []
        group.append(n)
    if group:
        build(group)
    with lib.db:
        lib.db.execute(
            "INSERT INTO exportJobs VALUES (?,?,?,?)", (key, d["id"], now(), str(base))
        )
    return base
