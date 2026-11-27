# 🦙 RAGZentroAI

[![tests](https://github.com/Karunakar234/RAGZentroAI/actions/workflows/tests.yml/badge.svg)](https://github.com/Karunakar234/RAGZentroAI/actions/workflows/tests.yml)

A hands-on collection of AI agents and RAG apps that run **100% locally** on [Ollama](https://ollama.com). No API keys, no cloud bills. Your data stays on your machine.

It's laid out like [awesome-llm-apps](https://github.com/Shubhamsaboo/awesome-llm-apps), but it's built for **learning**. Every app is small, self-contained, and heavily commented, and the apps go from "hello world" up to multi-agent systems.

## 📂 What's inside

| Category | App | What you learn |
|---|---|---|
| **foundations** | [01_hello_ollama](foundations/01_hello_ollama) | Chat, streaming, conversation history |
| | [02_tool_calling_from_scratch](foundations/02_tool_calling_from_scratch) | The agent loop, built by hand with no framework |
| | [03_structured_output](foundations/03_structured_output) | Getting reliable JSON back with Pydantic schemas |
| | [04_embeddings_and_similarity](foundations/04_embeddings_and_similarity) | Embeddings, cosine similarity, and semantic search |
| **starter_ai_agents** | [ai_travel_agent](starter_ai_agents/ai_travel_agent) | Streamlit UI + web-search tool + itinerary writer |
| | [data_analysis_agent](starter_ai_agents/data_analysis_agent) | Asking questions about a CSV/Excel file with safe pandas tools |
| **rag_tutorials** | [chat_with_pdf](rag_tutorials/chat_with_pdf) | Chunking → embeddings → ChromaDB → answers with citations |
| | [corrective_rag](rag_tutorials/corrective_rag) | LangGraph: grade the retrieved docs, fall back to web search |
| **advanced_ai_agents** | [research_team](advanced_ai_agents/research_team) | Multi-agent: planner → researcher → writer → critic |
| **mcp_ai_agents** | [notes_mcp_agent](mcp_ai_agents/notes_mcp_agent) | Building an MCP server and connecting a local LLM to it |
| **memory_agents** | [chat_with_memory](memory_agents/chat_with_memory) | Long-term memory that survives restarts (SQLite + embeddings) |
| **always_on_agents** | [folder_watcher](always_on_agents/folder_watcher) | A background agent that summarizes new files as they arrive |

## 🚀 Quick start

### 1. Install Ollama and pull the models
Download Ollama from https://ollama.com/download (Windows, macOS, Linux), then run:

```bash
ollama pull qwen3:8b            # chat + tool calling (~5 GB)
ollama pull nomic-embed-text    # embeddings for RAG/memory (~270 MB)
```

> **Low on RAM (8 GB laptop)?** Use `qwen3:4b` instead and set `OLLAMA_MODEL=qwen3:4b` (see below).

Or, after cloning (step 2), just run the setup script, which pulls the models and creates a virtual environment:

```powershell
# Windows (PowerShell)
.\setup.ps1
```
```bash
# macOS / Linux
./setup.sh
```

### 2. Get the code
```bash
git clone https://github.com/Karunakar234/RAGZentroAI.git
cd RAGZentroAI
```

### 3. Run any app
Every app follows the same pattern:

```bash
cd starter_ai_agents/ai_travel_agent
pip install -r requirements.txt
streamlit run app.py          # Streamlit apps
# or
python main.py                # command-line apps
```

To install the dependencies for *every* app at once, run `pip install -r requirements-all.txt` from the repo root.

## ⚙️ Configuration

All apps read the same environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_MODEL` | `qwen3:8b` | Chat / tool-calling model |
| `OLLAMA_EMBED_MODEL` | `nomic-embed-text` | Embedding model for RAG & memory |
| `OLLAMA_HOST` | `http://localhost:11434` | Where Ollama is running |

```powershell
$env:OLLAMA_MODEL = "qwen3:4b"     # Windows PowerShell
```
```bash
export OLLAMA_MODEL=qwen3:4b       # macOS / Linux
```

## 🧭 Suggested learning path

See [LEARNING_PATH.md](LEARNING_PATH.md). In short: **foundations 01 → 04**, then **starter agents**, then **RAG**, then **multi-agent / MCP / memory / always-on**.

## 🧪 Tests

The tests replace Ollama with a fake, so they run in seconds without a GPU:

```bash
pip install -r requirements-all.txt pytest
pytest
```

## 🗺️ Ideas to add next
See [ROADMAP.md](ROADMAP.md) for apps to build yourself once you've finished the path (voice agent, vision agent, generative UI, fine-tuning…).

## License
Apache-2.0
