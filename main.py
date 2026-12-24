import os
from pathlib import Path
import json
import streamlit as st
from library import Library
from review import review
from exporter import package
from geobench import validate

st.set_page_config(page_title="GeoBench · Data Factory", layout="wide")
lib = Library(os.getenv("FACTORY_DATA", str(Path(__file__).parent / "data")))
docs = lib.documents()
st.sidebar.title("GeoBench")
st.sidebar.caption("DATA FACTORY  /  Локальная библиотека")
tab = st.sidebar.radio(
    "Навигация",
    [
        "Dashboard",
        "Documents",
        "OCR Review",
        "Library",
        "Prepare for ChatGPT",
        "GeoBench JSONL",
    ],
    label_visibility="collapsed",
)
st.title(tab)
if "message" in st.session_state:
    st.success(st.session_state.pop("message"))


def done(message):
    st.session_state.message = message
    st.rerun()


def choose():
    if not docs:
        st.info("Добавьте первую книгу в Documents.")
        st.stop()
    topics = sorted({d["topic"] for d in docs if d["topic"]})
    topic = st.sidebar.selectbox(
        "Тема", [""] + topics, format_func=lambda x: x or "Все темы"
    )
    q = st.sidebar.text_input("Название или автор").casefold()
    visible = {
        d["id"]: d
        for d in docs
        if (not topic or topic == d["topic"])
        and q in (d["title"] + " " + d["author"]).casefold()
    }
    if not visible:
        st.info("Нет совпадений")
        st.stop()
    prior = st.session_state.get("last_document")
    index = list(visible).index(prior) if prior in visible else 0
    key = st.selectbox(
        "Документ",
        list(visible),
        index=index,
        format_func=lambda k: visible[k]["title"] + " · " + k[:7],
        key="selected",
    )
    st.session_state.last_document = key
    return visible[key]


def dashboard():
    def count(table, where=""):
        return lib.db.execute("SELECT count(*) FROM " + table + " " + where).fetchone()[
            0
        ]

    metrics = {
        "Книги": len(docs),
        "Страницы": count("pages"),
        "Обработано": count(
            "pages", "WHERE json_extract(data,'$.revision') IS NOT NULL"
        ),
        "На проверку": count(
            "pages", "WHERE json_extract(data,'$.status')='needs_review'"
        ),
        "Формулы": count("formulas"),
        "Таблицы": count("tables"),
        "Экспорты": count("exportJobs"),
    }
    for i, (label, num) in enumerate(metrics.items()):
        if i in (0, 4):
            cols = st.columns(4)
        cols[i % 4].metric(label, num)
    st.subheader("Библиотека")
    if docs:
        st.dataframe(
            [
                {
                    "Книга": d["title"],
                    "Автор": d["author"],
                    "Тема": d["topic"],
                    "Страниц": d["count"],
                }
                for d in docs
            ],
            hide_index=True,
        )
    else:
        st.info("Начните с Documents → Загрузить.")
    if st.button("Создать резервную копию"):
        st.code(str(lib.backup()))


def selection(d):
    chapters = lib.chapters(d)
    chosen = st.multiselect(
        "Главы и разделы",
        range(len(chapters)),
        format_func=lambda i: f"{chapters[i]['title']} · {chapters[i]['start']}–{chapters[i]['end']}"
        + (" · авто" if chapters[i]["auto"] else ""),
    )
    pages = set()
    for i in chosen:
        pages.update(range(chapters[i]["start"], chapters[i]["end"] + 1))
    return pages


def numbers(raw, d):
    pages = set()
    if raw.strip():
        for part in raw.split(","):
            ends = list(map(int, part.strip().split("-")))
            if len(ends) > 2 or not 1 <= ends[0] <= ends[-1] <= d["count"]:
                raise ValueError("Проверьте диапазон страниц")
            pages.update(range(ends[0], ends[-1] + 1))
    return pages


def documents():
    file = st.file_uploader("PDF, JPG или PNG", type=["pdf", "jpg", "jpeg", "png"])
    if st.button("Загрузить", disabled=file is None, type="primary"):
        doc = lib.add(file, file.name)
        st.session_state.last_document = doc["id"]
        st.session_state.pop("selected", None)
        done("Сохранён оригинал · " + doc["title"])
    d = choose()
    with st.expander("Карточка документа"):
        with st.form(d["id"]):
            for k, label in [
                ("title", "Название"),
                ("author", "Автор"),
                ("topic", "Тема"),
            ]:
                d[k] = st.text_input(label, d[k])
            if st.form_submit_button("Сохранить карточку"):
                lib.update(d)
                done("Карточка обновлена")
        st.json(d)
    rows = lib.rows(
        """SELECT n AS 'Стр.', json_extract(data,'$.layer') AS 'Текст',
        json_extract(data,'$.requires_ocr') AS 'Нужен OCR',json_extract(data,'$.status') AS 'Статус'
        FROM pages WHERE doc=? ORDER BY n""",
        d["id"],
    )
    st.dataframe(rows, hide_index=True, height=200)
    st.subheader("Обработка")
    raw = st.text_input("Страницы · например 1-5, 8. Пусто — вся книга")
    a, b, c = st.columns(3)
    mode = a.selectbox("Источник", ["Auto", "OCR", "PDF"])
    engine = b.selectbox("Движок", ["Windows", "Tesseract"])
    lang = c.selectbox(
        "Язык", ["ru", "en-US"] if engine == "Windows" else ["rus+eng", "rus", "eng"]
    )
    with st.expander("Параметры скана"):
        rotation = st.selectbox(
            "Поворот по часовой стрелке",
            (["auto"] if engine == "Tesseract" else []) + [0, 90, 180, 270],
        )
        dpi = st.select_slider("DPI", [150, 200, 250, 300, 350, 400], value=300)
        binary = st.checkbox("Бинаризация")
    repeat = st.checkbox(
        "Повторно обработать готовые страницы · прежние версии останутся в истории"
    )
    if st.button("Запустить обработку", type="primary"):
        group = sorted(numbers(raw, d) or range(1, d["count"] + 1))
        bar = st.progress(0)
        count = 0
        for i, n in enumerate(group):
            bar.progress(i / len(group), text=f"Страница {n}")
            if repeat or "revision" not in lib.page(d, n):
                lib.process(d, n, mode, engine, lang, rotation, binary, dpi)
                count += 1
        done(f"Обработано страниц: {count}")


