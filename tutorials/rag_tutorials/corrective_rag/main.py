"""Run:  python main.py

Try one question the knowledge base can answer and one it can't:
  - "How does Ollama tool calling work?"         -> answered from local docs
  - "Who won the most recent Super Bowl?"        -> graded irrelevant -> web search
"""
from crag import KnowledgeBase, build_graph


def main() -> None:
    print("Loading knowledge base (embedding the docs in ./knowledge)...")
    graph = build_graph(KnowledgeBase())
    print("Ask a question (or 'exit').\n")
    while True:
        q = input("You: ").strip()
        if q.lower() in {"exit", "quit"}:
            break
        if not q:
            continue
        result = graph.invoke({"question": q, "trace": []})
        print("\n  path: " + " → ".join(result["trace"]))
        print(f"  source: {'🌐 web' if result.get('used_web') else '📚 local knowledge base'}\n")
        print("AI:", result["answer"], "\n")


if __name__ == "__main__":
    main()
