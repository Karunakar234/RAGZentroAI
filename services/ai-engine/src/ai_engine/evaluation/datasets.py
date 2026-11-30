"""Evaluation cases: validation, CSV/JSON import and cases from conversations (v0.17)."""

import csv
import io
import itertools
import json
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from ai_engine.evaluation.metrics import Labels

MAX_CASES = 500
MAX_IMPORT_BYTES = 1024 * 1024
LIST_SEPARATOR = "|"  # CSV cells holding several sources or evidence phrases


class Case(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    expected_answer: str | None = Field(default=None, max_length=4000)
    expected_sources: list[str] = Field(default_factory=list, max_length=20)
    evidence: list[str] = Field(default_factory=list, max_length=20)
    should_refuse: bool | None = None  # True: the knowledge base cannot answer, the system should decline
    tags: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("expected_sources", "evidence", "tags")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        out = [s.strip() for s in v if s and s.strip()]
        if any(len(s) > 300 for s in out):
            raise ValueError("each entry is at most 300 characters")
        return out

    @field_validator("question")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("the question is empty")
        return v

    def labels(self) -> Labels:
        return Labels(tuple(self.expected_sources), tuple(self.evidence))


class DatasetError(ValueError):
    """A client-safe description of what is wrong with an import."""


def _bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    v = str(value).strip().lower()
    if v in {"true", "yes", "1", "y"}:
        return True
    if v in {"false", "no", "0", "n"}:
        return False
    raise DatasetError(f"should_refuse must be true or false, not {str(value)[:20]!r}")


def _list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x) for x in value]
    return [s for s in str(value).split(LIST_SEPARATOR) if s.strip()]


def validate_cases(rows: list[Any]) -> list[Case]:
    if not rows:
        raise DatasetError("the dataset has no questions")
    if len(rows) > MAX_CASES:
        raise DatasetError(f"at most {MAX_CASES} questions per dataset")
    cases = []
    for i, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise DatasetError(f"row {i} is not an object")
        try:
            cases.append(
                Case(
                    question=str(row.get("question") or ""),
                    expected_answer=(str(row["expected_answer"]) if row.get("expected_answer") else None),
                    expected_sources=_list(row.get("expected_sources")),
                    evidence=_list(row.get("evidence")),
                    should_refuse=_bool(row.get("should_refuse")),
                    tags=_list(row.get("tags")),
                )
            )
        except ValidationError as exc:
            first = exc.errors()[0]
            field = ".".join(str(x) for x in first.get("loc", ())) or "row"
            raise DatasetError(f"row {i}, {field}: {first.get('msg', 'invalid')}") from None
    return cases


def parse_import(fmt: str, text: str) -> list[Case]:
    """Parse a CSV (header row; lists separated by '|') or JSON (array of objects, or {"cases": [...]})."""
    if len(text.encode()) > MAX_IMPORT_BYTES:
        raise DatasetError("the import is larger than 1 MB")
    if fmt == "json":
        try:
            data = json.loads(text)
        except ValueError:
            raise DatasetError("the JSON could not be parsed") from None
        if isinstance(data, dict):
            data = data.get("cases")
        if not isinstance(data, list):
            raise DatasetError('expected a JSON array of questions or {"cases": [...]}')
        return validate_cases(data)
    if fmt == "csv":
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or "question" not in [f.strip() for f in reader.fieldnames]:
            raise DatasetError("the CSV needs a header row with a 'question' column")
        rows = [{(k or "").strip(): v for k, v in r.items()} for r in reader]
        return validate_cases(rows)
    raise DatasetError("format must be csv or json")


def cases_from_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each user question followed by a complete assistant answer becomes a case: the answer is the expected
    answer and the titles it cited are the expected sources (to be reviewed by a person)."""
    out: list[dict[str, Any]] = []
    for prev, msg in itertools.pairwise(messages):
        if prev.get("role") != "user" or msg.get("role") != "assistant":
            continue
        question = str(prev.get("content") or "").strip()
        if not question:
            continue
        status = msg.get("status")
        if status not in ("complete", "insufficient_evidence"):
            continue
        cited = [c for c in (msg.get("citations") or []) if isinstance(c, dict) and c.get("cited", True)]
        titles = sorted({str(c["title"]) for c in cited if c.get("title")})
        out.append(
            {
                "question": question[:2000],
                "expected_answer": None if status != "complete" else str(msg.get("content") or "")[:4000],
                "expected_sources": titles[:20],
                "should_refuse": status == "insufficient_evidence",
            }
        )
    return out
