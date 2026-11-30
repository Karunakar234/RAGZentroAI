"""Internal workflow API (v0.16): workflows, drafts and published versions, test and real runs, approvals,
schedules and signed webhooks."""

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ai_engine.llm.api import Org, problem
from ai_engine.llm.secrets import SecretBox, SecretsUnavailable
from ai_engine.workflows.cron import Cron, CronError
from ai_engine.workflows.engine import WorkflowBudgets, WorkflowEngine, WorkflowWorker
from ai_engine.workflows.graph import diff, validate
from ai_engine.workflows.store import Duplicate, WorkflowStore
from ai_engine.workflows.templates import TEMPLATES, instantiate, public

WEBHOOK_WINDOW_SECONDS = 300
MAX_WEBHOOK_BODY = 256 * 1024
MAX_INPUT_BYTES = 64 * 1024


@dataclass
class WorkflowContext:
    store: WorkflowStore
    engine: WorkflowEngine
    worker: WorkflowWorker | None
    box: SecretBox
    ingestion: Any


def wctx(request: Request) -> WorkflowContext:
    context: WorkflowContext | None = getattr(request.app.state, "workflows", None)
    if context is None:
        raise HTTPException(503, "Workflows are not available (no database configured).")
    return context


Wctx = Annotated[WorkflowContext, Depends(wctx)]


def actor_of(x_actor: str | None) -> str:
    return (x_actor or "unknown")[:100]


class TemplateRef(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9-]{1,40}$")
    knowledge_base_id: UUID
    model: str = Field(min_length=3, max_length=200)


class WorkflowIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    graph: dict[str, Any] | None = None
    template: TemplateRef | None = None


class WorkflowPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class DraftIn(BaseModel):
    graph: dict[str, Any]


class PublishIn(BaseModel):
    note: str | None = Field(default=None, max_length=200)


class RollbackIn(BaseModel):
    version: int = Field(ge=1)


