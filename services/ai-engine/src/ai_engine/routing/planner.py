"""Turn a question into a retrieval plan.

Modes:
- "off":    one query, the knowledge base's (or request's) strategy. Identical to v0.5.
- "auto":   rules first. Greetings get no retrieval; identifiers tilt hybrid search toward keywords;
            multi-part and comparison questions are decomposed (by a model when one is available,
            otherwise by the rules). Simple questions cost no extra model call.
- "expand": like auto, plus model-written rephrasings of the question (multi-query retrieval).

Model output is validated and bounded; any failure falls back to the rule-based plan, so routing can
make retrieval better but never makes a turn fail.
"""

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal
from uuid import UUID

from ai_engine.llm.errors import ProviderError
from ai_engine.llm.service import ModelService
from ai_engine.llm.types import ChatMessage, ChatRequest
from ai_engine.routing.rules import RuleResult, analyze

RoutingMode = Literal["off", "auto", "expand"]
MAX_SUB_QUESTIONS = 4
MAX_REWRITES = 3

PLANNER_PROMPT = """You prepare search queries for a document search engine. Do not answer the question.
Reply with JSON only, exactly in this shape:
{"sub_questions": ["..."], "rewrites": ["..."]}
- sub_questions: if the question asks several things or compares things, split it into 2-4 self-contained questions (one per thing to look up). Otherwise return [].
- rewrites: REWRITES_RULE"""
REWRITES_ON = "up to 3 different phrasings of the whole question using other words and synonyms."
REWRITES_OFF = "return []."


@dataclass
class QueryPlan:
    intent: str
    mode: str  # "none" | "single" | "multi_query" | "decompose" | "global"
    queries: list[str]  # queries[0] is always the question itself
    sub_questions: list[str] = field(default_factory=list)
    strategy: str | None = None  # None: knowledge-base default / request override
    keyword_weight: float | None = None
    reason: str = ""
    source: str = "rules"  # "rules" | "model" | "rules (model output unusable)" | "off"

    def public(self) -> dict[str, Any]:
        return asdict(self)


def _clean_list(value: Any, limit: int, exclude: str) -> list[str]:
    out: list[str] = []
    if not isinstance(value, list):
        return out
    seen = {exclude.strip().lower()}
    for item in value:
        if not isinstance(item, str):
            continue
        q = " ".join(item.split()).strip(" -*•\"'")
        if 3 <= len(q) <= 300 and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
        if len(out) == limit:
            break
    return out


def parse_planner(text: str, question: str) -> tuple[list[str], list[str]] | None:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    for candidate in re.findall(r"\{.*\}", text, flags=re.S):
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return (
                _clean_list(data.get("sub_questions"), MAX_SUB_QUESTIONS, question),
                _clean_list(data.get("rewrites"), MAX_REWRITES, question),
            )
    return None


def rule_sub_questions(rules: RuleResult) -> list[str]:
    if rules.intent == "multi_part":
        return rules.parts[:MAX_SUB_QUESTIONS]
    if rules.intent == "comparison" and len(rules.entities) == 2:
        return [f"What is {e}?" if len(e.split()) <= 6 else e for e in rules.entities]
    return []


class Planner:
    def __init__(self, models: ModelService) -> None:
        self.models = models

    async def plan(
        self,
        org: UUID,
        question: str,
        mode: RoutingMode,
        model: str | None,
        explicit_strategy: bool,
        cid: str,
    ) -> QueryPlan:
        if mode == "off":
            return QueryPlan("lookup", "single", [question], reason="routing off", source="off")
        rules = analyze(question)
        if rules.intent == "chitchat":
            return QueryPlan("chitchat", "none", [], reason=rules.reason)
        if rules.intent == "global":
            # answered from topic summaries when the knowledge base has them; otherwise a normal search
            return QueryPlan("global", "global", [question], reason=rules.reason)

        strategy, keyword_weight, reason = None, None, rules.reason
        if rules.identifiers and not explicit_strategy:
            strategy, keyword_weight = "hybrid", 2.0
            reason += "; exact identifiers favour keyword matching"

        complex_question = rules.intent in ("multi_part", "comparison")
        sub_questions = rule_sub_questions(rules)
        rewrites: list[str] = []
        source = "rules"
        if model is not None and (complex_question or mode == "expand"):
            parsed = await self._ask_model(org, question, model, want_rewrites=mode == "expand", cid=cid)
            if parsed is None:
                source = "rules (model output unusable)"
            else:
                source = "model"
                model_subs, rewrites = parsed
                if model_subs and (complex_question or len(model_subs) >= 2):
                    sub_questions = model_subs

        queries = [question, *sub_questions, *rewrites]
        if sub_questions:
            mode_name = "decompose"
        elif rewrites:
            mode_name = "multi_query"
        else:
            mode_name = "single"
        intent = rules.intent if rules.intent != "lookup" or not sub_questions else "multi_part"
        return QueryPlan(intent, mode_name, queries, sub_questions, strategy, keyword_weight, reason, source)

    async def _ask_model(
        self, org: UUID, question: str, model: str, want_rewrites: bool, cid: str
    ) -> tuple[list[str], list[str]] | None:
        prompt = PLANNER_PROMPT.replace("REWRITES_RULE", REWRITES_ON if want_rewrites else REWRITES_OFF)
        try:
            result = await self.models.complete(
                org,
                ChatRequest(
                    model=model,
                    temperature=0,
                    max_tokens=400,
                    messages=[
                        ChatMessage(role="system", content=prompt),
                        ChatMessage(role="user", content=question),
                    ],
                ),
                cid,
            )
        except ProviderError:
            return None
        return parse_planner(str(result["message"]["content"]), question)
