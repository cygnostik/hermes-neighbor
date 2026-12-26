"""Opt-in planning for a narrowly specified, user-directed memory change.

Only return ordinary Hermes memory arguments. The host still decides whether to
approve, stage or apply the request, under its normal lock and size limits.
"""
from __future__ import annotations

import re


_UNITS = {
    "ms": "ms", "millisecond": "ms", "milliseconds": "ms",
    "s": "s", "second": "s", "seconds": "s",
    "m": "m", "minute": "m", "minutes": "m",
    "h": "h", "hour": "h", "hours": "h",
    "d": "d", "day": "d", "days": "d",
}
_CHOICES = {
    "package manager": {"npm", "pnpm", "yarn", "bun"},
    "output format": {"json", "yaml", "xml", "csv", "markdown", "text"},
}
_TIMED_KEYS = (" timeout", " delay", " interval", " ttl", " retention", " cooldown", " duration")
_COUNT_KEYS = (" retry count", " retries", " worker count", " concurrency")
_QUALIFIER = re.compile(
    r"\b(?:if|unless|but|and|or|except|only|instead|not|no|never|avoid|without|before|"
    r"previous|previously|former|old|was|historical|history|example|sample|backup|"
    r"last|yesterday|today|tomorrow|temporary|temporarily|trial|draft|proposed|"
    r"testcase|passwords?|secrets?|tokens?|credentials?|keys?|pin|otp|code|passphrase)\b",
    re.IGNORECASE,
)
_LABEL = r"[A-Za-z][A-Za-z-]*(?: [A-Za-z][A-Za-z-]*){0,8}"
_SETTING = re.compile(
    rf"(?P<label>{_LABEL})(?: ?[:=] ?| is )(?P<value>[a-zA-Z]+|[0-9]+ ?[a-zA-Z]*)"
)
_SCHEDULE = re.compile(
    rf"(?P<label>(?:Retry|Refresh|Poll|Retain|Keep) {_LABEL} (?:every|after|for|within)) "
    r"(?P<value>[0-9]+ ?[a-zA-Z]+)", re.IGNORECASE,
)
_DIRECTIVE = re.compile(
    r"^(?:please )?(?:set|change|update|switch) (?:the )?(.+?) to (.+)$", re.IGNORECASE
)


def _compact(text: str) -> str:
    return re.sub(r" +", " ", text.strip().removesuffix("."))


def _setting(text: str) -> tuple[str, str, str] | None:
    """Read one complete scalar setting. Keep scope, case and units intact."""
    if len(text) > 180 or not text.isascii() or _QUALIFIER.search(text):
        return None
    text = _compact(text)
    match = _SETTING.fullmatch(text) or _SCHEDULE.fullmatch(text)
    if not match:
        return None
    label, value = match.groups()
    key = label.lower().removeprefix("the ")
    for name, choices in _CHOICES.items():
        if key.endswith(" " + name) and value.lower() in choices:
            return label, value.lower(), name
    number = re.fullmatch(r"(0|[1-9][0-9]{0,5}) ?([a-zA-Z]*)", value)
    if not number:
        return None
    digits, suffix = number.groups()
    if key.endswith(_COUNT_KEYS) and not suffix:
        return label, digits, "count"
    if key.endswith(_TIMED_KEYS) or match.re is _SCHEDULE:
        unit = _UNITS.get(suffix.lower())
        if unit:
            return label, digits, unit
    return None


def _directed(message: str, proposed: tuple[str, str, str]) -> bool:
    # Require a complete directive or the complete new setting. A mention in a
    # question, quoted text or a multi-part request is not permission to edit.
    if not isinstance(message, str) or len(message) > 250 or not message.isascii():
        return False
    text = _compact(message)
    directive = _DIRECTIVE.fullmatch(text)
    if directive:
        text = f"{directive[1]}: {directive[2]}"
    requested = _setting(text.lower())
    label, value, unit = proposed
    if not requested:
        return False
    return (requested[0].removeprefix("the ") == label.lower().removeprefix("the ")
            and requested[1:] == (value, unit))


def _single_add(args: dict) -> str | None:
    if not isinstance(args, dict) or args.get("target") not in ("memory", "user"):
        return None
    if "operations" in args:
        ops = args["operations"]
        if set(args) != {"target", "operations"} or not isinstance(ops, list) or len(ops) != 1:
            return None
        op = ops[0]
    else:
        op = {k: v for k, v in args.items() if k != "target"}
    if not isinstance(op, dict) or op.get("action") != "add":
        return None
    if set(op) not in ({"action", "content"}, {"action", "new_text"}):
        return None
    value = op.get("content", op.get("new_text"))
    return value.strip() if isinstance(value, str) and len(value) <= 180 else None


def requested_setting(args: dict, user_message: str):
    """Check the call and user intent before spending any time reading a store."""
    content = _single_add(args)
    if not content:
        return None
    proposed = _setting(content)
    if not proposed or not _directed(user_message, proposed):
        return None
    return content, proposed


def plan_memory(args: dict, body: str, user_message: str) -> dict | None:
    """Propose whole-entry patches only for the user's unequivocal new value."""
    request = requested_setting(args, user_message)
    if not request or not isinstance(body, str) or len(body) > 65536 or "\ufffd" in body:
        return None
    content, proposed = request

    label, _, unit = proposed
    # As in _directed, an article does not distinguish settings. Check every
    # possible variant for ambiguity before changing any exact label.
    key = label.lower().removeprefix("the ")
    prior = None
    patches = []
    # Match Hermes's whole-entry boundaries and its on-load exact deduplication.
    # Never synthesize remove: a stale substring could select an extended rule.
    raw = body.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    entries = dict.fromkeys(part.strip() for part in raw.split("\n§\n"))
    for entry in entries:
        if key not in " ".join(entry.lower().split()):
            continue
        existing = _setting(entry)
        if not existing or existing[0] != label or existing[2] != unit:
            return None
        if prior and prior != existing:
            return None
        prior = existing
        if entry != content:
            patches.append({"action": "patch", "old_text": entry, "content": content})
    if not patches or len(patches) > 4:
        return None
    return {"target": args["target"], "operations": patches}
