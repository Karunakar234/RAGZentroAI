from conftest import ROOT, load_app_module, reply

travel = load_app_module("starter_ai_agents/ai_travel_agent/agent.py", "travel_agent")
data = load_app_module("starter_ai_agents/data_analysis_agent/agent.py", "data_agent")
SAMPLE = ROOT / "starter_ai_agents/data_analysis_agent/sample_sales.csv"


def test_travel_agent_searches_then_writes(fake_ollama, monkeypatch):
    searched = []
    monkeypatch.setattr(travel, "web_search", lambda query, max_results=5: searched.append(query) or f"results for {query}")

    def responder(messages, tools=None, **kw):
        if not any(isinstance(m, dict) and m.get("role") == "tool" for m in messages):
            return reply(tool_calls=[("web_search", {"query": "Lisbon food March"})])
        return reply("## Day 1\nPastéis de nata in Belém")

    fake_ollama.responder = responder
    seen = []
    plan = travel.plan_trip("Lisbon", 2, "March", "mid-range", "food", on_tool_call=lambda n, a, r: seen.append(n))
    assert "## Day 1" in plan and searched == ["Lisbon food March"] and seen == ["web_search"]


def test_data_tools_compute_real_numbers():
    df = data.load_table(SAMPLE, "sample_sales.csv")
    tools = {t.__name__: t for t in data.make_tools(df)}
    expected_top = df.groupby("region")["revenue"].sum().idxmax()
    assert tools["group_aggregate"]("region", "revenue", "sum").splitlines()[1].startswith(expected_top)
    assert "Error" in tools["group_aggregate"]("nope", "revenue")
    assert "Error" in tools["group_aggregate"]("region", "revenue", "drop_table")
    assert tools["filter_rows"]("units", ">", "20").split()[0].isdigit()
    assert "Error" in tools["filter_rows"]("units", ">", "lots")
    assert tools["filter_rows"]("product", "contains", "lap").split()[0] != "0"
    assert -1 <= float(tools["correlation"]("discount_pct", "units")) <= 1
    assert "rows" in tools["describe_data"]()


def test_data_agent_loop_keeps_history(fake_ollama):
    df = data.load_table(SAMPLE, "sample_sales.csv")

    def responder(messages, tools=None, **kw):
        last = messages[-1]
        if isinstance(last, dict) and last.get("role") == "user":
            return reply(tool_calls=[("group_aggregate", {"group_by": "region", "column": "revenue", "agg": "sum"})])
        return reply("East leads.")

    fake_ollama.responder = responder
    answer, history = data.ask(df, "Top region?")
    assert answer == "East leads."
    answer2, history2 = data.ask(df, "And the lowest?", history)
    assert history2 is history and sum(1 for m in history2 if isinstance(m, dict) and m.get("role") == "user") == 2
