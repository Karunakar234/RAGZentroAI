"""Token budgets for history and retrieved context (replaces fixed message/character caps)."""

from collections.abc import Sequence


def estimate_tokens(text: str) -> int:
    """~4 characters per token for English-like text; conservative for code and numbers."""
    return max(1, (len(text) + 3) // 4)


def fit_history(
    messages: Sequence[dict[str, str]], budget_tokens: int, max_message_tokens: int = 1000
) -> list[dict[str, str]]:
    """Most recent first, keep whole messages while they fit; long messages are truncated, never split
    mid-history. Returns the kept messages oldest first, always as user/assistant pairs where possible."""
    kept: list[dict[str, str]] = []
    used = 0
    for m in reversed(messages):
        content = m["content"]
        if estimate_tokens(content) > max_message_tokens:
            content = content[: max_message_tokens * 4] + " …"
        cost = estimate_tokens(content) + 4  # role/format overhead
        if used + cost > budget_tokens:
            break
        kept.append({"role": m["role"], "content": content})
        used += cost
    kept.reverse()
    while kept and kept[0]["role"] == "assistant":  # never start the history with an orphan answer
        kept.pop(0)
    return kept
