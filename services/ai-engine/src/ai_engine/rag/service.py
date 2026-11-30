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
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from ai_engine.corrective.grading import Grader
from ai_engine.corrective.verify import verify
from ai_engine.corrective.web import SearxngSearch, WebSearchError
from ai_engine.data.query import ask as ask_data
from ai_engine.data.store import DataStore
from ai_engine.graph.store import GraphStore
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


log = logging.getLogger(__name__)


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
    corrective: str = "auto"  # "off" | "auto"
    max_retries: int = 1
    verify: str = "lexical"  # "off" | "lexical" | "model"
    web_fallback: bool = False
    data: str = "auto"  # "off" | "auto": also query the knowledge base's tables (v0.11)
    memory: str = "auto"  # "off" | "auto": recall and remember (v0.13)
    user: str = "default"  # the authenticated principal (from the gateway), whose memories these are


def source_link(uri: Any) -> str | None:
    """A document's original web address, when it has one (connector items)."""
    return uri if isinstance(uri, str) and uri.startswith(("https://", "http://")) else None


def parse_sse(chunk: str) -> tuple[str, dict[str, Any]]:
    event, data = "", "{}"
    for line in chunk.strip().splitlines():
        if line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: "):
            data = line[6:]
    return event, json.loads(data)


class RagService:
    def __init__(
        self,
        retriever: Retriever,
        conversations: ConversationStore,
        models: ModelService,
        web: SearxngSearch | None = None,
        graph: GraphStore | None = None,
        data: DataStore | None = None,
        memory: Any = None,
    ) -> None:
        self.data = data
        self.memory = memory  # MemoryService (v0.13)
        self.retriever = retriever
        self.conversations = conversations
        self.models = models
        self.planner = Planner(models)
        self.web = web
        self.graph = graph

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

    def _targets(self, turn: ChatTurn, plan: QueryPlan) -> list[Target]:
        targets = []
        for kb in [turn.knowledge_base, *turn.extra_knowledge_bases]:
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
        return targets

    async def _search(
        self, org: UUID, turn: ChatTurn, plan: QueryPlan, queries: list[str], cid: str
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        k_final = min(12, turn.k + 2 * len(plan.sub_questions))  # room for every part's evidence
        hits, info = await search_many(self.retriever, org, self._targets(turn, plan), queries, k_final, cid)
        return [h for h in hits if is_evidence(h, turn.min_score)], info

    async def _gather(
        self, org: UUID, turn: ChatTurn, plan: QueryPlan, cid: str
    ) -> tuple[list[Source], dict[str, Any]]:
        """Retrieve, then (corrective mode) grade, retry and fall back. Every step is recorded."""
        started = time.perf_counter()
        if plan.intent == "global" and self.graph is not None:
            topics = await self._topic_sources(org, turn)
            if topics:
                info: dict[str, Any] = {
                    "strategy": "topics",
                    "timings_ms": {"total": int((time.perf_counter() - started) * 1000)},
                    "rerank_error": None,
                    "searches": 0,
                    "knowledge_bases": [
                        {"id": str(kb["id"]), "name": kb["name"]}
                        for kb in [turn.knowledge_base, *turn.extra_knowledge_bases]
                    ],
                    "corrective": {
                        "mode": "off",
                        "attempts": [],
                        "dropped": [],
                        "uncovered": [],
                        "web": None,
                        "model_calls": 0,
                        "ms": 0,
                    },
                }
                return topics, info
            plan.reason += "; no topic summaries yet (build them in the Graph Explorer), so a normal search"
        hits, info = await self._search(org, turn, plan, plan.queries, cid)
        trace: dict[str, Any] = {
            "mode": turn.corrective,
            "attempts": [],
            "dropped": [],
            "uncovered": [],
            "web": None,
            "model_calls": 0,
        }
        grader = Grader(self.models)
        if turn.corrective == "auto":
            grades = await grader.grade(org, plan.queries[0], hits, turn.model, cid)
            kept = []
            for h, g in zip(hits, grades, strict=True):
                h["grade"] = f"{g.verdict} ({g.by}: {g.reason})"
                if g.verdict == "irrelevant":
                    trace["dropped"].append(
                        {"title": h["title"], "chunk_index": h["chunk_index"], "reason": g.reason}
                    )
                else:
                    kept.append(h)
            hits = kept
            for attempt in range(turn.max_retries):
                missing = self._uncovered(plan, hits, turn.min_score)
                if hits and not missing:
                    break
                targets = missing or [plan.queries[0]]
                rewrites = [
                    r for r in [await grader.rewrite(org, q, turn.model, cid) for q in targets[:2]] if r
                ]
                if not rewrites:
                    trace["attempts"].append(
                        {
                            "attempt": attempt + 1,
                            "queries": [],
                            "found": 0,
                            "note": "could not rewrite the query",
                        }
                    )
                    break
                more, _ = await self._search(org, turn, plan, rewrites, cid)
                seen = {str(h["id"]) for h in hits}
                more = [h for h in more if str(h["id"]) not in seen]
                more_grades = await grader.grade(
                    org, plan.queries[0], more, turn.model, cid, found_by_rewrite=True
                )
                added = 0
                for h, g in zip(more, more_grades, strict=True):
                    h["grade"] = f"{g.verdict} ({g.by}: {g.reason}; found by retry)"
                    if g.verdict != "irrelevant":
                        # a retry for sub-question i credits that sub-question
                        credited = [plan.queries.index(t) for t in targets[:2] if t in plan.queries]
                        h["matched_queries"] = credited
                        h["per_query"] = {qi: {"vector_score": 1.0} for qi in credited}  # model-confirmed
                        hits.append(h)
                        added += 1
                trace["attempts"].append({"attempt": attempt + 1, "queries": rewrites, "found": added})
            trace["uncovered"] = self._uncovered(plan, hits, turn.min_score)
        trace["model_calls"] = grader.model_calls

        kbs = [turn.knowledge_base, *turn.extra_knowledge_bases]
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
                grade=h.get("grade"),
                graph_facts=list(h.get("graph_facts") or []),
                modality=str((h["metadata"] or {}).get("kind") or "text"),
                asset_id=(h["metadata"] or {}).get("asset_id"),
                described_by=(h["metadata"] or {}).get("described_by"),
                url=source_link(h.get("source_uri")),  # v0.12: synced pages and files link to their source
            )
            for i, h in enumerate(hits, start=1)
        ]
        sources = fit_sources(sources, turn.context_budget_tokens)
        data_sources, info["data"] = await self._data_sources(org, turn, plan, cid)
        if not sources and not data_sources and turn.web_fallback and self.web is not None:
            sources = await self._web_sources(plan.queries[0], trace)
        sources = data_sources + sources  # an exact query result first, then passages
        trace["ms"] = int((time.perf_counter() - started) * 1000)
        info["knowledge_bases"] = [{"id": str(kb["id"]), "name": kb["name"]} for kb in kbs]
        info["corrective"] = trace
        return sources, info

    async def _data_sources(
        self, org: UUID, turn: ChatTurn, plan: QueryPlan, cid: str
    ) -> tuple[list[Source], dict[str, Any] | None]:
        """v0.11: when the knowledge bases have tables, ask the model for one SQL query and run it in the
        sandbox. The result is an untrusted source like any other, shown with its SQL."""
        if turn.data != "auto" or self.data is None:
            return [], None
        kb_ids = [kb["id"] for kb in [turn.knowledge_base, *turn.extra_knowledge_bases]]
        if not await self.data.has_tables(org, kb_ids):
            return [], None
        answer = await ask_data(self.data, self.models, org, kb_ids, plan.queries[0], turn.model, cid)
        if not answer.used or answer.result is None or not answer.result.rows:
            return [], answer.public()
        source = Source(
            id="D1",
            chunk_id="",
            document_id="",
            document_version=0,
            title="Query result: " + ", ".join(answer.result.tables or answer.tables),
            chunk_index=0,
            page=None,
            headings=[],
            content=f"Rows returned for the question: {plan.queries[0]}\n{answer.rendered()}",
            score=1.0,
            kind="data",
            grade="rows returned by a SQL query over your tables",
            sql=answer.sql,
        )
        return [source], answer.public()

    async def _topic_sources(self, org: UUID, turn: ChatTurn) -> list[Source]:
        """Community summaries of the knowledge base(s), each citing the passages it was written from."""
        assert self.graph is not None
        sources: list[Source] = []
        for kb in [turn.knowledge_base, *turn.extra_knowledge_bases]:
            for c in await self.graph.communities(org, kb["id"]):
                texts = await self.graph.chunk_texts(org, list(c["chunk_ids"]))
                evidence = [
                    {
                        "chunk_id": str(t["id"]),
                        "document_id": str(t["document_id"]),
                        "title": t["title"],
                        "chunk_index": t["chunk_index"],
                        "page": t["page_number"],
                    }
                    for cid in c["chunk_ids"]
                    if (t := texts.get(cid))
                ]
                sources.append(
                    Source(
                        id=f"S{len(sources) + 1}",
                        chunk_id="",
                        document_id="",
                        document_version=0,
                        title=f"Topic: {c['title']}",
                        chunk_index=0,
                        page=None,
                        headings=[],
                        content=c["summary"],
                        score=1.0,
                        knowledge_base_id=str(kb["id"]),
                        kind="topic",
                        knowledge_base_name=kb["name"] if turn.extra_knowledge_bases else None,
                        grade=f"topic summary written from {len(evidence)} passage(s)",
                        evidence=evidence,
                    )
                )
        return fit_sources(sources, turn.context_budget_tokens)

    @staticmethod
    def _uncovered(plan: QueryPlan, hits: list[dict[str, Any]], min_score: float) -> list[str]:
        """Sub-questions without a kept passage that is evidence for that sub-question's own query."""
        uncovered = []
        for i, sub in enumerate(plan.sub_questions, start=1):
            if not any(is_evidence((h.get("per_query") or {}).get(i, {}), min_score) for h in hits):
                uncovered.append(sub)
        return uncovered

    async def _web_sources(self, query: str, trace: dict[str, Any]) -> list[Source]:
        assert self.web is not None
        try:
            results = await self.web.search(query)
        except WebSearchError:
            trace["web"] = {"used": False, "error": "web search unavailable"}
            return []
        trace["web"] = {"used": bool(results), "results": len(results)}
        return [
            Source(
                id=f"W{i}",
                chunk_id="",
                document_id="",
                document_version=0,
                title=r.title,
                chunk_index=0,
                page=None,
                headings=[],
                content=r.snippet,
                score=0.0,
                kind="web",
                url=r.url,
                grade="web result (not from your documents)",
            )
            for i, r in enumerate(results, start=1)
        ]

    async def chat(self, org: UUID, turn: ChatTurn, cid: str) -> AsyncIterator[str]:
        """Run one turn, then (memory on) remember what the user said about themselves in it."""
        state: dict[str, Any] = {}
        async for chunk in self._chat(org, turn, cid, state):
            yield chunk
        if self.memory is not None and turn.memory == "auto" and "user_msg" in state:
            try:
                await self.memory.remember(
                    org,
                    turn.user,
                    turn.message,
                    chat_model=turn.model,
                    embed_model=turn.knowledge_base.get("embedding_model"),
                    message_id=state["user_msg"],
                    conversation_id=state["conv"],
                    cid=cid,
                )
            except Exception:  # memory is best effort; the answer has been delivered
                log.exception("memory write failed")

    async def _recall(self, org: UUID, turn: ChatTurn, query: str, cid: str) -> list[Any]:
        if self.memory is None or turn.memory != "auto":
            return []
        try:
            recalled: list[Any] = await self.memory.recall(
                org, turn.user, query, turn.knowledge_base.get("embedding_model"), cid
            )
            return recalled
        except Exception:
            log.exception("memory recall failed")
            return []

    async def _chat(self, org: UUID, turn: ChatTurn, cid: str, state: dict[str, Any]) -> AsyncIterator[str]:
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
        state.update(conv=conv_id, user_msg=user_msg)

        try:
            query = await self._standalone(org, turn, history, cid)
            plan = await self.planner.plan(
                org, query, turn.routing, turn.model, turn.strategy is not None, cid
            )
            if plan.intent == "chitchat":
                async for chunk in self._chitchat(org, conv_id, user_msg, query, plan):
                    yield chunk
                return
            sources, info = await self._gather(org, turn, plan, cid)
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

        record = plan.public() | {"corrective": info.get("corrective")}  # what is stored with the answer
        if not sources:  # evidence gate: nothing relevant enough, so don't ask a model to improvise
            msg_id = await self.conversations.add_message(
                org,
                conv_id,
                role="assistant",
                content=INSUFFICIENT_EVIDENCE,
                standalone_query=query,
                status="insufficient_evidence",
                model=None,
                plan=record,
            )
            yield sse("delta", {"content": INSUFFICIENT_EVIDENCE})
            yield sse(
                "done",
                {
                    "message_id": str(msg_id),
                    "status": "insufficient_evidence",
                    "citations": [],
                    "model_called": False,
                    "memories_used": [],
                },
            )
            return

        uncovered = (info.get("corrective") or {}).get("uncovered") or []
        memories = await self._recall(org, turn, query, cid)
        messages = build_messages(
            query if history else turn.message,
            sources,
            history,
            1_000_000,
            sub_questions=plan.sub_questions,
            uncovered=uncovered,
            memories=memories,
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
                    verification = None
                    if status == "complete" and turn.verify != "off":
                        checked = await verify(
                            self.models,
                            org,
                            answer,
                            {s.id: s.content for s in sources},
                            turn.verify,
                            turn.model,
                            cid,
                        )
                        verification = checked.public()
                        record["verification"] = verification
                    outcome = {"status": status, "error_code": None, "usage": data}
                    msg_id = await self._persist(
                        org, conv_id, answer, query, sources, model_used, outcome, record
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
                            "verification": verification,
                            "used_web": any(s.kind == "web" for s in sources),
                            "memories_used": [m.public(f"M{i}") for i, m in enumerate(memories, start=1)],
                        },
                    )
                    outcome["persisted"] = True
                elif event == "error":
                    outcome = {"status": "error", "error_code": data.get("code"), "usage": None}
                    msg_id = await self._persist(
                        org, conv_id, "".join(text), query, sources, model_used, outcome, record
                    )
                    outcome["persisted"] = True
                    yield sse("error", {**data, "message_id": str(msg_id)})
        finally:
            if not outcome.get("persisted"):  # client went away mid-answer: keep what was generated
                await asyncio.shield(
                    self._persist(org, conv_id, "".join(text), query, sources, model_used, outcome, record)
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
                "memories_used": [],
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
        plan: dict[str, Any] | None = None,
    ) -> UUID:
        return await self.conversations.add_message(
            org,
            conv_id,
            role="assistant",
            content=answer,
            standalone_query=query,
            citations=[s.public() for s in sources],
            plan=plan,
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
