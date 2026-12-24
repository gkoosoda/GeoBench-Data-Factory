import json
from typing import Annotated, Literal
from pydantic import (
    BaseModel,
    ConfigDict,
    StringConstraints,
    Field,
    FiniteFloat,
    model_validator,
)
from library import uid, dump

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Strings = Annotated[list[Text], Field(min_length=1)]


class Record(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)


class Answer(Record):
    value: FiniteFloat
    unit: Text
    quantity: Text


class Source(Record):
    source_document: Text
    source_page: int = Field(gt=0)
    source_quote: Text
    chapter: Text
    topic: Text
    quantity: Text | None = None
    unit: Text | None = None


class Task(Record):
    id: Text
    category: Text
    difficulty: Literal["easy", "medium", "hard"]
    type: Literal["numerical", "conceptual"]
    question: Text
    expected_answer: Answer | Text
    solution_steps: Strings
    assumptions: Strings
    metadata: Source
    source: Text
    tolerance: FiniteFloat | None = Field(default=None, ge=0)
    reference_formula: Text | None = None
    rubric: Strings | None = None

    @model_validator(mode="after")
    def validate_kind(self):
        if self.type == "numerical":
            if (
                not isinstance(self.expected_answer, Answer)
                or self.tolerance is None
                or not self.reference_formula
            ):
                raise ValueError("Нужны численный ответ, формула и погрешность")
            self.metadata.quantity = self.expected_answer.quantity
            self.metadata.unit = self.expected_answer.unit
        elif not isinstance(self.expected_answer, str) or not self.rubric:
            raise ValueError("Нужны текстовый ответ и критерии")
        return self


def validate(lib, d, raw):
    seen = set()
    records = []
    for i, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, parse_constant=lambda x: float(x))
            if not isinstance(row, dict) or not isinstance(
                row.setdefault("metadata", {}), dict
            ):
                raise ValueError("Ожидается объект с metadata")
            for field in Source.model_fields:
                if field in row:
                    if (
                        field in row["metadata"]
                        and row[field] != row["metadata"][field]
                    ):
                        raise ValueError("Конфликт " + field)
                    row["metadata"][field] = row[field]
            task = Task.model_validate(row)
            if task.id in seen:
                raise ValueError("Повтор ID")
            seen.add(task.id)
            m = task.metadata
            if m.source_document != d["id"] or m.source_page > d["count"]:
                raise ValueError("Неверный документ или страница")
            page = lib.page(d, m.source_page)
            text = " ".join(
                b["text"] for b in page.get("blocks", []) if b["status"] != "rejected"
            )
            if page.get("status") == "rejected" or " ".join(
                m.source_quote.split()
            ) not in " ".join(text.split()):
                raise ValueError("Цитата отсутствует или источник отклонён")
            m.source_revision = page["revision"]
            records.append(
                json.dumps(task.model_dump(), ensure_ascii=False, allow_nan=False)
            )
        except (ValueError, OverflowError) as error:
            raise ValueError(f"Строка {i}: {error}") from error
    if not records:
        raise ValueError("Пустой JSONL")
    path = lib.root / "imports" / (uid() + ".jsonl")
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(records) + "\n", encoding="utf8")
    return path
