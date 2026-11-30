"""Experiment execution (v0.17): every (configuration, question) pair is answered, measured and stored before
the next one starts, so an experiment resumes after a restart without repeating work. Budgets are shared by
the whole experiment and checked in code before every pair."""

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from ai_engine.evaluation import metrics as M
from ai_engine.evaluation.datasets import Case
from ai_engine.evaluation.judge import judge
from ai_engine.evaluation.optimize import summarize
from ai_engine.llm.types import split_model_id
from ai_engine.retrieval.schemas import StrategyName
from ai_engine.workflows.cron import Cron, CronError

log = logging.getLogger(__name__)

OUTPUT_ANSWER_CHARS = 4000
OUTPUT_EXCERPT_CHARS = 300


class PromptChoice(BaseModel):
    id: UUID
    version: int | None = Field(default=None, ge=1)


class Config(BaseModel):
    """One configuration under test. RAG configurations answer through the normal chat pipeline; workflow
    configurations run a published workflow version with {"question": ...} as input."""

    label: str = Field(default="", max_length=40)
    kind: Literal["rag", "workflow"] = "rag"
    knowledge_base_id: UUID | None = None  # default: the dataset's knowledge base
    strategy: StrategyName | None = None
    k: int = Field(default=5, ge=1, le=20)
    min_score: float = Field(default=0.25, ge=0, le=1)
    model: str | None = Field(default=None, min_length=3, max_length=200)
    prompt: PromptChoice | None = None  # a stored prompt rendered with {{question}}
    corrective: Literal["off", "auto"] = "auto"
    temperature: float = Field(default=0.0, ge=0, le=2)
    workflow_id: UUID | None = None
    workflow_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _consistent(self) -> "Config":
        if self.kind == "rag":
            if not self.model:
                raise ValueError("a RAG configuration needs a model")
            split_model_id(self.model)
        elif not self.workflow_id or not self.workflow_version:
            raise ValueError("a workflow configuration needs workflow_id and workflow_version")
        return self


class EvalBudgets(BaseModel):
    """Shared by the whole experiment (all configurations and questions)."""

    max_pairs: int = Field(default=2000, ge=1, le=2000)
    max_model_calls: int = Field(default=4000, ge=1, le=10_000)
    max_tokens: int = Field(default=4_000_000, ge=1_000, le=20_000_000)
    max_cost_usd: float = Field(default=5.0, ge=0, le=500)
    max_seconds: int = Field(default=3600, ge=10, le=24 * 3600)


@dataclass
class EvalDeps:
    store: Any  # EvalStore
    ingestion: Any  # IngestionStore (knowledge bases)
    rag: Any = None  # RagService
    models: Any = None  # ModelService (judge)
    prompts: Any = None  # PromptStore
    workflows: Any = None  # WorkflowStore
    engine: Any = None  # WorkflowEngine


@dataclass
class Used:
    model_calls: int = 0
    tokens: int = 0
    cost_usd: float = 0.0

    def add(self, u: dict[str, Any]) -> None:
        self.model_calls += int(u.get("model_calls") or 0)
        self.tokens += int(u.get("tokens") or 0)
        self.cost_usd += float(u.get("cost_usd") or 0)

    def over(self, b: EvalBudgets) -> str | None:
        if self.model_calls >= b.max_model_calls:
            return "model calls"
        if self.tokens >= b.max_tokens:
            return "tokens"
        if b.max_cost_usd and self.cost_usd >= b.max_cost_usd:
            return "cost"
        return None


def usage_of(result: dict[str, Any] | None, calls: int = 1) -> dict[str, Any]:
    if not result:
        return {"model_calls": 0, "tokens": 0, "cost_usd": 0.0}
    raw = result.get("usage")
    u: dict[str, Any] = raw if isinstance(raw, dict) else {}
    tokens = int(u.get("total_tokens") or 0) or int(u.get("prompt_tokens") or 0) + int(
        u.get("completion_tokens") or 0
    )
    cost = result.get("cost") if isinstance(result.get("cost"), dict) else u.get("cost")
    usd = float((cost or {}).get("usd") or 0) if isinstance(cost, dict) else float(u.get("cost_usd") or 0)
    return {"model_calls": int(u.get("model_calls") or calls), "tokens": tokens, "cost_usd": usd}


class PairError(Exception):
    """A client-safe reason why one (configuration, question) pair could not be evaluated."""


