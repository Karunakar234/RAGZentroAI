# 04 · Embeddings & semantic search

Search by meaning instead of keywords, using about 40 lines of NumPy.

```bash
ollama pull nomic-embed-text
pip install -r requirements.txt
python main.py
```
Search for `message queue`. Kafka ranks first even though neither word appears in its sentence.

## How it works
```
"Kafka is a distributed event streaming platform."  →  [0.012, -0.044, 0.091, ... 768 numbers]
"message queue"                                     →  [0.009, -0.051, 0.087, ...]
                                cosine similarity   →  0.71 (close!)
```
A vector database such as ChromaDB, Qdrant or pgvector does exactly this. It just does it fast across millions of vectors.

## Try it yourself
- Add 20 of your own sentences and see where the search succeeds and where it fails.
- Compare the embedding model `qwen3-embedding:0.6b` with `nomic-embed-text`.
- Build a duplicate detector: flag any pair of documents with similarity > 0.9.
