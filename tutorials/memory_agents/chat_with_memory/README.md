# 🧠 Chat with Long-Term Memory

A chatbot that remembers facts about you **across restarts**, built with SQLite and embeddings and no extra services.

```bash
pip install -r requirements.txt
python main.py
```
Say *"I'm a Java developer in Tampa learning about AI agents"*, type `exit`, run it again, then ask *"what should I learn next?"* You'll see 🧠 recalled memories shape the answer.

## How it works
| | Short-term memory | Long-term memory |
|---|---|---|
| What | The last 10 messages | Extracted facts |
| Where | A Python list | `memory.sqlite3` (text + embedding) |
| Lifetime | Until you quit | Forever (until `/forget`) |
| Retrieval | All of it | Only the top-k **relevant** facts |

1. **Write path**: after each message, `extract_facts()` asks the LLM (with a structured output schema) for durable facts. Near-duplicates (similarity ≥ 0.92) are skipped.
2. **Read path**: `recall()` embeds the new message and pulls the most similar memories into the system prompt.

This is a simplified version of what memory libraries like Mem0 and Letta do.

## Try it yourself
- Handle **updates**: if a new fact contradicts an old one ("I moved to Austin"), replace the old one instead of adding.
- Add memory **categories** (preference / fact / goal) to the schema.
- Add a `/summary` command that writes a short profile from all memories.