class ExperimentRunner:
    def __init__(self, deps: EvalDeps) -> None:
        self.d = deps

    async def execute(self, org: UUID, eid: UUID, cid: str = "") -> str:
        """Run (or continue) an experiment until it finishes, runs out of budget or is stopped."""
        store = self.d.store
        exp = await store.experiment(org, eid)
        if exp is None:
            return "missing"
        if exp["status"] in ("completed", "failed", "stopped"):
            return str(exp["status"])
        version = await store.version_by_id(org, exp["dataset_version_id"])
        dataset = await store.dataset(org, exp["dataset_id"])
        if version is None or dataset is None:
            await store.update_experiment(org, eid, status="failed", error="The dataset no longer exists.")
            return "failed"
        cases = [Case.model_validate(c) for c in version["cases"]]
        configs = [Config.model_validate(c) for c in exp["configs"]]
        budgets = EvalBudgets.model_validate(exp["budgets"] or {})
        gate = await store.gate(org, exp["gate_id"]) if exp.get("gate_id") else None
        thresholds = dict(gate["thresholds"]) if gate else None

        results = await store.results(org, eid)
        done = {(int(r["config_index"]), int(r["case_index"])) for r in results}
        used = Used()
        for r in results:
            used.add(r.get("usage") or {})
        started = time.monotonic()
        stop_reason: str | None = None
        pairs = [(ci, qi) for qi in range(len(cases)) for ci in range(len(configs))]
        if len(pairs) > budgets.max_pairs:
            pairs = pairs[: budgets.max_pairs]
            stop_reason = "the question limit"
        for ci, qi in pairs:
            if (ci, qi) in done:
                continue
            if await store.status(org, eid) == "stopped":
                return "stopped"
            if (over := used.over(budgets)) is not None:
                stop_reason = over
                break
            if time.monotonic() - started > budgets.max_seconds:
                stop_reason = "time"
                break
            status, output, metrics, usage, ms = await self._pair(
                org, configs[ci], dataset, cases[qi], exp.get("judge_model"), cid
            )
            used.add(usage)
            await store.save_result(org, eid, ci, qi, status, output, metrics, usage, ms)

        results = await store.results(org, eid)
        summary = summarize(
            [c.model_dump(mode="json") for c in configs],
            results,
            len(cases),
            thresholds,
            str(dataset["knowledge_base_id"]) if dataset.get("knowledge_base_id") else None,
        )
        summary["used"] = {"model_calls": used.model_calls, "tokens": used.tokens, "cost_usd": used.cost_usd}
        if stop_reason:
            summary["stopped_by_budget"] = stop_reason
        if not await store.set_status_if(org, eid, "completed", ("running", "queued")):
            return await store.status(org, eid) or "missing"
        await store.update_experiment(org, eid, summary=summary)
        return "completed"

    # ---------------------------------------------------------------- one pair
    async def _pair(
        self,
        org: UUID,
        config: Config,
        dataset: dict[str, Any],
        case: Case,
        judge_model: str | None,
        cid: str,
    ) -> tuple[str, dict[str, Any], dict[str, Any], dict[str, Any], int]:
        start = time.perf_counter()
        try:
            if config.kind == "workflow":
                answer = await self._workflow_answer(org, config, case)
            else:
                answer = await self._rag_answer(org, config, dataset, case, cid)
        except PairError as exc:
            ms = int((time.perf_counter() - start) * 1000)
            return "error", {"error": str(exc)}, {"latency_ms": ms}, {}, ms
        ms = int((time.perf_counter() - start) * 1000)
        usage = answer["usage"]
        labels = case.labels()
        hits: list[dict[str, Any]] = answer["sources"]
        rel = M.relevance(hits, labels)
        k = config.k
        metrics: dict[str, Any] = {
            "latency_ms": ms,
            "tokens": usage.get("tokens") or None,
            "cost_usd": usage.get("cost_usd") if usage.get("cost_usd") else None,
            "answer_f1": M.answer_f1(answer["text"], case.expected_answer)
            if answer["status"] == "complete"
            else (0.0 if case.expected_answer else None),
            "citation_correctness": M.citation_correctness(answer["citations"], labels),
            "refusal_correct": M.refusal_correct(answer["status"], case.should_refuse),
        }
        if answer["retrieval"]:
            metrics |= {
                "recall_at_k": M.recall_at_k(rel, labels, k),
                "precision_at_k": M.precision_at_k(rel, labels, k),
                "mrr": M.mrr(rel, labels),
                "ndcg_at_k": M.ndcg_at_k(rel, labels, k),
                "hit_rate": M.hit_rate(rel, labels, k),
            }
        verdict_out = None
        if judge_model and answer["status"] == "complete" and answer["text"].strip():
            verdict, raw = await judge(
                self.d.models,
                org,
                judge_model,
                case.question,
                [str(h.get("excerpt") or "") for h in hits],
                answer["text"],
                cid,
            )
            judge_usage = usage_of(raw)
            usage = {
                "model_calls": int(usage.get("model_calls") or 0) + judge_usage["model_calls"],
                "tokens": int(usage.get("tokens") or 0) + judge_usage["tokens"],
                "cost_usd": float(usage.get("cost_usd") or 0) + judge_usage["cost_usd"],
            }
            if verdict is not None:
                metrics["faithfulness"] = verdict.faithfulness
                metrics["answer_relevance"] = verdict.relevance
                verdict_out = verdict.public()
            else:
                verdict_out = {"error": "the judge gave no valid verdict"}
        output = {
            "answer": answer["text"][:OUTPUT_ANSWER_CHARS],
            "status": answer["status"],
            "retrieved": [
                {
                    "rank": i,
                    "title": h.get("title"),
                    "excerpt": str(h.get("excerpt") or "")[:OUTPUT_EXCERPT_CHARS],
                    "score": h.get("score"),
                    "relevant": bool(r),
                    "matched": sorted(r),
                }
                for i, (h, r) in enumerate(zip(hits, rel, strict=False), start=1)
            ],
            "citations": [c.get("title") for c in answer["citations"]],
            "judge": verdict_out,
        }
        return "ok", output, {k_: v for k_, v in metrics.items() if v is not None}, usage, ms

    async def _rag_answer(
        self, org: UUID, config: Config, dataset: dict[str, Any], case: Case, cid: str
    ) -> dict[str, Any]:
        from ai_engine.rag.service import ChatTurn, collect

        kb_id = config.knowledge_base_id or dataset.get("knowledge_base_id")
        if kb_id is None:
            raise PairError("no knowledge base: set one on the dataset or the configuration")
        kb = await self.d.ingestion.get_kb(org, UUID(str(kb_id)))
        if kb is None:
            raise PairError("the knowledge base does not exist")
        message = case.question
        if config.prompt is not None:
            from ai_engine.prompts.api import PromptError, PromptRef, resolve

            try:
                message = await resolve(
                    self.d.prompts,
                    org,
                    PromptRef(
                        id=config.prompt.id,
                        version=config.prompt.version,
                        variables={"question": case.question},
                    ),
                )
            except PromptError as exc:
                raise PairError(f"the prompt could not be used: {exc.detail}") from None
        turn = ChatTurn(
            knowledge_base=dict(kb),
            message=message,
            model=str(config.model),
            k=config.k,
            min_score=config.min_score,
            strategy=config.strategy,
            corrective=config.corrective,
            temperature=config.temperature,
            memory="off",
            user="evaluation",
        )
        result = await collect(self.d.rag.chat(org, turn, cid))
        conv = result.get("conversation_id")
        if conv:  # evaluation answers are not kept as conversations
            with contextlib.suppress(Exception):
                await self.d.rag.conversations.delete(org, UUID(str(conv)))
        if result.get("status") == "error":
            raise PairError("the answer could not be generated")
        citations = [c for c in result.get("citations") or [] if isinstance(c, dict) and c.get("cited", True)]
        return {
            "text": str(result.get("answer") or ""),
            "status": str(result.get("status") or "complete"),
            "sources": [s for s in result.get("sources") or [] if isinstance(s, dict)],
            "citations": citations,
            "usage": usage_of(result) if result.get("usage") else {"model_calls": 1},
            "retrieval": True,
        }

    async def _workflow_answer(self, org: UUID, config: Config, case: Case) -> dict[str, Any]:
        if self.d.workflows is None or self.d.engine is None:
            raise PairError("workflows are not available")
        wstore = self.d.workflows
        assert config.workflow_id is not None
        versions = await wstore.versions(org, config.workflow_id)
        version = next(
            (v for v in versions if v["version"] == config.workflow_version and v["state"] == "published"),
            None,
        )
        if version is None:
            raise PairError("no such published workflow version")
        run_id = await wstore.create_run(
            org,
            config.workflow_id,
            version["id"],
            "api",
            {"question": case.question},
            {},
            "evaluation",
        )
        # run it here, not in the workflow worker: take it out of the queue first
        if not await wstore.set_status_if(org, run_id, "running", ("queued",)):
            raise PairError("the workflow run could not be started")
        status = await self.d.engine.execute(org, run_id)
        run = await wstore.run(org, run_id)
        if status != "succeeded" or run is None:
            if status == "awaiting_approval":
                with contextlib.suppress(Exception):
                    await wstore.set_status_if(org, run_id, "stopped", ("awaiting_approval",))
                raise PairError(
                    "the workflow paused for an approval (approvals are not given in evaluations)"
                )
            raise PairError("the workflow run did not succeed")
        out = run.get("output")
        text, citations = "", []
        if isinstance(out, dict):
            value = out.get("value", out)
            if isinstance(value, dict):
                text = str(value.get("text") or value.get("answer") or "")
                citations = [c for c in value.get("citations") or [] if isinstance(c, dict)]
            else:
                text = str(value or "")
        elif out is not None:
            text = str(out)
        usage = run.get("usage") or {}
        return {
            "text": text,
            "status": "complete" if text.strip() else "insufficient_evidence",
            "sources": [],
            "citations": citations,
            "usage": {
                "model_calls": int(usage.get("model_calls") or 0),
                "tokens": int(usage.get("tokens") or 0),
                "cost_usd": float(usage.get("cost_usd") or 0),
            },
            "retrieval": False,
        }


