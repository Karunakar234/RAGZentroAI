"""Workflow executor (v0.16).

A run executes one immutable graph version node by node in topological order. Every node's result is stored
as a step before the next node starts, so an interrupted run resumes from the database: finished steps are
reused, never repeated. Branches follow the handle a node took (a condition's true/false, an approval's
approved/denied); a node whose incoming connections all come from untaken branches is skipped.

Side effects are never run without a stored human decision:
- an approval node always waits;
- an MCP tool node whose tool is not marked read-only waits;
- agent and multi-agent nodes wait whenever their own run asks for approval.

The run pauses (`awaiting_approval`); the decision queues it again and the background worker continues.
Budgets (steps, model calls, tokens, cost, time) are shared by the whole run, checked in code before every
node, and child agents get at most what is left.
"""

import asyncio
import contextlib
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from ai_engine.agents.orchestrator import OrchestrationBudgets
from ai_engine.agents.runner import BudgetsIn, RunOptions
from ai_engine.llm.errors import ProviderError
from ai_engine.prompts.api import PromptError, PromptRef, resolve
from ai_engine.retrieval.retriever import Params
from ai_engine.workflows.expr import ExprError, evaluate, render
from ai_engine.workflows.graph import NODE_TYPES, Graph, topological, validate

log = logging.getLogger(__name__)


class WorkflowBudgets(BaseModel):
    """Limits shared by every node of one run (server-side caps)."""

    max_steps: int = Field(default=50, ge=1, le=200)
    max_model_calls: int = Field(default=40, ge=1, le=200)
    max_tokens: int = Field(default=200_000, ge=1_000, le=1_000_000)
    max_cost_usd: float = Field(default=0.5, ge=0, le=20)
    max_seconds: int = Field(default=900, ge=10, le=3600)


class NodeError(Exception):
    """A client-safe message about why a node failed."""


