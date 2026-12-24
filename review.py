import streamlit as st
from layout import TYPES, VISUAL, crop
from quality import STATUSES, edit
from recognition import block


def review(page, image, save):
    left, right = st.columns(2)
    left.image(image, caption=f"Оригинал · стр. {page['number']}")
    with right:
        st.caption(" · ".join(page["warnings"]) or "Нет автоматических замечаний")
        with st.form(page["revision"]):
            changes = {}
            for i, b in enumerate(page["blocks"]):
                key = b["id"]
                st.caption(
                    f"{i+1} · {b['type']} · {b['confidence'] if b['confidence'] is not None else '—'}  "
                    + " / ".join(b["warnings"])
                )
                if b["type"] in VISUAL:
                    st.image(crop(image, b))
                a, c = st.columns(2)
                kind = a.selectbox("Тип", TYPES, TYPES.index(b["type"]), key="k" + key)
                state = c.selectbox(
                    "Проверка", STATUSES, STATUSES.index(b["status"]), key="s" + key
                )
                text = st.text_area(
                    "Текст · для таблиц используйте табуляцию",
                    b["text"],
                    key="t" + key,
                    height=85,
                )
                changes[key] = dict(text=text, type=kind, status=state)
                if b["type"] == "formula":
                    changes[key]["math"] = st.text_input(
                        "LaTeX после сверки", b.get("math", ""), key="m" + key
                    )
            status = st.selectbox(
                "Статус страницы", STATUSES, STATUSES.index(page["status"])
            )
            note = st.text_input("Замечания", page.get("note", ""))
            if st.form_submit_button("Сохранить версию", type="primary"):
                save(edit(page, changes, status, note))
        with st.expander("Добавить пропущенную область"):
            x, X = st.slider("Слева и справа, %", 0, 100, (10, 90))
            y, Y = st.slider("Сверху и снизу, %", 0, 100, (30, 60))
            b = block(
                "",
                [x / 100, y / 100, X / 100, Y / 100],
                kind=st.selectbox("Тип области", TYPES),
            )
            st.image(crop(image, b))
            if st.button("Добавить область") and x < X and y < Y:
                b["status"] = "needs_review"
                page["blocks"].append(b)
                page["status"] = "needs_review"
                save(page)
