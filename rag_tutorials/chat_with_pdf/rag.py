"""
RAG (Retrieval-Augmented Generation) pipeline, step by step.

  INDEXING (once per document)              QUERYING (every question)
  ────────────────────────────              ─────────────────────────
  1. load    PDF -> text per page            5. embed the question
  2. chunk   split into ~800-char pieces     6. retrieve the k closest chunks
  3. embed   chunk -> vector                 7. build a prompt: question + chunks
  4. store   vectors + text in ChromaDB      8. generate an answer that cites [1], [2]...

Why chunk? The model's context window is limited, and a small focused
chunk embeds more precisely than a whole 50-page document.
"""
import hashlib
import os
from dataclasses import dataclass

import chromadb
import ollama

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")


@dataclass
class Chunk:
    text: str
    source: str
    page: int
    score: float = 0.0


# ---------------------------------------------------------------- 1. load
def load_document(path_or_file, filename: str) -> list[tuple[int, str]]:
    """Return [(page_number, text), ...]. Supports PDF, TXT and MD."""
    if filename.lower().endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(path_or_file)
        return [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
    raw = path_or_file.read() if hasattr(path_or_file, "read") else open(path_or_file, "rb").read()
    text = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else raw
    return [(1, text)]


# ---------------------------------------------------------------- 2. chunk
def chunk_text(text: str, size: int = 800, overlap: int = 150) -> list[str]:
    """Split text into overlapping chunks, preferring to break at paragraph/sentence ends.

    Overlap keeps a sentence that straddles a boundary present in both chunks.
    """
    text = " ".join(text.split())  # normalize whitespace
    chunks, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):  # try to end at a sentence boundary
            cut = text.rfind(". ", start + size // 2, end)
            if cut != -1:
                end = cut + 1
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


# ---------------------------------------------------------------- 3. embed
def embed(texts: list[str]) -> list[list[float]]:
    return ollama.embed(model=EMBED_MODEL, input=texts).embeddings


# ---------------------------------------------------------------- 4. store / 6. retrieve
class DocumentIndex:
    def __init__(self, path: str = "chroma_db", collection: str = "documents"):
        self.client = chromadb.PersistentClient(path=path)
        self.col = self.client.get_or_create_collection(collection, configuration={"hnsw": {"space": "cosine"}})

    def sources(self) -> list[str]:
        metas = self.col.get(include=["metadatas"])["metadatas"] or []
        return sorted({m["source"] for m in metas})

    def add(self, source: str, pages: list[tuple[int, str]], batch_size: int = 32) -> int:
        """Index a document (re-indexing replaces the old version). Returns number of chunks."""
        self.col.delete(where={"source": source})
        ids, docs, metas = [], [], []
        for page_no, page_text in pages:
            for i, chunk in enumerate(chunk_text(page_text)):
                ids.append(hashlib.md5(f"{source}|{page_no}|{i}".encode()).hexdigest())
                docs.append(chunk)
                metas.append({"source": source, "page": page_no})
        for b in range(0, len(docs), batch_size):  # embed in batches
            self.col.add(ids=ids[b:b + batch_size], documents=docs[b:b + batch_size],
                         embeddings=embed(docs[b:b + batch_size]), metadatas=metas[b:b + batch_size])
        return len(docs)

    def search(self, query: str, k: int = 4) -> list[Chunk]:
        if self.col.count() == 0:
            return []
        r = self.col.query(query_embeddings=embed([query]), n_results=min(k, self.col.count()))
        return [
            Chunk(text=d, source=m["source"], page=m["page"], score=1 - dist)  # cosine distance -> similarity
            for d, m, dist in zip(r["documents"][0], r["metadatas"][0], r["distances"][0])
        ]


# ---------------------------------------------------------------- 7-8. answer
ANSWER_PROMPT = """Answer the question using ONLY the numbered context below.
Cite sources inline like [1] or [2][3]. If the context doesn't contain the answer,
say "I couldn't find that in the documents." Do not use outside knowledge.

Context:
{context}

Question: {question}"""


def answer(question: str, chunks: list[Chunk], history: list[dict] | None = None) -> str:
    context = "\n\n".join(f"[{i}] ({c.source}, p.{c.page})\n{c.text}" for i, c in enumerate(chunks, 1))
    messages = list(history or [])
    messages.append({"role": "user", "content": ANSWER_PROMPT.format(context=context or "(no documents)", question=question)})
    return ollama.chat(model=MODEL, messages=messages, options={"temperature": 0.1}).message.content
