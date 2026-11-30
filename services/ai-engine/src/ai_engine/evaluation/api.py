"""Internal evaluation API (v0.17): datasets and versions, experiments with comparisons and suggestions,
approval-gated promotions with rollback, and regression gates."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from ai_engine.evaluation.datasets import (
    MAX_CASES,
    DatasetError,
    cases_from_messages,
    parse_import,
    validate_cases,
)
from ai_engine.evaluation.metrics import ALL_METRICS, LOWER_IS_BETTER
from ai_engine.evaluation.optimize import promotable, summarize
from ai_engine.evaluation.runner import Config, EvalBudgets, EvalWorker, ExperimentRunner, fire_gate
from ai_engine.evaluation.store import Duplicate, EvalStore, InvalidSettings
from ai_engine.llm.api import Org, problem
from ai_engine.llm.types import split_model_id
from ai_engine.workflows.api import jsonable, jsonable_dict
from ai_engine.workflows.cron import Cron, CronError

METRIC_INFO = {
    "recall_at_k": "Share of the expected sources/evidence found in the top k passages",
    "precision_at_k": "Relevant passages in the top k, divided by k",
    "mrr": "1 / rank of the first relevant passage (0 when none)",
    "ndcg_at_k": "Rank-aware retrieval quality (binary gains), 1 is ideal",
    "hit_rate": "1 when any of the top k passages is relevant",
    "faithfulness": "Judge: claims supported by the passages (1-5 rubric, scaled to 0-1)",
    "answer_relevance": "Judge: the answer addresses the question (1-5 rubric, scaled to 0-1)",
    "answer_f1": "Word-overlap F1 with the expected answer",
    "citation_correctness": "Share of cited passages that are relevant",
    "refusal_correct": "1 when the system declined exactly when it should have",
    "latency_ms": "Time to the full answer",
    "tokens": "Tokens used (answer and judge)",
    "cost_usd": "Cost reported by the provider (answer and judge)",
}


@dataclass
class EvalContext:
    store: EvalStore
    runner: ExperimentRunner
    worker: EvalWorker | None
    ingestion: Any
    conversations: Any = None  # ConversationStore (cases from conversations)
    workflows: Any = None  # WorkflowStore (workflow configurations)


def ectx(request: Request) -> EvalContext:
    context: EvalContext | None = getattr(request.app.state, "evaluation", None)
    if context is None:
        raise HTTPException(503, "Evaluation is not available (no database configured).")
    return context


Ectx = Annotated[EvalContext, Depends(ectx)]


def actor_of(x_actor: str | None) -> str:
    return (x_actor or "unknown")[:100]


class ImportIn(BaseModel):
    format: Literal["csv", "json"]
    text: str = Field(min_length=1, max_length=1024 * 1024)


class CasesIn(BaseModel):
    """Exactly one source of questions."""

    cases: list[dict[str, Any]] | None = Field(default=None, max_length=MAX_CASES)
    import_: ImportIn | None = Field(default=None, alias="import")
    conversation_ids: list[UUID] | None = Field(default=None, max_length=50)

    model_config = {"populate_by_name": True}


class DatasetIn(CasesIn):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    knowledge_base_id: UUID | None = None


class DatasetPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class VersionIn(CasesIn):
    note: str | None = Field(default=None, max_length=200)


class ExperimentIn(BaseModel):
    dataset_id: UUID
    dataset_version: int | None = Field(default=None, ge=1)  # default: the latest
    name: str = Field(min_length=1, max_length=100)
    configs: list[Config] = Field(min_length=1, max_length=4)
    judge_model: str | None = Field(default=None, min_length=3, max_length=200)
    budgets: EvalBudgets = Field(default_factory=EvalBudgets)

    @field_validator("judge_model")
    @classmethod
    def _qualified(cls, v: str | None) -> str | None:
        if v is not None:
            split_model_id(v)
        return v


class PromotionIn(BaseModel):
    config_index: int = Field(ge=1, le=3)
    reason: str | None = Field(default=None, max_length=500)


class DecisionIn(BaseModel):
    approve: bool


def _thresholds(v: dict[str, float]) -> dict[str, float]:
    unknown = sorted(set(v) - set(ALL_METRICS))
    if unknown:
        raise ValueError(f"unknown metrics: {', '.join(unknown)}")
    if not v:
        raise ValueError("at least one threshold")
    for m, x in v.items():
        if m not in LOWER_IS_BETTER and not 0 <= x <= 1:
            raise ValueError(f"{m} thresholds are between 0 and 1")
        if x < 0:
            raise ValueError("thresholds are not negative")
    return v


class GateIn(BaseModel):
    dataset_id: UUID
    name: str = Field(min_length=1, max_length=100)
    config: Config
    judge_model: str | None = Field(default=None, min_length=3, max_length=200)
    thresholds: dict[str, float] = Field(max_length=len(ALL_METRICS))
    cron: str | None = Field(default=None, max_length=100)

    @field_validator("thresholds")
    @classmethod
    def _t(cls, v: dict[str, float]) -> dict[str, float]:
        return _thresholds(v)


class GatePatch(BaseModel):
    enabled: bool | None = None
    thresholds: dict[str, float] | None = Field(default=None, max_length=len(ALL_METRICS))
    cron: str | None = Field(default=None, max_length=100)

    @field_validator("thresholds")
    @classmethod
    def _t(cls, v: dict[str, float] | None) -> dict[str, float] | None:
        return _thresholds(v) if v is not None else v


async def _cases(c: EvalContext, org: UUID, body: CasesIn) -> list[dict[str, Any]] | JSONResponse:
    given = [x is not None for x in (body.cases, body.import_, body.conversation_ids)]
    if sum(given) != 1:
        return problem(
            422,
            "Invalid request",
            "Give exactly one of cases, import or conversation_ids.",
            "invalid_request",
        )
    try:
        if body.import_ is not None:
            cases = parse_import(body.import_.format, body.import_.text)
        elif body.conversation_ids is not None:
            if c.conversations is None:
                return problem(503, "Unavailable", "Conversations are not available.", "unavailable")
            rows: list[dict[str, Any]] = []
            for conv in body.conversation_ids:
                if await c.conversations.get(org, conv) is None:
                    return problem(404, "Not found", "No such conversation.", "not_found")
                rows += cases_from_messages([dict(m) for m in await c.conversations.messages(org, conv)])
            if not rows:
                return problem(
                    422, "No questions", "These conversations have no answered questions.", "invalid_request"
                )
            cases = validate_cases(rows[:MAX_CASES])
        else:
            cases = validate_cases(body.cases or [])
    except DatasetError as exc:
        return problem(422, "Invalid dataset", str(exc), "invalid_request")
    return [x.model_dump() for x in cases]


def _experiment_public(exp: dict[str, Any], results: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out = dict(exp)
    if results is not None:
        out["results"] = [dict(r) for r in results]
    return jsonable_dict(out)


def build_evaluation_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["evaluation"])

    @router.get("/eval-metrics", response_model=None)
    async def metrics_info() -> dict[str, Any]:
        return {
            "data": [
                {"name": m, "description": METRIC_INFO[m], "lower_is_better": m in LOWER_IS_BETTER}
                for m in ALL_METRICS
            ]
        }

    # ---------------------------------------------------------------- datasets
    @router.get("/eval-datasets", response_model=None)
    async def datasets(org: Org, c: Ectx) -> Response:
        return JSONResponse({"data": [jsonable(dict(r)) for r in await c.store.datasets(org)]})

    @router.post("/eval-datasets", status_code=201, response_model=None)
    async def create_dataset(
        body: DatasetIn, org: Org, c: Ectx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        if body.knowledge_base_id and await c.ingestion.get_kb(org, body.knowledge_base_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        cases = await _cases(c, org, body)
        if isinstance(cases, JSONResponse):
            return cases
        try:
            did = await c.store.create_dataset(
                org, body.name.strip(), body.description, body.knowledge_base_id, cases, actor_of(x_actor)
            )
        except Duplicate:
            return problem(409, "Conflict", "A dataset with this name already exists.", "conflict")
        return JSONResponse(await _dataset_detail(c, org, did), status_code=201)

    async def _dataset_detail(c: EvalContext, org: UUID, did: UUID, version: int | None = None) -> Any:
        ds = await c.store.dataset(org, did)
        if ds is None:
            return None
        v = await c.store.version(org, did, version)
        return jsonable_dict(
            {
                **dict(ds),
                "version": dict(v) if v else None,
                "versions": [dict(x) for x in await c.store.versions(org, did)],
            }
        )

    @router.get("/eval-datasets/{did}", response_model=None)
    async def get_dataset(did: UUID, org: Org, c: Ectx) -> Response:
        detail = await _dataset_detail(c, org, did)
        if detail is None:
            return problem(404, "Not found", "No such dataset.", "not_found")
        return JSONResponse(detail)

    @router.get("/eval-datasets/{did}/versions/{version}", response_model=None)
    async def get_version(did: UUID, version: int, org: Org, c: Ectx) -> Response:
        detail = await _dataset_detail(c, org, did, version)
        if detail is None or detail["version"] is None:
            return problem(404, "Not found", "No such dataset version.", "not_found")
        return JSONResponse(detail)

    @router.patch("/eval-datasets/{did}", response_model=None)
    async def update_dataset(did: UUID, body: DatasetPatch, org: Org, c: Ectx) -> Response:
        try:
            ok = await c.store.update_dataset(
                org, did, body.name.strip() if body.name else None, body.description
            )
        except Duplicate:
            return problem(409, "Conflict", "A dataset with this name already exists.", "conflict")
        if not ok:
            return problem(404, "Not found", "No such dataset.", "not_found")
        return JSONResponse(await _dataset_detail(c, org, did))

    @router.delete("/eval-datasets/{did}", status_code=204, response_model=None)
    async def delete_dataset(did: UUID, org: Org, c: Ectx) -> Response:
        if not await c.store.delete_dataset(org, did):
            return problem(404, "Not found", "No such dataset.", "not_found")
        return Response(status_code=204)

    @router.post("/eval-datasets/{did}/versions", status_code=201, response_model=None)
    async def add_version(
        did: UUID, body: VersionIn, org: Org, c: Ectx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        if await c.store.dataset(org, did) is None:
            return problem(404, "Not found", "No such dataset.", "not_found")
        cases = await _cases(c, org, body)
        if isinstance(cases, JSONResponse):
            return cases
        row = await c.store.add_version(org, did, cases, body.note, actor_of(x_actor))
        if row is None:
            return problem(404, "Not found", "No such dataset.", "not_found")
        return JSONResponse(await _dataset_detail(c, org, did, int(row["version"])), status_code=201)

    # ---------------------------------------------------------------- experiments
    async def _check_configs(
        c: EvalContext, org: UUID, configs: list[Config], ds: dict[str, Any]
    ) -> str | None:
        for i, cfg in enumerate(configs, start=1):
            if cfg.kind == "rag":
                kb = cfg.knowledge_base_id or ds.get("knowledge_base_id")
                if kb is None:
                    return f"configuration {i} has no knowledge base (set one on it or on the dataset)"
                if await c.ingestion.get_kb(org, UUID(str(kb))) is None:
                    return f"configuration {i}: no such knowledge base"
            else:
                if c.workflows is None:
                    return "workflows are not available"
                assert cfg.workflow_id is not None
                versions = await c.workflows.versions(org, cfg.workflow_id)
                if not any(
                    v["version"] == cfg.workflow_version and v["state"] == "published" for v in versions
                ):
                    return f"configuration {i}: no such published workflow version"
        return None

    @router.get("/eval-experiments", response_model=None)
    async def experiments(org: Org, c: Ectx, dataset_id: UUID | None = None) -> Response:
        return JSONResponse({"data": [jsonable(dict(r)) for r in await c.store.experiments(org, dataset_id)]})

    @router.post("/eval-experiments", status_code=202, response_model=None)
    async def create_experiment(
        body: ExperimentIn, org: Org, c: Ectx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        ds = await c.store.dataset(org, body.dataset_id)
        if ds is None:
            return problem(404, "Not found", "No such dataset.", "not_found")
        version = await c.store.version(org, body.dataset_id, body.dataset_version)
        if version is None:
            return problem(404, "Not found", "No such dataset version.", "not_found")
        problem_text = await _check_configs(c, org, body.configs, ds)
        if problem_text:
            return problem(422, "Invalid configuration", problem_text, "invalid_request")
        for i, cfg in enumerate(body.configs):
            if not cfg.label:
                cfg.label = "Baseline" if i == 0 else f"Config {i + 1}"
        exp = await c.store.create_experiment(
            org,
            version["id"],
            body.name.strip(),
            [cfg.model_dump(mode="json") for cfg in body.configs],
            body.judge_model,
            body.budgets.model_dump(),
            actor_of(x_actor),
        )
        if c.worker is not None:
            c.worker.wake()
        return JSONResponse(_experiment_public(exp), status_code=202)

    @router.get("/eval-experiments/{eid}", response_model=None)
    async def get_experiment(eid: UUID, org: Org, c: Ectx) -> Response:
        exp = await c.store.experiment(org, eid)
        if exp is None:
            return problem(404, "Not found", "No such experiment.", "not_found")
        results = await c.store.results(org, eid)
        out: dict[str, Any] = dict(exp)
        if out["summary"] is None:  # still running: summarize what is stored so far
            version = await c.store.version_by_id(org, exp["dataset_version_id"])
            gate = await c.store.gate(org, exp["gate_id"]) if exp.get("gate_id") else None
            ds = await c.store.dataset(org, exp["dataset_id"])
            live = summarize(
                list(exp["configs"]),
                results,
                len(version["cases"]) if version else 0,
                dict(gate["thresholds"]) if gate else None,
                str(ds["knowledge_base_id"]) if ds and ds.get("knowledge_base_id") else None,
            )
            out["summary"] = live | {"partial": True}
        version = await c.store.version_by_id(org, exp["dataset_version_id"])
        out["cases"] = version["cases"] if version else []
        return JSONResponse(_experiment_public(out, results))

    @router.post("/eval-experiments/{eid}/stop", response_model=None)
    async def stop(eid: UUID, org: Org, c: Ectx) -> Response:
        if not await c.store.set_status_if(org, eid, "stopped", ("queued", "running")):
            return problem(409, "Conflict", "The experiment is not running.", "conflict")
        return JSONResponse({"id": str(eid), "status": "stopped"})

    @router.post("/eval-experiments/{eid}/promotions", status_code=201, response_model=None)
    async def promote(
        eid: UUID, body: PromotionIn, org: Org, c: Ectx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        exp = await c.store.experiment(org, eid)
        if exp is None:
            return problem(404, "Not found", "No such experiment.", "not_found")
        if exp["status"] != "completed":
            return problem(409, "Conflict", "Only completed experiments can be promoted.", "conflict")
        configs = list(exp["configs"])
        if body.config_index >= len(configs):
            return problem(422, "Invalid request", "No such configuration.", "invalid_request")
        config = dict(configs[body.config_index])
        ds = await c.store.dataset(org, exp["dataset_id"])
        if not config.get("knowledge_base_id") and ds and ds.get("knowledge_base_id"):
            config["knowledge_base_id"] = str(ds["knowledge_base_id"])
        settings = promotable(config)
        if settings is None:
            return problem(
                422,
                "Not promotable",
                "Only RAG configurations with a knowledge base can be promoted (workflow versions are "
                "published in the Workflow Builder).",
                "invalid_request",
            )
        try:
            row = await c.store.request_promotion(
                org,
                UUID(str(config["knowledge_base_id"])),
                eid,
                body.config_index,
                settings,
                body.reason,
                actor_of(x_actor),
            )
        except Duplicate:
            return problem(
                409,
                "Conflict",
                "This knowledge base already has a promotion waiting for a decision.",
                "conflict",
            )
        return JSONResponse(jsonable_dict(dict(row)), status_code=201)

    # ---------------------------------------------------------------- promotions
    @router.get("/eval-promotions", response_model=None)
    async def promotions(org: Org, c: Ectx, knowledge_base_id: UUID | None = None) -> Response:
        return JSONResponse(
            {"data": [jsonable(dict(r)) for r in await c.store.promotions(org, knowledge_base_id)]}
        )

    @router.post("/eval-promotions/{pid}/decision", response_model=None)
    async def decide(
        pid: UUID, body: DecisionIn, org: Org, c: Ectx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        try:
            row = await c.store.decide_promotion(org, pid, body.approve, actor_of(x_actor))
        except InvalidSettings as exc:
            return problem(422, "Cannot apply", str(exc), "invalid_request")
        if row is None:
            return problem(409, "Conflict", "No pending promotion with this id.", "conflict")
        return JSONResponse(jsonable_dict(dict(row)))

    @router.post("/eval-promotions/{pid}/rollback", response_model=None)
    async def rollback(
        pid: UUID, org: Org, c: Ectx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        try:
            row = await c.store.rollback_promotion(org, pid, actor_of(x_actor))
        except InvalidSettings as exc:
            return problem(422, "Cannot apply", str(exc), "invalid_request")
        if row is None:
            return problem(409, "Conflict", "No approved promotion with this id.", "conflict")
        if row == "not_latest":
            return problem(
                409,
                "Conflict",
                "Only the knowledge base's most recent approved promotion can be rolled back.",
                "conflict",
            )
        assert isinstance(row, dict)
        return JSONResponse(jsonable_dict(dict(row)))

    # ---------------------------------------------------------------- gates
    def _next_run(cron: str | None) -> datetime | None:
        return Cron(cron).next_after(datetime.now(UTC)) if cron else None

    @router.get("/eval-gates", response_model=None)
    async def gates(org: Org, c: Ectx) -> Response:
        return JSONResponse({"data": [jsonable(dict(r)) for r in await c.store.gates(org)]})

    @router.post("/eval-gates", status_code=201, response_model=None)
    async def create_gate(
        body: GateIn, org: Org, c: Ectx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        ds = await c.store.dataset(org, body.dataset_id)
        if ds is None:
            return problem(404, "Not found", "No such dataset.", "not_found")
        problem_text = await _check_configs(c, org, [body.config], ds)
        if problem_text:
            return problem(422, "Invalid configuration", problem_text, "invalid_request")
        try:
            nxt = _next_run(body.cron)
        except CronError as exc:
            return problem(422, "Invalid schedule", str(exc), "invalid_request")
        if body.judge_model:
            try:
                split_model_id(body.judge_model)
            except ValueError:
                return problem(422, "Invalid request", "The judge model is not valid.", "invalid_request")
        if not body.config.label:
            body.config.label = "Gate"
        try:
            row = await c.store.create_gate(
                org,
                body.dataset_id,
                body.name.strip(),
                body.config.model_dump(mode="json"),
                body.judge_model,
                body.thresholds,
                body.cron,
                nxt,
                actor_of(x_actor),
            )
        except Duplicate:
            return problem(409, "Conflict", "A gate with this name already exists.", "conflict")
        return JSONResponse(jsonable_dict(dict(row)), status_code=201)

    @router.get("/eval-gates/{gid}", response_model=None)
    async def get_gate(gid: UUID, org: Org, c: Ectx) -> Response:
        gate = await c.store.gate(org, gid)
        if gate is None:
            return problem(404, "Not found", "No such gate.", "not_found")
        out = dict(gate)
        last = (
            await c.store.experiment(org, gate["last_experiment_id"]) if gate["last_experiment_id"] else None
        )
        out["last_experiment"] = (
            {
                "id": last["id"],
                "status": last["status"],
                "finished_at": last["finished_at"],
                "verdict": (last["summary"] or {}).get("gate"),
            }
            if last
            else None
        )
        return JSONResponse(jsonable_dict(out))

    @router.patch("/eval-gates/{gid}", response_model=None)
    async def update_gate(gid: UUID, body: GatePatch, org: Org, c: Ectx) -> Response:
        changes = body.model_dump(exclude_unset=True)
        if not changes:
            return problem(422, "Invalid request", "Nothing to change.", "invalid_request")
        if "cron" in changes:
            try:
                changes["next_run_at"] = _next_run(changes["cron"])
            except CronError as exc:
                return problem(422, "Invalid schedule", str(exc), "invalid_request")
        if changes.get("enabled") is None:
            changes.pop("enabled", None)
        row = await c.store.update_gate(org, gid, **changes) if changes else None
        if row is None:
            return problem(404, "Not found", "No such gate.", "not_found")
        return JSONResponse(jsonable_dict(dict(row)))

    @router.delete("/eval-gates/{gid}", status_code=204, response_model=None)
    async def delete_gate(gid: UUID, org: Org, c: Ectx) -> Response:
        if not await c.store.delete_gate(org, gid):
            return problem(404, "Not found", "No such gate.", "not_found")
        return Response(status_code=204)

    @router.post("/eval-gates/{gid}/runs", status_code=202, response_model=None)
    async def run_gate(
        gid: UUID, org: Org, c: Ectx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        gate = await c.store.gate(org, gid)
        if gate is None:
            return problem(404, "Not found", "No such gate.", "not_found")
        try:
            Config.model_validate(gate["config"])
        except ValidationError:
            return problem(
                422,
                "Invalid configuration",
                "The gate's configuration is no longer valid.",
                "invalid_request",
            )
        exp = await fire_gate(c.store, org, gid, actor_of(x_actor))
        if exp is None:
            return problem(404, "Not found", "The gate's dataset has no version.", "not_found")
        if c.worker is not None:
            c.worker.wake()
        return JSONResponse(_experiment_public(exp), status_code=202)

    return router
