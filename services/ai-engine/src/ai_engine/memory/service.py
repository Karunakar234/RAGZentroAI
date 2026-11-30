"""Remember and recall, per organization and user.

- remember(): after a chat turn, a model reads ONLY the user's message and proposes facts; they are
  validated in code (extract.py), de-duplicated, and a newer fact replaces an older similar one in the same
  category (the old one is kept as history). Every 6 user messages, the user's messages of the conversation
  are summarized. Nothing is written while the user has paused memory.
- episode(): a finished agent run is recorded as the question, its status and the titles it cited (never the
  answer text, which comes from documents).
- recall(): the most relevant active memories (embedding similarity with the same model, else word overlap,
  plus a small recency bonus) within a character budget; memories unused for the retention period expire.
"""

import logging
import math
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from ai_engine.llm.errors import ProviderError
from ai_engine.llm.service import ModelService
from ai_engine.llm.types import ChatMessage, ChatRequest, EmbeddingRequest
from ai_engine.memory.extract import (
    EXTRACT_PROMPT,
    looks_secret,
    mentions_self,
    normalize,
    parse_candidates,
    predicate,
    similar,
)
from ai_engine.memory.store import MemoryStore

log = logging.getLogger(__name__)
SUMMARY_EVERY = 6
SUMMARY_PROMPT = """Summarize what the user asked about and told you in these messages, in at most two short
sentences starting with "User". Only use the user's own words; do not add facts. Reply with the summary only."""
CONFLICT_SIMILARITY = 0.8
CONFLICT_OVERLAP = 0.5


@dataclass
class Recalled:
    id: UUID
    kind: str
    category: str
    content: str
    score: float

    def public(self, ref: str) -> dict[str, Any]:
        return {
            "ref": ref,
            "id": str(self.id),
            "kind": self.kind,
            "category": self.category,
            "content": self.content,
        }


def _vec(text: str | None) -> list[float] | None:
    if not text:
        return None
    try:
        return [float(x) for x in text.strip("[]").split(",")]
    except ValueError:
        return None


