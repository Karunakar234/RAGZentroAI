"""Integration (v0.17): evaluations against REAL PostgreSQL (as ragz_app) with a scripted model.

Real: API, dataset versions (immutable in the DB), imports and cases from conversations, the experiment runner
and background worker (`run_once`, `fire_due`), resume without repeating work, stop, budgets, the judge,
comparisons, approval-gated promotions with rollback (applied to the knowledge base and used by chat), gates
and RLS.
"""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from tests.test_ingestion_db import new_org
from tests.test_rag_db import CHAT, DB_URL, RagEnv, ScriptedModel, make_rag_env

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]
ADMIN_URL = os.environ.get("RAGZ_TEST_ADMIN_DATABASE_URL")
ANSWER = "Refund requests must be submitted within thirty days [S1]."
CASES = [
    {
        "question": "How long do I have to request a refund?",
        "expected_answer": "Refund requests must be submitted within thirty days of purchase.",
        "expected_sources": ["policies"],
        "evidence": ["thirty days"],
    },
    {
        "question": "Where do orders ship from?",
        "expected_answer": "Orders ship from the Tampa warehouse.",
        "expected_sources": ["policies"],
        "evidence": ["Tampa warehouse"],
    },
]


class Judged(ScriptedModel):
    def __init__(self) -> None:
        super().__init__()
        self.judge_calls = 0
        self.verdict = {"faithfulness": 5, "relevance": 4, "reason": "supported"}

        def reply(body: dict[str, Any]) -> str:
            if body["messages"][0]["content"].startswith("You grade an answer"):
                self.judge_calls += 1
                return json.dumps(self.verdict)
            return ANSWER

        self.reply = reply


class EvalEnv(RagEnv):
    model: Judged

    @property
    def ha(self) -> dict[str, str]:
        return {**self.h, "X-Actor": "alice"}

    def dataset(
        self, kb: str | None, cases: list[dict[str, Any]] | None = None, name: str = "Policies"
    ) -> Any:
        r = self.c.post(
            "/v1/eval-datasets",
            headers=self.ha,
            json={"name": name, "knowledge_base_id": kb, "cases": cases or CASES},
        )
        assert r.status_code == 201, r.text
        return r.json()

    def experiment(self, did: str, configs: list[dict[str, Any]], **extra: Any) -> Any:
        return self.c.post(
            "/v1/eval-experiments",
            headers=self.ha,
            json={"dataset_id": did, "name": "Exp", "configs": configs, **extra},
        )

    def work(self, n: int = 10) -> None:  # type: ignore[override]
        worker = self.c.app.state.evaluation.worker  # type: ignore[attr-defined]
        for _ in range(n):
            if not self.c.portal.call(worker.run_once):  # type: ignore[union-attr]
                break

    def get(self, eid: str) -> dict[str, Any]:
        r = self.c.get(f"/v1/eval-experiments/{eid}", headers=self.h)
        assert r.status_code == 200, r.text
        return dict(r.json())


def make_env(tmp_path: Path) -> Iterator[EvalEnv]:
    for e in make_rag_env(tmp_path, Judged(), workflow_workers=0, eval_workers=0):
        e.__class__ = EvalEnv
        RagEnv.work(e, 10_000)
        EvalEnv.work(e, 100)  # drain experiments left by other tests (the claim is global)
        yield e  # type: ignore[misc]


def index(env: EvalEnv) -> str:
    kb = env.setup_kb()
    RagEnv.work(env, 100)
    return str(kb["id"])


