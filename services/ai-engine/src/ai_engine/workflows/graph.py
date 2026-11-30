"""Workflow graphs (v0.16): node types, their configuration and code-side validation.

A graph is `{"nodes": [{id, type, config, position}], "edges": [{source, target, handle}]}`. Edges decide
execution order and branching; data moves through expressions that read earlier nodes (`nodes.<id>`) and the
run input (`input`). Validation runs on every save and again before every run, so a graph that does not
validate can never be published or executed.
"""

from collections import defaultdict, deque
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_engine.workflows.expr import ExprError, parse, references, template_parts

MAX_NODES = 50
MAX_EDGES = 100
NODE_ID = r"^[A-Za-z][A-Za-z0-9_-]{0,39}$"


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TriggerConfig(_Config):
    fields: list[str] = Field(default_factory=list, max_length=20)  # documented input fields (UI only)


class PromptConfig(_Config):
    prompt_id: str | None = None  # a Prompt Library prompt …
    version: int | None = Field(default=None, ge=1)
    variables: dict[str, str] = Field(default_factory=dict, max_length=20)  # name -> text with {{ }}
    template: str | None = Field(default=None, max_length=8000)  # … or an inline template with {{ }}


class RetrieveConfig(_Config):
    knowledge_base_id: str
    query: str = Field(min_length=1, max_length=4000)
    k: int = Field(default=5, ge=1, le=20)


class AnswerConfig(_Config):
    knowledge_base_id: str
    question: str = Field(min_length=1, max_length=8000)
    model: str = Field(min_length=3, max_length=200)


class AgentConfig(_Config):
    knowledge_base_id: str
    task: str = Field(min_length=1, max_length=8000)
    model: str = Field(min_length=3, max_length=200)
    mcp: bool = False  # MCP tools with side effects still pause for approval


class SqlConfig(_Config):
    knowledge_base_id: str
    question: str = Field(min_length=1, max_length=4000)
    model: str = Field(min_length=3, max_length=200)


class McpToolConfig(_Config):
    tool: str = Field(pattern=r"^mcp_[A-Za-z0-9_]{1,80}$")
    arguments: dict[str, str] = Field(default_factory=dict, max_length=30)  # name -> text with {{ }}


class ConditionConfig(_Config):
    expression: str = Field(min_length=1, max_length=1000)


class ApprovalConfig(_Config):
    message: str = Field(min_length=1, max_length=2000)


class TransformConfig(_Config):
    expression: str = Field(min_length=1, max_length=1000)


class OutputConfig(_Config):
    value: str = Field(min_length=1, max_length=1000)  # an expression


NODE_TYPES: dict[str, dict[str, Any]] = {
    "trigger": {"config": TriggerConfig, "handles": ["out"], "label": "Trigger", "output": "object"},
    "prompt": {"config": PromptConfig, "handles": ["out"], "label": "Prompt template", "output": "text"},
    "retrieve": {"config": RetrieveConfig, "handles": ["out"], "label": "Retrieve", "output": "passages"},
    "answer": {"config": AnswerConfig, "handles": ["out"], "label": "Answer (RAG)", "output": "answer"},
    "agent": {"config": AgentConfig, "handles": ["out"], "label": "Agent", "output": "answer"},
    "multi_agent": {
        "config": AgentConfig,
        "handles": ["out"],
        "label": "Multi-agent team",
        "output": "answer",
    },
    "sql": {"config": SqlConfig, "handles": ["out"], "label": "SQL question", "output": "table"},
    "mcp_tool": {"config": McpToolConfig, "handles": ["out"], "label": "MCP tool", "output": "text"},
    "condition": {
        "config": ConditionConfig,
        "handles": ["true", "false"],
        "label": "Condition",
        "output": "bool",
    },
    "approval": {
        "config": ApprovalConfig,
        "handles": ["approved", "denied"],
        "label": "Approval",
        "output": "decision",
    },
    "transform": {"config": TransformConfig, "handles": ["out"], "label": "Transform", "output": "any"},
    "output": {"config": OutputConfig, "handles": [], "label": "Output", "output": "any"},
}
# which config fields are {{ }} text (rendered) and which are plain expressions
TEXT_FIELDS = {
    "retrieve": ["query"],
    "answer": ["question"],
    "agent": ["task"],
    "multi_agent": ["task"],
    "sql": ["question"],
    "approval": ["message"],
}
EXPR_FIELDS = {"condition": ["expression"], "transform": ["expression"], "output": ["value"]}
MODEL_NODES = {"prompt", "answer", "agent", "multi_agent", "sql"}


