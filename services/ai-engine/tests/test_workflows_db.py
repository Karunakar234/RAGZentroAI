"""Integration (v0.16): workflows against REAL PostgreSQL (as ragz_app) with a scripted model.

Real: API, graph validation, versions (immutable published versions in the DB), the executor and background
worker (`run_once`, `fire_due`), approvals (approval nodes and an agent's side-effect tool), resume after a
crash, budgets, schedules, signed webhooks and RLS.
"""

import copy
import hashlib
import hmac
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from tests.test_agents_db import DONE, Agent, Outbox, search
from tests.test_ingestion_db import new_org
from tests.test_rag_db import CHAT, DB_URL, RagEnv, make_rag_env

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]
ADMIN_URL = os.environ.get("RAGZ_TEST_ADMIN_DATABASE_URL")
ANSWER = "Refund requests must be submitted within thirty days [S1]."


class WfEnv(RagEnv):
    def wf(self, body: dict[str, Any], headers: dict[str, str] | None = None) -> dict[str, Any]:
        r = self.c.post(
            "/v1/workflows", headers={**self.h, "X-Actor": "api-key", **(headers or {})}, json=body
        )
        assert r.status_code == 201, r.text
        return dict(r.json())

    def from_template(self, key: str, kb: str, name: str | None = None) -> dict[str, Any]:
        return self.wf(
            {"name": name or key, "template": {"key": key, "knowledge_base_id": kb, "model": CHAT}}
        )

    def publish(self, wid: str) -> Any:
        return self.c.post(f"/v1/workflows/{wid}/publish", headers=self.h, json={"note": "v"})

    def start(self, wid: str, input_: dict[str, Any], **extra: Any) -> Any:
        return self.c.post(
            f"/v1/workflows/{wid}/runs",
            headers={**self.h, "X-Actor": "api-key"},
            json={"input": input_, **extra},
        )

    def work(self, n: int = 10) -> None:  # type: ignore[override]
        worker = self.c.app.state.workflows.worker  # type: ignore[attr-defined]
        for _ in range(n):
            if not self.c.portal.call(worker.run_once):  # type: ignore[union-attr]
                break

    def run(self, run_id: str) -> dict[str, Any]:
        r = self.c.get(f"/v1/workflow-runs/{run_id}", headers=self.h)
        assert r.status_code == 200, r.text
        return dict(r.json())


def make_env(tmp_path: Path, model: Agent | None = None, outbox: Outbox | None = None) -> Iterator[WfEnv]:
    for e in make_rag_env(
        tmp_path,
        model or Agent(answer=ANSWER),
        agent_tools=outbox.tools if outbox else None,
        workflow_workers=0,
    ):
        e.__class__ = WfEnv
        RagEnv.work(e, 10_000)  # drain ingestion jobs left by other tests
        yield e  # type: ignore[misc]


def index(env: WfEnv) -> str:
    kb = env.setup_kb()
    RagEnv.work(env, 100)
    return str(kb["id"])


