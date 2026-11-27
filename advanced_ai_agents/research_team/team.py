"""
Multi-agent research team
=========================
Four "agents" = the same local model wearing four different hats
(system prompts), each doing one focused job:

    topic ─► 🧭 Planner ─► sub-questions
                              │ (for each)
                              ▼
                         🔎 Researcher (tool: web_search) ─► notes
                              │
                              ▼
                         ✍️ Writer ─► draft report ◄──────┐
                              │                           │ feedback
                              ▼                           │
                         🧐 Critic ── not approved ───────┘ (max 2 revisions)
                              │ approved
                              ▼
                           final report

Why split into roles? Small focused prompts beat one giant prompt, especially
on small local models. Each step is also easy to inspect and debug.
"""
import os
from dataclasses import dataclass, field
from typing import Callable

import ollama
from pydantic import BaseModel, Field

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
Log = Callable[[str, str], None]  # (agent_name, message) -> None


def ddg_search(query: str) -> str:
    """Search the web and return the top results with links.

    Args:
        query: The search query.
    """
    from ddgs import DDGS

    try:
        hits = DDGS().text(query, max_results=5)
        return "\n\n".join(f"{h['title']} ({h['href']})\n{h['body']}" for h in hits) or "No results."
    except Exception as exc:
        return f"Search failed: {exc}"


@dataclass
class Agent:
    """A role: a name, a system prompt, and optionally some tools."""
    name: str
    system_prompt: str
    tools: list[Callable] = field(default_factory=list)
    max_steps: int = 6

    def run(self, task: str, log: Log | None = None, fmt: dict | None = None) -> str:
        messages = [{"role": "system", "content": self.system_prompt}, {"role": "user", "content": task}]
        by_name = {t.__name__: t for t in self.tools}
        for _ in range(self.max_steps):
            kwargs = {"tools": self.tools} if self.tools else {}
            if fmt:
                kwargs["format"] = fmt
            msg = ollama.chat(model=MODEL, messages=messages, **kwargs).message
            messages.append(msg)
            if not msg.tool_calls:
                return msg.content
            for call in msg.tool_calls:
                args = call.function.arguments or {}
                if log:
                    log(self.name, f"🔧 {call.function.name}({args})")
                try:
                    result = by_name[call.function.name](**args)
                except Exception as exc:
                    result = f"Error: {exc}"
                messages.append({"role": "tool", "tool_name": call.function.name, "content": str(result)})
        # Out of steps: ask for a final answer with tools switched off.
        messages.append({"role": "user", "content": "Give your final answer now with what you have."})
        return ollama.chat(model=MODEL, messages=messages, **({"format": fmt} if fmt else {})).message.content


class Plan(BaseModel):
    sub_questions: list[str] = Field(description="3-4 focused research questions")


class Review(BaseModel):
    approved: bool
    feedback: str = Field(description="Specific, actionable changes if not approved")


def build_team(search_fn: Callable = ddg_search) -> dict[str, Agent]:
    return {
        "planner": Agent("🧭 Planner",
                         "You break a research topic into 3-4 focused, non-overlapping sub-questions that together cover it well."),
        "researcher": Agent("🔎 Researcher",
                            "You research ONE question using web search (1-2 searches). Return concise bullet-point "
                            "notes with facts, numbers and the source URL for each point. No fluff.",
                            tools=[search_fn]),
        "writer": Agent("✍️ Writer",
                        "You write clear, well-structured Markdown reports from research notes: a title, a 2-sentence "
                        "summary, sections with headings, and a Sources list. Only use facts from the notes."),
        "critic": Agent("🧐 Critic",
                        "You are a demanding editor. Approve the report only if it is accurate to the notes, answers the "
                        "topic, is well organized and cites sources. Otherwise give specific feedback."),
    }


def research(topic: str, log: Log | None = None, max_revisions: int = 2, search_fn: Callable = ddg_search) -> str:
    log = log or (lambda who, what: print(f"{who}: {what}"))
    team = build_team(search_fn)

    plan = Plan.model_validate_json(team["planner"].run(f"Topic: {topic}", fmt=Plan.model_json_schema()))
    log(team["planner"].name, "Plan:\n" + "\n".join(f"- {q}" for q in plan.sub_questions))

    notes = []
    for q in plan.sub_questions:
        log(team["researcher"].name, f"Researching: {q}")
        notes.append(f"### {q}\n{team['researcher'].run(q, log=log)}")
    all_notes = "\n\n".join(notes)

    draft = team["writer"].run(f"Topic: {topic}\n\nResearch notes:\n{all_notes}")
    log(team["writer"].name, "Draft written.")

    for i in range(max_revisions):
        review = Review.model_validate_json(team["critic"].run(
            f"Topic: {topic}\n\nNotes:\n{all_notes}\n\nReport:\n{draft}", fmt=Review.model_json_schema()))
        if review.approved:
            log(team["critic"].name, "✅ Approved.")
            break
        log(team["critic"].name, f"Revision {i + 1} requested: {review.feedback}")
        draft = team["writer"].run(
            f"Topic: {topic}\n\nResearch notes:\n{all_notes}\n\nPrevious draft:\n{draft}\n\n"
            f"Editor feedback to address:\n{review.feedback}\n\nWrite the improved full report.")
    return draft


if __name__ == "__main__":
    import sys

    print(research(" ".join(sys.argv[1:]) or "Pros and cons of running LLMs locally vs in the cloud"))
