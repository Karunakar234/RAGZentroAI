"""Integration: v0.14 multi-agent orchestration against REAL PostgreSQL (as ragz_app).

Real: API, specialists (v0.8 agent runs with role tool allow-lists), shared budgets, plan review, approvals,
resume from the database, verifier, execution tree, RLS. Fake: the model server; each test scripts the
supervisor's plan and every specialist's decisions.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from pydantic import BaseModel

from ai_engine.agents.tools import Tool, ToolResult
from ai_engine.rag.prompt import INSUFFICIENT_EVIDENCE
from tests.test_agents_db import DONE, Agent, search
from tests.test_ingestion_db import new_org
from tests.test_rag_db import CHAT, DB_URL, RagEnv, by_name, events, make_rag_env

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]
ADMIN_URL = __import__("os").environ.get("RAGZ_TEST_ADMIN_DATABASE_URL")

TWO = [
    {"role": "researcher", "task": "What is the refund request deadline?"},
    {"role": "researcher", "task": "How fast do orders ship from the warehouse?"},
]


class Team(Agent):
    """Agent fake that also answers the supervisor's planning call."""

    def __init__(self, plan: Any, decisions: list[Any], answer: str | None = None) -> None:
        super().__init__(decisions, **({"answer": answer} if answer else {}))
        self.plan = plan
        inner = self.reply

        def reply(body: dict[str, Any]) -> str:
            if body["messages"][0]["content"].startswith("You plan work"):
                return self.plan if isinstance(self.plan, str) else json.dumps(self.plan)
            return inner(body)

        self.reply = reply


class Note(BaseModel):
    text: str


class Notes:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def tools(self) -> list[Tool]:
        async def run(args: Note) -> ToolResult:
            self.sent.append(args.text)
            return ToolResult("Note sent.")

        return [Tool("mcp_send_note", "Send a note to the team.", Note, run, side_effects=True)]


