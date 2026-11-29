"""Conversational RAG: condense -> plan -> retrieve -> (gate) -> generate with citations -> persist.

Event stream (SSE), in order:
    retrieval  {conversation_id, user_message_id, standalone_query, plan, knowledge_bases, sources: [...]}
    start      {model, provider, attempts}            (only when a model is called)
    delta      {content}                              (0..n)
    done       {message_id, status, citations, ...usage/cost/latency when a model was called}
    error      {code, message, partial, message_id}   (instead of done)

"Insufficient evidence" is decided twice: in code before generation (no source scores above
`min_score`, so no model call is made at all), and by the model following its instructions when
the retrieved sources turn out not to contain the answer.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from ai_engine.llm.errors import ProviderError
from ai_engine.llm.service import ModelService, sse
from ai_engine.llm.types import ChatMessage, ChatRequest
from ai_engine.rag.prompt import (
    INSUFFICIENT_EVIDENCE,
    Source,
    build_messages,
    cited_ids,
    clean_condensed,
    condense_messages,
    fit_sources,
    is_insufficient,
)
from ai_engine.rag.store import ConversationStore
from ai_engine.retrieval.retriever import Params, Retriever, Target, is_evidence, search_many
from ai_engine.retrieval.store import Filters
from ai_engine.routing.budget import fit_history
from ai_engine.routing.planner import Planner, QueryPlan, RoutingMode

HISTORY_FETCH = 40  # most recent messages considered; the token budget decides how many are sent
CHITCHAT_REPLY = (
    "Hi! I answer questions using the documents in this knowledge base. Ask me anything about them."
)


@dataclass
class ChatTurn:
    knowledge_base: dict[str, Any]
    message: str
    model: str
    fallback_models: list[str] = field(default_factory=list)
    conversation_id: UUID | None = None
    k: int = 5
    min_score: float = 0.25
    temperature: float | None = 0.2
    max_tokens: int | None = 1024
    strategy: str | None = None  # None = the knowledge base's default (or the planner's choice)
    filters: Filters = field(default_factory=Filters)
    routing: RoutingMode = "auto"
    extra_knowledge_bases: list[dict[str, Any]] = field(default_factory=list)
    history_budget_tokens: int = 1500
    context_budget_tokens: int = 3000


def parse_sse(chunk: str) -> tuple[str, dict[str, Any]]:
    event, data = "", "{}"
    for line in chunk.strip().splitlines():
        if line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: "):
            data = line[6:]
    return event, json.loads(data)


class RagService:
    def __init__(self, retriever: Retriever, conversations: ConversationStore, models: ModelService) -> None:
        self.retriever = retriever
        self.conversations = conversations
        self.models = models
        self.planner = Planner(models)

    async def _standalone(self, org: UUID, turn: ChatTurn, history: list[dict[str, str]], cid: str) -> str:
        if not history:
            return turn.message
        try:
            result = await self.models.complete(
                org,
                ChatRequest(
                    model=turn.model,
                    fallback_models=turn.fallback_models,
                    temperature=0,
                    max_tokens=200,
                    messages=[
                        ChatMessage(role=m["role"], content=m["content"])
                        for m in condense_messages(history, turn.message)
                    ],
                ),
                cid,
            )
        except ProviderError:
            return turn.message  # retrieval with the raw message is better than failing the turn
        return clean_condensed(str(result["message"]["content"]), turn.message)

    async def _retrieve(
        self, org: UUID, turn: ChatTurn, plan: QueryPlan, cid: str
    ) -> tuple[list[Source], dict[str, Any]]:
        kbs = [turn.knowledge_base, *turn.extra_knowledge_bases]
        targets = []
        for kb in kbs:
            params = Params.for_kb(
                kb,
                strategy=turn.strategy or plan.strategy,
                k=turn.k,
                keyword_weight=None if turn.strategy else plan.keyword_weight,
            )
            if params.strategy == "hybrid_rerank" and not params.rerank_model:
                params.strategy = "hybrid"  # an extra knowledge base without a reranker
            params.filters = turn.filters
            targets.append(Target(kb, params))
        # decomposed questions need room for every part's evidence
        k_final = min(12, turn.k + 2 * len(plan.sub_questions))
        hits, info = await search_many(self.retriever, org, targets, plan.queries, k_final, cid)
        evidence = [h for h in hits if is_evidence(h, turn.min_score)]
        sources = [
            Source(
                id=f"S{i}",
                chunk_id=str(h["id"]),
                document_id=str(h["document_id"]),
                document_version=int(h["document_version"]),
                title=h["title"],
                chunk_index=h["chunk_index"],
                page=h["page_number"],
                headings=list((h["metadata"] or {}).get("headings") or []),
                content=h["content"],
                score=float(h["score"]),
                knowledge_base_id=h.get("knowledge_base_id"),
                knowledge_base_name=h.get("knowledge_base_name") if len(kbs) > 1 else None,
            )
            for i, h in enumerate(evidence, start=1)
        ]
        sources = fit_sources(sources, turn.context_budget_tokens)
        info["knowledge_bases"] = [{"id": str(kb["id"]), "name": kb["name"]} for kb in kbs]
        return sources, info

    async def chat(self, org: UUID, turn: ChatTurn, cid: str) -> AsyncIterator[str]:
        """Run one turn. The caller has verified that the knowledge base (and conversation) exist."""
        conv_id = turn.conversation_id
        if conv_id is None:
            title = " ".join(turn.message.split())[:80] or "New conversation"
            conv_id = await self.conversations.create(org, turn.knowledge_base["id"], title, turn.model)
            history: list[dict[str, str]] = []
        else:
            history = await self.conversations.history(org, conv_id, HISTORY_FETCH)
        history = fit_history(history, turn.history_budget_tokens)
        user_msg = await self.conversations.add_message(org, conv_id, role="user", content=turn.message)

        try:
            query = await self._standalone(org, turn, history, cid)
            plan = await self.planner.plan(
                org, query, turn.routing, turn.model, turn.strategy is not None, cid
            )
            if plan.intent == "chitchat":
                async for chunk in self._chitchat(org, conv_id, user_msg, query, plan):
                    yield chunk
                return
            sources, info = await self._retrieve(org, turn, plan, cid)
        except ProviderError as exc:
            msg_id = await self.conversations.add_message(
                org, conv_id, role="assistant", content="", status="error", error_code=exc.code
            )
            yield sse(
                "retrieval",
                {
                    "conversation_id": str(conv_id),
                    "user_message_id": str(user_msg),
                    "standalone_query": turn.message,
                    "sources": [],
                },
            )
            yield sse(
                "error",
                {"code": exc.code, "message": exc.message, "partial": False, "message_id": str(msg_id)},
            )
            return

        yield sse(
            "retrieval",
            {
                "conversation_id": str(conv_id),
                "user_message_id": str(user_msg),
                "standalone_query": query,
                "plan": plan.public(),
                "sources": [s.public() for s in sources],
                **info,
            },
        )

        if not sources:  # evidence gate: nothing relevant enough, so don't ask a model to improvise
            msg_id = await self.conversations.add_message(
                org,
                conv_id,
                role="assistant",
                content=INSUFFICIENT_EVIDENCE,
                standalone_query=query,
                status="insufficient_evidence",
                model=None,
                plan=plan.public(),
            )
            yield sse("delta", {"content": INSUFFICIENT_EVIDENCE})
            yield sse(
                "done",
                {
                    "message_id": str(msg_id),
                    "status": "insufficient_evidence",
                    "citations": [],
                    "model_called": False,
                },
            )
            return

        messages = build_messages(
            query if history else turn.message, sources, history, 1_000_000, sub_questions=plan.sub_questions
        )
        request = ChatRequest(
            model=turn.model,
            fallback_models=turn.fallback_models,
            stream=True,
            temperature=turn.temperature,
            max_tokens=turn.max_tokens,
            messages=[ChatMessage(role=m["role"], content=m["content"]) for m in messages],
        )
        text: list[str] = []
        model_used: str | None = None
        outcome: dict[str, Any] = {"status": "cancelled", "error_code": "client_disconnected"}
        try:
            async for chunk in self.models.stream(org, request, cid):
                event, data = parse_sse(chunk)
                if event == "start":
                    model_used = data.get("model")
                    yield chunk
                elif event == "delta":
                    text.append(str(data.get("content", "")))
                    yield chunk
                elif event == "done":
                    answer = "".join(text)
                    status = "insufficient_evidence" if is_insufficient(answer) else "complete"
                    valid = {src.id for src in sources}
                    cited = set(cited_ids(answer)) & valid if status == "complete" else set()
                    for s in sources:
                        s.cited = s.id in cited
                    outcome = {"status": status, "error_code": None, "usage": data}
                    msg_id = await self._persist(
                        org, conv_id, answer, query, sources, model_used, outcome, plan
                    )
                    yield sse(
                        "done",
                        {
                            **data,
                            "message_id": str(msg_id),
                            "status": status,
                            "model_called": True,
                            "citations": [s.public() for s in sources if s.cited],
                            "uncited": status == "complete" and not cited,
                        },
                    )
                    outcome["persisted"] = True
                elif event == "error":
                    outcome = {"status": "error", "error_code": data.get("code"), "usage": None}
                    msg_id = await self._persist(
                        org, conv_id, "".join(text), query, sources, model_used, outcome, plan
                    )
                    outcome["persisted"] = True
                    yield sse("error", {**data, "message_id": str(msg_id)})
        finally:
            if not outcome.get("persisted"):  # client went away mid-answer: keep what was generated
                await asyncio.shield(
                    self._persist(org, conv_id, "".join(text), query, sources, model_used, outcome, plan)
                )

    async def _chitchat(
        self, org: UUID, conv_id: UUID, user_msg: UUID, query: str, plan: QueryPlan
    ) -> AsyncIterator[str]:
        """Greetings and thanks get a fixed reply: no retrieval, no model call."""
        msg_id = await self.conversations.add_message(
            org, conv_id, role="assistant", content=CHITCHAT_REPLY, standalone_query=query, plan=plan.public()
        )
        yield sse(
            "retrieval",
            {
                "conversation_id": str(conv_id),
                "user_message_id": str(user_msg),
                "standalone_query": query,
                "plan": plan.public(),
                "sources": [],
            },
        )
        yield sse("delta", {"content": CHITCHAT_REPLY})
        yield sse(
            "done",
            {
                "message_id": str(msg_id),
                "status": "complete",
                "intent": "chitchat",
                "citations": [],
                "model_called": False,
            },
        )

    async def _persist(
        self,
        org: UUID,
        conv_id: UUID,
        answer: str,
        query: str,
        sources: list[Source],
        model: str | None,
        outcome: dict[str, Any],
        plan: QueryPlan | None = None,
    ) -> UUID:
        return await self.conversations.add_message(
            org,
            conv_id,
            role="assistant",
            content=answer,
            standalone_query=query,
            citations=[s.public() for s in sources],
            plan=plan.public() if plan else None,
            status=outcome["status"],
            model=model,
            error_code=outcome.get("error_code"),
            usage=outcome.get("usage"),
        )


async def collect(events: AsyncIterator[str]) -> dict[str, Any]:
    """Run a turn to completion and return a single JSON result (non-streaming API)."""
    result: dict[str, Any] = {"answer": ""}
    async for chunk in events:
        event, data = parse_sse(chunk)
        if event == "retrieval":
            result.update(data)
        elif event == "start":
            result["model"] = data.get("model")
            result["attempts"] = data.get("attempts", [])
        elif event == "delta":
            result["answer"] += str(data.get("content", ""))
        elif event == "done":
            result.update(data)
        elif event == "error":
            result["error"] = data
            result["status"] = "error"
            result["message_id"] = data.get("message_id")
    return result
