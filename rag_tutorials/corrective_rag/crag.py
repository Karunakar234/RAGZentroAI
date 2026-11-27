"""
Corrective RAG (CRAG) with LangGraph
====================================
Plain RAG trusts whatever the retriever returns. If the documents are
irrelevant, the model either hallucinates or says "I don't know".

Corrective RAG adds a GRADER step: the model checks each retrieved chunk for
relevance. If nothing relevant survives, it rewrites the query and searches
the web instead.

                ┌──────────┐    ┌───────────────┐  relevant docs  ┌──────────┐
     START ───► │ retrieve │ ─► │ grade_documents│ ──────────────► │ generate │ ─► END
                └──────────┘    └───────────────┘                 └──────────┘
                                        │ none relevant                ▲
                                        ▼                              │
                                ┌──────────────┐   ┌────────────┐      │
                                │ rewrite_query │─► │ web_search │ ─────┘
                                └──────────────┘   └────────────┘

LangGraph lets you write this as a STATE MACHINE: nodes are plain functions
that read and update a shared state dict, and edges (including conditional
ones) decide what runs next.
"""
import os
from pathlib import Path
from typing import TypedDict

import numpy as np
import ollama
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"


# ------------------------------------------------------------------ tiny vector store
class KnowledgeBase:
    """In-memory vector store (same math as foundations/04). Good enough for a few hundred chunks."""

    def __init__(self, folder: Path = KNOWLEDGE_DIR):
        self.chunks: list[str] = []
        for f in sorted(folder.glob("*.md")):
            # one chunk per paragraph, tagged with the file name
            self.chunks += [f"({f.stem}) {p.strip()}" for p in f.read_text(encoding="utf-8").split("\n\n") if len(p.strip()) > 40]
        self.vectors = self._embed(self.chunks) if self.chunks else np.zeros((0, 1))

    @staticmethod
    def _embed(texts: list[str]) -> np.ndarray:
        v = np.array(ollama.embed(model=EMBED_MODEL, input=texts).embeddings, dtype=float)
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    def search(self, query: str, k: int = 3) -> list[str]:
        if not self.chunks:
            return []
        scores = self.vectors @ self._embed([query])[0]
        return [self.chunks[i] for i in np.argsort(scores)[::-1][:k]]


# ------------------------------------------------------------------ graph state
class State(TypedDict, total=False):
    question: str
    documents: list[str]
    search_query: str
    used_web: bool
    answer: str
    trace: list[str]  # human-readable log of the path taken


class Grade(BaseModel):
    relevant: bool


def build_graph(kb: KnowledgeBase, web_search_fn=None):
    """Build and compile the CRAG graph. web_search_fn is injectable for testing."""

    def retrieve(state: State) -> State:
        docs = kb.search(state["question"])
        return {"documents": docs, "trace": state.get("trace", []) + [f"retrieve: {len(docs)} chunks"]}

    def grade_documents(state: State) -> State:
        kept = []
        for doc in state["documents"]:
            resp = ollama.chat(
                model=MODEL,
                messages=[{"role": "user", "content":
                           f"Does this document contain information useful for answering the question?\n\n"
                           f"Question: {state['question']}\n\nDocument: {doc}\n\nAnswer with JSON."}],
                format=Grade.model_json_schema(), options={"temperature": 0},
            )
            if Grade.model_validate_json(resp.message.content).relevant:
                kept.append(doc)
        return {"documents": kept, "trace": state["trace"] + [f"grade: {len(kept)}/{len(state['documents'])} relevant"]}

    def decide(state: State) -> str:
        # Conditional edge: the returned string picks the next node.
        return "generate" if state["documents"] else "rewrite_query"

    def rewrite_query(state: State) -> State:
        q = ollama.chat(model=MODEL, messages=[{"role": "user", "content":
                        f"Rewrite this question as a short, keyword-rich web search query. "
                        f"Return only the query.\n\n{state['question']}"}]).message.content.strip().strip('"')
        return {"search_query": q, "trace": state["trace"] + [f"rewrite: '{q}'"]}

    def web_search(state: State) -> State:
        search = web_search_fn or _ddg_search
        results = search(state["search_query"])
        return {"documents": results, "used_web": True, "trace": state["trace"] + [f"web_search: {len(results)} results"]}

    def generate(state: State) -> State:
        context = "\n\n".join(f"[{i}] {d}" for i, d in enumerate(state["documents"], 1))
        prompt = (f"Answer the question using the context. Cite like [1]. Be concise.\n\n"
                  f"Context:\n{context}\n\nQuestion: {state['question']}")
        ans = ollama.chat(model=MODEL, messages=[{"role": "user", "content": prompt}]).message.content
        return {"answer": ans, "trace": state["trace"] + ["generate"]}

    g = StateGraph(State)
    for name, fn in [("retrieve", retrieve), ("grade_documents", grade_documents),
                     ("rewrite_query", rewrite_query), ("web_search", web_search), ("generate", generate)]:
        g.add_node(name, fn)
    g.add_edge(START, "retrieve")
    g.add_edge("retrieve", "grade_documents")
    g.add_conditional_edges("grade_documents", decide, {"generate": "generate", "rewrite_query": "rewrite_query"})
    g.add_edge("rewrite_query", "web_search")
    g.add_edge("web_search", "generate")
    g.add_edge("generate", END)
    return g.compile()


def _ddg_search(query: str, n: int = 4) -> list[str]:
    from ddgs import DDGS

    try:
        return [f"{r['title']}: {r['body']} ({r['href']})" for r in DDGS().text(query, max_results=n)]
    except Exception as exc:
        return [f"(web search failed: {exc})"]
