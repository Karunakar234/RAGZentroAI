# 🛠️ Corrective RAG (LangGraph)

RAG that **checks its own retrieval**. Irrelevant chunks are thrown away, and if nothing useful is left the agent rewrites the query and searches the web.

```bash
pip install -r requirements.txt
python main.py
```
Ask *"How does Ollama tool calling work?"* (answered from `knowledge/`), then *"Who won the most recent Super Bowl?"* (graded irrelevant, so it goes to the web). The printed **path** shows which branch ran.

## How it works
```
retrieve → grade_documents ─(relevant)──────────────────────► generate
                         └─(none relevant)→ rewrite_query → web_search ┘
```
- **LangGraph** models the flow as a state machine. Each node is a plain function `State -> partial State`, and `add_conditional_edges` picks the branch.
- **Grading** uses structured output (`format=Grade.model_json_schema()`) so the model returns a clean `{"relevant": true/false}`.
- The knowledge base is the `.md` files in `knowledge/`. Drop your own notes in there.

## Try it yourself
- Add a **hallucination check** node after `generate`: "Is this answer supported by the context?" If not, loop back.
- Keep partially relevant docs *and* add web results (CRAG's "ambiguous" case).
- Render the graph: `print(build_graph(kb).get_graph().draw_mermaid())` and paste the output into mermaid.live.
