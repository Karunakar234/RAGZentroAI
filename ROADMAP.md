# 🗺️ Roadmap: apps to build yourself next

When you've finished the learning path, try adding these. Each one maps to a category in awesome-llm-apps.

| Category | Idea | Hints |
|---|---|---|
| voice_ai_agents | Voice assistant | `faster-whisper` for speech-to-text, `piper-tts` for text-to-speech, reuse the agent loop from foundations/02 |
| vision agents | Receipt / screenshot reader | `ollama pull qwen3-vl` (or `llava`); pass `images=[path]` in the message |
| generative_ui_agents | Agent that returns charts | Have the model output a JSON chart spec (foundations/03) and render it with `st.bar_chart` / Plotly |
| rag_tutorials | Hybrid search RAG | Combine BM25 keyword search (`rank_bm25`) with vector search and merge the scores |
| rag_tutorials | Chat with your codebase | Chunk by function/class instead of by characters; store the file path in the metadata |
| advanced_ai_agents | Coding agent | Tools: `read_file`, `write_file`, `run_tests`; confirm before writes |
| mcp_ai_agents | GitHub MCP agent | Connect to an existing MCP server instead of writing your own |
| frameworks | Same agent in 3 frameworks | Rebuild ai_travel_agent with LangGraph, CrewAI and Pydantic AI and compare them |
| fine-tuning | LoRA fine-tune a small model | Unsloth + a small dataset, then import the result into Ollama with a `Modelfile` |
| Java bonus | Spring AI port | Port data_analysis_agent to Spring Boot + Spring AI's Ollama starter |
