"""Request models shared by the search and chat APIs."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from ai_engine.llm.types import split_model_id
from ai_engine.retrieval.store import SEARCH_CONFIGS, Filters

StrategyName = Literal["vector", "keyword", "hybrid", "hybrid_rerank", "graph"]
SearchConfig = Literal[
    "simple", "english", "spanish", "french", "german", "italian", "portuguese", "dutch", "russian"
]
assert set(SearchConfig.__args__) == set(SEARCH_CONFIGS)  # type: ignore[attr-defined]


class FiltersIn(BaseModel):
    document_ids: list[UUID] = Field(default_factory=list, max_length=100)
    mime_types: list[str] = Field(default_factory=list, max_length=10)
    created_after: datetime | None = None
    created_before: datetime | None = None
    heading: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("mime_types")
    @classmethod
    def _mimes(cls, v: list[str]) -> list[str]:
        for m in v:
            if len(m) > 100 or "/" not in m:
                raise ValueError("mime types look like 'application/pdf'")
        return v

    def to_filters(self) -> Filters:
        return Filters(
            self.document_ids, self.mime_types, self.created_after, self.created_before, self.heading
        )


class RetrievalSettingsIn(BaseModel):
    """Per-knowledge-base retrieval defaults (all optional on update)."""

    text_search_config: SearchConfig | None = None
    retrieval_strategy: StrategyName | None = None
    vector_weight: float | None = Field(default=None, ge=0, le=10)
    keyword_weight: float | None = Field(default=None, ge=0, le=10)
    rerank_model: str | None = Field(default=None, min_length=3, max_length=200)
    rerank_method: Literal["llm", "api"] | None = None
    # v0.9: chat model that extracts entities and relations while indexing (None: no knowledge graph)
    graph_model: str | None = Field(default=None, min_length=3, max_length=200)
    # v0.10: OCR for scanned pages and images ("auto"), and an optional vision model that describes images
    ocr: Literal["off", "auto"] | None = None
    vision_model: str | None = Field(default=None, min_length=3, max_length=200)

    @field_validator("rerank_model", "graph_model", "vision_model")
    @classmethod
    def _qualified(cls, v: str | None) -> str | None:
        if v is not None:
            split_model_id(v)
        return v

    @model_validator(mode="after")
    def _consistent(self) -> "RetrievalSettingsIn":
        if self.vector_weight == 0 and self.keyword_weight == 0:
            raise ValueError("vector_weight and keyword_weight cannot both be 0")
        return self
