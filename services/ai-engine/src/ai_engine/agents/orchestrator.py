"""Multi-agent orchestration (v0.14).

A supervisor turns a task into at most four steps, each for a specialist with a fixed role:

- researcher: searches and reads the knowledge base's documents (and the web when allowed);
- analyst: lists and queries the knowledge base's tables;
- operator: uses the organization's MCP tools.

Each step runs as an ordinary v0.8 agent run linked to the orchestration, so its steps, approvals and evidence
are stored exactly as before. A specialist only gets its role's tools (`role_allows`, enforced when the
toolbox is built) and only its own step's task; it hands back evidence, never prose. The supervisor writes one
answer from all the evidence through `build_messages`, the same prompt RAG chat uses, so every source, tool
output and other agent's finding reaches the model as untrusted, delimited source text. A verifier checks the
answer's claims against that evidence; unsupported claims are sent back to a researcher once and the answer is
rewritten from the larger evidence set.

Budgets are shared: every agent's usage counts against the orchestration's limits and each specialist also
has its own limits. Both are checked in code before each step and each supervisor model call. A side-effect
tool in any specialist pauses the whole orchestration; it continues, from the database, once a human decides.
"""

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from ai_engine.agents.orchestration_store import OrchestrationStore
from ai_engine.agents.runner import AgentService, BudgetsIn, RunOptions, Usage, run_public
from ai_engine.corrective.verify import verify
from ai_engine.llm.errors import ProviderError
from ai_engine.llm.types import ChatMessage, ChatRequest
from ai_engine.rag.prompt import INSUFFICIENT_EVIDENCE, Source, build_messages, cited_ids, is_insufficient

log = logging.getLogger(__name__)

ROLES = ("researcher", "analyst", "operator")
MAX_PLAN_STEPS = 4
ROLE_HELP = {
    "researcher": "searches and reads the uploaded documents",
    "analyst": "queries the uploaded tables (CSV/Excel) with SQL",
    "operator": "calls the organization's external tools (order systems, tickets, ...)",
}
PLAN_PROMPT = """You plan work for a team of specialist agents. Split the user's task into 1 to {max} steps.
Each step is one self-contained question for one specialist. Available specialists:
{roles}
Use one step per distinct part of the task; do not add steps the task does not need. Each task repeats the
concrete part of the user's question it answers (names, places, numbers), not the specialist's description.
Example for "What is our refund window, and how many orders shipped last week?":
[{{"role": "researcher", "task": "What is the refund window?"}}, {{"role": "analyst", "task": "How many orders shipped last week?"}}]
Reply with JSON only."""


class OrchestrationBudgets(BaseModel):
    """Limits shared by every agent of one orchestration (server-side caps)."""

    max_steps: int = Field(default=16, ge=1, le=48)
    max_model_calls: int = Field(default=24, ge=3, le=80)
    max_tokens: int = Field(default=120_000, ge=2_000, le=600_000)
    max_cost_usd: float = Field(default=0.15, ge=0, le=10)
    max_seconds: int = Field(default=300, ge=10, le=1800)


class PlanStep(BaseModel):
    role: str = Field(pattern="^(researcher|analyst|operator)$")
    task: str = Field(min_length=3, max_length=600)


