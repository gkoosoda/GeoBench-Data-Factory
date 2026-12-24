import json
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from ingestion import ingest, original, uid, fitz
from recognition import recognize
from layout import layout, crop, VISUAL
from quality import assess, missing_regions


def dump(obj):
    return json.dumps(obj, ensure_ascii=False)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Library:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(exist_ok=True, parents=True)
        self.db = sqlite3.connect(self.root / "library.sqlite", timeout=20)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE IF NOT EXISTS pages(doc TEXT,n INTEGER,data TEXT,PRIMARY KEY(doc,n));
        CREATE TABLE IF NOT EXISTS chapters(id TEXT PRIMARY KEY,doc TEXT,title TEXT,start INTEGER,end INTEGER,kind TEXT,auto INTEGER);
        CREATE TABLE IF NOT EXISTS processingHistory(id TEXT PRIMARY KEY,doc TEXT,n INTEGER,date TEXT,event TEXT,data TEXT);
        CREATE TABLE IF NOT EXISTS exportJobs(id TEXT PRIMARY KEY,doc TEXT,date TEXT,path TEXT);
        CREATE VIEW IF NOT EXISTS OCRCorrections AS SELECT * FROM processingHistory WHERE event='edit';
        CREATE VIEW IF NOT EXISTS textBlocks AS SELECT doc,n,b.value AS block FROM pages,json_each(data,'$.blocks') b;
        CREATE VIEW IF NOT EXISTS formulas AS SELECT * FROM textBlocks WHERE json_extract(block,'$.type')='formula';
        CREATE VIEW IF NOT EXISTS tables AS SELECT * FROM textBlocks WHERE json_extract(block,'$.type')='table';
        CREATE VIEW IF NOT EXISTS figures AS SELECT * FROM textBlocks WHERE json_extract(block,'$.type')='figure';
        """)

    def rows(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args)]

    def add(self, stream, name):
        doc, pages = ingest(self.root, stream, name)
        doc.update(topic="", created=now())
        with self.db:
            self.db.execute(
                "INSERT INTO documents VALUES (?,?)", (doc["id"], dump(doc))
            )
            self.db.executemany(
                "INSERT INTO pages VALUES (?,?,?)",
                ((doc["id"], p["number"], dump(p)) for p in pages),
            )
        return doc

    def documents(self):
        return [
            json.loads(r[0])
            for r in self.db.execute("SELECT data FROM documents ORDER BY rowid DESC")
        ]

    def update(self, d):
        with self.db:
            self.db.execute(
                "UPDATE documents SET data=? WHERE id=?", (dump(d), d["id"])
            )

    def page(self, d, n):
        return json.loads(
            self.db.execute(
                "SELECT data FROM pages WHERE doc=? AND n=?", (d["id"], n)
            ).fetchone()[0]
        )

    def chapters(self, d):
        return self.rows(
            "SELECT * FROM chapters WHERE doc=? ORDER BY start,kind", d["id"]
        )

    def chapter(self, d, title, start, end, kind):
        if not title.strip() or not 1 <= start <= end <= d["count"]:
            raise ValueError("Проверьте название и диапазон")
        with self.db:
            self.db.execute(
                "INSERT INTO chapters VALUES (?,?,?,?,?,?,0)",
                (uid(), d["id"], title, start, end, kind),
            )

    def image(self, d, n, dpi=180):
        return original(self.root / d["file"], n, dpi)

    def process(
        self,
        d,
        n,
        mode="Auto",
        engine="Windows",
        lang="ru",
        rotation=0,
        binary=False,
        dpi=300,
    ):
        p = self.page(d, n)
        native = mode == "PDF" or (mode == "Auto" and not p["requires_ocr"])
        with fitz.open(self.root / d["file"]) as pdf:
            page = pdf[n - 1]
            img, blocks, info = recognize(
                page, "PDF" if native else engine, lang, rotation, binary, dpi
            )
            layout(page, img, blocks, native)
        if not native:
            blocks.extend(missing_regions(img, blocks))
        warnings = assess(blocks, info)
        p.update(
            blocks=blocks,
            info=info,
            warnings=warnings,
            note="",
            status="needs_review" if warnings else "processed",
        )
        return self.save(d, p, "recognize", img)

    def save(self, d, p, event="edit", image=None):
        n = p["number"]
        key = d["id"]
        previous = p.get("revision")
        p = dict(p, revision=uid(), date=now())
        for b in p["blocks"]:
            b.update(page=n, document=key)
            if b["type"] in VISUAL and not b.get("image"):
                if image is None:
                    image = self.image(d, n, 300)
                path = Path(key) / (b["id"] + ".png")
                crop(image, b).save(self.root / path)
                b["image"] = path.as_posix()
        if p["status"] == "processed" and any(
            b["status"] in ("needs_review", "rejected") for b in p["blocks"]
        ):
            p["status"] = "needs_review"
        data = dump(p)
        with self.db:
            updated = self.db.execute(
                "UPDATE pages SET data=? WHERE doc=? AND n=? AND json_extract(data,'$.revision') IS ?",
                (data, key, n, previous),
            )
            if not updated.rowcount:
                raise ValueError("Страница уже изменена. Обновите окно.")
            self.db.execute(
                "INSERT INTO processingHistory VALUES (?,?,?,?,?,?)",
                (p["revision"], key, n, p["date"], event, data),
            )
            self.db.execute(
                "DELETE FROM chapters WHERE auto=1 AND doc=? AND start=?", (key, n)
            )
            for b in p["blocks"]:
                if b["type"] in ("chapter", "section") and b["status"] != "rejected":
                    self.db.execute(
                        "INSERT INTO chapters VALUES (?,?,?,?,?,?,1)",
                        (b["id"], key, b["text"], n, d["count"], b["type"]),
                    )
            end = d["count"]
            section_end = end
            for c in reversed(self.chapters(d)):
                if c["auto"]:
                    self.db.execute(
                        "UPDATE chapters SET end=? WHERE id=?",
                        (
                            max(
                                c["start"],
                                end if c["kind"] == "chapter" else section_end,
                            ),
                            c["id"],
                        ),
                    )
                section_end = c["start"] - 1
                if c["kind"] == "chapter":
                    end = section_end
        return p

    def search(self, d, query):
        for n, data in self.db.execute(
            "SELECT n,data FROM pages WHERE doc=? ORDER BY n", (d["id"],)
        ):
            for b in json.loads(data).get("blocks", []):
                if query.casefold() in b["text"].casefold():
                    yield n, b["text"]

    def backup(self):
        dest = self.root.parent / "backups"
        dest.mkdir(exist_ok=True)
        key = uid()
        path = dest / (key + ".zip")
        tmp = dest / (key + ".sqlite")
        db = sqlite3.connect(tmp)
        self.db.backup(db)
        db.close()
        with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as out:
            out.write(tmp, "library.sqlite")
            for f in self.root.rglob("*"):
                if f.is_file() and not f.name.startswith("library.sqlite"):
                    out.write(f, f.relative_to(self.root))
        tmp.unlink()
        return path