class RunIn(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    budgets: WorkflowBudgets = Field(default_factory=WorkflowBudgets)
    test: bool = False  # run the current draft (from the editor)
    trigger: Literal["manual", "api"] = "api"


class DecisionIn(BaseModel):
    approve: bool


class TriggerIn(BaseModel):
    kind: Literal["schedule", "webhook"]
    cron: str | None = Field(default=None, max_length=100)
    input: dict[str, Any] = Field(default_factory=dict)


class TriggerPatch(BaseModel):
    enabled: bool


def jsonable(value: Any) -> Any:
    """Deep conversion of rows (UUIDs, datetimes, bytes are never returned) to JSON values."""
    return json.loads(
        json.dumps(value, default=lambda v: v.isoformat() if hasattr(v, "isoformat") else str(v))
    )


def jsonable_dict(value: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = jsonable(value)
    return out


def _size_ok(value: Any, limit: int) -> bool:
    return len(json.dumps(value, default=str)) <= limit


def problems_public(problems: list[Any]) -> list[dict[str, Any]]:
    return [p.model_dump() for p in problems]


def run_public(run: dict[str, Any]) -> dict[str, Any]:
    return jsonable_dict(dict(run))


async def start_run(
    c: WorkflowContext,
    org: UUID,
    wid: UUID,
    trigger: str,
    input_: dict[str, Any],
    budgets: WorkflowBudgets,
    actor: str,
    test: bool = False,
) -> UUID | None:
    """Queue a run of the published version (or the draft, for a test run). None when there is nothing to run."""
    version = await (c.store.draft(org, wid) if test else c.store.latest_published(org, wid))
    if version is None:
        return None
    run_id = await c.store.create_run(
        org, wid, version["id"], "test" if test else trigger, input_, budgets.model_dump(), actor
    )
    if c.worker is not None:
        c.worker.wake()
    return run_id


async def fire_schedule(c: WorkflowContext, org: UUID, trigger_id: UUID) -> None:
    """Called by the worker for a claimed, due schedule: queue a run and set the next fire time."""
    t = await c.store.trigger(org, trigger_id)
    if t is None or not t["enabled"] or t["kind"] != "schedule":
        return
    now = datetime.now(UTC)
    try:
        nxt = Cron(t["cron"]).next_after(now)
    except CronError:
        await c.store.set_trigger(org, trigger_id, enabled=False)
        return
    await start_run(
        c, org, t["workflow_id"], "schedule", dict(t["input"] or {}), WorkflowBudgets(), "schedule"
    )
    await c.store.set_trigger(org, trigger_id, next_run_at=nxt, last_fired_at=now)


def signature(secret: str, timestamp: str, body: bytes) -> str:
    """`sha256=<hex HMAC-SHA256 of "<timestamp>.<body>">` (the format senders must produce)."""
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def trigger_public(t: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in dict(t).items() if k not in ("secret_ciphertext", "secret_nonce")}
    if t["kind"] == "webhook":
        out["path"] = f"/api/v1/hooks/{{organization}}/{t['id']}"
    return jsonable_dict(out)


def build_workflow_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["workflows"])

    @router.get("/workflow-templates", response_model=None)
    async def templates() -> dict[str, Any]:
        return {"data": public()}

    @router.get("/workflows", response_model=None)
    async def list_(org: Org, c: Wctx) -> Response:
        return JSONResponse({"data": [jsonable(dict(r)) for r in await c.store.list_workflows(org)]})

    @router.post("/workflows", status_code=201, response_model=None)
    async def create(
        body: WorkflowIn, org: Org, c: Wctx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        if body.template is not None:
            if body.template.key not in TEMPLATES:
                return problem(404, "Not found", "No such template.", "not_found")
            if await c.ingestion.get_kb(org, body.template.knowledge_base_id) is None:
                return problem(404, "Not found", "No such knowledge base.", "not_found")
            graph = instantiate(body.template.key, str(body.template.knowledge_base_id), body.template.model)
        else:
            graph = body.graph or {
                "nodes": [{"id": "start", "type": "trigger", "config": {}, "position": {"x": 0, "y": 0}}],
                "edges": [],
            }
        if not _size_ok(graph, 512 * 1024):
            return problem(413, "Too large", "The workflow graph is too large.", "too_large")
        try:
            wid = await c.store.create(org, body.name.strip(), body.description, graph, actor_of(x_actor))
        except Duplicate:
            return problem(409, "Conflict", "A workflow with this name already exists.", "conflict")
        return JSONResponse(await _detail(c, org, wid), status_code=201)

    async def _detail(c: WorkflowContext, org: UUID, wid: UUID) -> dict[str, Any]:
        wf = await c.store.get(org, wid)
        assert wf is not None
        versions = await c.store.versions(org, wid)
        draft = next((v for v in versions if v["state"] == "draft"), None)
        _, problems = validate(draft["graph"]) if draft else (None, [])
        return jsonable_dict(
            {
                **dict(wf),
                "draft": dict(draft) if draft else None,
                "problems": problems_public(problems),
                "versions": [
                    {
                        k: v[k]
                        for k in (
                            "id",
                            "version",
                            "state",
                            "note",
                            "created_by",
                            "created_at",
                            "published_at",
                        )
                    }
                    for v in versions
                ],
                "triggers": [trigger_public(t) for t in await c.store.triggers(org, wid)],
            }
        )

    @router.get("/workflows/{wid}", response_model=None)
    async def get(wid: UUID, org: Org, c: Wctx) -> Response:
        if await c.store.get(org, wid) is None:
            return problem(404, "Not found", "No such workflow.", "not_found")
        return JSONResponse(await _detail(c, org, wid))

    @router.patch("/workflows/{wid}", response_model=None)
    async def update(wid: UUID, body: WorkflowPatch, org: Org, c: Wctx) -> Response:
        try:
            ok = await c.store.update(org, wid, body.name.strip() if body.name else None, body.description)
        except Duplicate:
            return problem(409, "Conflict", "A workflow with this name already exists.", "conflict")
        if not ok:
            return problem(404, "Not found", "No such workflow.", "not_found")
        return JSONResponse(await _detail(c, org, wid))

    @router.delete("/workflows/{wid}", status_code=204, response_model=None)
    async def delete(wid: UUID, org: Org, c: Wctx) -> Response:
        if not await c.store.delete(org, wid):
            return problem(404, "Not found", "No such workflow.", "not_found")
        return Response(status_code=204)

    @router.post("/workflows/{wid}/validate", response_model=None)
    async def check(wid: UUID, body: DraftIn) -> dict[str, Any]:
        _, problems = validate(body.graph)
        return {"valid": not problems, "problems": problems_public(problems)}

    @router.put("/workflows/{wid}/draft", response_model=None)
    async def save_draft(
        wid: UUID, body: DraftIn, org: Org, c: Wctx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        """Drafts may be incomplete (problems are returned); only a valid draft can be published or test-run."""
        if not _size_ok(body.graph, 512 * 1024):
            return problem(413, "Too large", "The workflow graph is too large.", "too_large")
        graph, problems = validate(body.graph)
        if graph is None:  # not even the shape of a graph
            return JSONResponse(
                {
                    "type": "about:blank",
                    "title": "Invalid graph",
                    "status": 400,
                    "detail": "The graph is not valid.",
                    "problems": problems_public(problems),
                },
                status_code=400,
            )
        row = await c.store.save_draft(org, wid, graph.model_dump(), actor_of(x_actor))
        if row is None:
            return problem(404, "Not found", "No such workflow.", "not_found")
        return JSONResponse(jsonable({"draft": dict(row), "problems": problems_public(problems)}))

    @router.post("/workflows/{wid}/publish", response_model=None)
    async def publish(wid: UUID, body: PublishIn, org: Org, c: Wctx) -> Response:
        draft = await c.store.draft(org, wid)
        if draft is None:
            return problem(409, "Conflict", "There is no draft to publish.", "conflict")
        _, problems = validate(draft["graph"])
        if problems:
            return JSONResponse(
                {
                    "type": "about:blank",
                    "title": "Invalid workflow",
                    "status": 400,
                    "detail": "Fix the problems before publishing.",
                    "problems": problems_public(problems),
                },
                status_code=400,
            )
        row = await c.store.publish(org, wid, body.note)
        if row is None:
            return problem(409, "Conflict", "There is no draft to publish.", "conflict")
        return JSONResponse(jsonable(dict(row)))

    @router.get("/workflows/{wid}/versions/{version}", response_model=None)
    async def get_version(wid: UUID, version: int, org: Org, c: Wctx) -> Response:
        row = next((v for v in await c.store.versions(org, wid) if v["version"] == version), None)
        if row is None:
            return problem(404, "Not found", "No such version.", "not_found")
        return JSONResponse(jsonable(dict(row)))

    @router.get("/workflows/{wid}/diff", response_model=None)
    async def diff_(
        wid: UUID,
        org: Org,
        c: Wctx,
        from_: Annotated[int, Query(alias="from", ge=1)],
        to: Annotated[int, Query(ge=1)],
    ) -> Response:
        versions = {v["version"]: v for v in await c.store.versions(org, wid)}
        if from_ not in versions or to not in versions:
            return problem(404, "Not found", "No such version.", "not_found")
        return JSONResponse(
            {"from": from_, "to": to, **diff(versions[from_]["graph"], versions[to]["graph"])}
        )

    @router.post("/workflows/{wid}/rollback", response_model=None)
    async def rollback(
        wid: UUID, body: RollbackIn, org: Org, c: Wctx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        """Copy an earlier version into the draft (published versions themselves never change)."""
        row = next((v for v in await c.store.versions(org, wid) if v["version"] == body.version), None)
        if row is None:
            return problem(404, "Not found", "No such version.", "not_found")
        draft = await c.store.save_draft(org, wid, row["graph"], actor_of(x_actor))
        return JSONResponse(jsonable({"draft": dict(draft) if draft else None}))

    @router.post("/workflows/{wid}/runs", status_code=202, response_model=None)
    async def run(
        wid: UUID, body: RunIn, org: Org, c: Wctx, x_actor: Annotated[str | None, Header()] = None
    ) -> Response:
        if await c.store.get(org, wid) is None:
            return problem(404, "Not found", "No such workflow.", "not_found")
        if not _size_ok(body.input, MAX_INPUT_BYTES):
            return problem(413, "Too large", "The run input is too large.", "too_large")
        if body.test:
            draft = await c.store.draft(org, wid)
            _, problems = validate(draft["graph"]) if draft else (None, [])
            if draft is None or problems:
                return JSONResponse(
                    {
                        "type": "about:blank",
                        "title": "Invalid workflow",
                        "status": 400,
                        "detail": "Fix the problems before a test run.",
                        "problems": problems_public(problems),
                    },
                    status_code=400,
                )
        run_id = await start_run(
            c, org, wid, body.trigger, body.input, body.budgets, actor_of(x_actor), body.test
        )
        if run_id is None:
            return problem(
                409,
                "Not published",
                "Publish the workflow first (or start a test run of the draft).",
                "conflict",
            )
        row = await c.store.run(org, run_id)
        return JSONResponse(run_public(row or {}), status_code=202)

    @router.get("/workflow-runs", response_model=None)
    async def runs(
        org: Org, c: Wctx, workflow_id: UUID | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50
    ) -> Response:
        return JSONResponse({"data": [run_public(r) for r in await c.store.runs(org, workflow_id, limit)]})

    @router.get("/workflow-runs/{run_id}", response_model=None)
    async def get_run(run_id: UUID, org: Org, c: Wctx) -> Response:
        row = await c.store.run(org, run_id)
        if row is None:
            return problem(404, "Not found", "No such run.", "not_found")
        version = await c.store.version(org, row["version_id"])
        return JSONResponse(
            jsonable(
                {
                    **dict(row),
                    "version": version["version"] if version else None,
                    "graph": version["graph"] if version else None,
                    "steps": [dict(s) for s in await c.store.steps(org, run_id)],
                    "approvals": [dict(a) for a in await c.store.approvals(org, run_id)],
                }
            )
        )

    @router.post("/workflow-runs/{run_id}/stop", response_model=None)
    async def stop(run_id: UUID, org: Org, c: Wctx) -> Response:
        if not await c.store.set_status_if(
            org, run_id, "stopped", ("queued", "running", "awaiting_approval")
        ):
            return problem(409, "Conflict", "This run has already finished.", "conflict")
        return JSONResponse(run_public(await c.store.run(org, run_id) or {}))

    @router.post("/workflow-runs/{run_id}/approvals/{approval_id}", response_model=None)
    async def decide(
        run_id: UUID,
        approval_id: UUID,
        body: DecisionIn,
        org: Org,
        c: Wctx,
        x_actor: Annotated[str | None, Header()] = None,
    ) -> Response:
        if not await c.store.decide(org, run_id, approval_id, body.approve, actor_of(x_actor)):
            return problem(404, "Not found", "No such pending approval on this run.", "not_found")
        if c.worker is not None:
            c.worker.wake()
        return JSONResponse(run_public(await c.store.run(org, run_id) or {}))

    @router.get("/workflows/{wid}/triggers", response_model=None)
    async def triggers(wid: UUID, org: Org, c: Wctx) -> Response:
        return JSONResponse({"data": [trigger_public(t) for t in await c.store.triggers(org, wid)]})

    @router.post("/workflows/{wid}/triggers", status_code=201, response_model=None)
    async def add_trigger(wid: UUID, body: TriggerIn, org: Org, c: Wctx) -> Response:
        if await c.store.get(org, wid) is None:
            return problem(404, "Not found", "No such workflow.", "not_found")
        if not _size_ok(body.input, MAX_INPUT_BYTES):
            return problem(413, "Too large", "The trigger input is too large.", "too_large")
        if len([t for t in await c.store.triggers(org, wid) if t["enabled"]]) >= 10:
            return problem(409, "Too many triggers", "A workflow has at most 10 active triggers.", "conflict")
        if body.kind == "schedule":
            try:
                cron = Cron(body.cron or "")
            except CronError as exc:
                return problem(400, "Invalid schedule", str(exc), "invalid_request")
            row = await c.store.add_trigger(
                org,
                wid,
                "schedule",
                cron.expression,
                body.input,
                None,
                None,
                cron.next_after(datetime.now(UTC)),
            )
            return JSONResponse(trigger_public(row), status_code=201)
        secret = "whsec_" + secrets.token_urlsafe(32)
        # the trigger id is not known before the insert, so the secret is bound to the workflow id
        try:
            enc = c.box.encrypt(secret, org, str(wid), purpose="webhook")
        except SecretsUnavailable:
            return problem(
                503,
                "Secret storage unavailable",
                "Set RAGZ_SECRETS_KEY to create webhooks.",
                "secrets_unavailable",
            )
        row = await c.store.add_trigger(
            org, wid, "webhook", None, body.input, enc.ciphertext, enc.nonce, None
        )
        out = trigger_public(row)
        out["secret"] = secret  # shown once
        return JSONResponse(out, status_code=201, headers={"Cache-Control": "no-store"})

    @router.patch("/workflow-triggers/{trigger_id}", response_model=None)
    async def set_trigger(trigger_id: UUID, body: TriggerPatch, org: Org, c: Wctx) -> Response:
        t = await c.store.trigger(org, trigger_id)
        if t is None:
            return problem(404, "Not found", "No such trigger.", "not_found")
        fields: dict[str, Any] = {"enabled": body.enabled}
        if body.enabled and t["kind"] == "schedule":
            fields["next_run_at"] = Cron(t["cron"]).next_after(datetime.now(UTC))
        await c.store.set_trigger(org, trigger_id, **fields)
        return JSONResponse(trigger_public(await c.store.trigger(org, trigger_id) or t))

    @router.delete("/workflow-triggers/{trigger_id}", status_code=204, response_model=None)
    async def delete_trigger(trigger_id: UUID, org: Org, c: Wctx) -> Response:
        if not await c.store.delete_trigger(org, trigger_id):
            return problem(404, "Not found", "No such trigger.", "not_found")
        return Response(status_code=204)

    @router.post("/hooks/{trigger_id}", status_code=202, response_model=None)
    async def webhook(
        trigger_id: UUID,
        request: Request,
        org: Org,
        c: Wctx,
        x_ragz_timestamp: Annotated[str | None, Header()] = None,
        x_ragz_signature: Annotated[str | None, Header()] = None,
    ) -> Response:
        """A signed webhook. The organization comes from the URL (the gateway passes it on) and is only a hint:
        nothing happens unless the HMAC over "<timestamp>.<body>" verifies with that trigger's secret."""
        denied = problem(
            401, "Invalid signature", "The webhook signature is missing, invalid or expired.", "unauthorized"
        )
        body = await request.body()
        if len(body) > MAX_WEBHOOK_BODY:
            return problem(413, "Too large", "The webhook body is too large.", "too_large")
        t = await c.store.trigger(org, trigger_id)
        if (
            t is None
            or t["kind"] != "webhook"
            or not t["enabled"]
            or not x_ragz_timestamp
            or not x_ragz_signature
        ):
            return denied
        try:
            ts = int(x_ragz_timestamp)
        except ValueError:
            return denied
        if abs(time.time() - ts) > WEBHOOK_WINDOW_SECONDS:
            return denied
        try:
            secret = c.box.decrypt(
                bytes(t["secret_ciphertext"]),
                bytes(t["secret_nonce"]),
                org,
                str(t["workflow_id"]),
                purpose="webhook",
            )
        except Exception:
            return denied
        if not hmac.compare_digest(signature(secret, x_ragz_timestamp, body), x_ragz_signature.strip()):
            return denied
        if not await c.store.remember_delivery(
            org, trigger_id, hashlib.sha256(x_ragz_signature.encode()).digest()
        ):
            return problem(409, "Replay", "This delivery was already accepted.", "conflict")
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            return problem(400, "Invalid body", "The webhook body must be a JSON object.", "invalid_request")
        if not isinstance(payload, dict):
            return problem(400, "Invalid body", "The webhook body must be a JSON object.", "invalid_request")
        run_id = await start_run(
            c,
            org,
            t["workflow_id"],
            "webhook",
            {**dict(t["input"] or {}), **payload},
            WorkflowBudgets(),
            "webhook",
        )
        await c.store.set_trigger(org, trigger_id, last_fired_at=datetime.now(UTC))
        if run_id is None:
            return problem(409, "Not published", "The workflow has no published version.", "conflict")
        return JSONResponse({"run_id": str(run_id), "status": "queued"}, status_code=202)

    return router