def _cos(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else 0.0


class MemoryService:
    def __init__(
        self,
        store: MemoryStore,
        models: ModelService,
        *,
        retention_days: int,
        recall_k: int,
        recall_chars: int,
    ) -> None:
        self.store, self.models = store, models
        self.retention_days, self.recall_k, self.recall_chars = retention_days, recall_k, recall_chars

    async def _embed(self, org: UUID, model: str | None, text: str, cid: str) -> list[float] | None:
        if not model:
            return None
        try:
            emb = await self.models.embed(org, EmbeddingRequest(model=model, input=[text]), cid)
            vector: list[float] = emb["data"][0]["embedding"]
            return vector
        except (ProviderError, KeyError, IndexError):
            return None

    # ------------------------------------------------------------------ writing
    async def remember(
        self,
        org: UUID,
        user: str,
        message: str,
        *,
        chat_model: str,
        embed_model: str | None,
        message_id: UUID | None,
        conversation_id: UUID | None,
        cid: str,
    ) -> list[UUID]:
        if (await self.store.settings(org, user))["paused"]:
            return []
        added: list[UUID] = []
        if not mentions_self(message):  # no model call for questions that say nothing about the user
            candidates = []
        else:
            candidates = await self._extract(org, message, chat_model, cid)
        existing = await self.store.active(org, user) if candidates else []
        for c in candidates:
            vec = await self._embed(org, embed_model, c.text, cid)
            replaces = None
            for m in existing:
                if m["kind"] != "fact" or m["category"] != c.category:
                    continue
                other = _vec(m["embedding"]) if m["embedding_model"] == embed_model else None
                score = _cos(vec, other) if vec and other else similar(c.text, m["content"])
                limit = CONFLICT_SIMILARITY if vec and other else CONFLICT_OVERLAP
                same_slot = predicate(c.text) is not None and predicate(c.text) == predicate(m["content"])
                if (score >= limit or same_slot) and normalize(c.text) != m["normalized"]:
                    replaces = m["id"]
                    break
            new = await self.store.add(
                org,
                user,
                kind="fact",
                category=c.category,
                content=c.text,
                normalized=normalize(c.text),
                embedding=vec,
                embedding_model=embed_model,
                source_kind="message",
                source_id=message_id,
                replaces=replaces,
            )
            if new:
                added.append(new)
        if conversation_id is not None:
            await self._summarize(org, user, conversation_id, chat_model, embed_model, cid)
        return added

    async def _extract(self, org: UUID, message: str, chat_model: str, cid: str) -> list[Any]:
        try:
            reply = await self.models.complete(
                org,
                ChatRequest(
                    model=chat_model,
                    temperature=0.0,
                    max_tokens=300,
                    messages=[
                        ChatMessage(role="system", content=EXTRACT_PROMPT),
                        ChatMessage(role="user", content=message[:4000]),
                    ],
                ),
                cid,
            )
        except ProviderError:
            return []
        return parse_candidates(str(reply["message"]["content"]), message)

    async def _summarize(
        self, org: UUID, user: str, conversation_id: UUID, chat_model: str, embed_model: str | None, cid: str
    ) -> None:
        count = await self.store.count_user_messages(org, conversation_id)
        if count == 0 or count % SUMMARY_EVERY:
            return
        messages = await self.store.user_messages(org, conversation_id, SUMMARY_EVERY * 2)
        try:
            reply = await self.models.complete(
                org,
                ChatRequest(
                    model=chat_model,
                    temperature=0.0,
                    max_tokens=200,
                    messages=[
                        ChatMessage(role="system", content=SUMMARY_PROMPT),
                        ChatMessage(role="user", content="\n".join(f"- {m[:500]}" for m in messages)),
                    ],
                ),
                cid,
            )
        except ProviderError:
            return
        text = " ".join(str(reply["message"]["content"]).split())[:600]
        if len(text) < 10 or looks_secret(text):
            return
        previous = await self.store.summary_of(org, user, conversation_id)
        await self.store.add(
            org,
            user,
            kind="summary",
            category="other",
            content=text,
            normalized=normalize(text),
            embedding=await self._embed(org, embed_model, text, cid),
            embedding_model=embed_model,
            source_kind="conversation",
            source_id=conversation_id,
            replaces=previous["id"] if previous else None,
        )

    async def edit(
        self, org: UUID, user: str, memory_id: UUID, content: str, embed_model: str | None, cid: str
    ) -> UUID | None:
        old = await self.store.get(org, user, memory_id)
        if old is None or old["status"] != "active":
            return None
        if looks_secret(content):
            raise ValueError("This looks like a secret or an identifier; it is not stored.")
        return await self.store.add(
            org,
            user,
            kind=old["kind"],
            category=old["category"],
            content=content,
            normalized=normalize(content),
            embedding=await self._embed(org, embed_model, content, cid),
            embedding_model=embed_model,
            source_kind="user_edit",
            source_id=None,
            replaces=memory_id,
        )

    async def episode(
        self, org: UUID, user: str, run_id: UUID, question: str, status: str, cited_titles: list[str]
    ) -> None:
        if (await self.store.settings(org, user))["paused"] or looks_secret(question):
            return
        titles = ", ".join(dict.fromkeys(t[:80] for t in cited_titles if t))[:300]
        text = f"Research task: {' '.join(question.split())[:300]} ({status}" + (
            f"; sources: {titles})" if titles else ")"
        )
        await self.store.add(
            org,
            user,
            kind="episode",
            category="other",
            content=text[:1000],
            normalized=normalize(text) + f" {run_id}",
            embedding=None,
            embedding_model=None,
            source_kind="agent_run",
            source_id=run_id,
        )

    # ------------------------------------------------------------------ reading
    async def recall(
        self, org: UUID, user: str, query: str, embed_model: str | None, cid: str
    ) -> list[Recalled]:
        if not (await self.store.settings(org, user))["recall"]:
            return []
        await self.store.expire(org, user, self.retention_days)
        memories = await self.store.active(org, user)
        if not memories:
            return []
        qvec = (
            await self._embed(org, embed_model, query, cid)
            if any(m["embedding_model"] == embed_model and m["embedding"] for m in memories)
            else None
        )
        scored: list[Recalled] = []
        for rank, m in enumerate(memories):  # newest first
            other = _vec(m["embedding"]) if m["embedding_model"] == embed_model else None
            relevance = _cos(qvec, other) if qvec and other else similar(query, m["content"])
            # preferences and profile facts apply broadly; a little recency breaks ties
            prior = 0.15 if m["category"] in ("preference", "profile", "constraint") else 0.0
            scored.append(
                Recalled(
                    m["id"], m["kind"], m["category"], m["content"], relevance + prior + 0.05 / (1 + rank)
                )
            )
        scored.sort(key=lambda r: r.score, reverse=True)
        out: list[Recalled] = []
        used = 0
        for r in scored:
            if r.score < 0.15 or len(out) == self.recall_k or used + len(r.content) > self.recall_chars:
                continue
            out.append(r)
            used += len(r.content)
        await self.store.mark_used(org, user, [r.id for r in out])
        return out