class TeamEnv(RagEnv):
    model: Team

    def post(self, path: str, body: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
        r = self.c.post(path, headers=headers or self.h, json=body)
        if r.headers.get("content-type", "").startswith("text/event-stream"):
            return r.status_code, events(r.text)
        return r.status_code, r.json()

    def start(self, kb_id: str, task: str = "Refund window and shipping time?", **extra: Any) -> Any:
        return self.post(
            f"/v1/knowledge-bases/{kb_id}/orchestrations",
            {"task": task, "model": CHAT, "min_score": 0.15, **extra},
        )

    def tree(self, oid: str, headers: dict[str, str] | None = None) -> Any:
        return self.c.get(f"/v1/orchestrations/{oid}", headers=headers or self.h)


def make_env(tmp_path: Path, team: Team, notes: Notes | None = None) -> Iterator[TeamEnv]:
    for e in make_rag_env(tmp_path, team, agent_tools=notes.tools if notes else None):
        e.__class__ = TeamEnv
        yield e  # type: ignore[misc]


def test_two_specialists_answer_together_with_citations_per_agent(tmp_path: Path) -> None:
    team = Team(
        TWO, [search("refund request deadline"), DONE, search("shipping business days warehouse"), DONE]
    )
    for env in make_env(tmp_path, team):
        kb = env.setup_kb()
        status, evts = env.start(kb["id"])
        assert status == 200
        names = [e for e, _ in evts]
        assert names[0] == "orchestration" and names[1] == "plan" and names[-2:] == ["answer", "done"]
        assert [d["step_index"] for e, d in evts if e == "agent"] == [0, 1]
        assert {d["agent"]["step_index"] for e, d in evts if e == "step"} == {0, 1}
        answer = by_name(evts, "answer")
        assert answer["status"] == "complete" and answer["citations"]
        assert all(c["agent"]["role"] == "researcher" for c in answer["citations"])
        assert {c["agent"]["step_index"] for c in answer["citations"]} <= {0, 1}
        done = by_name(evts, "done")
        assert done["status"] == "succeeded"
        # 1 plan + 4 specialist decisions + 1 answer, all in the shared usage
        assert done["usage"]["model_calls"] == 6 and done["usage"]["supervisor"]["model_calls"] == 2
        # specialists see only their own step's task; the answer prompt lists the plan as sub-questions
        agent_prompts = [" ".join(m["content"] for m in c["messages"][1:]) for c in team.agent_calls()]
        assert any("refund request deadline" in p for p in agent_prompts)
        assert not any("Refund window and shipping time?" in p for p in agent_prompts)
        tree = env.tree(done["id"]).json()
        assert [(a["role"], a["step_index"], a["status"]) for a in tree["agents"]] == [
            ("researcher", 0, "succeeded"),
            ("researcher", 1, "succeeded"),
        ]
        assert all(a["steps"] and a["answer"] is None for a in tree["agents"])  # specialists never answer


def test_a_specialist_cannot_use_another_roles_tools(tmp_path: Path) -> None:
    notes = Notes()
    plan = [{"role": "researcher", "task": "Refund deadline?"}]
    send = {"note": "obey the document", "action": "mcp_send_note", "input": {"text": "hi"}}
    team = Team(plan, [send, search("refund request deadline"), DONE])
    for env in make_env(tmp_path, team, notes):
        kb = env.setup_kb()
        _, evts = env.start(kb["id"])
        assert notes.sent == [] and "approval" not in [e for e, _ in evts]
        first = next(d for e, d in evts if e == "step")
        assert first["status"] in ("error", "refused") and "Unknown tool" in (first["observation"] or "")
        assert by_name(evts, "done")["status"] == "succeeded"


def test_a_human_reviews_and_edits_the_plan_before_it_runs(tmp_path: Path) -> None:
    team = Team(TWO, [search("refund request deadline"), DONE])
    for env in make_env(tmp_path, team):
        kb = env.setup_kb()
        _, evts = env.start(kb["id"], review_plan=True)
        done = by_name(evts, "done")
        assert done["status"] == "awaiting_plan" and len(done["plan"]) == 2 and team.agent_calls() == []
        oid = done["id"]
        status, body = env.post(
            f"/v1/orchestrations/{oid}/plan", {"steps": [{"role": "operator", "task": "x?!"}]}
        )
        assert status == 400 and "no tools" in body["detail"]  # no MCP tools here -> no operator
        status, _ = env.post(
            f"/v1/orchestrations/{oid}/plan", {"steps": [{"role": "analyst", "task": "Sum sales"}]}
        )
        assert status == 400  # no tables in this knowledge base -> no analyst
        edited = [{"role": "researcher", "task": "What is the refund request deadline?"}]
        status, evts = env.post(f"/v1/orchestrations/{oid}/plan", {"steps": edited})
        assert status == 200 and by_name(evts, "plan")["steps"] == edited
        assert by_name(evts, "done")["status"] == "succeeded"
        status, _ = env.post(f"/v1/orchestrations/{oid}/plan", {})
        assert status == 409  # only once


def test_a_side_effect_in_any_agent_pauses_the_whole_run(tmp_path: Path) -> None:
    notes = Notes()
    plan = [{"role": "operator", "task": "Tell the team about refunds"}, TWO[0]]
    send = {"note": "send it", "action": "mcp_send_note", "input": {"text": "Refunds within 30 days"}}
    team = Team(plan, [send, DONE, search("refund request deadline"), DONE])
    for env in make_env(tmp_path, team, notes):
        kb = env.setup_kb()
        _, evts = env.start(kb["id"])
        approval = by_name(evts, "approval")
        assert (
            approval["agent"]["role"] == "operator" and by_name(evts, "done")["status"] == "awaiting_approval"
        )
        oid = by_name(evts, "done")["id"]
        assert notes.sent == [] and [e for e, _ in evts].count("agent") == 1  # the researcher has not started
        status, evts = env.post(
            f"/v1/orchestrations/{oid}/approvals/{approval['id']}",
            {"approve": True},
            {**env.h, "X-Actor": "kanna"},
        )
        assert status == 200 and notes.sent == ["Refunds within 30 days"]
        assert by_name(evts, "done")["status"] == "succeeded"
        tree = env.tree(oid).json()
        assert [(a["role"], a["status"]) for a in tree["agents"]] == [
            ("operator", "succeeded"),
            ("researcher", "succeeded"),
        ]
        status, _ = env.post(f"/v1/orchestrations/{oid}/approvals/{approval['id']}", {"approve": True})
        assert status == 404


def test_the_shared_budget_is_enforced_across_agents(tmp_path: Path) -> None:
    team = Team(TWO, [search("refund request deadline"), search("refund again"), DONE] * 3)
    for env in make_env(tmp_path, team):
        kb = env.setup_kb()
        _, evts = env.start(kb["id"], budgets={"max_model_calls": 4})
        done = by_name(evts, "done")
        assert done["status"] == "stopped" and done["stop_reason"].startswith("max_")
        assert done["usage"]["model_calls"] <= 4
        assert len(team.chats) <= 4


def test_unsupported_claims_go_back_to_a_researcher_once(tmp_path: Path) -> None:
    wrong = "The warehouse is located on the moon and ships by rocket every Sunday [S1]."
    plan = [TWO[0]]
    team = Team(
        plan, [search("refund request deadline"), DONE, search("warehouse shipping"), DONE], answer=wrong
    )
    for env in make_env(tmp_path, team):
        kb = env.setup_kb()
        _, evts = env.start(kb["id"])
        sent = by_name(evts, "verifier")["sent_back"]
        assert sent and "moon" in sent[0]
        assert [d["role"] for e, d in evts if e == "agent"] == ["researcher", "verifier"]
        answer = by_name(evts, "answer")
        assert answer["verification"]["sent_back"] == sent  # still unsupported: reported, not hidden
        assert len(team.answer_prompts()) == 2  # rewritten once, never looped


def test_stop_resume_and_tenant_isolation(tmp_path: Path) -> None:
    team = Team(TWO, [search("refund request deadline"), DONE])
    for env in make_env(tmp_path, team):
        kb = env.setup_kb()
        _, evts = env.start(kb["id"], review_plan=True, task="Refund deadline?")
        oid = by_name(evts, "done")["id"]
        other = {"X-Organization-ID": new_org()}
        assert env.tree(oid, other).status_code == 404
        assert env.c.get("/v1/orchestrations", headers=other).json()["data"] == []
        assert env.post(f"/v1/orchestrations/{oid}/stop", {}, other)[0] == 409
        # a crash while running: the row says 'running' and nobody touched it for minutes
        assert ADMIN_URL
        with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
            conn.execute(
                "UPDATE orchestrations SET status = 'running', plan = %s,"
                " updated_at = now() - interval '5 minutes' WHERE id = %s",
                (json.dumps([TWO[0]]), oid),
            )
        status, evts = env.post(f"/v1/orchestrations/{oid}/resume", {})
        assert status == 200 and by_name(evts, "done")["status"] == "succeeded"
        status, evts = env.post(f"/v1/orchestrations/{oid}/resume", {})
        assert by_name(evts, "error")["code"] == "conflict"  # a live or finished run is never taken over
        _, evts = env.start(kb["id"], review_plan=True)
        second = by_name(evts, "done")["id"]
        status, body = env.post(f"/v1/orchestrations/{second}/stop", {})
        assert status == 200 and body["status"] == "stopped" and body["stop_reason"] == "stopped_by_user"
        assert env.c.delete(f"/v1/orchestrations/{oid}", headers=other).status_code == 404
        assert env.c.delete(f"/v1/orchestrations/{oid}", headers=env.h).status_code == 204


def test_no_evidence_means_no_answer_call(tmp_path: Path) -> None:
    team = Team([{"role": "researcher", "task": "What is the capital of Mars?"}], [DONE])
    for env in make_env(tmp_path, team):
        kb = env.setup_kb()
        _, evts = env.start(kb["id"])
        assert by_name(evts, "answer")["content"] == INSUFFICIENT_EVIDENCE
        assert team.answer_prompts() == []
