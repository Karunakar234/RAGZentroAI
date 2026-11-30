"""Turning a user's own message into memory candidates, validated in code.

The model only ever sees the user's message (never documents, web pages or tool output), so planted text in
sources cannot become a memory. Its output is then checked: fixed categories, bounded length, grounded in
the message (most of its words must appear there), and nothing that looks like a secret or an identifier
(tokens, keys, passwords, card / ID / account numbers, email addresses) is kept.
"""

import json
import re
import unicodedata
from dataclasses import dataclass

CATEGORIES = ("preference", "profile", "goal", "constraint", "other")
MAX_FACTS = 3
MAX_CHARS = 200
STOP = {
    "the",
    "and",
    "for",
    "that",
    "this",
    "with",
    "user",
    "users",
    "they",
    "their",
    "them",
    "have",
    "has",
    "are",
    "was",
    "who",
    "wants",
    "likes",
    "prefers",
    "from",
    "about",
    "would",
    "should",
    "into",
    "when",
}

EXTRACT_PROMPT = """You extract durable facts that a user states about THEMSELVES in their message: preferences,
profile (role, location, language), goals and constraints. Ignore questions, requests and anything about other
people or documents. Write each fact as a short sentence starting with "User". Reply with JSON only:
{"facts": [{"category": "preference|profile|goal|constraint|other", "text": "User ..."}]}
At most 3 facts. If the message states none, reply {"facts": []}."""

SECRET_PATTERNS = [
    re.compile(
        r"\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|xox[abp]|AKIA|ASIA|AIza)[-_A-Za-z0-9]{8,}", re.IGNORECASE
    ),
    re.compile(r"\b[A-Za-z0-9+/_-]{32,}\b"),  # long opaque strings (keys, tokens, hashes)
    re.compile(r"\b(?:password|passwd|passcode|pin|secret|api[ _-]?key|token)\b", re.IGNORECASE),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # US SSN shape
    re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"),  # IBAN shape
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),  # email addresses
]
DIGITS = re.compile(r"(?:\d[ -]?){12,19}")


@dataclass(frozen=True)
class Candidate:
    category: str
    text: str


SELF = re.compile(r"\b(i|i'm|i've|i'd|i'll|im|me|my|mine|myself|we|our|ours)\b", re.IGNORECASE)


def mentions_self(message: str) -> bool:
    """Cheap gate: only messages in which the user speaks about themselves are sent for extraction."""
    return bool(SELF.search(message))


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return " ".join(re.findall(r"[\w']+", text))


def _words(text: str) -> set[str]:
    return {w for w in normalize(text).split() if len(w) > 3 and w not in STOP}


def _luhn(number: str) -> bool:
    digits = [int(d) for d in number if d.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        d = d * 2 if i % 2 else d
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def looks_secret(text: str) -> bool:
    if any(p.search(text) for p in SECRET_PATTERNS):
        return True
    return any(_luhn(m.group()) or len(re.sub(r"\D", "", m.group())) >= 9 for m in DIGITS.finditer(text))


def parse_candidates(reply: str, message: str) -> list[Candidate]:
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL | re.IGNORECASE)
    m = re.search(r"\{.*\}", reply, flags=re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group())
    except ValueError:
        return []
    facts = data.get("facts") if isinstance(data, dict) else None
    out: list[Candidate] = []
    source = _words(message)
    for f in facts if isinstance(facts, list) else []:
        if not isinstance(f, dict) or not isinstance(f.get("text"), str):
            continue
        text = " ".join(f["text"].split())[:MAX_CHARS]
        category = f.get("category") if f.get("category") in CATEGORIES else "other"
        words = _words(text)
        if not re.match(r"(?i)^user\b", text):  # must be about the user, not about documents or the world
            continue
        if len(text) < 8 or not words or looks_secret(text):
            continue
        if len(words & source) * 2 < len(words):  # mostly the user's own words, not invented
            continue
        if all(normalize(text) != normalize(c.text) for c in out):
            out.append(Candidate(str(category), text))
        if len(out) == MAX_FACTS:
            break
    return out


def similar(a: str, b: str) -> float:
    """Word-overlap (Jaccard) similarity, used when no embeddings are comparable."""
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


# predicates that hold one value at a time: a newer "User lives in Porto" replaces "User lives in Lisbon"
SINGLE_VALUED = {
    "lives",
    "live",
    "works",
    "work",
    "speaks",
    "is",
    "am",
    "moved",
    "manages",
    "leads",
    "reports",
    "uses",
}


def predicate(text: str) -> str | None:
    """The single-valued predicate of a fact ("lives", "is a", "works at"), or None."""
    words = normalize(text).split()
    if words and words[0] in ("user", "the"):
        words = words[1:] if words[0] == "user" else words[2:]
    if not words or words[0] not in SINGLE_VALUED:
        return None
    return " ".join(words[:2]) if words[0] in ("is", "am", "works", "work") and len(words) > 1 else words[0]
