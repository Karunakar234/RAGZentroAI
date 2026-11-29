"""Cheap, deterministic query analysis. Runs before (and instead of, when sufficient) any model call."""

import re
from dataclasses import dataclass, field

GREETING = re.compile(
    r"^\s*(hi|hello|hey|hiya|good (morning|afternoon|evening)|thanks|thank you|thx|ok(ay)?|cool|great|bye|goodbye)"
    r"[\s!.,?]*(there|claude|ragzentro|so much|a lot)?[\s!.,?]*$",
    re.IGNORECASE,
)
# Tokens that look like identifiers: error codes, SKUs, versions, ticket numbers, quoted phrases.
IDENTIFIER = re.compile(
    r"\"[^\"]{2,60}\"|\b(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+\b"
    r"|\b[A-Z]{2,}\d+\b|\bv\d+(?:\.\d+)+\b|#\d{3,}\b"
)
COMPARISON = re.compile(
    r"\b(compare|comparison|versus|vs\.?|difference(s)? between|differ(s)? from|better than|pros and cons)\b",
    re.IGNORECASE,
)
BETWEEN = re.compile(
    r"\b(?:between|compare)\s+(.+?)\s+(?:and|with|to|vs\.?|versus)\s+(.+?)[?.!]*$", re.IGNORECASE
)
VERSUS = re.compile(
    r"^(?:is\s+|what(?:'s| is)\s+better[,:]?\s+)?(.+?)\s+(?:vs\.?|versus|or)\s+(.+?)[?.!]*$", re.IGNORECASE
)
# questions about a whole collection rather than one fact ("what are the main themes?")
GLOBAL = re.compile(
    r"\b(main|key|major|common|recurring|overall|central|biggest|top)\s+(themes?|topics?|ideas?|points?|subjects?"
    r"|issues?|trends?|takeaways?)\b"
    r"|\bsummari[sz]e\s+(all|everything|the\s+(documents?|collection|knowledge\s+base|corpus))\b"
    r"|\bwhat\s+(is|are)\s+(this|these|the)\s+(collection|documents?|knowledge\s+base|corpus)\s+about\b"
    r"|\boverview\s+of\s+(all|everything|the\s+(documents?|collection|knowledge\s+base))\b",
    re.IGNORECASE,
)
QUESTION_WORD = re.compile(
    r"\b(what|how|when|where|who|why|which|can|do|does|is|are|should)\b", re.IGNORECASE
)

Intent = str  # "chitchat" | "lookup" | "multi_part" | "comparison" | "global"


@dataclass
class RuleResult:
    intent: Intent
    identifiers: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)  # sub-questions found by splitting, when multi-part
    entities: list[str] = field(default_factory=list)  # the two sides of a comparison
    reason: str = ""


def _split_questions(text: str) -> list[str]:
    # several explicit questions: "What is X? And how do I Y?"
    pieces = [p.strip(" ,;") for p in re.split(r"(?<=\?)\s+", text) if p.strip(" ,;")]
    if len(pieces) >= 2:
        return [re.sub(r"^(and|also|plus)\s+", "", p, flags=re.IGNORECASE) for p in pieces]
    # one sentence joining two questions: "what is X and how do I Y"
    m = re.split(
        r"\s+(?:and|also)\s+(?=(?:what|how|when|where|who|why|which|can|do|does|is|are)\b)",
        text,
        flags=re.IGNORECASE,
    )
    if len(m) >= 2 and all(len(x.split()) >= 2 for x in m):
        return [x.strip(" ?") + "?" for x in m]
    return []


def analyze(text: str) -> RuleResult:
    q = " ".join(text.split())
    if GREETING.match(q):
        return RuleResult("chitchat", reason="greeting or acknowledgement")
    if GLOBAL.search(q):
        return RuleResult("global", reason="asks about the collection as a whole")
    identifiers = [m.group(0).strip('"') for m in IDENTIFIER.finditer(q)]
    if COMPARISON.search(q) or (VERSUS.match(q) and re.search(r"\bvs\.?\b|\bversus\b", q, re.IGNORECASE)):
        m = BETWEEN.search(q) or VERSUS.match(q)
        entities = [e.strip(" ?.") for e in m.groups()] if m else []
        return RuleResult("comparison", identifiers, entities=entities, reason="comparison wording")
    parts = _split_questions(q)
    if len(parts) >= 2:
        return RuleResult(
            "multi_part", identifiers, parts=parts[:4], reason=f"{len(parts)} questions in one message"
        )
    reason = f"identifier(s): {', '.join(identifiers)}" if identifiers else "single question"
    return RuleResult("lookup", identifiers, reason=reason)