class BudgetExhausted(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _words(text: str) -> set[str]:
    """Crude stems (first 4 letters) so "ship" matches "shipping"."""
    return {w[:4] for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 4 or w.isdigit()}


def parse_plan(text: str, task: str, roles: set[str]) -> list[dict[str, str]]:
    """Validate the supervisor's plan in code. Anything malformed falls back to one researcher step on the
    whole task; unknown or unavailable roles, duplicates and excess steps are dropped, and a step that
    shares no word with the task (e.g. a copied role description) gets the whole task instead."""
    match = re.search(r"\[.*\]", text, re.S)
    steps: list[dict[str, str]] = []
    if match:
        try:
            raw = json.loads(match.group(0))
        except ValueError:
            raw = []
        seen: set[tuple[str, str]] = set()
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role", "")).strip().lower()
            sub = " ".join(str(item.get("task", "")).split())[:600]
            if len(sub) >= 3 and not _words(sub) & _words(task):
                sub = " ".join(task.split())[:600]
            if role not in roles or len(sub) < 3 or (role, sub.lower()) in seen:
                continue
            seen.add((role, sub.lower()))
            steps.append({"role": role, "task": sub})
            if len(steps) == MAX_PLAN_STEPS:
                break
    fallback = "researcher" if "researcher" in roles else sorted(roles)[0]
    return steps or [{"role": fallback, "task": task[:600]}]


def validate_plan(plan: list[PlanStep], roles: set[str]) -> list[dict[str, str]]:
    """A plan edited by a human: same rules, but errors are reported instead of repaired."""
    if not 1 <= len(plan) <= MAX_PLAN_STEPS:
        raise ValueError(f"a plan has 1 to {MAX_PLAN_STEPS} steps")
    for s in plan:
        if s.role not in roles:
            raise ValueError(f"the {s.role} specialist has no tools in this organization")
    return [{"role": s.role, "task": " ".join(s.task.split())} for s in plan]


def remaining(shared: OrchestrationBudgets, used: Usage) -> dict[str, float]:
    return {
        "steps": shared.max_steps - used.steps,
        "model_calls": shared.max_model_calls - used.model_calls,
        "tokens": shared.max_tokens - used.prompt_tokens - used.completion_tokens,
        "cost": shared.max_cost_usd - used.cost_usd if shared.max_cost_usd > 0 else float("inf"),
        "seconds": shared.max_seconds - used.elapsed_ms / 1000,
    }


def child_budget(shared: OrchestrationBudgets, agent: BudgetsIn, used: Usage) -> BudgetsIn:
    """A specialist gets the smaller of its own limits and what is left of the shared budget. Raises when
    what is left is below the least a specialist run can work with."""
    left = remaining(shared, used)
    floors = {"steps": 1, "model_calls": 2, "tokens": 1_000, "seconds": 5}
    for key, floor in floors.items():
        if left[key] < floor:
            raise BudgetExhausted(f"max_{key}")
    if left["cost"] <= 0:
        raise BudgetExhausted("max_cost_usd")
    cost = agent.max_cost_usd if agent.max_cost_usd > 0 else left["cost"]
    return BudgetsIn(
        max_steps=min(agent.max_steps, int(left["steps"])),
        max_model_calls=min(agent.max_model_calls, int(left["model_calls"])),
        max_tokens=min(agent.max_tokens, int(left["tokens"])),
        max_cost_usd=round(min(cost, left["cost"], 5.0), 6),
        max_seconds=min(agent.max_seconds, int(left["seconds"])),
    )


def total_usage(supervisor: Usage, runs: list[dict[str, Any]]) -> Usage:
    total = Usage.load(supervisor.__dict__)
    for r in runs:
        u = Usage.load(r.get("usage") or {})
        total.steps += u.steps
        total.model_calls += u.model_calls
        total.prompt_tokens += u.prompt_tokens
        total.completion_tokens += u.completion_tokens
        total.cost_usd += u.cost_usd
        total.elapsed_ms += u.elapsed_ms
        total.estimated = total.estimated or u.estimated
    return total


def source_key(kind: str, title: str, content: str) -> str:
    return f"{kind}\x00{title}\x00{content}"


@dataclass
class OrchState:
    org: UUID
    id: UUID
    kb: dict[str, Any]
    task: str
    model: str
    budgets: OrchestrationBudgets
    agent_budgets: BudgetsIn
    options: dict[str, Any]
    plan: list[dict[str, Any]]
    supervisor: Usage
    cid: str
    started: float = field(default_factory=time.perf_counter)
    elapsed_before_ms: int = 0

    def tick(self) -> None:
        now = time.perf_counter()
        self.supervisor.elapsed_ms = self.elapsed_before_ms + int((now - self.started) * 1000)


class OrchestratorService:
    def __init__(self, store: OrchestrationStore, agents: AgentService) -> None:
        self.store = store
        self.agents = agents

    # ------------------------------------------------------------------ roles and plan
    async def available_roles(
        self, org: UUID, kb: dict[str, Any], options: dict[str, Any], cid: str
    ) -> set[str]:
        """Roles with something to work on: no MCP tools -> no operator; no tables -> no analyst."""
        roles = set()
        data = self.agents.data
        for role in ROLES:
            if role == "analyst" and (data is None or not await data.has_tables(org, [kb["id"]])):
                continue  # nothing to query: the planner must not hand work to an analyst
            box = await self.agents._toolbox(org, kb, self._child_options(options, role, None, 0), cid)
            if box.tools:
                roles.add(role)
        return roles

    @staticmethod
    def _child_options(options: dict[str, Any], role: str, oid: UUID | None, index: int) -> RunOptions:
        return RunOptions(
            min_score=float(options.get("min_score", 0.3)),
            verify="off",  # the supervisor verifies the combined answer
            web_search=bool(options.get("web_search", False)),
            mcp=role == "operator",
            memory=False,  # specialists see only their step's task
            user=str(options.get("user", "default")),
            role="verifier" if role == "verifier" else role,
            answer=False,
            orchestration_id=str(oid) if oid else None,
            step_index=index,
        )

    # ------------------------------------------------------------------ entry points
    async def start(
        self,
        org: UUID,
        kb: dict[str, Any],
        task: str,
        model: str,
        budgets: OrchestrationBudgets,
        agent_budgets: BudgetsIn,
        options: dict[str, Any],
        cid: str,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        oid = await self.store.create(
            org, kb["id"], task, model, budgets.model_dump(), agent_budgets.model_dump(), options
        )
        state = OrchState(org, oid, kb, task, model, budgets, agent_budgets, options, [], Usage(), cid)
        yield "orchestration", await self.public(org, oid)
        roles = await self.available_roles(org, kb, options, cid)
        if not roles:
            await self._end(state, "failed", "no_tools")
            yield "error", {"code": "no_tools", "message": "No specialist has any tool in this organization."}
            yield "done", await self.public(org, oid)
            return
        try:
            self._check(state, [])
            listed = "\n".join(f"- {r}: {ROLE_HELP[r]}" for r in ROLES if r in roles)
            text = await self._call(
                state,
                [
                    {"role": "system", "content": PLAN_PROMPT.format(max=MAX_PLAN_STEPS, roles=listed)},
                    {"role": "user", "content": task},
                ],
                max_tokens=400,
            )
        except BudgetExhausted as exc:
            await self._end(state, "stopped", exc.reason)
            yield "done", await self.public(org, oid)
            return
        except ProviderError as exc:
            await self._end(state, "failed", f"model_error:{exc.code}")
            yield "error", {"code": exc.code, "message": "The model could not be reached."}
            yield "done", await self.public(org, oid)
            return
        state.plan = parse_plan(text, task, roles)
        state.tick()
        review = bool(options.get("review_plan"))
        await self.store.update(
            org,
            oid,
            plan=state.plan,
            usage=self._usage_json(state, []),
            status="awaiting_plan" if review else "running",
        )
        yield "plan", {"steps": state.plan}
        if review:  # a human approves or edits the plan before anything runs
            yield "done", await self.public(org, oid)
            return
        async for e in self._run(state):
            yield e

    async def approve_plan(
        self, org: UUID, oid: UUID, plan: list[PlanStep] | None, cid: str
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        row = await self.store.get(org, oid)
        if row is None or row["status"] != "awaiting_plan":
            raise LookupError("not awaiting a plan")
        state = await self._load(org, row, cid)
        if plan is not None:
            state.plan = validate_plan(plan, await self.available_roles(org, state.kb, state.options, cid))
            await self.store.update(org, oid, plan=state.plan)
        if not await self.store.claim(org, oid, ("awaiting_plan",)):
            raise LookupError("not awaiting a plan")
        yield "plan", {"steps": state.plan}
        async for e in self._run(state):
            yield e

    async def decide(
        self, org: UUID, oid: UUID, approval_id: UUID, approve: bool, decided_by: str, cid: str
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Apply a human decision in the paused specialist, then continue the whole orchestration."""
        row = await self.store.get(org, oid)
        if row is None or row["status"] != "awaiting_approval":
            raise LookupError("not awaiting approval")
        paused = next(
            (
                r
                for r in await self.agents.store.orchestration_runs(org, oid)
                if r["status"] == "awaiting_approval"
            ),
            None,
        )
        if paused is None:
            raise LookupError("not awaiting approval")
        pending = await self.agents.store.pending_approval(org, paused["id"])
        if pending is None or pending["id"] != approval_id:
            raise LookupError("no such approval")
        if not await self.store.claim(org, oid, ("awaiting_approval",)):
            raise LookupError("already decided")
        state = await self._load(org, row, cid)
        agent = {"step_index": paused["step_index"], "role": paused["role"], "run_id": str(paused["id"])}
        async for event, data in self.agents.resume(org, paused["id"], approval_id, approve, decided_by, cid):
            out = self._relay(event, data, agent)
            if out is not None:
                yield out
        async for e in self._run(state):
            yield e

    async def resume(self, org: UUID, oid: UUID, cid: str) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Continue an orchestration whose process died (e.g. a restart): finished steps are kept, an
        interrupted step is run again. Only taken over once nobody has touched it for a while."""
        row = await self.store.get(org, oid)
        if row is None:
            raise LookupError("no such orchestration")
        stale = 60
        if not await self.store.claim(org, oid, ("running",), stale_seconds=stale):
            raise LookupError("orchestration is not interrupted")
        for r in await self.agents.store.orchestration_runs(org, oid):
            if r["status"] == "running":
                await self.agents.store.update_run(org, r["id"], status="failed", stop_reason="interrupted")
        state = await self._load(org, row, cid)
        async for e in self._run(state):
            yield e

    async def stop(self, org: UUID, oid: UUID) -> bool:
        row = await self.store.get(org, oid)
        if row is None or row["status"] in ("succeeded", "stopped", "failed"):
            return False
        await self.store.update(org, oid, status="stopped", stop_reason="stopped_by_user")
        return True

    # ------------------------------------------------------------------ the run
    async def _run(self, state: OrchState) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        org, oid = state.org, state.id
        for index, step in enumerate(state.plan):
            runs = await self.agents.store.orchestration_runs(org, oid)
            latest = [r for r in runs if r["step_index"] == index and r["role"] != "verifier"]
            if latest and latest[-1]["status"] in ("succeeded", "stopped"):
                continue  # finished before a pause or restart
            current = await self.store.get(org, oid)
            if current is None or current["status"] == "stopped":  # stopped by a human meanwhile
                yield "done", await self.public(org, oid)
                return
            try:
                budget = child_budget(state.budgets, state.agent_budgets, total_usage(state.supervisor, runs))
            except BudgetExhausted as exc:
                async for e in self._answer(state, exc.reason):
                    yield e
                return
            paused = False
            async for out in self._specialist(state, index, step["role"], step["task"], budget):
                if out[0] == "approval":
                    paused = True
                yield out
            if paused:
                await self.store.update(
                    org,
                    oid,
                    status="awaiting_approval",
                    usage=self._usage_json(state, await self._runs(state)),
                )
                yield "done", await self.public(org, oid)
                return
        async for e in self._answer(state, None):
            yield e

    async def _specialist(
        self, state: OrchState, index: int, role: str, task: str, budget: BudgetsIn
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        options = self._child_options(state.options, role, state.id, index)
        agent: dict[str, Any] = {"step_index": index, "role": role, "task": task}
        async for event, data in self.agents.start(
            state.org, state.kb, task, state.model, budget, options, state.cid
        ):
            if event == "run":
                agent["run_id"] = data.get("id")
                yield "agent", {**agent, "status": "running", "budgets": budget.model_dump()}
                continue
            out = self._relay(event, data, agent)
            if out is not None:
                yield out

    @staticmethod
    def _relay(event: str, data: dict[str, Any], agent: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        tag = {k: agent.get(k) for k in ("step_index", "role", "run_id")}
        if event == "step":
            return "step", {**data, "agent": tag}
        if event == "approval":
            return "approval", {**data, "agent": tag}
        if event == "done":
            return "agent_done", {
                **tag,
                "status": data.get("status"),
                "stop_reason": data.get("stop_reason"),
                "usage": data.get("usage"),
            }
        if event == "error":
            return "agent_error", {**tag, "code": data.get("code")}
        return None

    # ------------------------------------------------------------------ answer and verification
    async def _evidence(self, state: OrchState) -> tuple[list[Source], dict[str, dict[str, Any]]]:
        evidence: list[dict[str, Any]] = []
        owner: dict[str, dict[str, Any]] = {}
        for r in await self._runs(state):
            tag = {"step_index": r["step_index"], "role": r["role"], "run_id": str(r["id"])}
            for s in await self.agents.store.steps(state.org, r["id"]):
                for e in s.get("evidence") or []:
                    evidence.append(e)
                    owner.setdefault(source_key(e["kind"], e["title"], e["content"]), tag)
        budget = int(state.options.get("context_budget_tokens", 4000))
        sources = self.agents._sources(evidence, budget)
        return sources, {s.id: owner.get(source_key(s.kind, s.title, s.content), {}) for s in sources}

    async def _compose(self, state: OrchState, sources: list[Source]) -> str:
        messages = build_messages(
            state.task, sources, [], 1_000_000, sub_questions=[s["task"] for s in state.plan] or None
        )
        return await self._call(
            state,
            messages,
            int(state.options.get("max_tokens") or 1024),
            state.options.get("temperature", 0.2),
        )

    async def _verify(self, state: OrchState, answer: str, sources: list[Source]) -> Any:
        method = str(state.options.get("verify", "lexical"))
        if method == "model":
            try:
                self._check(state, await self._runs(state))
                state.supervisor.model_calls += 1
            except BudgetExhausted:
                method = "lexical"  # no model call left in the shared budget
        return await verify(
            self.agents.models,
            state.org,
            answer,
            {s.id: s.content for s in sources},
            method,
            state.model,
            state.cid,
        )

    async def _answer(
        self, state: OrchState, stop_reason: str | None
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        org, oid = state.org, state.id
        sources, owners = await self._evidence(state)
        verification: dict[str, Any] | None = None
        try:
            if not sources:
                answer = INSUFFICIENT_EVIDENCE  # evidence gate: no model call
            else:
                self._check(state, await self._runs(state))
                answer = await self._compose(state, sources)
                if not is_insufficient(answer) and state.options.get("verify", "lexical") != "off":
                    checked = await self._verify(state, answer, sources)
                    sent_back = [c.sentence for c in checked.unsupported if c.verdict == "unsupported"]
                    if sent_back:  # the verifier sends unsupported claims back to a researcher, once
                        yield "verifier", {"sent_back": sent_back}
                        retried = await self._recheck(state, sent_back)
                        if retried is not None:
                            async for out in retried:
                                yield out
                            sources, owners = await self._evidence(state)
                            self._check(state, await self._runs(state))
                            answer = await self._compose(state, sources)
                            checked = await self._verify(state, answer, sources)
                    verification = {**checked.public(), "sent_back": sent_back}
        except BudgetExhausted as exc:
            stop_reason = stop_reason or exc.reason
            answer, sources = INSUFFICIENT_EVIDENCE, []
        except ProviderError as exc:
            await self._end(state, "failed", f"model_error:{exc.code}")
            yield "error", {"code": exc.code, "message": "The model could not be reached."}
            yield "done", await self.public(org, oid)
            return
        complete = not is_insufficient(answer)
        cited = set(cited_ids(answer)) & {s.id for s in sources} if complete else set()
        citations = []
        for s in sources:
            s.cited = s.id in cited
            if s.cited:
                citations.append({**s.public(), "agent": owners.get(s.id, {})})
        await self.store.update(org, oid, answer=answer, citations=citations, verification=verification)
        yield (
            "answer",
            {
                "content": answer,
                "status": "complete" if complete else "insufficient_evidence",
                "citations": citations,
                "verification": verification,
            },
        )
        await self._end(state, "stopped" if stop_reason else "succeeded", stop_reason)
        yield "done", await self.public(org, oid)

    async def _recheck(
        self, state: OrchState, claims: list[str]
    ) -> AsyncIterator[tuple[str, dict[str, Any]]] | None:
        runs = await self._runs(state)
        try:
            budget = child_budget(state.budgets, state.agent_budgets, total_usage(state.supervisor, runs))
        except BudgetExhausted:
            return None
        listed = "; ".join(c[:200] for c in claims[:4])
        task = f"Find evidence that confirms or corrects these statements: {listed}"
        return self._specialist(state, len(state.plan), "verifier", task[:600], budget)

    # ------------------------------------------------------------------ helpers
    def _check(self, state: OrchState, runs: list[dict[str, Any]]) -> None:
        """Checked in code before every supervisor model call."""
        state.tick()
        left = remaining(state.budgets, total_usage(state.supervisor, runs))
        for key in ("model_calls", "tokens", "seconds"):
            if left[key] <= 0:
                raise BudgetExhausted(f"max_{key}")
        if left["cost"] <= 0:
            raise BudgetExhausted("max_cost_usd")

    async def _call(
        self,
        state: OrchState,
        messages: list[dict[str, str]],
        max_tokens: int | None,
        temperature: float | None = 0.0,
    ) -> str:
        req = ChatRequest(
            model=state.model,
            temperature=temperature,
            max_tokens=max_tokens,
            messages=[ChatMessage(role=m["role"], content=m["content"]) for m in messages],
        )
        state.supervisor.model_calls += 1
        left = remaining(state.budgets, total_usage(state.supervisor, await self._runs(state)))["seconds"]
        try:
            result = await asyncio.wait_for(
                self.agents.models.complete(state.org, req, state.cid), max(left, 0.001)
            )
        except TimeoutError as exc:
            raise BudgetExhausted("max_seconds") from exc
        u = result.get("usage") or {}
        state.supervisor.prompt_tokens += int(u.get("prompt_tokens") or 0)
        state.supervisor.completion_tokens += int(u.get("completion_tokens") or 0)
        state.supervisor.estimated = state.supervisor.estimated or bool(u.get("estimated"))
        state.supervisor.cost_usd += float((result.get("cost") or {}).get("usd") or 0.0)
        return str(result["message"]["content"])

    async def _runs(self, state: OrchState) -> list[dict[str, Any]]:
        return await self.agents.store.orchestration_runs(state.org, state.id)

    def _usage_json(self, state: OrchState, runs: list[dict[str, Any]]) -> dict[str, Any]:
        state.tick()
        return {**total_usage(state.supervisor, runs).as_json(), "supervisor": state.supervisor.as_json()}

    async def _end(self, state: OrchState, status: str, reason: str | None) -> None:
        usage = self._usage_json(state, await self._runs(state))
        await self.store.update(state.org, state.id, status=status, stop_reason=reason, usage=usage)

    async def _load(self, org: UUID, row: dict[str, Any], cid: str) -> OrchState:
        kb = await self.agents.ingestion.get_kb(org, row["knowledge_base_id"])
        if kb is None:
            raise LookupError("knowledge base deleted")
        supervisor = Usage.load((row["usage"] or {}).get("supervisor") or {})
        return OrchState(
            org,
            row["id"],
            kb,
            row["task"],
            row["model"],
            OrchestrationBudgets(**row["budgets"]),
            BudgetsIn(**row["agent_budgets"]),
            row["options"] or {},
            list(row["plan"] or []),
            supervisor,
            cid,
            elapsed_before_ms=supervisor.elapsed_ms,
        )

    async def public(self, org: UUID, oid: UUID) -> dict[str, Any]:
        row = await self.store.get(org, oid)
        assert row is not None
        return orchestration_public(row)

    async def tree(self, org: UUID, oid: UUID) -> dict[str, Any] | None:
        """The execution history: the orchestration, its plan and every agent with its steps."""
        row = await self.store.get(org, oid)
        if row is None:
            return None
        from ai_engine.agents.runner import step_public

        agents = []
        for r in await self.agents.store.orchestration_runs(org, oid):
            steps = await self.agents.store.steps(org, r["id"])
            approval = await self.agents.store.pending_approval(org, r["id"])
            agents.append(
                {
                    **run_public(r),
                    "role": r["role"],
                    "step_index": r["step_index"],
                    "steps": [step_public(s) for s in steps],
                    "pending_approval": None
                    if approval is None
                    else {"id": str(approval["id"]), "tool": approval["tool"], "input": approval["input"]},
                }
            )
        return {**orchestration_public(row), "agents": agents}


def orchestration_public(row: dict[str, Any]) -> dict[str, Any]:
    answer = row["answer"]
    return {
        "id": str(row["id"]),
        "knowledge_base_id": str(row["knowledge_base_id"]),
        "task": row["task"],
        "model": row["model"],
        "status": row["status"],
        "stop_reason": row["stop_reason"],
        "plan": row["plan"],
        "budgets": row["budgets"],
        "agent_budgets": row["agent_budgets"],
        "usage": row["usage"],
        "answer": answer,
        "answer_status": None
        if answer is None
        else ("insufficient_evidence" if is_insufficient(answer) else "complete"),
        "citations": row["citations"],
        "verification": row["verification"],
        "created_at": row["created_at"].isoformat(),
        "finished_at": row["finished_at"].isoformat() if row["finished_at"] else None,
    }