class BudgetExhausted(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Outcome:
    status: str  # ok | waiting | denied | error
    output: Any = None
    usage: dict[str, Any] = field(default_factory=dict)
    child_kind: str | None = None
    child_id: UUID | None = None
    wait: dict[str, Any] | None = None  # approval request when status == "waiting"


@dataclass
class Usage:
    steps: int = 0
    model_calls: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    elapsed_ms: int = 0

    def add(self, u: dict[str, Any]) -> None:
        self.model_calls += int(u.get("model_calls") or 0)
        self.tokens += int(u.get("tokens") or 0)
        self.cost_usd += float(u.get("cost_usd") or 0.0)

    def as_json(self) -> dict[str, Any]:
        return {**self.__dict__, "cost_usd": round(self.cost_usd, 6)}


def usage_of(d: dict[str, Any] | None, calls: int = 1) -> dict[str, Any]:
    """Normalize the usage a chat/agent result reports into {model_calls, tokens, cost_usd}."""
    if not d:
        return {}
    raw = d.get("usage")
    u: dict[str, Any] = raw if isinstance(raw, dict) else d
    tokens = int(u.get("total_tokens") or 0) or int(u.get("prompt_tokens") or 0) + int(
        u.get("completion_tokens") or 0
    )
    cost = d.get("cost")
    usd = float(cost.get("usd") or 0) if isinstance(cost, dict) else float(u.get("cost_usd") or 0)
    return {"model_calls": int(u.get("model_calls") or calls), "tokens": tokens, "cost_usd": usd}


def branch_of(node_type: str, output: Any) -> str:
    if node_type == "condition":
        return "true" if isinstance(output, dict) and output.get("value") else "false"
    if node_type == "approval":
        return "approved" if isinstance(output, dict) and output.get("decision") == "approved" else "denied"
    return "out"


@dataclass
class Deps:
    store: Any  # WorkflowStore
    ingestion: Any  # IngestionStore
    retriever: Any = None
    rag: Any = None  # RagService
    agents: Any = None  # AgentService
    orchestrator: Any = None
    data: Any = None  # DataStore
    models: Any = None  # ModelService
    mcp: Any = None  # McpService
    prompts: Any = None  # PromptStore


class WorkflowEngine:
    def __init__(self, deps: Deps) -> None:
        self.d = deps

    # ---------------------------------------------------------------- one run
    async def execute(self, org: UUID, run_id: UUID, cid: str = "") -> str:
        """Run (or continue) a run until it finishes, pauses or is stopped. Returns the final status."""
        store = self.d.store
        run = await store.run(org, run_id)
        if run is None:
            return "missing"
        version = await store.version(org, run["version_id"])
        graph, problems = validate(version["graph"] if version else {})
        if graph is None or problems:
            await store.update_run(org, run_id, status="failed", error="The workflow version is not valid.")
            return "failed"
        budgets = WorkflowBudgets(**run["budgets"])
        steps = {s["node_id"]: s for s in await store.steps(org, run_id)}
        approvals = await store.approvals(org, run_id)
        usage = Usage()
        for s in steps.values():
            if s["status"] != "skipped":
                usage.add(s["usage"] or {})
                usage.elapsed_ms += int(s["duration_ms"] or 0)
                usage.steps += 1 if s["status"] in ("ok", "error", "denied") else 0
        nodes = {n.id: n for n in graph.nodes}
        incoming = defaultdict(list)
        for e in graph.edges:
            incoming[e.target].append(e)
        scope: dict[str, Any] = {"input": run["input"], "nodes": {}}
        for nid, s in steps.items():
            if s["status"] == "ok":
                scope["nodes"][nid] = s["output"]
        actor = str(run["created_by"])

        for nid in topological(graph) or []:
            node = nodes[nid]
            step = steps.get(nid)
            if step and step["status"] in ("ok", "skipped", "error", "denied"):
                continue
            if node.type != "trigger":
                active = any(
                    steps.get(e.source, {}).get("status") == "ok"
                    and branch_of(nodes[e.source].type, steps[e.source]["output"]) == e.handle
                    for e in incoming[nid]
                )
                if not active:
                    await store.save_step(org, run_id, nid, node.type, "skipped", None, {}, 0)
                    steps[nid] = {"status": "skipped", "output": None}
                    continue
            status = await store.heartbeat(org, run_id)
            if status == "stopped":
                return "stopped"
            started = time.perf_counter()
            try:
                self._check(budgets, usage)
                if step and step["status"] == "waiting":
                    decided = next((a for a in reversed(approvals) if a["node_id"] == nid), None)
                    if decided is None or decided["status"] == "pending":
                        await store.set_status_if(org, run_id, "awaiting_approval", ("running", "queued"))
                        return "awaiting_approval"
                    outcome = await self._resume(org, node, step, decided, scope, budgets, usage, actor, cid)
                else:
                    outcome = await self._run_node(org, node, scope, budgets, usage, actor, cid)
            except BudgetExhausted as exc:
                await store.update_run(
                    org,
                    run_id,
                    status="failed",
                    error=f"Budget exhausted: {exc.reason}.",
                    usage=usage.as_json(),
                )
                return "failed"
            except (NodeError, ExprError) as exc:
                outcome = Outcome("error", {"error": str(exc)})
            except ProviderError as exc:
                outcome = Outcome("error", {"error": f"The model could not be reached ({exc.code})."})
            ms = int((time.perf_counter() - started) * 1000)
            usage.add(outcome.usage)
            usage.elapsed_ms += ms
            await store.save_step(
                org,
                run_id,
                nid,
                node.type,
                outcome.status,
                outcome.output,
                outcome.usage,
                ms,
                outcome.child_kind,
                outcome.child_id,
            )
            steps[nid] = {"status": outcome.status, "output": outcome.output}
            if outcome.status == "waiting":
                assert outcome.wait is not None
                await store.request_approval(org, run_id, nid, outcome.wait)
                await store.update_run(org, run_id, usage=usage.as_json())
                return "awaiting_approval"
            usage.steps += 1
            if outcome.status == "ok":
                scope["nodes"][nid] = outcome.output
            elif outcome.status == "denied":
                await store.update_run(
                    org,
                    run_id,
                    status="stopped",
                    error=f"{nid}: the action was denied.",
                    usage=usage.as_json(),
                )
                return "stopped"
            else:
                message = (outcome.output or {}).get("error", "failed")
                await store.update_run(
                    org, run_id, status="failed", error=f"{nid}: {message}", usage=usage.as_json()
                )
                return "failed"

        outputs = {
            nid: scope["nodes"][nid]
            for nid, n in nodes.items()
            if n.type == "output" and nid in scope["nodes"]
        }
        result = next(iter(outputs.values())) if len(outputs) == 1 else outputs
        await store.update_run(
            org, run_id, status="succeeded", output={"value": result}, usage=usage.as_json()
        )
        return "succeeded"

    @staticmethod
    def _check(b: WorkflowBudgets, u: Usage) -> None:
        if u.steps >= b.max_steps:
            raise BudgetExhausted("max_steps")
        if u.model_calls >= b.max_model_calls:
            raise BudgetExhausted("max_model_calls")
        if u.tokens >= b.max_tokens:
            raise BudgetExhausted("max_tokens")
        if b.max_cost_usd > 0 and u.cost_usd >= b.max_cost_usd:
            raise BudgetExhausted("max_cost_usd")
        if u.elapsed_ms >= b.max_seconds * 1000:
            raise BudgetExhausted("max_seconds")

    @staticmethod
    def _child_budgets(b: WorkflowBudgets, u: Usage) -> BudgetsIn:
        left_calls = b.max_model_calls - u.model_calls
        left_tokens = b.max_tokens - u.tokens
        left_seconds = b.max_seconds - u.elapsed_ms // 1000
        if left_calls < 2 or left_tokens < 1_000 or left_seconds < 5:
            raise BudgetExhausted(
                "max_model_calls"
                if left_calls < 2
                else "max_tokens"
                if left_tokens < 1_000
                else "max_seconds"
            )
        cost = max(0.0, b.max_cost_usd - u.cost_usd) if b.max_cost_usd > 0 else 0.0
        return BudgetsIn(
            max_steps=6,
            max_model_calls=min(10, left_calls),
            max_tokens=min(40_000, left_tokens),
            max_cost_usd=min(5.0, cost),
            max_seconds=min(300, left_seconds),
        )

    async def _kb(self, org: UUID, kb_id: str) -> dict[str, Any]:
        try:
            kb = await self.d.ingestion.get_kb(org, UUID(kb_id))
        except ValueError as exc:
            raise NodeError("the knowledge base id is not valid") from exc
        if kb is None:
            raise NodeError("the knowledge base does not exist")
        return dict(kb)

    # ---------------------------------------------------------------- nodes
    async def _run_node(
        self, org: UUID, node: Any, scope: dict[str, Any], b: WorkflowBudgets, u: Usage, actor: str, cid: str
    ) -> Outcome:
        try:
            c = NODE_TYPES[node.type]["config"].model_validate(node.config)
        except ValidationError as exc:
            raise NodeError("the node's settings are not valid") from exc
        t = node.type
        if t == "trigger":
            return Outcome("ok", scope["input"])
        if t == "condition":
            return Outcome("ok", {"value": bool(evaluate(c.expression, scope))})
        if t in ("transform", "output"):
            return Outcome("ok", evaluate(c.expression if t == "transform" else c.value, scope))
        if t == "approval":
            return Outcome(
                "waiting", None, wait={"kind": "approval", "message": render(c.message, scope)[:2000]}
            )
        if t == "prompt":
            if c.template:
                return Outcome("ok", {"text": render(c.template, scope)})
            try:
                ref = PromptRef(
                    id=UUID(c.prompt_id),
                    version=c.version,
                    variables={k: render(v, scope) for k, v in c.variables.items()},
                )
                return Outcome("ok", {"text": await resolve(self.d.prompts, org, ref)})
            except (ValueError, ValidationError) as exc:
                raise NodeError("the prompt reference is not valid") from exc
            except PromptError as exc:
                raise NodeError(exc.detail) from exc
        if t == "retrieve":
            kb = await self._kb(org, c.knowledge_base_id)
            result = await self.d.retriever.search(
                org, kb, render(c.query, scope), Params.for_kb(kb, k=c.k), cid
            )
            passages = [
                {
                    "title": h.get("title"),
                    "content": h.get("content"),
                    "score": round(float(h.get("score") or 0), 4),
                    "document_id": str(h.get("document_id")),
                    "chunk_index": h.get("chunk_index"),
                }
                for h in result.hits
            ]
            return Outcome(
                "ok", {"passages": passages, "text": "\n\n".join(str(p["content"]) for p in passages)}
            )
        if t == "answer":
            return await self._answer(org, c, scope, actor, cid)
        if t == "sql":
            return await self._sql(org, c, scope, cid)
        if t == "agent":
            kb = await self._kb(org, c.knowledge_base_id)
            options = RunOptions(mcp=c.mcp, memory=False, user=actor)
            events = self.d.agents.start(
                org, kb, render(c.task, scope), c.model, self._child_budgets(b, u), options, cid
            )
            return await self._agent_events(org, events, None)
        if t == "multi_agent":
            kb = await self._kb(org, c.knowledge_base_id)
            child = self._child_budgets(b, u)
            shared = OrchestrationBudgets(
                max_steps=min(48, child.max_steps * 3),
                max_model_calls=max(3, min(80, child.max_model_calls * 2)),
                max_tokens=max(2_000, child.max_tokens * 2),
                max_cost_usd=child.max_cost_usd,
                max_seconds=max(10, child.max_seconds),
            )
            events = self.d.orchestrator.start(
                org,
                kb,
                render(c.task, scope),
                c.model,
                shared,
                child,
                {"verify": "lexical", "user": actor},
                cid,
            )
            return await self._team_events(events, None)
        if t == "mcp_tool":
            args = {k: render(v, scope) for k, v in c.arguments.items()}
            tool = await self._tool(org, c.tool)
            try:
                tool.parse(args)
            except (ValidationError, ValueError) as exc:
                raise NodeError("the tool arguments do not match its schema") from exc
            if tool.side_effects:
                return Outcome("waiting", None, wait={"kind": "tool", "tool": c.tool, "input": args})
            return await self._call_tool(tool, args)
        raise NodeError(f"unknown node type {t}")

    async def _resume(
        self,
        org: UUID,
        node: Any,
        step: dict[str, Any],
        decided: dict[str, Any],
        scope: dict[str, Any],
        b: WorkflowBudgets,
        u: Usage,
        actor: str,
        cid: str,
    ) -> Outcome:
        approve = decided["status"] == "approved"
        request = decided["request"] or {}
        by = str(decided.get("decided_by") or "unknown")
        kind = request.get("kind")
        if kind == "approval":
            return Outcome("ok", {"decision": decided["status"], "decided_by": by})
        if kind == "tool":
            if not approve:
                return Outcome(
                    "denied", {"tool": request.get("tool"), "decision": "denied", "decided_by": by}
                )
            return await self._call_tool(
                await self._tool(org, str(request.get("tool"))), request.get("input") or {}
            )
        if kind == "agent":
            events = self.d.agents.resume(
                org, UUID(request["agent_run_id"]), UUID(request["agent_approval_id"]), approve, by, cid
            )
            return await self._agent_events(org, events, UUID(request["agent_run_id"]))
        if kind == "orchestration":
            events = self.d.orchestrator.decide(
                org, UUID(request["orchestration_id"]), UUID(request["approval_id"]), approve, by, cid
            )
            return await self._team_events(events, UUID(request["orchestration_id"]))
        raise NodeError("unknown approval request")

    async def _answer(self, org: UUID, c: Any, scope: dict[str, Any], actor: str, cid: str) -> Outcome:
        from ai_engine.rag.service import ChatTurn, collect

        kb = await self._kb(org, c.knowledge_base_id)
        turn = ChatTurn(
            knowledge_base=kb, message=render(c.question, scope), model=c.model, memory="off", user=actor
        )
        result = await collect(self.d.rag.chat(org, turn, cid))
        if result.get("status") == "error":
            raise NodeError("the answer could not be generated")
        citations = [
            {"source": x.get("source"), "title": x.get("title")}
            for x in result.get("citations") or []
            if x.get("cited", True)
        ]
        return Outcome(
            "ok",
            {"text": result.get("answer", ""), "status": result.get("status"), "citations": citations},
            usage_of(result) if result.get("usage") else {"model_calls": 1},
        )

    async def _sql(self, org: UUID, c: Any, scope: dict[str, Any], cid: str) -> Outcome:
        from ai_engine.data.query import ask

        await self._kb(org, c.knowledge_base_id)
        answer = (
            await ask(
                self.d.data,
                self.d.models,
                org,
                [UUID(c.knowledge_base_id)],
                render(c.question, scope),
                c.model,
                cid,
            )
        ).public()
        if not answer.get("used"):
            raise NodeError(
                (answer.get("error") or {}).get("message")
                or "the question could not be answered from the tables"
            )
        return Outcome("ok", answer, {"model_calls": 1})

    async def _tool(self, org: UUID, name: str) -> Any:
        if self.d.mcp is None:
            raise NodeError("MCP tools are not available")
        tool = next((x for x in await self.d.mcp.agent_tools(org) if x.name == name), None)
        if tool is None:
            raise NodeError(f"the tool {name} is not available (disabled or removed)")
        return tool

    @staticmethod
    async def _call_tool(tool: Any, args: dict[str, Any]) -> Outcome:
        result = await tool.run(tool.parse(args))
        return Outcome("ok", {"text": result.observation[:20_000], "tool": tool.name})

    async def _agent_events(self, org: UUID, events: Any, run_id: UUID | None) -> Outcome:
        approval: dict[str, Any] | None = None
        done: dict[str, Any] | None = None
        answer: dict[str, Any] | None = None
        async for event, data in events:
            if event == "run":
                run_id = UUID(str(data["id"]))
            elif event == "approval":
                approval = data
            elif event == "answer":
                answer = data
            elif event == "done":
                done = data
        if approval is not None and run_id is not None:
            return Outcome(
                "waiting",
                {"agent_run_id": str(run_id)},
                child_kind="agent_run",
                child_id=run_id,
                wait={
                    "kind": "agent",
                    "agent_run_id": str(run_id),
                    "agent_approval_id": approval["id"],
                    "tool": approval.get("tool"),
                    "input": approval.get("input"),
                },
            )
        if done is None:
            raise NodeError("the agent run did not finish")
        if done.get("status") == "failed":
            raise NodeError("the agent run failed")
        text = (answer or {}).get("answer") or done.get("answer") or ""
        cites = [
            {"source": x.get("source"), "title": x.get("title")}
            for x in (answer or done).get("citations") or []
        ]
        return Outcome(
            "ok",
            {
                "text": text,
                "status": done.get("answer_status"),
                "citations": cites,
                "agent_run_id": str(run_id),
            },
            usage_of(done.get("usage") or {}, calls=0),
            child_kind="agent_run",
            child_id=run_id,
        )

    @staticmethod
    async def _team_events(events: Any, oid: UUID | None) -> Outcome:
        approval: dict[str, Any] | None = None
        done: dict[str, Any] | None = None
        async for event, data in events:
            if event == "orchestration":
                oid = UUID(str(data["id"]))
            elif event == "approval":
                approval = data
            elif event == "done":
                done = data
        if approval is not None and oid is not None and (done or {}).get("status") == "awaiting_approval":
            return Outcome(
                "waiting",
                {"orchestration_id": str(oid)},
                child_kind="orchestration",
                child_id=oid,
                wait={
                    "kind": "orchestration",
                    "orchestration_id": str(oid),
                    "approval_id": approval["id"],
                    "tool": approval.get("tool"),
                    "input": approval.get("input"),
                },
            )
        if done is None or done.get("status") == "failed":
            raise NodeError("the multi-agent run failed")
        cites = [
            {"source": x.get("source"), "title": x.get("title"), "agent": x.get("agent")}
            for x in done.get("citations") or []
        ]
        return Outcome(
            "ok",
            {
                "text": done.get("answer") or "",
                "status": done.get("answer_status"),
                "citations": cites,
                "orchestration_id": str(oid),
            },
            usage_of(done.get("usage") or {}, calls=0),
            child_kind="orchestration",
            child_id=oid,
        )


class WorkflowWorker:
    """Background execution: claims queued (or orphaned) runs and fires due schedules. Runs keep going after the
    browser disconnects and resume after a restart (finished steps are reused)."""

    def __init__(
        self,
        engine: WorkflowEngine,
        store: Any,
        fire: Any,
        workers: int = 1,
        poll_seconds: float = 1.0,
        stale_seconds: int = 300,
    ) -> None:
        self.engine = engine
        self.store = store
        self.fire = fire  # async callable(org, trigger_id) used by schedules
        self.workers = workers
        self.poll_seconds = poll_seconds
        self.stale_seconds = stale_seconds
        self._tasks: list[asyncio.Task[None]] = []
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def start(self) -> None:
        self._tasks = [asyncio.create_task(self._loop()) for _ in range(self.workers)]
        self._tasks.append(asyncio.create_task(self._schedules()))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    async def run_once(self) -> bool:
        claimed = await self.store.claim_run(self.stale_seconds)
        if claimed is None:
            return False
        org, run_id = claimed
        beat = asyncio.create_task(self._beat(org, run_id))
        try:
            await self.engine.execute(org, run_id)
        except Exception:
            log.exception("workflow run failed unexpectedly")
            with contextlib.suppress(Exception):
                await self.store.update_run(
                    org, run_id, status="failed", error="The run failed unexpectedly."
                )
        finally:
            beat.cancel()
        return True

    async def fire_due(self) -> int:
        due = await self.store.claim_schedules(20)
        for org, trigger_id in due:
            try:
                await self.fire(org, trigger_id)
            except Exception:
                log.exception("scheduled workflow trigger failed")
        if due:
            self.wake()
        return len(due)

    async def _beat(self, org: UUID, run_id: UUID) -> None:
        while True:
            await asyncio.sleep(max(5, self.stale_seconds // 5))
            with contextlib.suppress(Exception):
                await self.store.heartbeat(org, run_id)

    async def _loop(self) -> None:
        while True:
            try:
                if not await self.run_once():
                    self._wake.clear()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), timeout=self.poll_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("workflow loop error")
                await asyncio.sleep(self.poll_seconds * 5)

    async def _schedules(self) -> None:
        while True:
            try:
                await self.fire_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("workflow schedule loop error")
            await asyncio.sleep(30)


def graph_of(raw: Any) -> Graph:
    return Graph.model_validate(raw)
