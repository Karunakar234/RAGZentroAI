"""Ready-made workflows (v0.16). `{kb}` and `{model}` are filled in when a workflow is created from one."""

import json
from typing import Any


def _n(i: str, t: str, x: float, y: float, **config: Any) -> dict[str, Any]:
    return {"id": i, "type": t, "config": config, "position": {"x": x, "y": y}}


def _e(s: str, t: str, h: str = "out") -> dict[str, Any]:
    return {"source": s, "target": t, "handle": h}


TEMPLATES: dict[str, dict[str, Any]] = {
    "document-qa": {
        "name": "Document Q&A",
        "description": "Answer a question from a knowledge base, with citations; say so when the documents do not cover it.",
        "input": {"question": "How long do I have to request a refund?"},
        "graph": {
            "nodes": [
                _n("start", "trigger", 0, 0, fields=["question"]),
                _n(
                    "answer",
                    "answer",
                    0,
                    120,
                    knowledge_base_id="{kb}",
                    question="{{ input.question }}",
                    model="{model}",
                ),
                _n("covered", "condition", 0, 240, expression="nodes.answer.status == 'complete'"),
                _n(
                    "result",
                    "output",
                    -160,
                    360,
                    value="{'answer': nodes.answer.text, 'sources': nodes.answer.citations}",
                ),
                _n(
                    "not_covered",
                    "output",
                    160,
                    360,
                    value="{'answer': 'The documents do not cover this question.', 'sources': []}",
                ),
            ],
            "edges": [
                _e("start", "answer"),
                _e("answer", "covered"),
                _e("covered", "result", "true"),
                _e("covered", "not_covered", "false"),
            ],
        },
    },
    "research-report": {
        "name": "Research report with agents",
        "description": "A team of agents researches a topic; the result is formatted as a short report.",
        "input": {"topic": "refunds and shipping"},
        "graph": {
            "nodes": [
                _n("start", "trigger", 0, 0, fields=["topic"]),
                _n(
                    "brief",
                    "prompt",
                    0,
                    120,
                    template="Research {{ input.topic }}: give the key rules, numbers and exceptions.",
                ),
                _n(
                    "team",
                    "multi_agent",
                    0,
                    240,
                    knowledge_base_id="{kb}",
                    task="{{ nodes.brief.text }}",
                    model="{model}",
                ),
                _n(
                    "report",
                    "output",
                    0,
                    360,
                    value="{'title': 'Report: ' + input.topic, 'body': nodes.team.text, 'sources': nodes.team.citations}",
                ),
            ],
            "edges": [_e("start", "brief"), _e("brief", "team"), _e("team", "report")],
        },
    },
    "data-question": {
        "name": "Data question with SQL",
        "description": "Turn a question into SQL over the knowledge base's tables and return the rows with the query.",
        "input": {"question": "What were total sales by region?"},
        "graph": {
            "nodes": [
                _n("start", "trigger", 0, 0, fields=["question"]),
                _n(
                    "query",
                    "sql",
                    0,
                    120,
                    knowledge_base_id="{kb}",
                    question="{{ input.question }}",
                    model="{model}",
                ),
                _n(
                    "result",
                    "output",
                    0,
                    240,
                    value="{'sql': nodes.query.sql, 'columns': nodes.query.columns, 'rows': nodes.query.rows}",
                ),
            ],
            "edges": [_e("start", "query"), _e("query", "result")],
        },
    },
    "triage-approval": {
        "name": "Triage with approval",
        "description": "Draft a reply to a customer message from the documents; urgent messages need a person's approval first.",
        "input": {"message": "My order arrived broken and I need a refund today!", "customer": "Ana"},
        "graph": {
            "nodes": [
                _n("start", "trigger", 0, 0, fields=["message", "customer"]),
                _n(
                    "urgent",
                    "condition",
                    0,
                    120,
                    expression="contains(input.message, 'urgent') or contains(input.message, 'today') or contains(input.message, 'broken')",
                ),
                _n(
                    "review",
                    "approval",
                    -160,
                    240,
                    message="Urgent message from {{ input.customer }}: {{ input.message }}. Draft a reply?",
                ),
                _n(
                    "draft",
                    "answer",
                    0,
                    360,
                    knowledge_base_id="{kb}",
                    question="Write a short reply to {{ input.customer }} who wrote: {{ input.message }}",
                    model="{model}",
                ),
                _n(
                    "reply",
                    "output",
                    0,
                    480,
                    value="{'reply': nodes.draft.text, 'sources': nodes.draft.citations}",
                ),
                _n(
                    "declined",
                    "output",
                    -320,
                    360,
                    value="{'reply': null, 'note': 'A person declined to draft a reply.'}",
                ),
            ],
            "edges": [
                _e("start", "urgent"),
                _e("urgent", "review", "true"),
                _e("urgent", "draft", "false"),
                _e("review", "draft", "approved"),
                _e("review", "declined", "denied"),
                _e("draft", "reply"),
            ],
        },
    },
}


def instantiate(key: str, kb_id: str, model: str) -> dict[str, Any]:
    """The template's graph with the knowledge base and model filled in (json-safe substitution)."""
    raw = json.dumps(TEMPLATES[key]["graph"])
    raw = raw.replace('"{kb}"', json.dumps(kb_id)).replace('"{model}"', json.dumps(model))
    return dict(json.loads(raw))


def public() -> list[dict[str, Any]]:
    return [
        {
            "key": k,
            "name": t["name"],
            "description": t["description"],
            "input": t["input"],
            "node_types": sorted({n["type"] for n in t["graph"]["nodes"]}),
        }
        for k, t in TEMPLATES.items()
    ]