async def fire_gate(store: Any, org: UUID, gate_id: UUID, actor: str = "schedule") -> dict[str, Any] | None:
    """Start an experiment for a gate (on demand or from its schedule) and set its next run time."""
    gate = await store.gate(org, gate_id)
    if gate is None:
        return None
    version = await store.version(org, gate["dataset_id"])
    if version is None:
        return None
    exp = await store.create_experiment(
        org,
        version["id"],
        f"Gate: {gate['name']}"[:100],
        [dict(gate["config"])],
        gate["judge_model"],
        EvalBudgets().model_dump(),
        actor,
        gate_id=gate_id,
    )
    changes: dict[str, Any] = {"last_experiment_id": exp["id"]}
    if gate["cron"]:
        try:
            changes["next_run_at"] = Cron(gate["cron"]).next_after(datetime.now(UTC))
        except CronError:
            changes["enabled"] = False
    await store.update_gate(org, gate_id, **changes)
    out: dict[str, Any] = exp
    return out


class EvalWorker:
    """Background execution of experiments and scheduled gates; resumes orphaned experiments."""

    def __init__(
        self,
        runner: ExperimentRunner,
        store: Any,
        workers: int = 1,
        poll_seconds: float = 1.0,
        stale_seconds: int = 300,
    ) -> None:
        self.runner = runner
        self.store = store
        self.workers = workers
        self.poll_seconds = poll_seconds
        self.stale_seconds = stale_seconds
        self._tasks: list[asyncio.Task[None]] = []
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def start(self) -> None:
        self._tasks = [asyncio.create_task(self._loop()) for _ in range(self.workers)]
        self._tasks.append(asyncio.create_task(self._gates()))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    async def run_once(self) -> bool:
        claimed = await self.store.claim_experiment(self.stale_seconds)
        if claimed is None:
            return False
        org, eid = claimed
        beat = asyncio.create_task(self._beat(org, eid))
        try:
            await self.runner.execute(org, eid)
        except Exception:
            log.exception("experiment failed unexpectedly")
            with contextlib.suppress(Exception):
                await self.store.update_experiment(
                    org, eid, status="failed", error="The experiment failed unexpectedly."
                )
        finally:
            beat.cancel()
        return True

    async def fire_due(self) -> int:
        due = await self.store.claim_gates(20)
        for org, gid in due:
            try:
                await fire_gate(self.store, org, gid)
            except Exception:
                log.exception("scheduled evaluation gate failed")
        if due:
            self.wake()
        return len(due)

    async def _beat(self, org: UUID, eid: UUID) -> None:
        while True:
            await asyncio.sleep(max(5, self.stale_seconds // 5))
            with contextlib.suppress(Exception):
                await self.store.heartbeat(org, eid)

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
                log.exception("evaluation worker loop error")
                await asyncio.sleep(self.poll_seconds)

    async def _gates(self) -> None:
        while True:
            try:
                await self.fire_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("evaluation gate loop error")
            await asyncio.sleep(30)