def browse(d):
    if tab == "Library":
        with st.expander("Создать главу или раздел"):
            title = st.text_input("Название")
            kind = st.radio("Уровень", ["chapter", "section"], horizontal=True)
            start = st.number_input("Начало", 1, d["count"])
            end = st.number_input("Конец", 1, d["count"], d["count"])
            if st.button("Добавить"):
                lib.chapter(d, title, start, end, kind)
                done("Раздел сохранён")
        group = selection(d)
        q = st.text_input("Искать в тексте книги")
        if q:
            matches = [
                {"Стр.": n, "Фрагмент": text}
                for n, text in lib.search(d, q)
                if not group or n in group
            ]
            st.dataframe(matches, hide_index=True)
            group = {m["Стр."] for m in matches}
            if not group:
                return
    else:
        only = st.checkbox("Только требующие проверки")
        group = (
            {
                r["n"]
                for r in lib.rows(
                    "SELECT n FROM pages WHERE doc=? AND json_extract(data,'$.status')='needs_review'",
                    d["id"],
                )
            }
            if only
            else set()
        )
        if only and not group:
            st.info("Нет страниц на проверку")
            return
    n = st.selectbox("Страница", sorted(group) or range(1, d["count"] + 1))
    p = lib.page(d, n)
    image = lib.image(d, n)
    if tab == "Library" or "revision" not in p:
        a, b = st.columns(2)
        a.image(image)
        for item in p.get("blocks", []):
            b.text(item["text"])
            if item.get("image"):
                b.image(str(lib.root / item["image"]))
        if "revision" not in p:
            b.info("Сначала запустите обработку в Documents.")
        return
    with st.expander("История и параметры"):
        st.json(p["info"])
        for r in lib.rows(
            "SELECT * FROM processingHistory WHERE doc=? AND n=? ORDER BY rowid DESC",
            d["id"],
            n,
        ):
            old = json.loads(r["data"])
            st.caption(r["date"] + " · " + r["event"])
            st.text("\n".join(b["text"] for b in old["blocks"]))
            if r["id"] != p["revision"] and st.button("Восстановить", key=r["id"]):
                old["revision"] = p["revision"]
                lib.save(d, old, "restore")
                done("Версия восстановлена")

    def save(changed):
        lib.save(d, changed)
        done("Версия сохранена")

    review(p, image, save)


def prepare(d):
    group = selection(d)
    group.update(numbers(st.text_input("Дополнительные страницы · 2, 5-8"), d))
    st.caption(
        f"Выбрано страниц: {len(group)}"
        if group
        else "Без выбора экспортируется вся книга"
    )
    formats = st.multiselect(
        "Форматы",
        ["md", "json", "txt", "pdf", "zip"],
        default=["md", "json", "txt", "pdf", "zip"],
    )
    a, b = st.columns(2)
    limit = a.number_input("МиБ на часть", 1, 500, 25)
    cap = b.number_input("Страниц на часть", 1, 200, 20)
    images = st.checkbox("Изображения всех страниц")
    if st.button("Подготовить пакет", type="primary"):
        with st.spinner("Создаю файлы"):
            package(
                lib, d, group or range(1, d["count"] + 1), formats, limit, cap, images
            )
        st.success("Экспорт завершён")
    jobs = lib.rows("SELECT * FROM exportJobs WHERE doc=? ORDER BY rowid DESC", d["id"])
    if jobs:
        job = jobs[
            st.selectbox(
                "Экспорты", range(len(jobs)), format_func=lambda i: jobs[i]["date"]
            )
        ]
        root = lib.root / "exports" / job["id"]
        st.code(str(root))
        files = [f for f in root.rglob("*") if f.is_file()]
        st.dataframe(
            [
                {
                    "Файл": str(f.relative_to(root)),
                    "КиБ": round(f.stat().st_size / 1024, 1),
                }
                for f in files
            ],
            hide_index=True,
        )
        if files:
            f = st.selectbox(
                "Файл", files, format_func=lambda f: str(f.relative_to(root))
            )
            st.download_button("Скачать", f.read_bytes(), f.name)


try:
    if tab == "Dashboard":
        dashboard()
    elif tab == "Documents":
        documents()
    elif tab in ("Library", "OCR Review"):
        browse(choose())
    elif tab == "Prepare for ChatGPT":
        prepare(choose())
    else:
        d = choose()
        st.caption("Загрузите проверенные задачи по инструкции из CHATGPT_PROMPT.md")
        file = st.file_uploader("Задачи", type="jsonl")
        if file and st.button("Проверить и сохранить"):
            path = validate(lib, d, file.getvalue())
            st.code(str(path))
            st.download_button("Скачать JSONL", path.read_bytes(), path.name)
except Exception as exc:
    st.error(str(exc))
finally:
    lib.db.close()
