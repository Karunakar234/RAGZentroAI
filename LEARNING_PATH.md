# 🧭 Learning Path

Work through these in order. Each step builds on the one before it. Read the code first (it's short and commented), run it, then try the "Try it yourself" exercises in each app's README.

## Stage 1: Foundations (1–2 evenings)
How a local LLM is actually called, with no frameworks.

1. **01_hello_ollama**: a chat loop. Key idea: the model is *stateless*, so *you* resend the whole message history on every call.
2. **02_tool_calling_from_scratch**: the most important file in the repo. An "agent" is just a `while` loop:
   `ask model → model asks for a tool → you run it → send the result back → repeat until it answers`.
3. **03_structured_output**: force the model to return JSON that matches a Pydantic schema. This is how you make LLM output usable by normal code.
4. **04_embeddings_and_similarity**: text → vector of numbers. Similar meaning = vectors close together. This is the basis of RAG and memory.

## Stage 2: Starter agents (1 weekend)
5. **ai_travel_agent**: the agent loop from step 2, plus a real tool (web search) and a Streamlit UI.
6. **data_analysis_agent**: tools that work on *your* data. Notice that we give the model safe, fixed tools instead of letting it run arbitrary code.

## Stage 3: RAG (Retrieval-Augmented Generation)
7. **chat_with_pdf**: the classic pipeline: load → chunk → embed → store → retrieve → answer with citations.
8. **corrective_rag**: the same pipeline as a **graph** (LangGraph). The model grades its own retrieved documents and falls back to web search when they're irrelevant.

## Stage 4: Advanced patterns
9. **research_team**: several agents with different system prompts handing work to each other, including a critic that sends drafts back for revision.
10. **notes_mcp_agent**: MCP (Model Context Protocol) is the standard way to plug tools into *any* AI app. You build a server and connect Ollama to it.
11. **chat_with_memory**: long-term memory: extract facts, store them as embeddings, and recall the relevant ones in later conversations.
12. **folder_watcher**: an *always-on* agent. No chat UI; it reacts to events (new files) on its own.

## Concepts cheat sheet

| Term | Plain meaning |
|---|---|
| **Token** | A chunk of text (~¾ of a word). Models read and write tokens. |
| **Context window** | How many tokens the model can "see" at once (prompt + history + docs). |
| **System prompt** | Instructions that set the model's role and rules. |
| **Tool / function calling** | The model outputs a structured request ("call `search` with `query=...`"); *your code* runs it. |
| **Agent** | An LLM in a loop that can call tools until the task is done. |
| **Embedding** | A list of numbers representing the meaning of a piece of text. |
| **Vector DB** | A database that finds the stored embeddings closest to a query embedding (e.g. ChromaDB). |
| **RAG** | Retrieve relevant chunks, put them in the prompt, then generate an answer. |
| **MCP** | An open protocol for exposing tools/resources to AI apps, like USB-C for LLM tools. |
| **Multi-agent** | Several LLM "roles" collaborating, each with a focused prompt. |

## For a Java developer
| Python / this repo | Java analogue |
|---|---|
| `requirements.txt` + `pip` | `pom.xml` + Maven |
| `venv` | A per-project local `.m2` |
| Pydantic model | A DTO/record with Bean Validation |
| Streamlit | A server-rendered UI with no controllers to write |
| LangGraph `StateGraph` | A state machine (think Spring State Machine) |
| Spring AI | The Java equivalent of most of this (it has Ollama + tool calling + vector stores) |
