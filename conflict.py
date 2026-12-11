"""Conservative conflict hints for two complete rules. Never decide which wins."""
from __future__ import annotations

import re
from decimal import Decimal


_CONDITIONAL = re.compile(
    r"\b(?:if|when|unless|except|only|otherwise|but|or|and|instead|formerly|previously|was|were)\b"
    r"|[;?\n\r]|\.\s"
)
_NEGATION = re.compile(r"\b(?:do not|don't|never|must not|should not|mustn't|shouldn't) ")
_POSITIVE = re.compile(r"\b(?:always|must|should) ")
_OPPOSITES = {
    "disable": "enable", "disabled": "enabled", "deny": "allow", "forbid": "allow",
    "forbidden": "allowed", "disallowed": "allowed", "avoid": "use",
}
_NEGATIVE_VERB = re.compile(r"\b(" + "|".join(_OPPOSITES) + r")\b")
_TIMES = {
    "ms": 1, "millisecond": 1, "s": 1000, "sec": 1000, "second": 1000,
    "m": 60000, "min": 60000, "minute": 60000, "h": 3600000, "hr": 3600000,
    "hour": 3600000, "d": 86400000, "day": 86400000,
}
_DURATION = re.compile(
    r"(?<![\w.])(\d{1,9}(?:\.\d{1,6})?) *(ms|[smhd]|(?:milliseconds?|secs?|seconds?|"
    r"mins?|minutes?|hrs?|hours?|days?))\b"
)
_CHOICES = (
    frozenset("pnpm npm yarn bun".split()),
    frozenset("json yaml csv xml markdown text".split()),
    frozenset("on off".split()),
    frozenset("true false".split()),
)
_ASSIGNMENT = re.compile(r" *[:=] *| (?:is|must be|should be) ")


def _rule(text: str) -> str:
    if not isinstance(text, str) or len(text) > 512:
        return ""
    text = text.strip().casefold().replace("’", "'").replace("`", "")
    text = re.sub(r"^(?:[-*+]|\d+[.)]) +", "", text)
    if _CONDITIONAL.search(text):
        return ""
    return " ".join(text.rstrip(".!").split())


def _polarity(text: str) -> tuple[str, bool]:
    # Strip just one marker. Multiple negatives can cancel each other.
    if _NEGATION.search(text):
        return _NEGATION.sub("", text, count=1), True
    text = _POSITIVE.sub("", text, count=1)
    if _NEGATIVE_VERB.search(text):
        return _NEGATIVE_VERB.sub(lambda m: _OPPOSITES[m[0]], text, count=1), True
    return text, False


def _scalar(text: str):
    # Preserve the entire surrounding sentence as the key, including scope.
    normalized = _ASSIGNMENT.sub(" = ", text)
    duration = _DURATION.search(normalized)
    if duration:
        if duration[0] == normalized or _DURATION.search(normalized, duration.end()):
            return None
        unit = duration[2]
        scale = _TIMES.get(unit) or _TIMES[unit.removesuffix("s")]
        key = normalized[:duration.start()] + "<duration>" + normalized[duration.end():]
        return key, Decimal(duration[1]) * scale
    label, _, value = normalized.rpartition(" = ")
    if label and re.fullmatch(r"\d{1,9}(?:\.\d{1,6})?", value):
        return label + " = <number>", Decimal(value)
    if text.startswith("use "):
        value, _, scope = text[4:].partition(" ")
        label = "use " + scope
    for group in _CHOICES:
        if label and value in group:
            return (label, group), value
    return None


def conflict_keys(text: str) -> set:
    """Shortlist opposite rules even if no ordinary keyword survives tokenization."""
    normalized = _rule(text)
    if not normalized:
        return set()
    action, negative = _polarity(normalized)
    keys = {("action", action)} if len(action.split()) >= 2 else set()
    value = None if negative else _scalar(action)
    if value:
        keys.add(("setting", value[0]))
    return keys


def conflict_reason(left: str, right: str) -> str:
    """Return a fixed reason only when the subject and context agree."""
    left, right = _rule(left), _rule(right)
    if not left or not right or left == right:
        return ""
    a, neg_a = _polarity(left)
    b, neg_b = _polarity(right)
    if neg_a != neg_b and a == b and len(a.split()) >= 2:
        return "opposite instructions"
    if neg_a or neg_b:
        return ""
    first, second = _scalar(left), _scalar(right)
    if first and second and first[0] == second[0] and first[1] != second[1]:
        return "different values"
    return ""
