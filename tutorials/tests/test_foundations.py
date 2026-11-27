import json

from conftest import load_app_module, reply

tools_mod = load_app_module("foundations/02_tool_calling_from_scratch/main.py", "f02")
struct_mod = load_app_module("foundations/03_structured_output/main.py", "f03")
embed_mod = load_app_module("foundations/04_embeddings_and_similarity/main.py", "f04")
hello_mod = load_app_module("foundations/01_hello_ollama/main.py", "f01")


def test_hello_non_streaming(fake_ollama):
    fake_ollama.responder = lambda **kw: reply("Hi there")
    assert hello_mod.ask([{"role": "user", "content": "hi"}], stream=False) == "Hi there"


def test_calculator_is_safe():
    assert tools_mod.calculator("(12.5 * 4) / 2") == "25.0"
    assert tools_mod.calculator("2 ** 10") == "1024"
    assert tools_mod.calculator("__import__('os').system('echo hacked')").startswith("Error")


def test_convert_units_accepts_string_numbers():
    assert tools_mod.convert_units("42", "km", "miles") == "26.098 miles"
    assert tools_mod.convert_units(100, "c", "f") == "212.0 f"
    assert tools_mod.convert_units(1, "km", "parsecs").startswith("Error")


def test_agent_loop_runs_tools_then_answers(fake_ollama):
    def responder(messages, tools=None, **kw):
        tool_msgs = [m for m in messages if isinstance(m, dict) and m.get("role") == "tool"]
        if not tool_msgs:  # first call: ask for two tools at once
            return reply(tool_calls=[("calculator", {"expression": "2340 * 0.15"}),
                                     ("convert_units", {"value": 42, "from_unit": "km", "to_unit": "miles"})])
        return reply(f"Results: {[m['content'] for m in tool_msgs]}")

    fake_ollama.responder = responder
    answer = tools_mod.run_agent("15% of 2340 and 42 km in miles?", verbose=False)
    assert "351.0" in answer and "26.098 miles" in answer
    assert len(fake_ollama.calls) == 2
    assert fake_ollama.calls[0]["tools"]  # tool schemas were sent


def test_agent_loop_reports_bad_tool_and_stops(fake_ollama, monkeypatch):
    monkeypatch.setattr(tools_mod, "MAX_STEPS", 3)
    fake_ollama.responder = lambda **kw: reply(tool_calls=[("no_such_tool", {})])
    assert tools_mod.run_agent("loop forever", verbose=False).startswith("Stopped")
    tool_results = [m["content"] for m in fake_ollama.calls[-1]["messages"] if isinstance(m, dict) and m.get("role") == "tool"]
    assert all("unknown tool" in r for r in tool_results)


VALID_JOB = {
    "title": "Senior Java Full Stack Engineer", "company": "Acme Payments", "location": "Tampa, FL",
    "work_mode": "hybrid", "seniority": "senior", "required_skills": ["Java", "Spring Boot", "Kafka"],
    "nice_to_have_skills": ["AWS"], "years_experience": 8, "salary": {"minimum": 145000, "maximum": 175000},
}


def test_structured_output_parses(fake_ollama):
    fake_ollama.responder = lambda **kw: reply(json.dumps(VALID_JOB))
    job = struct_mod.extract(struct_mod.SAMPLE)
    assert job.work_mode == "hybrid" and job.salary.maximum == 175000
    assert "properties" in fake_ollama.calls[0]["format"]  # schema was passed


def test_structured_output_self_corrects(fake_ollama):
    responses = iter([reply('{"title": "oops"}'), reply(json.dumps(VALID_JOB))])
    fake_ollama.responder = lambda **kw: next(responses)
    job = struct_mod.extract("posting")
    assert job.company == "Acme Payments"
    assert "invalid" in fake_ollama.calls[1]["messages"][-1]["content"]


def test_semantic_search_ranks_related_doc_first(fake_ollama):
    vectors = embed_mod.embed(embed_mod.DOCUMENTS)
    top_score, top_doc = embed_mod.search("event streaming platform", vectors, embed_mod.DOCUMENTS, k=1)[0]
    assert "Kafka" in top_doc and 0 < top_score <= 1.0001
