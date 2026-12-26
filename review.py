"""On-demand, read-only review. Never run this scan on the tool-call path."""
from __future__ import annotations

from collections import defaultdict
from contextvars import copy_context
from itertools import zip_longest
import os
from pathlib import Path
import stat
import threading
import time

from .conflict import conflict_keys, conflict_reason


_TIME_LIMIT = 2.0
_MAX_PASSAGES = 1024
_MAX_PAIRS = 8
_SKILL_SLOTS = 8
_PASSAGES_PER_SECONDARY_FILE = 32
_review_lock = threading.Lock()
PROJECT_SKIPPED = "Project skipped. The requested folder was unavailable."


def _project_available(probe, workspace):
    if workspace is None:
        return False
    path = str(workspace)
    try:
        if not probe.safe(path, directory=True):
            return False
        if probe.read_blocked and probe.read_blocked(path):
            return False
        if not os.access(path, os.R_OK | os.X_OK):
            return False
        # Open the directory without enumerating unrelated files or spending the entry budget.
        with os.scandir(path):
            return True
    except (OSError, ValueError, RuntimeError):
        return False


def _instructions(api, probe, home, workspace):
    for name in ("MEMORY.md", "USER.md"):
        yield home / "memories" / name, home, "memory"
    if not probe.bootstrap:
        return
    for name in api.HOME_BOOTSTRAPS:
        yield home / name, home, "profile"
    if workspace and probe.safe(str(workspace)):
        for candidate in api._workspace_paths(workspace):
            yield Path(candidate), workspace, "project"
        for entry in probe.children(str(workspace / ".cursor" / "rules")):
            if entry.name.casefold().endswith(".mdc"):
                yield Path(entry.path), workspace, "project"


def _documents(api, probe, workspace):
    """Take one file per folder in rotation. Don't recurse or use the process cwd."""
    folders = []
    for name in ("docs", "notes", "runbooks"):
        listing = api._Probe(probe.deadline, read_blocked=probe.read_blocked)
        entries = listing.children(str(workspace / name))
        # Each folder has its own entry budget so a large docs folder can't hide the others.
        probe.incomplete |= listing.incomplete
        folders.append(sorted(
            Path(entry.path) for entry in entries
            if not entry.name.startswith(".") and Path(entry.name).suffix.casefold() in {".md", ".markdown", ".txt"}
            and (probe.bootstrap or not api._is_bootstrap_path(entry.path))
        ))
    for row in zip_longest(*folders):
        for path in row:
            if path is not None:
                yield path, workspace, "document"


def _sources(api, probe, home, workspace):
    """Prioritize instructions, giving local skills a share before scanning documents."""
    instructions = _instructions(api, probe, home, workspace)
    for source in instructions:
        yield source
        if probe.headers >= api.MAX_HEADERS - _SKILL_SLOTS:
            break
    listing = api._Probe(probe.deadline, read_blocked=probe.read_blocked)
    skills = sorted(listing._resolve_skill_roots(str(home)))
    for _, path in skills[:_SKILL_SLOTS]:
        yield Path(path), home, "skill"
    yield from instructions
    probe.incomplete |= listing.incomplete
    if workspace and workspace not in (home, workspace.parent, Path.home()) and probe.safe(str(workspace)):
        yield from _documents(api, probe, workspace)
    for _, path in skills[_SKILL_SLOTS:]:
        yield Path(path), home, "skill"


def _location(path, base, kind, section):
    prefix = "project" if kind in {"project", "document"} else "profile"
    relative = path.relative_to(base).as_posix()
    name = "".join(c if c.isprintable() and c != "`" else "?" for c in relative)
    lines = str(section.start_line)
    if section.end_line != section.start_line:
        lines += f"-{section.end_line}"
    return f"`{prefix}/{name}:{lines}`"


def _passages(api, sections, kind):
    if kind == "memory":
        # Hermes ignores exact repeats at load time. Removing a copy via the
        # memory tool would remove the sole live entry.
        seen = set()
        for section in sections:
            if section.raw not in seen:
                seen.add(section.raw)
                yield section, section.topic
        return

    for index, section in enumerate(sections):
        if not section.raw or section.label == "frontmatter":
            continue
        # The live matcher returns both the parent and its nested paragraphs.
        # Only compare leaf passages, and don't count a shared heading twice.
        if index + 1 < len(sections) and sections[index + 1].start_line <= section.end_line:
            continue
        yield section, api._analyze(section.raw)