def test_datasets_versions_imports_conversations_and_isolation(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        ds = env.dataset(kb)
        did = ds["id"]
        assert ds["version"]["version"] == 1 and len(ds["version"]["cases"]) == 2
        assert ds["version"]["cases"][0]["expected_sources"] == ["policies"]
        assert (
            env.c.post(
                "/v1/eval-datasets", headers=env.h, json={"name": "Policies", "cases": CASES}
            ).status_code
            == 409
        )
        csv = "question,expected_sources,evidence\nShipping time?,policies,two business days\n"
        v2 = env.c.post(
            f"/v1/eval-datasets/{did}/versions",
            headers=env.ha,
            json={"import": {"format": "csv", "text": csv}, "note": "shipping"},
        )
        assert v2.status_code == 201 and v2.json()["version"]["version"] == 2
        assert v2.json()["version"]["cases"][0]["evidence"] == ["two business days"]
        bad = env.c.post(
            f"/v1/eval-datasets/{did}/versions",
            headers=env.h,
            json={"import": {"format": "csv", "text": "x\n1\n"}},
        )
        assert bad.status_code == 422 and "question" in bad.json()["detail"]
        both = env.c.post(
            f"/v1/eval-datasets/{did}/versions",
            headers=env.h,
            json={"cases": CASES, "import": {"format": "json", "text": "[]"}},
        )
        assert both.status_code == 422
        v1 = env.c.get(f"/v1/eval-datasets/{did}/versions/1", headers=env.h).json()
        assert len(v1["version"]["cases"]) == 2 and [v["version"] for v in v1["versions"]] == [2, 1]
        # dataset versions are immutable in the database itself
        with psycopg.connect(DB_URL) as conn, pytest.raises(psycopg.errors.CheckViolation):  # type: ignore[arg-type]
            conn.execute("SELECT set_config('app.current_org', %s, false)", (env.org,))
            conn.execute("UPDATE eval_dataset_versions SET note = 'x' WHERE dataset_id = %s", (did,))
        # cases from a real conversation
        _, evts = env.ask(kb, "How long do I have to request a refund?")
        conv = evts[0][1]["conversation_id"]
        from_conv = env.c.post(
            "/v1/eval-datasets", headers=env.ha, json={"name": "From chat", "conversation_ids": [conv]}
        )
        assert from_conv.status_code == 201, from_conv.text
        case = from_conv.json()["version"]["cases"][0]
        assert case["question"].startswith("How long") and case["expected_sources"] == ["policies.md"]
        assert case["should_refuse"] is False and "thirty days" in case["expected_answer"]
        listed = env.c.get("/v1/eval-datasets", headers=env.h).json()["data"]
        assert {d["name"] for d in listed} == {"Policies", "From chat"}
        other = {"X-Organization-ID": new_org()}
        assert env.c.get(f"/v1/eval-datasets/{did}", headers=other).status_code == 404
        assert env.c.get("/v1/eval-datasets", headers=other).json()["data"] == []
        assert (
            env.c.post(
                "/v1/eval-datasets", headers=other, json={"name": "x", "conversation_ids": [conv]}
            ).status_code
            == 404
        )
        assert (
            env.experiment(
                did,
                [{"model": CHAT}],
            ).status_code
            == 202
        )
        assert (
            env.c.post(
                "/v1/eval-experiments",
                headers=other,
                json={"dataset_id": did, "name": "x", "configs": [{"model": CHAT}]},
            ).status_code
            == 404
        )
        assert env.c.delete(f"/v1/eval-datasets/{did}", headers=env.h).status_code == 204


def test_experiment_runs_measures_compares_and_promotes_with_approval(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        did = env.dataset(kb)["id"]
        convs_before = len(env.c.get("/v1/conversations", headers=env.h).json()["data"])
        configs = [
            {"label": "Baseline", "k": 1, "min_score": 0.15, "model": CHAT},
            {"label": "Wider", "k": 4, "min_score": 0.15, "model": CHAT, "strategy": "hybrid"},
        ]
        r = env.experiment(did, configs, judge_model=CHAT)
        assert r.status_code == 202, r.text
        eid = r.json()["id"]
        assert env.get(eid)["summary"]["partial"] is True
        env.work()
        exp = env.get(eid)
        assert exp["status"] == "completed", exp
        s = exp["summary"]
        assert s["done"] == 4 and s["total"] == 4 and "partial" not in s
        base = s["configs"][0]["metrics"]
        assert base["hit_rate"] == 1.0 and base["mrr"] == 1.0 and base["precision_at_k"] == 1.0
        assert base["faithfulness"] == 1.0 and base["answer_relevance"] == 0.75
        assert 0 < base["answer_f1"] <= 1 and base["latency_ms"] is not None
        assert env.model.judge_calls == 4
        assert {c["metric"] for c in s["comparisons"]} >= {"ndcg_at_k", "faithfulness"}
        first = exp["results"][0]
        assert (
            first["output"]["retrieved"][0]["relevant"] is True
            and first["output"]["judge"]["reason"] == "supported"
        )
        assert first["output"]["retrieved"][0]["matched"]
        assert exp["cases"][0]["question"] == CASES[0]["question"]
        # evaluation answers are not kept as conversations
        assert len(env.c.get("/v1/conversations", headers=env.h).json()["data"]) == convs_before

        # promotion: pending until a person decides; applied to the knowledge base; reversible
        assert (
            env.c.post(
                f"/v1/eval-experiments/{eid}/promotions", headers=env.ha, json={"config_index": 0}
            ).status_code
            == 422
        )
        p = env.c.post(
            f"/v1/eval-experiments/{eid}/promotions",
            headers=env.ha,
            json={"config_index": 1, "reason": "wider"},
        )
        assert p.status_code == 201, p.text
        promo = p.json()
        assert promo["status"] == "pending" and promo["settings"]["retrieval"] == {
            "retrieval_strategy": "hybrid"
        }
        again = env.c.post(f"/v1/eval-experiments/{eid}/promotions", headers=env.ha, json={"config_index": 1})
        assert again.status_code == 409
        kb_before = env.c.get(f"/v1/knowledge-bases/{kb}", headers=env.h).json()
        assert kb_before["answer_defaults"] == {}
        assert env.c.post(f"/v1/eval-promotions/{promo['id']}/rollback", headers=env.h).status_code == 409
        ok = env.c.post(
            f"/v1/eval-promotions/{promo['id']}/decision",
            headers={**env.h, "X-Actor": "bob"},
            json={"approve": True},
        ).json()
        assert ok["status"] == "approved" and ok["decided_by"] == "bob"
        assert ok["previous"]["retrieval"] == {"retrieval_strategy": kb_before["retrieval_strategy"]}
        kb_after = env.c.get(f"/v1/knowledge-bases/{kb}", headers=env.h).json()
        assert kb_after["retrieval_strategy"] == "hybrid" and kb_after["answer_defaults"] == {
            "k": 4,
            "min_score": 0.15,
        }
        assert (
            env.c.post(
                f"/v1/eval-promotions/{promo['id']}/decision", headers=env.h, json={"approve": True}
            ).status_code
            == 409
        )
        rolled = env.c.post(
            f"/v1/eval-promotions/{promo['id']}/rollback", headers={**env.h, "X-Actor": "bob"}
        ).json()
        assert rolled["status"] == "rolled_back" and rolled["rolled_back_by"] == "bob"
        kb_back = env.c.get(f"/v1/knowledge-bases/{kb}", headers=env.h).json()
        assert (
            kb_back["retrieval_strategy"] == kb_before["retrieval_strategy"]
            and kb_back["answer_defaults"] == {}
        )
        # a denied promotion changes nothing
        p2 = env.c.post(
            f"/v1/eval-experiments/{eid}/promotions", headers=env.ha, json={"config_index": 1}
        ).json()
        denied = env.c.post(
            f"/v1/eval-promotions/{p2['id']}/decision", headers=env.h, json={"approve": False}
        ).json()
        assert denied["status"] == "denied" and denied["previous"] is None
        assert env.c.get(f"/v1/knowledge-bases/{kb}", headers=env.h).json()["answer_defaults"] == {}
        history = env.c.get("/v1/eval-promotions", params={"knowledge_base_id": kb}, headers=env.h).json()[
            "data"
        ]
        assert [x["status"] for x in history] == ["denied", "rolled_back"]
        other = {"X-Organization-ID": new_org()}
        assert env.c.get(f"/v1/eval-experiments/{eid}", headers=other).status_code == 404
        assert env.c.get("/v1/eval-promotions", headers=other).json()["data"] == []
        assert env.c.post(f"/v1/eval-promotions/{p2['id']}/rollback", headers=other).status_code == 409


def test_chat_uses_promoted_defaults(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        with psycopg.connect(ADMIN_URL or DB_URL) as conn:  # type: ignore[arg-type]
            conn.execute(
                'UPDATE knowledge_bases SET answer_defaults = \'{"k": 1, "min_score": 0.15}\' WHERE id = %s',
                (kb,),
            )
        r = env.c.post(
            f"/v1/knowledge-bases/{kb}/chat",
            headers=env.h,
            json={"message": "Refund window?", "model": CHAT, "stream": False},
        )
        assert r.status_code == 200, r.text
        assert len(r.json()["sources"]) == 1  # k = 1 from the knowledge base
        r2 = env.c.post(
            f"/v1/knowledge-bases/{kb}/chat",
            headers=env.h,
            json={"message": "Refund window?", "model": CHAT, "stream": False, "k": 3, "min_score": 0.0},
        )
        assert len(r2.json()["sources"]) > 1  # the request's own k wins


def test_resume_without_repeating_stop_and_budgets(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        did = env.dataset(kb)["id"]
        store = env.c.app.state.evaluation.store  # type: ignore[attr-defined]
        runner = env.c.app.state.evaluation.runner  # type: ignore[attr-defined]
        eid = env.experiment(did, [{"model": CHAT, "min_score": 0.15}]).json()["id"]
        from uuid import UUID

        org = UUID(env.org)
        # a previous worker stored the first question before it crashed
        env.c.portal.call(
            store.save_result,
            org,
            UUID(eid),
            0,
            0,
            "ok",
            {"answer": "from before"},
            {"mrr": 0.0},
            {"model_calls": 1},
            5,
        )
        assert env.c.portal.call(runner.execute, org, UUID(eid)) == "completed"
        exp = env.get(eid)
        assert exp["results"][0]["output"] == {"answer": "from before"}  # kept, not repeated
        assert exp["summary"]["configs"][0]["done"] == 2
        # stop
        eid2 = env.experiment(did, [{"model": CHAT}]).json()["id"]
        assert env.c.post(f"/v1/eval-experiments/{eid2}/stop", headers=env.h).status_code == 200
        env.work()
        assert env.get(eid2)["status"] == "stopped" and env.get(eid2)["results"] == []
        assert env.c.post(f"/v1/eval-experiments/{eid2}/stop", headers=env.h).status_code == 409
        # budgets: one model call allowed in total
        eid3 = env.experiment(
            did, [{"model": CHAT, "min_score": 0.15}], budgets={"max_model_calls": 1}
        ).json()["id"]
        env.work()
        exp3 = env.get(eid3)
        assert exp3["status"] == "completed" and exp3["summary"]["stopped_by_budget"] == "model calls"
        assert exp3["summary"]["done"] < 2
        # invalid configurations are refused before anything runs
        bad = env.experiment(
            did, [{"model": CHAT, "knowledge_base_id": "00000000-0000-0000-0000-000000000001"}]
        )
        assert bad.status_code == 422
        assert (
            env.experiment(
                did,
                [
                    {
                        "kind": "workflow",
                        "workflow_id": "00000000-0000-0000-0000-000000000001",
                        "workflow_version": 1,
                    }
                ],
            ).status_code
            == 422
        )
        assert env.experiment(did, [{"model": CHAT}] * 5).status_code == 422


def test_gates_run_on_demand_and_on_schedule(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        did = env.dataset(kb)["id"]
        assert (
            env.c.post(
                "/v1/eval-gates",
                headers=env.ha,
                json={"dataset_id": did, "name": "bad", "config": {"model": CHAT}, "thresholds": {"nope": 1}},
            ).status_code
            == 422
        )
        assert (
            env.c.post(
                "/v1/eval-gates",
                headers=env.ha,
                json={
                    "dataset_id": did,
                    "name": "bad",
                    "config": {"model": CHAT},
                    "thresholds": {"mrr": 0.5},
                    "cron": "* * * * *",
                },
            ).status_code
            == 422
        )  # more often than every 5 minutes
        g = env.c.post(
            "/v1/eval-gates",
            headers=env.ha,
            json={
                "dataset_id": did,
                "name": "Nightly",
                "config": {"model": CHAT, "min_score": 0.15},
                "thresholds": {"hit_rate": 0.9, "latency_ms": 600000},
                "cron": "0 3 * * *",
            },
        )
        assert g.status_code == 201, g.text
        gid = g.json()["id"]
        assert g.json()["next_run_at"] is not None
        run = env.c.post(f"/v1/eval-gates/{gid}/runs", headers=env.ha)
        assert run.status_code == 202
        env.work()
        verdict = env.c.get(f"/v1/eval-gates/{gid}", headers=env.h).json()["last_experiment"]["verdict"]
        assert verdict["passed"] is True and verdict["failures"] == []
        strict = env.c.patch(
            f"/v1/eval-gates/{gid}", headers=env.h, json={"thresholds": {"faithfulness": 0.5}}
        )
        assert strict.status_code == 200
        env.c.post(f"/v1/eval-gates/{gid}/runs", headers=env.ha)
        env.work()
        failed = env.c.get(f"/v1/eval-gates/{gid}", headers=env.h).json()["last_experiment"]["verdict"]
        assert failed["passed"] is False and failed["failures"][0] == {
            "metric": "faithfulness",
            "threshold": 0.5,
            "value": None,
        }
        # schedule: make it due, the worker fires it
        with psycopg.connect(ADMIN_URL or DB_URL) as conn:  # type: ignore[arg-type]
            conn.execute(
                "UPDATE eval_gates SET next_run_at = now() - interval '1 minute' WHERE id = %s", (gid,)
            )
        worker = env.c.app.state.evaluation.worker  # type: ignore[attr-defined]
        assert env.c.portal.call(worker.fire_due) >= 1
        gates = env.c.get("/v1/eval-gates", headers=env.h).json()["data"]
        assert gates[0]["last_status"] == "queued" and gates[0]["name"] == "Nightly"
        env.work()
        assert (
            env.c.patch(f"/v1/eval-gates/{gid}", headers=env.h, json={"enabled": False}).json()["enabled"]
            is False
        )
        other = {"X-Organization-ID": new_org()}
        assert env.c.post(f"/v1/eval-gates/{gid}/runs", headers=other).status_code == 404
        assert env.c.delete(f"/v1/eval-gates/{gid}", headers=env.h).status_code == 204


def test_workflow_configuration(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        kb = index(env)
        did = env.dataset(kb)["id"]
        wf = env.c.post(
            "/v1/workflows",
            headers=env.ha,
            json={"name": "QA", "template": {"key": "document-qa", "knowledge_base_id": kb, "model": CHAT}},
        ).json()
        assert env.c.post(f"/v1/workflows/{wf['id']}/publish", headers=env.h, json={}).status_code == 200
        r = env.experiment(
            did,
            [
                {"label": "RAG", "model": CHAT, "min_score": 0.15},
                {"label": "Workflow", "kind": "workflow", "workflow_id": wf["id"], "workflow_version": 1},
            ],
        )
        assert r.status_code == 202, r.text
        env.work()
        exp = env.get(r.json()["id"])
        assert exp["status"] == "completed"
        wf_rows = [x for x in exp["results"] if x["config_index"] == 1]
        assert len(wf_rows) == 2 and all(x["status"] == "ok" for x in wf_rows), wf_rows
        assert wf_rows[0]["output"]["answer"] and "mrr" not in wf_rows[0]["metrics"]
        p = env.c.post(
            f"/v1/eval-experiments/{exp['id']}/promotions", headers=env.ha, json={"config_index": 1}
        )
        assert p.status_code == 422  # workflow versions are published in the Workflow Builder
