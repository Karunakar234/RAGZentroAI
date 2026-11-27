import json

from conftest import load_app_module, reply, text_of

rag = load_app_module("rag_tutorials/chat_with_pdf/rag.py", "rag_pdf")
crag = load_app_module("rag_tutorials/corrective_rag/crag.py", "crag")


def test_chunking_covers_text_with_overlap():
    text = " ".join(f"Sentence number {i} talks about topic {i % 7}." for i in range(300))
    chunks = rag.chunk_text(text, size=400, overlap=80)
    assert len(chunks) > 5
    assert all(len(c) <= 400 for c in chunks)
    assert "Sentence number 0" in chunks[0] and "Sentence number 299" in chunks[-1]
    assert rag.chunk_text("") == []


def test_index_add_search_and_reindex(fake_ollama, tmp_path):
    idx = rag.DocumentIndex(path=str(tmp_path / "db"), collection="testdocs")
    n = idx.add("guide.txt", [(1, "Kafka partitions let consumers scale. " * 5), (2, "Spring Security handles login. " * 5)])
    assert n >= 2 and idx.sources() == ["guide.txt"]
    hits = idx.search("How do Kafka partitions scale consumers?", k=1)
    assert hits[0].page == 1 and hits[0].source == "guide.txt"
    count_before = idx.col.count()
    idx.add("guide.txt", [(1, "Replaced content. " * 5)])  # re-index replaces, not duplicates
    assert idx.col.count() < count_before


def test_answer_prompt_contains_numbered_context(fake_ollama):
    fake_ollama.responder = lambda **kw: reply("Partitions [1]")
    chunks = [rag.Chunk("Kafka partitions...", "guide.pdf", 3)]
    assert rag.answer("What are partitions?", chunks) == "Partitions [1]"
    prompt = fake_ollama.calls[0]["messages"][-1]["content"]
    assert "[1] (guide.pdf, p.3)" in prompt and "ONLY" in prompt


def _crag_responder(messages, format=None, **kw):
    prompt = text_of(messages)
    if format:  # grading call
        return reply(json.dumps({"relevant": "Ollama" in prompt.split("Document:")[0]}))
    if "web search query" in prompt:
        return reply('"super bowl winner"')
    return reply("final answer [1]")


def test_crag_answers_from_local_docs(fake_ollama):
    fake_ollama.responder = _crag_responder
    graph = crag.build_graph(crag.KnowledgeBase(), web_search_fn=lambda q: ["should not be used"])
    result = graph.invoke({"question": "How does Ollama tool calling work?", "trace": []})
    assert not result.get("used_web") and result["answer"] == "final answer [1]"
    assert result["trace"][0].startswith("retrieve") and result["trace"][-1] == "generate"


def test_crag_falls_back_to_web(fake_ollama):
    fake_ollama.responder = _crag_responder
    queries = []
    graph = crag.build_graph(crag.KnowledgeBase(), web_search_fn=lambda q: queries.append(q) or ["Team X won"])
    result = graph.invoke({"question": "Who won the most recent Super Bowl?", "trace": []})
    assert result["used_web"] and queries == ["super bowl winner"]
    assert any(t.startswith("rewrite") for t in result["trace"])
