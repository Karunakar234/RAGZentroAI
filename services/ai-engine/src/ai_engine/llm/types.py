"""Provider-neutral request/response types for the model gateway."""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Role = Literal["system", "user", "assistant"]

MAX_MESSAGES = 200
MAX_TOTAL_CHARS = 400_000
MAX_FALLBACKS = 3


MAX_IMAGES = 4
MAX_IMAGE_B64 = 8_000_000  # ~6 MB of image data per image


class ChatMessage(BaseModel):
    role: Role
    content: str = Field(max_length=200_000)
    # v0.10: base64-encoded images for vision models (sent only to the provider; never logged or stored)
    images: list[str] | None = Field(default=None, max_length=MAX_IMAGES)

    @field_validator("images")
    @classmethod
    def _bounded(cls, v: list[str] | None) -> list[str] | None:
        for image in v or []:
            if not image or len(image) > MAX_IMAGE_B64 or not image.isascii():
                raise ValueError("images must be base64 strings of at most ~6 MB")
        return v

    def text_only(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


class ChatRequest(BaseModel):
    """`model` is "<provider>/<model-name>", e.g. "ollama/qwen3:8b" or "groq/llama-3.3-70b-versatile"."""

    model: str = Field(min_length=3, max_length=200)
    messages: list[ChatMessage] = Field(min_length=1, max_length=MAX_MESSAGES)
    stream: bool = False
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=32_768)
    fallback_models: list[str] = Field(default_factory=list, max_length=MAX_FALLBACKS)

    @field_validator("model")
    @classmethod
    def _qualified(cls, v: str) -> str:
        split_model_id(v)
        return v

    @field_validator("fallback_models")
    @classmethod
    def _qualified_fallbacks(cls, v: list[str]) -> list[str]:
        for m in v:
            split_model_id(m)
        return v

    @model_validator(mode="after")
    def _size_limit(self) -> "ChatRequest":
        if sum(len(m.content) for m in self.messages) > MAX_TOTAL_CHARS:
            raise ValueError(f"total message content exceeds {MAX_TOTAL_CHARS} characters")
        return self


class EmbeddingRequest(BaseModel):
    model: str = Field(min_length=3, max_length=200)
    input: list[str] = Field(min_length=1, max_length=256)

    @field_validator("model")
    @classmethod
    def _qualified(cls, v: str) -> str:
        split_model_id(v)
        return v

    @field_validator("input")
    @classmethod
    def _bounded(cls, v: list[str]) -> list[str]:
        if any(len(t) > 32_000 for t in v):
            raise ValueError("each input must be at most 32000 characters")
        return v


def split_model_id(model_id: str) -> tuple[str, str]:
    """ "groq/meta-llama/x" -> ("groq", "meta-llama/x"). Only the first slash separates the provider."""
    provider, sep, name = model_id.partition("/")
    if not sep or not provider or not name:
        raise ValueError("model must look like '<provider>/<model>', e.g. 'ollama/qwen3:8b'")
    return provider, name


class Capabilities(BaseModel):
    chat: bool = True
    streaming: bool = True
    embeddings: bool = False
    tools: bool | None = None  # None = provider does not say
    vision: bool | None = None
    thinking: bool | None = None


class ModelInfo(BaseModel):
    id: str  # "<provider>/<name>"
    provider: str
    name: str
    capabilities: Capabilities
    context_length: int | None = None
    local: bool = False


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    estimated: bool  # True when the provider did not report token counts

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class ProviderChatResult:
    content: str
    usage: Usage | None
    finish_reason: str | None


@dataclass(frozen=True)
class StreamDelta:
    content: str


@dataclass(frozen=True)
class StreamEnd:
    usage: Usage | None
    finish_reason: str | None


StreamItem = StreamDelta | StreamEnd


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    usage: Usage | None


@dataclass
class ModelListing:
    models: list[ModelInfo] = field(default_factory=list)