def test_versions_validation_publish_diff_and_rollback(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        wf = env.wf({"name": "Blank"})
        assert wf["draft"]["version"] == 1 and any("output" in p["message"] for p in wf["problems"])
        wid = wf["id"]
        assert env.publish(wid).status_code == 400  # an invalid draft cannot be published
        bad = env.c.put(f"/v1/workflows/{wid}/draft", headers=env.h, json={"graph": {"nodes": "x"}})
        assert bad.status_code == 400
        graph = {
            "nodes": [
                {"id": "start", "type": "trigger"},
                {"id": "double", "type": "transform", "config": {"expression": "input.n * 2"}},
                {"id": "out", "type": "output", "config": {"value": "nodes.double"}},
            ],
            "edges": [{"source": "start", "target": "double"}, {"source": "double", "target": "out"}],
        }
        saved = env.c.put(f"/v1/workflows/{wid}/draft", headers=env.h, json={"graph": graph}).json()
        assert saved["problems"] == []
        assert env.start(wid, {"n": 2}).status_code == 409  # nothing published yet
        v1 = env.publish(wid).json()
        assert v1["state"] == "published" and v1["version"] == 1
        changed = copy.deepcopy(graph)
        changed["nodes"][1]["config"]["expression"] = "input.n * 3"
        d2 = env.c.put(f"/v1/workflows/{wid}/draft", headers=env.h, json={"graph": changed}).json()["draft"]
        assert d2["version"] == 2 and d2["state"] == "draft"  # editing after a publish starts a new draft
        assert (
            env.c.get(f"/v1/workflows/{wid}/versions/1", headers=env.h).json()["graph"]["nodes"][1]["config"][
                "expression"
            ]
            == "input.n * 2"
        )
        diff = env.c.get(f"/v1/workflows/{wid}/diff?from=1&to=2", headers=env.h).json()
        assert diff["nodes_changed"] == ["double"] and diff["edges_added"] == []
        env.c.post(f"/v1/workflows/{wid}/rollback", headers=env.h, json={"version": 1})
        assert (
            env.c.get(f"/v1/workflows/{wid}", headers=env.h).json()["draft"]["graph"]["nodes"][1]["config"][
                "expression"
            ]
            == "input.n * 2"
        )
        run = env.start(wid, {"n": 21}).json()
        env.work()
        done = env.run(run["id"])
        assert done["status"] == "succeeded" and done["output"] == {"value": 42} and done["version"] == 1
        test = env.start(wid, {"n": 1}, test=True).json()
        assert test["trigger"] == "test"
        # published versions are immutable in the database itself
        assert ADMIN_URL
        with psycopg.connect(DB_URL) as conn, pytest.raises(psycopg.errors.CheckViolation):  # type: ignore[arg-type]
            conn.execute("SELECT set_config('app.current_org', %s, false)", (env.org,))
            conn.execute(
                "UPDATE workflow_versions SET graph = '{}' WHERE workflow_id = %s AND version = 1", (wid,)
            )
        other = {"X-Organization-ID": new_org()}
        assert env.c.get(f"/v1/workflows/{wid}", headers=other).status_code == 404
        assert env.c.get("/v1/workflows", headers=other).json()["data"] == []
        assert env.c.get(f"/v1/workflow-runs/{run['id']}", headers=other).status_code == 404
        assert env.c.post(f"/v1/workflows/{wid}/runs", headers=other, json={}).status_code == 404


def test_document_qa_template_runs_in_the_background(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        templates = env.c.get("/v1/workflow-templates", headers=env.h).json()["data"]
        assert {t["key"] for t in templates} == {
            "document-qa",
            "research-report",
            "data-question",
            "triage-approval",
        }
        wf = env.from_template("document-qa", kb)
        assert wf["problems"] == []
        env.publish(wf["id"])
        run = env.start(wf["id"], {"question": "How long do I have to request a refund?"}).json()
        assert run["status"] == "queued"
        env.work()
        done = env.run(run["id"])
        assert done["status"] == "succeeded", done
        assert "thirty days" in done["output"]["value"]["answer"] and done["output"]["value"]["sources"]
        steps = {s["node_id"]: s["status"] for s in done["steps"]}
        assert steps == {
            "start": "ok",
            "answer": "ok",
            "covered": "ok",
            "result": "ok",
            "not_covered": "skipped",
        }
        assert done["usage"]["steps"] == 4 and done["usage"]["model_calls"] >= 1


def test_approval_node_pauses_and_a_decision_continues_or_takes_the_denied_branch(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        wf = env.from_template("triage-approval", kb)
        env.publish(wf["id"])
        urgent = {"message": "Broken order, refund today!", "customer": "Ana"}
        runs = [env.start(wf["id"], urgent).json()["id"] for _ in range(2)]
        env.work()
        for rid in runs:
            r = env.run(rid)
            assert r["status"] == "awaiting_approval"
            assert r["approvals"][0]["request"]["message"].startswith("Urgent message from Ana")
        a0 = env.run(runs[0])["approvals"][0]["id"]
        assert (
            env.c.post(
                f"/v1/workflow-runs/{runs[0]}/approvals/{a0}",
                headers={"X-Organization-ID": new_org()},
                json={"approve": True},
            ).status_code
            == 404
        )
        assert (
            env.c.post(
                f"/v1/workflow-runs/{runs[0]}/approvals/{a0}",
                headers={**env.h, "X-Actor": "key-1234"},
                json={"approve": True},
            ).status_code
            == 200
        )
        assert (
            env.c.post(
                f"/v1/workflow-runs/{runs[0]}/approvals/{a0}", headers=env.h, json={"approve": True}
            ).status_code
            == 404
        )
        a1 = env.run(runs[1])["approvals"][0]["id"]
        env.c.post(f"/v1/workflow-runs/{runs[1]}/approvals/{a1}", headers=env.h, json={"approve": False})
        env.work()
        approved, denied = env.run(runs[0]), env.run(runs[1])
        assert approved["status"] == "succeeded" and isinstance(approved["output"]["value"]["reply"], str)
        assert {s["node_id"]: s["status"] for s in approved["steps"]}["draft"] == "ok"
        assert approved["approvals"][0]["decided_by"] == "key-1234"
        assert denied["status"] == "succeeded" and denied["output"]["value"]["reply"] is None
        assert {s["node_id"]: s["status"] for s in denied["steps"]}["draft"] == "skipped"


def test_an_agent_node_side_effect_waits_for_a_stored_approval(tmp_path: Path) -> None:
    outbox = Outbox()
    send = {
        "note": "notify",
        "action": "send_email",
        "input": {"to": "ops@example.com", "body": "Refund policy"},
    }
    for env in make_env(tmp_path, Agent([send, DONE], answer=ANSWER), outbox):
        kb = index(env)
        graph = {
            "nodes": [
                {"id": "start", "type": "trigger"},
                {
                    "id": "act",
                    "type": "agent",
                    "config": {"knowledge_base_id": kb, "task": "{{ input.task }}", "model": CHAT},
                },
                {"id": "out", "type": "output", "config": {"value": "nodes.act.text"}},
            ],
            "edges": [{"source": "start", "target": "act"}, {"source": "act", "target": "out"}],
        }
        wid = env.wf({"name": "Agent with email", "graph": graph})["id"]
        env.publish(wid)
        rid = env.start(wid, {"task": "Email ops the refund window"}).json()["id"]
        env.work()
        paused = env.run(rid)
        assert paused["status"] == "awaiting_approval" and outbox.sent == []
        req = paused["approvals"][0]["request"]
        assert req["kind"] == "agent" and req["tool"] == "send_email"
        env.c.post(
            f"/v1/workflow-runs/{rid}/approvals/{paused['approvals'][0]['id']}",
            headers=env.h,
            json={"approve": True},
        )
        env.work()
        done = env.run(rid)
        assert done["status"] == "succeeded" and len(outbox.sent) == 1
        step = next(s for s in done["steps"] if s["node_id"] == "act")
        assert step["child_kind"] == "agent_run" and step["child_id"]


def test_runs_resume_after_a_crash_without_repeating_steps_and_respect_budgets_and_stop(
    tmp_path: Path,
) -> None:
    agent = Agent([search("refund request deadline"), DONE], answer=ANSWER)
    for env in make_env(tmp_path, agent):
        kb = index(env)
        wf = env.from_template("document-qa", kb)
        env.publish(wf["id"])
        rid = env.start(wf["id"], {"question": "Refund window?"}).json()["id"]
        env.work()
        calls_after_first = len(env.model.answer_prompts())
        # simulate a crash right after the answer step: the run says 'running', the later steps are gone
        assert ADMIN_URL
        with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
            conn.execute(
                "DELETE FROM workflow_run_steps WHERE run_id = %s"
                " AND node_id IN ('covered', 'result', 'not_covered')",
                (rid,),
            )
            conn.execute(
                "UPDATE workflow_runs SET status = 'running', heartbeat_at = now() - interval '1 hour', "
                "output = NULL, finished_at = NULL WHERE id = %s",
                (rid,),
            )
        env.work()
        resumed = env.run(rid)
        assert resumed["status"] == "succeeded" and resumed["attempts"] == 2
        assert (
            len(env.model.answer_prompts()) == calls_after_first
        )  # the answer step was reused, not repeated
        tight = env.start(wf["id"], {"question": "Refund window?"}, budgets={"max_steps": 1}).json()["id"]
        env.work()
        assert env.run(tight)["status"] == "failed" and "max_steps" in env.run(tight)["error"]
        stopped = env.start(wf["id"], {"question": "x"}).json()["id"]
        assert env.c.post(f"/v1/workflow-runs/{stopped}/stop", headers=env.h).json()["status"] == "stopped"
        env.work()
        assert env.run(stopped)["steps"] == [] and env.run(stopped)["status"] == "stopped"
        assert env.c.post(f"/v1/workflow-runs/{stopped}/stop", headers=env.h).status_code == 409


def test_schedules_fire_due_runs(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        graph = {
            "nodes": [
                {"id": "start", "type": "trigger"},
                {"id": "out", "type": "output", "config": {"value": "input.source"}},
            ],
            "edges": [{"source": "start", "target": "out"}],
        }
        wid = env.wf({"name": "Nightly", "graph": graph})["id"]
        env.publish(wid)
        assert (
            env.c.post(
                f"/v1/workflows/{wid}/triggers", headers=env.h, json={"kind": "schedule", "cron": "* * * * *"}
            ).status_code
            == 400
        )
        t = env.c.post(
            f"/v1/workflows/{wid}/triggers",
            headers=env.h,
            json={"kind": "schedule", "cron": "*/5 * * * *", "input": {"source": "schedule"}},
        ).json()
        assert t["next_run_at"] and t["cron"] == "*/5 * * * *"
        assert ADMIN_URL
        with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
            conn.execute(
                "UPDATE workflow_triggers SET next_run_at = now() - interval '1 minute' WHERE id = %s",
                (t["id"],),
            )
        worker = env.c.app.state.workflows.worker  # type: ignore[attr-defined]
        assert env.c.portal.call(worker.fire_due) >= 1  # type: ignore[union-attr]
        env.work()
        runs = env.c.get(f"/v1/workflow-runs?workflow_id={wid}", headers=env.h).json()["data"]
        assert [(r["trigger"], r["status"], r["output"]) for r in runs] == [
            ("schedule", "succeeded", {"value": "schedule"})
        ]
        again = env.c.get(f"/v1/workflows/{wid}/triggers", headers=env.h).json()["data"][0]
        assert again["last_fired_at"] and again["next_run_at"] > again["last_fired_at"]
        env.c.patch(f"/v1/workflow-triggers/{t['id']}", headers=env.h, json={"enabled": False})
        assert env.c.portal.call(worker.fire_due) == 0  # type: ignore[union-attr]


def sign(secret: str, body: bytes, ts: int | None = None) -> dict[str, str]:
    stamp = str(ts if ts is not None else int(time.time()))
    mac = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {
        "X-Ragz-Timestamp": stamp,
        "X-Ragz-Signature": f"sha256={mac}",
        "Content-Type": "application/json",
    }


def test_signed_webhooks_start_runs_once(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        graph = {
            "nodes": [
                {"id": "start", "type": "trigger"},
                {"id": "out", "type": "output", "config": {"value": "input.order"}},
            ],
            "edges": [{"source": "start", "target": "out"}],
        }
        wid = env.wf({"name": "Hook", "graph": graph})["id"]
        env.publish(wid)
        created = env.c.post(f"/v1/workflows/{wid}/triggers", headers=env.h, json={"kind": "webhook"})
        hook = created.json()
        assert created.headers["cache-control"] == "no-store" and hook["secret"].startswith("whsec_")
        listed = env.c.get(f"/v1/workflows/{wid}/triggers", headers=env.h).text
        assert hook["secret"] not in listed and "secret_ciphertext" not in listed
        url = f"/v1/hooks/{hook['id']}"
        body = json.dumps({"order": "A-17"}).encode()
        headers = sign(hook["secret"], body)
        ok = env.c.post(url, headers={**env.h, **headers}, content=body)
        assert ok.status_code == 202
        assert env.c.post(url, headers={**env.h, **headers}, content=body).status_code == 409  # replay
        assert (
            env.c.post(url, headers={**env.h, **sign("whsec_wrong", body)}, content=body).status_code == 401
        )
        assert (
            env.c.post(
                url, headers={**env.h, **sign(hook["secret"], body, int(time.time()) - 3600)}, content=body
            ).status_code
            == 401
        )
        assert (
            env.c.post(
                url, headers={**env.h, **sign(hook["secret"], b'{"order": "B"}')}, content=body
            ).status_code
            == 401
        )
        other = {"X-Organization-ID": new_org()}
        assert (
            env.c.post(url, headers={**other, **sign(hook["secret"], b"{}")}, content=b"{}").status_code
            == 401
        )
        env.work()
        runs = env.c.get(f"/v1/workflow-runs?workflow_id={wid}", headers=env.h).json()["data"]
        assert [(r["trigger"], r["output"]) for r in runs] == [("webhook", {"value": "A-17"})]


def test_retrieve_prompt_and_failing_nodes(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        p = env.c.post(
            "/v1/prompts", headers=env.h, json={"name": "Q", "template": "Refund {{ thing }} rules?"}
        ).json()
        graph = {
            "nodes": [
                {"id": "start", "type": "trigger"},
                {
                    "id": "q",
                    "type": "prompt",
                    "config": {"prompt_id": p["id"], "variables": {"thing": "{{ input.thing }}"}},
                },
                {"id": "inline", "type": "prompt", "config": {"template": "Search: {{ nodes.q.text }}"}},
                {
                    "id": "find",
                    "type": "retrieve",
                    "config": {"knowledge_base_id": kb, "query": "{{ nodes.q.text }}", "k": 3},
                },
                {
                    "id": "out",
                    "type": "output",
                    "config": {"value": "{'n': len(nodes.find.passages), 'q': nodes.inline.text}"},
                },
            ],
            "edges": [
                {"source": "start", "target": "q"},
                {"source": "q", "target": "inline"},
                {"source": "inline", "target": "find"},
                {"source": "find", "target": "out"},
            ],
        }
        wid = env.wf({"name": "Retrieve", "graph": graph})["id"]
        env.publish(wid)
        rid = env.start(wid, {"thing": "request"}).json()["id"]
        env.work()
        done = env.run(rid)
        assert done["status"] == "succeeded", done
        assert (
            done["output"]["value"]["q"] == "Search: Refund request rules?"
            and done["output"]["value"]["n"] >= 1
        )
        # a node failure stops the run with a safe message naming the node
        sql = {
            "nodes": [
                {"id": "start", "type": "trigger"},
                {
                    "id": "ask",
                    "type": "sql",
                    "config": {"knowledge_base_id": kb, "question": "Total?", "model": CHAT},
                },
                {"id": "out", "type": "output", "config": {"value": "nodes.ask.rows"}},
            ],
            "edges": [{"source": "start", "target": "ask"}, {"source": "ask", "target": "out"}],
        }
        wid2 = env.wf({"name": "SQL", "graph": sql})["id"]
        env.publish(wid2)
        r2 = env.start(wid2, {}).json()["id"]
        env.work()
        failed = env.run(r2)
        assert failed["status"] == "failed" and failed["error"].startswith("ask: ")
        assert next(s for s in failed["steps"] if s["node_id"] == "ask")["status"] == "error"
