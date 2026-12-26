"""Opt-in, tool-free review. No model access from live write hooks."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import threading

from .review import PROJECT_SKIPPED, review_existing

_SKILL = Path(__file__).parent / "skills" / "rule-review" / "SKILL.md"
_LOCK = threading.Lock()
_KEY = "rule-review"
_LIMIT = 24
_MAX_BYTES = 6000
_LABELS = {"conflict": "Possible conflict", "revision": "Possible revision", "repeat": "Possible repeat"}
_SENSITIVE = re.compile(
    r"(?i)\b(?:passwords?|passphrase|secret|private key|api[_ -]?key|bearer|token|credentials?)\b"
    r"|-----BEGIN|[a-z0-9+/=_-]{40,}|\x00|\ufffd"
)
_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["pairs"],
    "properties": {"pairs": {
        "type": "array", "maxItems": 8,
        "items": {
            "type": "object", "additionalProperties": False, "required": ["a", "b", "kind"],
            "properties": {"a": {"type": "integer"}, "b": {"type": "integer"},
                           "kind": {"type": "string", "enum": list(_LABELS)}},
        },
    }},
}


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _enabled(engine, api, scheduled):
    """Recheck saved consent in case a gateway still holds an older registration."""
    ctx = engine.context
    if engine.closed or not ctx or engine.semantic_review == "off":
        return False
    if engine.active_home and api._norm(str(engine.active_home())) != engine.home_key:
        return False
    if engine.local_allowed and not engine.local_allowed():
        return False
    if ctx.get_config("semantic_review", "off") != engine.semantic_review:
        return False
    if (ctx.get_config("bootstrap", True) is True) != engine.bootstrap:
        return False
    workspace = ctx.get_config("workspace", "")
    if (api._clean_path(workspace) != engine.workspace
            or (workspace not in (None, "")) != engine.workspace_requested):
        return False
    if scheduled:
        if (engine.semantic_review not in ("weekly", "daily") or engine.posture == "off"
                or ctx.get_config("posture", "nudge") == "off"):
            return False
    return True


def _rows(scan):
    """Keep complete short rules. Truncated exceptions could reverse the meaning."""
    sources = {}
    for location, kind, heading, raw in scan["passages"]:
        if not raw.strip():
            continue
        text = f"{heading}\n{raw}" if heading else raw
        if len(text) > 512 or _SENSITIVE.search(text):
            scan["partial"] = True
            continue
        file_id = location.rsplit(":", 1)[0]
        source = sources.setdefault(file_id, len(sources) + 1)
        yield location, {"source": source, "scope": kind, "text": text}


def _hash(data):
    return sha256(_json(data).encode()).hexdigest()


def _pages(rows):
    """Every page must fit at least one fresh passage, including multibyte text."""
    costs = [1 + len(_json(dict(row, id=_LIMIT)).encode()) for _, row in rows]
    cursor = 0
    while cursor < len(rows):
        start = cursor
        indices = []
        size = 2
        # Retain a small sample from the start to relate instructions to later notes.
        for i in range(min(3, start)):
            if size + costs[i] <= _MAX_BYTES // 3:
                indices.append(i)
                size += costs[i]
        while cursor < len(rows) and len(indices) < _LIMIT and size + costs[cursor] <= _MAX_BYTES:
            indices.append(cursor)
            size += costs[cursor]
            cursor += 1
        if cursor == start:
            raise ValueError("Passage exceeds the review budget")
        page = [rows[i] for i in indices]
        yield _hash(page), page, cursor - start


def _compare(ctx, page, fresh, instructions, allowed):
    # Apply the host's forced redaction even when normal chat redaction is off.
    # Exclude changed text so placeholders cannot match one another.
    items, refs = [], []
    for i, (_, row) in enumerate(page):
        if ctx.redact_text(row["text"], force=True) == row["text"]:
            items.append(dict(row, id=len(items) + 1))
            refs.append(i)
    checked = any(i >= len(page) - fresh for i in refs) and len(items) >= 2
    if not checked:
        return {"valid": [], "pairs": []}
    if not allowed():
        raise ValueError("Review no longer enabled")
    response = ctx.llm.complete_structured(
        system_prompt=instructions,
        instructions="Compare all supplied passages. Use integer IDs for a and b. Return empty pairs if none.",
        input=[{"type": "text", "text": _json(items)}], json_schema=_SCHEMA,
        max_tokens=512, timeout=30, purpose="neighbor.rule-review",
    )
    return {"valid": refs, "pairs": _validated(response.parsed, refs)}


def _validated(parsed, locations):
    if not isinstance(parsed, dict) or set(parsed) != {"pairs"}:
        raise ValueError
    pairs = parsed["pairs"]
    if not isinstance(pairs, list) or len(pairs) > 8:
        raise ValueError
    result = {}
    for pair in pairs:
        if not isinstance(pair, dict) or set(pair) != {"a", "b", "kind"}:
            raise ValueError
        a, b, kind = pair["a"], pair["b"], pair["kind"]
        if (type(a) is not int or type(b) is not int or a == b or kind not in _LABELS
                or not 1 <= a <= len(locations) or not 1 <= b <= len(locations)):
            raise ValueError
        key = tuple(sorted((locations[a-1], locations[b-1])))
        if key in result and kind != result[key]:
            raise ValueError
        result[key] = kind
    return [[kind, a, b] for (a, b), kind in result.items()]


def _report(record):
    lines = [f"Checked {record['count']} passages by meaning. No rules changed."]
    if record.get("project_skipped"):
        lines.append(PROJECT_SKIPPED)
    for kind, a, b in record["findings"]:
        lines.append(f"- {_LABELS[kind]} · {a} and {b}")
    if record["findings"]:
        lines.append("Compare the originals. Keep exceptions and confirm which rule applies.")
    elif record["count"] >= 2:
        lines.append("No likely matches in the passages compared.")
    else:
        lines.append("Too few eligible passages to compare. No model call made.")
    if record["more"]:
        lines.append("More passages remain. The next review continues with a new batch.")
    if record["partial"]:
        lines.append("Partial coverage. Some material was skipped or compared in separate batches.")
    return "\n".join(lines)


def last_report(ctx):
    try:
        record = ctx.state.get(_KEY, {}).get("report")
        if record:
            return f"Last review · {record['at']} · {record['scope']}\n" + _report(record)
    except Exception:
        return "Could not read the saved report."
    return "No saved review yet. Enable review by meaning and use /neighbor deep."


def run_review(engine, api, cwd, *, scheduled, project_requested=False):
    if not _LOCK.acquire(blocking=False):
        return "A review by meaning is already running."
    try:
        if not _enabled(engine, api, scheduled):
            return "Review by meaning is inactive. Choose manual, weekly or daily in Palimpsest settings and reload Hermes."
        ctx = engine.context
        if (not callable(getattr(ctx, "redact_text", None)) or not hasattr(ctx, "state")
                or not callable(getattr(getattr(ctx, "llm", None), "complete_structured", None))):
            return "This Hermes version lacks a required review feature. Use /neighbor review for a local check."
        scan = {}
        result = review_existing(engine.home, cwd, api=api, read_blocked=engine.read_blocked,
                                 bootstrap=engine.bootstrap, collect=scan, project_requested=project_requested)
        if result != "Ready":
            return result
        rows = list(_rows(scan))
        instructions = _SKILL.read_text(encoding="utf-8").split("---", 2)[-1].strip()
        # A manual review in a different project must not reset the scheduled
        # cursor. Cache only hashes and validated local indices per batch.
        scope = _hash([instructions, engine.bootstrap, cwd])
        saved = ctx.state.get(_KEY, {})
        scopes = dict(saved.get("scopes", {}))
        prior = scopes.pop(scope, {})
        pages = list(_pages(rows))
        cached = prior.get("pages", {})
        completed = {key: cached[key] for key, _, _ in pages if key in cached}
        cursor = prior.get("cursor", 0) % max(1, len(pages))
        unchanged = len(completed) == len(pages)
        for offset in range(len(pages)):
            i = (cursor + offset) % len(pages)
            key, page, fresh = pages[i]
            if key not in completed:
                completed[key] = _compare(ctx, page, fresh, instructions, lambda: _enabled(engine, api, scheduled))
                cursor = i + 1
                break
        if not _enabled(engine, api, scheduled):
            return "Review settings changed. Results discarded."
        compared = set()
        matches = {}
        for key, page, _ in pages:
            if key not in completed:
                continue
            data = completed[key]
            compared.update(page[i][0] for i in data["valid"])
            for kind, a, b in data["pairs"]:
                matches[page[a][0], page[b][0]] = kind
        findings = [[kind, a, b] for (a, b), kind in matches.items()]
        findings.sort(key=lambda p: list(_LABELS).index(p[0]))
        scope_label = "profile only"
        if cwd and not scan["project_skipped"]:
            scope_label = "project " + api._safe_display(Path(cwd).name)
        scope_label = ctx.redact_text(scope_label, force=True)
        for pair in findings[:8]:
            pair[1:] = [ctx.redact_text(path, force=True) for path in pair[1:]]
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        record = {
            "at": prior.get("at", now) if unchanged else now, "scope": scope_label,
            "more": len(completed) < len(pages), "count": len(compared),
            "project_skipped": scan["project_skipped"],
            "partial": bool(scan["partial"] or len(compared) < len(rows) or len(pages) > 1 or len(findings) > 8),
            "findings": findings[:8],
        }
        scopes[scope] = {"pages": completed, "cursor": cursor, "at": record["at"]}
        state = {"scopes": dict(list(scopes.items())[-4:]), "report": record}
        if not _enabled(engine, api, scheduled):
            return "Review settings changed. Results discarded."
        if state != saved:
            ctx.state.set(_KEY, state)
        if scheduled and record["project_skipped"]:
            return f"Partial coverage. {PROJECT_SKIPPED} Use /neighbor results."
        if unchanged and pages:
            return ("Already reviewed. No new model call." if scheduled else
                    "Unchanged batches. No new model call.\n" + _report(record))
        if scheduled:
            n = len(record["findings"])
            return f"Review complete. {n} possible {'match' if n == 1 else 'matches'}. Use /neighbor results."
        return _report(record)
    except Exception:
        # Never forward provider errors, prompt fragments or paths into scheduler logs.
        return "Could not complete the review by meaning. Check your model or use /neighbor review. No rules changed."
    finally:
        _LOCK.release()