class Node(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=NODE_ID)
    type: Literal[
        "trigger",
        "prompt",
        "retrieve",
        "answer",
        "agent",
        "multi_agent",
        "sql",
        "mcp_tool",
        "condition",
        "approval",
        "transform",
        "output",
    ]
    config: dict[str, Any] = Field(default_factory=dict)
    position: dict[str, float] = Field(default_factory=lambda: {"x": 0.0, "y": 0.0})
    label: str | None = Field(default=None, max_length=80)


class Edge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    target: str
    handle: str = "out"


class Graph(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nodes: list[Node] = Field(default_factory=list, max_length=MAX_NODES)
    edges: list[Edge] = Field(default_factory=list, max_length=MAX_EDGES)


class GraphProblem(BaseModel):
    node: str | None = None
    message: str


def _texts(node: Node, config: BaseModel) -> tuple[list[str], list[str]]:
    """(expressions inside {{ }} text fields, plain expression fields) of one node."""
    data = config.model_dump()
    texts = [data[f] for f in TEXT_FIELDS.get(node.type, []) if data.get(f)]
    if node.type == "prompt":
        texts += list(data["variables"].values()) + ([data["template"]] if data.get("template") else [])
    if node.type == "mcp_tool":
        texts += list(data["arguments"].values())
    exprs = [data[f] for f in EXPR_FIELDS.get(node.type, [])]
    parts: list[str] = []
    for t in texts:
        parts += template_parts(t)
    return parts, exprs


def validate(raw: Any) -> tuple[Graph | None, list[GraphProblem]]:
    """Every problem found (empty list = valid). Problems name the node, so the editor can mark it."""
    try:
        graph = Graph.model_validate(raw)
    except ValidationError as exc:
        return None, [
            GraphProblem(message=f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}")
            for e in exc.errors()[:20]
        ]
    problems: list[GraphProblem] = []
    ids = [n.id for n in graph.nodes]
    by_id = {n.id: n for n in graph.nodes}
    if len(set(ids)) != len(ids):
        problems.append(GraphProblem(message="node ids must be unique"))
    triggers = [n for n in graph.nodes if n.type == "trigger"]
    if len(triggers) != 1:
        problems.append(GraphProblem(message="a workflow has exactly one trigger"))
    if not any(n.type == "output" for n in graph.nodes):
        problems.append(GraphProblem(message="a workflow needs at least one output"))

    incoming: dict[str, list[Edge]] = defaultdict(list)
    outgoing: dict[str, list[Edge]] = defaultdict(list)
    seen_edges: set[tuple[str, str, str]] = set()
    for e in graph.edges:
        if e.source not in by_id or e.target not in by_id:
            problems.append(GraphProblem(message=f"edge {e.source} → {e.target} points to a missing node"))
            continue
        if e.handle not in NODE_TYPES[by_id[e.source].type]["handles"]:
            problems.append(
                GraphProblem(
                    node=e.source, message=f"'{e.handle}' is not an output of a {by_id[e.source].type} node"
                )
            )
        if by_id[e.target].type == "trigger":
            problems.append(
                GraphProblem(node=e.target, message="the trigger cannot have incoming connections")
            )
        if e.source == e.target or (e.source, e.target, e.handle) in seen_edges:
            problems.append(GraphProblem(node=e.source, message="duplicate or self connection"))
        seen_edges.add((e.source, e.target, e.handle))
        incoming[e.target].append(e)
        outgoing[e.source].append(e)

    # no cycles (Kahn); every node reachable from the trigger
    order = topological(graph)
    if order is None:
        problems.append(GraphProblem(message="connections form a cycle"))
    if len(triggers) == 1:
        reach, queue = {triggers[0].id}, deque([triggers[0].id])
        while queue:
            for e in outgoing[queue.popleft()]:
                if e.target not in reach:
                    reach.add(e.target)
                    queue.append(e.target)
        for n in graph.nodes:
            if n.id not in reach:
                problems.append(GraphProblem(node=n.id, message="not connected to the trigger"))
    for n in graph.nodes:
        if n.type == "condition" and {e.handle for e in outgoing[n.id]} != {"true", "false"}:
            problems.append(
                GraphProblem(node=n.id, message="a condition needs both a true and a false connection")
            )
        if n.type not in ("trigger", "output") and not outgoing[n.id]:
            problems.append(GraphProblem(node=n.id, message="the result is not used: connect it onward"))

    # configuration and expressions (references must be to nodes that always run before this one)
    ancestors = _ancestors(graph, incoming)
    for n in graph.nodes:
        try:
            config = NODE_TYPES[n.type]["config"].model_validate(n.config)
        except ValidationError as exc:
            problems += [
                GraphProblem(node=n.id, message=f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}")
                for e in exc.errors()[:5]
            ]
            continue
        if n.type == "prompt" and bool(config.prompt_id) == bool(config.template):
            problems.append(
                GraphProblem(
                    node=n.id, message="choose a Prompt Library prompt or write a template, not both"
                )
            )
        try:
            parts, exprs = _texts(n, config)
            for source in parts + exprs:
                for ref in references(source):
                    if ref not in ancestors.get(n.id, set()):
                        problems.append(
                            GraphProblem(
                                node=n.id, message=f"reads nodes.{ref}, which does not run before this node"
                            )
                        )
        except ExprError as exc:
            problems.append(GraphProblem(node=n.id, message=str(exc)))
    return graph, problems


def topological(graph: Graph) -> list[str] | None:
    indegree = {n.id: 0 for n in graph.nodes}
    nexts: dict[str, list[str]] = defaultdict(list)
    for e in graph.edges:
        if e.source in indegree and e.target in indegree:
            indegree[e.target] += 1
            nexts[e.source].append(e.target)
    queue = deque(n.id for n in graph.nodes if indegree[n.id] == 0)
    order: list[str] = []
    while queue:
        x = queue.popleft()
        order.append(x)
        for y in nexts[x]:
            indegree[y] -= 1
            if indegree[y] == 0:
                queue.append(y)
    return order if len(order) == len(graph.nodes) else None


def _ancestors(graph: Graph, incoming: dict[str, list[Edge]]) -> dict[str, set[str]]:
    order = topological(graph) or [n.id for n in graph.nodes]
    out: dict[str, set[str]] = {}
    for x in order:
        acc: set[str] = set()
        for e in incoming.get(x, []):
            acc |= {e.source} | out.get(e.source, set())
        out[x] = acc
    return out


def parse_checked(source: str) -> None:
    parse(source)


def diff(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """What changed between two graphs: nodes added/removed/changed and connections added/removed."""
    on = {n["id"]: n for n in old.get("nodes", [])}
    nn = {n["id"]: n for n in new.get("nodes", [])}
    oe = {(e["source"], e["target"], e.get("handle", "out")) for e in old.get("edges", [])}
    ne = {(e["source"], e["target"], e.get("handle", "out")) for e in new.get("edges", [])}
    return {
        "nodes_added": sorted(nn.keys() - on.keys()),
        "nodes_removed": sorted(on.keys() - nn.keys()),
        "nodes_changed": sorted(
            k for k in on.keys() & nn.keys() if {**on[k], "position": None} != {**nn[k], "position": None}
        ),
        "edges_added": [list(e) for e in sorted(ne - oe)],
        "edges_removed": [list(e) for e in sorted(oe - ne)],
    }