def _scan(api, home, workspace, probe, collect=None, project_skipped=False):
    seen = set()
    passages = []
    by_term = defaultdict(list)
    pairs = []
    conflicts = []
    partial = project_skipped
    files = 0
    for path, base, kind in _sources(api, probe, home, workspace):
        if not probe.alive() or probe.headers >= api.MAX_HEADERS or len(passages) >= _MAX_PASSAGES:
            partial = True
            break
        key = api._path_key(str(path))
        if key in seen:
            continue
        seen.add(key)
        try:
            if not probe.safe(str(path)):
                continue
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode):
                continue
            before = probe.headers
            body = probe.header(str(path))
        except OSError:
            partial = True
            continue
        if probe.headers == before or (not body and info.st_size):
            partial = True
            continue
        files += 1
        sections = (api._memory_sections(body, keep_raw=True) if kind == "memory"
                    else api._doc_sections(body, path.stem, keep_raw=True))
        cut_line = len(body.splitlines()) if info.st_size > api.HEADER_BYTES else None
        if info.st_size > api.HEADER_BYTES or (kind != "memory" and len(sections) >= api.MAX_SECTIONS):
            partial = True
        secondary = kind in {"skill", "document"}
        for index, (section, topic) in enumerate(_passages(api, sections, kind)):
            if (not probe.alive() or len(passages) >= _MAX_PASSAGES
                    or (secondary and index >= _PASSAGES_PER_SECONDARY_FILE)):
                partial = True
                break
            if cut_line is not None and section.end_line >= cut_line:
                continue
            here = _location(path, base, kind, section)
            heading = "" if kind == "memory" or section.label == path.stem else section.label
            if collect is not None:
                # Compare meaning even where the lexical index has no shared terms.
                passages.append((here, kind, heading, section.raw))
                continue
            keys = conflict_keys(section.raw)
            terms = topic.stems | topic.concepts | keys
            if not terms:
                continue
            # Shortlist passages before computing the more expensive overlap.
            candidates = set()
            for term in terms:
                candidates.update(by_term[term])
                by_term[term].append(len(passages))
            best = None
            for i in candidates:
                if not probe.alive():
                    partial = True
                    break
                previous, other, other_kind, other_heading, raw, other_keys = passages[i]
                if (keys and not keys.isdisjoint(other_keys)
                        and (not heading or not other_heading or heading.casefold() == other_heading.casefold())):
                    reason = conflict_reason(raw, section.raw)
                    if reason:
                        if len(conflicts) <= _MAX_PAIRS:
                            conflicts.append((previous, here, reason))
                        continue
                if keys and section.raw.casefold() == raw.casefold() and kind != "skill" and other_kind != "skill":
                    best = (1.0, previous, here)
                    continue
                if len(terms) < 2 and not keys:
                    continue
                score, matched = api._match_score(topic, other)
                # Shared templates and boilerplate are common across skills.
                if "skill" in (kind, other_kind):
                    if len(matched) < 4 or score < 0.78:
                        continue
                elif score < 0.55 or (len(matched) < 3 and score < 0.95):
                    continue
                if best is None or score > best[0]:
                    best = (score, previous, here)
            if best:
                # A large set of skills with common scaffolding should never
                # push a profile or project rule out of the preview.
                pairs.append((not secondary, *best))
            passages.append((here, topic, kind, heading, section.raw, keys))
    partial = partial or probe.incomplete or not probe.alive()
    if collect is not None:
        collect.update(passages=passages, partial=partial, files=files, project_skipped=project_skipped)
        return "Ready"
    scope = "this profile and project" if workspace else "this profile"
    noun = "file" if files == 1 else "files"
    lines = [f"Checked {files} {noun} in {scope}. No files changed."]
    if project_skipped:
        lines.append(PROJECT_SKIPPED)
    if conflicts:
        lines.append("Possible conflicts. Check which rule applies before editing.")
        for first, second, reason in conflicts[:_MAX_PAIRS]:
            lines.append(f"- {first} and {second} ({reason})")
    remaining = max(0, _MAX_PAIRS - len(conflicts))
    if pairs and remaining:
        lines.append("Compare these possible repeats. Keep separate rules when their scope differs.")
        for _, _, first, second in sorted(pairs, reverse=True)[:remaining]:
            lines.append(f"- {first} and {second}")
    if len(pairs) + len(conflicts) > _MAX_PAIRS:
        lines.append(f"Showing {_MAX_PAIRS} matches, with conflicts first.")
    if files and not (conflicts or pairs):
        lines.append("No likely repeats found in the passages checked.")
    elif not files:
        lines.append("No readable memory, instruction, skill, or project files found.")
    if partial:
        lines.append("Partial review. Some files or passages were unavailable or exceeded the scan limits.")
    return "\n".join(lines)


def review_existing(home, workspace=None, *, api, read_blocked=None, bootstrap=True, collect=None,
                    project_requested=False) -> str:
    """Return a local preview. A stalled disk cannot tie up the command loop."""
    home = api._clean_path(str(home), allow_tilde=False)
    project_requested = project_requested or workspace not in (None, "")
    workspace = api._clean_path(str(workspace), allow_tilde=False) if workspace else None
    if not home or home.startswith(("\\\\", "//")):
        return "A local Hermes profile is required. No files changed."
    if workspace and workspace.startswith(("\\\\", "//")):
        workspace = None
    if not _review_lock.acquire(blocking=False):
        return "A review is already running. Try again shortly."
    result = []
    # Leave a little time to return the partial report before the hard wait ends.
    deadline = time.perf_counter() + _TIME_LIMIT * 0.95

    def run():
        try:
            root = Path(workspace) if workspace else None
            probe = api._Probe(deadline, read_blocked=read_blocked, bootstrap=bootstrap)
            skipped = project_requested and not _project_available(probe, root)
            result.append(_scan(api, Path(home), None if skipped else root, probe, collect, skipped))
        except Exception:
            result.append("Could not finish the local review. No files changed.")
        finally:
            _review_lock.release()

    worker = threading.Thread(
        target=copy_context().run, args=(run,), name="neighbor-review", daemon=True
    )
    try:
        worker.start()
    except RuntimeError:
        _review_lock.release()
        return "Could not start the local review. No files changed."
    worker.join(_TIME_LIMIT)
    return result[0] if result else "Review timed out. No files changed."
