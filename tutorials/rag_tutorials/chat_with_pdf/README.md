# 📄 Chat with PDF (local RAG)

Upload PDFs, text or markdown files and ask questions. Answers cite the exact chunks they came from.

```bash
ollama pull nomic-embed-text
pip install -r requirements.txt
streamlit run app.py
```

## How it works
| Step | Code | Notes |
|---|---|---|
| Load | `load_document()` | `pypdf` extracts text page by page, and the page number is kept for citations |
| Chunk | `chunk_text()` | ~800 chars with 150 overlap, breaking at sentence ends |
| Embed | `embed()` | `nomic-embed-text` via Ollama |
| Store | `DocumentIndex.add()` | ChromaDB on disk in `./chroma_db` (cosine distance) |
| Retrieve | `DocumentIndex.search()` | top-k nearest chunks |
| Generate | `answer()` | strict prompt: answer **only** from the context and cite `[n]` |

Turn on **"Show retrieved chunks"** to see what the model was given. When an answer is wrong, the cause is usually retrieval, not the model.

## Try it yourself
- Change the chunk `size` to 300 and to 2000, then ask the same question each time. How do the answers change?
- Feed in your resume and ask "what are my strongest Spring Boot achievements?"
- Add a "rewrite the question" step before retrieval (query rewriting), which helps with follow-up questions.
- Move on to **corrective_rag**, which grades the retrieved chunks before answering.
