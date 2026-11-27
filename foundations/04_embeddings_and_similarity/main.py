"""
04 - Embeddings & semantic search
=================================
An embedding model turns text into a vector (a list of numbers, 768 of them
for nomic-embed-text). Texts with similar *meaning* get vectors that point in
similar directions, even when they share no words.

We measure "closeness" with cosine similarity:
    1.0  = same direction (very similar)
    ~0   = unrelated

This is the engine underneath RAG, recommendation, de-duplication and memory.

Run:  python main.py
"""
import os

import numpy as np
import ollama

EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")

DOCUMENTS = [
    "Spring Boot makes it easy to create stand-alone Java microservices.",
    "Kafka is a distributed event streaming platform.",
    "The Tampa Bay Buccaneers play in the NFL.",
    "React is a JavaScript library for building user interfaces.",
    "Kubernetes orchestrates containers across a cluster of machines.",
    "Grilled grouper sandwiches are a Florida classic.",
    "PostgreSQL is a powerful open-source relational database.",
    "Ollama runs large language models on your own computer.",
]


def embed(texts: list[str]) -> np.ndarray:
    """Return one normalized vector per text (shape: [n_texts, dims])."""
    vectors = np.array(ollama.embed(model=EMBED_MODEL, input=texts).embeddings, dtype=float)
    # Normalizing to length 1 means a plain dot product == cosine similarity.
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def search(query: str, doc_vectors: np.ndarray, docs: list[str], k: int = 3) -> list[tuple[float, str]]:
    q = embed([query])[0]
    scores = doc_vectors @ q                 # cosine similarity with every document
    top = np.argsort(scores)[::-1][:k]       # indices of the k highest scores
    return [(float(scores[i]), docs[i]) for i in top]


def main() -> None:
    print(f"Embedding {len(DOCUMENTS)} documents with {EMBED_MODEL}...")
    doc_vectors = embed(DOCUMENTS)
    print(f"Each document is now a vector of {doc_vectors.shape[1]} numbers.\n")
    print("Ask something. Note that matches work on meaning, not keywords.")
    print("e.g. 'message queue', 'frontend framework', 'seafood', 'run AI locally'\n")
    while True:
        q = input("Search: ").strip()
        if q.lower() in {"exit", "quit"}:
            break
        if q:
            for score, doc in search(q, doc_vectors, DOCUMENTS):
                print(f"  {score:.3f}  {doc}")
            print()


if __name__ == "__main__":
    main()
