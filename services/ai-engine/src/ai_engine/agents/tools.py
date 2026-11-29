"""Agent tools. The allow-list is fixed in code: the model can only pick from it, and every tool's input is
validated before it runs. All shipped tools are read-only; a tool marked `side_effects=True` is never
executed without a recorded human approval (see runner.py)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from ai_engine.data.engine import QueryRefused, render_result
from ai_engine.data.query import execute as execute_sql
from ai_engine.data.sqlgen import describe_tables
from ai_engine.data.store import DataStore
from ai_engine.ingestion.store import IngestionStore
from ai_engine.rag.prompt import neutralize
from ai_engine.retrieval.retriever import Params, Retriever, Target, is_evidence, search_many

OBS_PASSAGE_CHARS = 500
EVIDENCE_CHARS = 2000


class SearchInput(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    strategy: str | None = Field(default=None, pattern="^(vector|keyword|hybrid|hybrid_rerank|graph)$")
    k: int = Field(default=4, ge=1, le=8)


class ListInput(BaseModel):
    pass


class ReadInput(BaseModel):
    document_id: UUID
    offset: int = Field(default=0, ge=0, le=10_000)
    limit: int = Field(default=4, ge=1, le=8)


class WebInput(BaseModel):
    query: str = Field(min_length=2, max_length=300)


class QueryInput(BaseModel):
    sql: str = Field(min_length=6, max_length=5000)


@dataclass
class ToolResult:
    observation: str  # what the model sees (untrusted content neutralized)
    evidence: list[dict[str, Any]] = field(default_factory=list)  # passages usable for the final answer


@dataclass
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    run: Callable[[Any], Awaitable[ToolResult]]
    side_effects: bool = False

    def describe(self) -> str:
        fields = ", ".join(
            f'"{n}": {getattr(f.annotation, "__name__", str(f.annotation))}'
            + ("" if f.is_required() else " (optional)")
            for n, f in self.input_model.model_fields.items()
        )
        return f"- {self.name}: {self.description} Input: {{{fields}}}"

    def parse(self, raw: Any) -> BaseModel:
        return self.input_model.model_validate(raw if isinstance(raw, dict) else {})


def _evidence(h: dict[str, Any], kind: str = "document") -> dict[str, Any]:
    return {
        "kind": kind,
        "chunk_id": str(h.get("id", "")),
        "document_id": str(h.get("document_id", "")),
        "document_version": int(h.get("document_version") or 0),
        "title": h.get("title", ""),
        "chunk_index": int(h.get("chunk_index") or 0),
        "page": h.get("page_number"),
        "headings": list(((h.get("metadata") or {}).get("headings")) or []),
        "content": str(h.get("content", ""))[:EVIDENCE_CHARS],
        "score": float(h.get("score") or 0.0),
        "knowledge_base_id": h.get("knowledge_base_id"),
        "url": h.get("url")
        or (h["source_uri"] if str(h.get("source_uri", "")).startswith(("https://", "http://")) else None),
        "modality": ((h.get("metadata") or {}).get("kind")) or "text",
        "asset_id": (h.get("metadata") or {}).get("asset_id"),
    }


def _passages(evidence: list[dict[str, Any]], first_id: int) -> str:
    lines = []
    for i, e in enumerate(evidence, start=first_id):
        where = " > ".join(e["headings"]) if e["headings"] else ""
        body = neutralize(e["content"][:OBS_PASSAGE_CHARS], "observation")
        label = {
            "ocr": " (OCR text)",
            "table": " (table)",
            "image_description": " (generated image description)",
        }
        lines.append(
            f"[P{i}] {neutralize(e['title'], 'observation')}{' > ' + where if where else ''}"
            f"{label.get(e.get('modality', 'text'), '')}: {body}"
        )
    return "\n".join(lines)


class Toolbox:
    """The tools of one run, bound to its organization and knowledge base."""

    def __init__(
        self,
        org: UUID,
        kb: dict[str, Any],
        retriever: Retriever,
        ingestion: IngestionStore,
        min_score: float,
        cid: str,
        web: Any = None,
        data: DataStore | None = None,
    ) -> None:
        self.data = data
        self.org, self.kb, self.retriever, self.ingestion = org, kb, retriever, ingestion
        self.min_score, self.cid, self.web = min_score, cid, web
        self.passage_counter = 0
        self.tools: dict[str, Tool] = {
            t.name: t
            for t in [
                Tool(
                    "search",
                    "Search the knowledge base for passages relevant to a query.",
                    SearchInput,
                    self._search,
                ),
                Tool(
                    "list_documents",
                    "List the documents in the knowledge base (titles and ids).",
                    ListInput,
                    self._list,
                ),
                Tool(
                    "read_document",
                    "Read consecutive passages of one document by its id.",
                    ReadInput,
                    self._read,
                ),
            ]
        }
        if web is not None:
            self.tools["web_search"] = Tool(
                "web_search",
                "Search the public web (only when documents lack the answer).",
                WebInput,
                self._web,
            )

        if data is not None:
            self.tools["list_tables"] = Tool(
                "list_tables",
                "List the knowledge base's data tables with their columns, types and sample values.",
                ListInput,
                self._tables,
            )
            self.tools["query_data"] = Tool(
                "query_data",
                "Run ONE read-only SQLite SELECT over those tables (call list_tables first).",
                QueryInput,
                self._query,
            )

    def register(self, tool: Tool) -> None:
        """Extension point (tests, future connectors). Side-effecting tools still go through approvals."""
        self.tools[tool.name] = tool

    def describe(self) -> str:
        return "\n".join(t.describe() for t in self.tools.values())

    def validate(self, name: str, raw: Any) -> tuple[Tool, BaseModel] | str:
        tool = self.tools.get(name)
        if tool is None:
            return f'Unknown tool {name!r}. Available tools: {", ".join(self.tools)} (or action "answer").'
        try:
            return tool, tool.parse(raw)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['msg']}" for e in exc.errors()
            )
            return f"Invalid input for {name}: {problems}"
        except ValueError as exc:  # MCP tools: checked against the tool's JSON Schema
            return f"Invalid input for {name}: {str(exc)[:500]}"

    def _number(self, evidence: list[dict[str, Any]]) -> str:
        text = _passages(evidence, self.passage_counter + 1)
        self.passage_counter += len(evidence)
        return text

    async def _search(self, args: SearchInput) -> ToolResult:
        if args.strategy == "hybrid_rerank" and not self.kb.get("rerank_model"):
            return ToolResult("This knowledge base has no rerank model. Use strategy hybrid instead.")
        params = Params.for_kb(self.kb, strategy=args.strategy, k=args.k)
        hits, _ = await search_many(
            self.retriever, self.org, [Target(self.kb, params)], [args.query], args.k, self.cid
        )
        evidence = [_evidence(h) for h in hits if is_evidence(h, self.min_score)]
        if not evidence:
            return ToolResult("No relevant passages found. Try other words, or list the documents.")
        return ToolResult(self._number(evidence), evidence)

    async def _list(self, args: ListInput) -> ToolResult:
        docs = await self.ingestion.list_documents(self.org, self.kb["id"])
        if not docs:
            return ToolResult("The knowledge base has no documents.")
        lines = [
            f"- {neutralize(d['title'], 'observation')} "
            f"(id {d['id']}, {d['chunk_count']} passages, {d['status']})"
            for d in docs[:50]
        ]
        return ToolResult("\n".join(lines))

    async def _read(self, args: ReadInput) -> ToolResult:
        doc = await self.ingestion.get_document(self.org, args.document_id)
        if doc is None or str(doc["knowledge_base_id"]) != str(self.kb["id"]):
            return ToolResult("No such document in this knowledge base.")
        rows = await self.ingestion.chunks(self.org, args.document_id, args.limit, args.offset)
        evidence = [
            _evidence(
                {
                    **r,
                    "id": f"{args.document_id}:{r['chunk_index']}",
                    "document_id": args.document_id,
                    "title": doc["title"],
                    "score": 0.0,
                    "page_number": r["page_number"],
                    "knowledge_base_id": str(self.kb["id"]),
                }
            )
            for r in rows
        ]
        if not evidence:
            return ToolResult("No passages at that offset.")
        return ToolResult(self._number(evidence), evidence)

    async def _tables(self, args: ListInput) -> ToolResult:
        assert self.data is not None
        tables = await self.data.queryable(self.org, [self.kb["id"]])
        if not tables:
            return ToolResult("The knowledge base has no queryable tables.")
        return ToolResult(neutralize(describe_tables(tables), "observation"))

    async def _query(self, args: QueryInput) -> ToolResult:
        """The SQL is checked and run only in the sandbox (data/engine.py); a refusal is an observation."""
        assert self.data is not None
        try:
            result = await execute_sql(self.data, self.org, [self.kb["id"]], args.sql)
        except QueryRefused as exc:
            return ToolResult(f"Query refused ({exc.code}): {neutralize(exc.message, 'observation')}")
        table = render_result(result)
        evidence = (
            [
                {
                    "kind": "data",
                    "chunk_id": "",
                    "document_id": "",
                    "document_version": 0,
                    "title": "Query result: " + ", ".join(result.tables),
                    "chunk_index": 0,
                    "page": None,
                    "headings": [],
                    "content": table[:EVIDENCE_CHARS],
                    "score": 1.0,
                    "knowledge_base_id": str(self.kb["id"]),
                    "url": None,
                    "modality": "text",
                    "asset_id": None,
                    "sql": result.sql,
                }
            ]
            if result.rows
            else []
        )
        return ToolResult(f"{len(result.rows)} row(s):\n{neutralize(table[:4000], 'observation')}", evidence)

    async def _web(self, args: WebInput) -> ToolResult:
        try:
            results = await self.web.search(args.query)
        except Exception:
            return ToolResult("Web search is unavailable.")
        evidence = [
            _evidence({"id": r.url, "title": r.title, "content": r.snippet, "url": r.url}, kind="web")
            for r in results
        ]
        if not evidence:
            return ToolResult("No web results.")
        return ToolResult(self._number(evidence), evidence)
