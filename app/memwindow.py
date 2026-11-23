"""Pure logic for chat memory windows (no DB, no network) so it can be unit-tested.
Model: the newest `recent` messages are kept in FULL detail. Older messages are never deleted; they are folded
(in batches) into a rolling summary of important details. Until folded they are still included, trimmed."""
import re


def fold_range(ids: list[int], through: int, recent: int, batch: int) -> list[int]:
    """ids: all message ids of a chat in order. -> ids to fold into the summary now ([] = nothing to do yet)."""
    if len(ids) <= recent:
        return []
    older = ids[:len(ids) - recent]
    todo = [i for i in older if i > through]
    return todo if len(todo) >= batch else []


def context_split(ids: list[int], through: int, recent: int, max_uncompressed: int = 30):
    """-> (uncompressed_older_ids, recent_ids). uncompressed_older = older messages not yet in the summary
    (capped to the newest `max_uncompressed`, the rest wait for the summarizer)."""
    recent_ids = ids[-recent:] if recent else []
    older = ids[:len(ids) - len(recent_ids)]
    pending = [i for i in older if i > through]
    return pending[-max_uncompressed:], recent_ids


def title_from(text: str, n: int = 60) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    t = re.sub(r"^(please|hey dora|hi dora|dora,?)\s+", "", t, flags=re.I)
    if not t:
        return "New chat"
    t = t[0].upper() + t[1:]
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0]
    return (cut or t[:n]).rstrip(",.;:") + "\u2026"


def snippet(text: str, q: str, width: int = 70) -> str:
    text = re.sub(r"\s+", " ", text or "")
    i = text.lower().find((q or "").lower())
    if i < 0:
        return text[:width * 2]
    a, b = max(0, i - width), min(len(text), i + len(q) + width)
    return ("\u2026" if a else "") + text[a:b] + ("\u2026" if b < len(text) else "")


def like_pattern(q: str) -> str:
    """Escape LIKE wildcards (use with escape='\\\\')."""
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
