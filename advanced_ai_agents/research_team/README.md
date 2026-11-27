# 🧑‍🔬 Multi-Agent Research Team

Four agents work together to research a topic and write a cited report. A critic sends drafts back until they're good enough.

```bash
pip install -r requirements.txt
streamlit run app.py          # UI with a live activity feed
python team.py "your topic"   # or from the terminal
```

## How it works
| Agent | Job | Technique |
|---|---|---|
| 🧭 Planner | Split the topic into 3–4 sub-questions | Structured output (`Plan` schema) |
| 🔎 Researcher | Research each sub-question | Agent loop + `web_search` tool |
| ✍️ Writer | Turn the notes into a Markdown report | Plain generation, grounded in the notes |
| 🧐 Critic | Approve the draft or request changes | Structured output (`Review` schema) → revision loop |

`Agent` is a ~30-line class: a name, a system prompt, optional tools, and the same loop as foundations/02. **No framework is needed.** Frameworks like CrewAI and LangGraph package this same pattern.

## Try it yourself
- Run the researchers **in parallel** with `concurrent.futures.ThreadPoolExecutor` and see how much faster it gets.
- Add a **Fact-checker** agent between the Researcher and the Writer.
- Give each agent a *different* model (e.g. a small fast one for the Planner and a bigger one for the Writer).
- Rebuild it in CrewAI or LangGraph and compare how much code each takes.
