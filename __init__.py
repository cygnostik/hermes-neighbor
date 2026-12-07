"""Neighbor: one read-neighbors nudge, never an approval gate.

Stdlib only. No import-time I/O, persistence, network, tool dispatch or argument
rewriting. An unqueued, single-flight daemon does bounded read-only probes; the
hook requests at most a 3ms wait; late results are discarded. A stuck filesystem can
occupy that one worker, but cannot hold up subsequent tools. Python/OS scheduling
is not a hard-real-time guarantee; measured callback latency is tested separately.

The RAM epoch is one registration. We never evict ceiling/read records: saturation
passes silently instead of forgetting that a target was already nudged. Native
hook identities, plus registration and active profile homes, isolate sessions.
Unknown identities, relative gateway paths without a trusted cwd, unsupported
payloads, ambiguity, exceptions, overload and probe timeouts all pass through.
"""
from __future__ import annotations

import os
import re
import stat
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

CUE = "Read neighbors; update first.\nHonor new files."
MAX_SESSIONS = 32
MAX_TARGETS = 64
MAX_READS = 128
MAX_MENTIONS = 128
MAX_PATH = 1024
MAX_TEXT = 4096
MAX_ENTRIES = 32
MAX_HEADERS = 16
HEADER_BYTES = 2048
WAIT_SECONDS = 0.003
HOOK_SECONDS = 0.020
DOC_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".org"}
SKIP_DIRS = {".git", ".venv", "node_modules", "vendor", "__pycache__", "tests", "test", "fixtures", "fixture", "cache", "scratch", "tmp"}
STOP = frozenset("a an and are as at be by for from in is it of on or that the this to with "
                 "doc docs documentation note notes plan plans report reports guide guides "
                 "readme skill skills reference references memory user version new create "
                 "add update file files page pages md txt rst org v draft final copy "
                 "project status progress summary overview context details task tasks work "
                 "current existing general related local using".split())
WORDS = re.compile(r"[^\W_]+", re.UNICODE)
MENTIONS = re.compile(r'''`([^`\n]{1,1024})`|"([^"\n]{1,1024})"|'([^'\n]{1,1024})'|([^\s`"'<>()[\]{},;!?]+)''')
ARTIFACT = r"(?:files?|artifacts?|documents?|docs?|reports?|snapshots?|backups?|notes?|plans?|skills?|references?|entr(?:y|ies)|memor(?:y|ies)|facts?)"
NEW_INTENT = re.compile(
    r"\b(?:create|write|make|build|produce|generate|save|draft|add|want|need|give)\b"
    r"[^\n.!?]{0,96}\b(?:new|separate|standalone|distinct|additional|independent|another|fresh)\b"
    r"[^\n.!?]{0,48}\b" + ARTIFACT + r"\b"
    r"|\b(?:create|write|make|produce|generate|save|draft)\b[^\n.!?]{0,48}"
    r"\b(?:reports?|snapshots?|backups?)\b"
    r"|\b(?:new|separate|standalone|distinct|additional|independent|another|fresh)\s+" + ARTIFACT + r"\b"
    r"|\b(?:create|add|make|generate|produce)\s+(?:(?:a|an|the|some)\s+)?" + ARTIFACT + r"\b", re.IGNORECASE)


def _tokens(text):
    # Never regex/normalize an unbounded provider/tool payload.
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text)[:MAX_TEXT])
    return frozenset(w for w in WORDS.findall(text.casefold())[:128]
                     if len(w) > 1 and not w.isdecimal() and w not in STOP)


def _overlap(left, right):
    common = left & right
    # Generic singleton topics cannot justify interrupting work.
    return len(common) >= 2 and len(common) / max(1, min(len(left), len(right))) >= 0.65


def _norm(path, cwd=None):
    if not isinstance(path, str) or not path or len(path) > MAX_PATH or "\x00" in path:
        return None
    if not os.path.isabs(path):
        if not cwd or path.startswith("~") or os.path.splitdrive(path)[0]:
            return None
        path = os.path.join(cwd, path)
    return os.path.normcase(os.path.normpath(path))


def _excluded_doc_path(path, home):
    p = Path(path)
    parent_names = {p.parent.name.casefold(), p.parent.parent.name.casefold()}
    if parent_names & SKIP_DIRS:
        return True
    prefixes = ["/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/"]
    tmpdir = os.environ.get("TMPDIR", "")
    if tmpdir:
        norm_tmp = _norm(tmpdir)
        if norm_tmp:
            prefixes.append(norm_tmp.rstrip(os.sep) + os.sep)
    if home:
        prefixes.append(os.path.join(home, "cache") + os.sep)
    return any(path.startswith(pref) for pref in prefixes)


def _text(value):
    if isinstance(value, str):
        return value if len(value) <= MAX_TEXT else None
    if isinstance(value, list) and len(value) <= 16:
        parts = [p.get("text", "") for p in value if isinstance(p, dict) and p.get("type") == "text"]
        if any(not isinstance(p, str) for p in parts):
            return None
        if sum(len(p) for p in parts) + max(0, len(parts) - 1) > MAX_TEXT:
            return None
        return "\n".join(parts)
    return None


def _mentioned(user):
    """Bounded literal filenames/skill identifiers, never assistant/tool prose."""
    result = set()
    for match in MENTIONS.finditer(user):
        value = next(part for part in match.groups() if part is not None).strip(" .:")
        name = re.split(r"[/\\]", value)[-1].casefold()
        if len(name) <= MAX_PATH and (Path(name).suffix in DOC_SUFFIXES or
                re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name)):
            result.add(name)
        if len(result) > MAX_MENTIONS:
            return None
    return result


def _ceilings(requests):
    signatures = {req.signature for req in requests}
    signatures.update(("dir_scope", os.path.dirname(req.path))
                      for req in requests if req.kind == "doc")
    return signatures


def _overridden(requests, state):
    return state.bypass or any(req.kind != "memory" and (
        Path(req.path).name.casefold() in state.mentions or
        Path(req.path).name.casefold() in state.intent or
        (req.kind == "skill" and (req.name.casefold() in state.mentions or
                                  req.name.casefold() in state.intent))) for req in requests)


@dataclass
class State:
    cwd: str | None = None
    intent: str = ""
    bypass: bool = False
    saturated: bool = False
    mentions: set = field(default_factory=set)
    reads: set = field(default_factory=set)
    nudged: set = field(default_factory=set)


@dataclass(frozen=True)
class Request:
    signature: tuple
    kind: str
    path: str
    topic: frozenset
    name: str = ""
    relative: str = ""


@dataclass(frozen=True)
class Neighbor:
    path: str
    read_key: tuple
    label: str


class _Probe:
    """Budgeted filesystem reads. Construct/use only on the single probe worker."""
    def __init__(self, deadline):
        self.deadline = deadline
        self.entries = 0
        self.headers = 0

    def alive(self):
        return time.perf_counter() < self.deadline

    def safe(self, path):
        # Do not follow symlinks or non-regular files (including FIFOs/devices).
        # Checking ancestors also prevents a sibling link leaking another home.
        current = Path(path)
        for _ in range(64):
            if not self.alive() or stat.S_ISLNK(os.lstat(current).st_mode):
                return False
            if current == current.parent:
                return self.alive()
            current = current.parent
        return False

    def header(self, path):
        if self.headers >= MAX_HEADERS or not self.alive() or not self.safe(path):
            return ""
        self.headers += 1
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return ""
            return os.read(fd, HEADER_BYTES).decode("utf-8", errors="replace")
        finally:
            os.close(fd)

    def children(self, directory):
        if not self.alive() or not self.safe(directory):
            return []
        result = []
        with os.scandir(directory) as entries:
            for entry in entries:
                if self.entries >= MAX_ENTRIES or not self.alive():
                    break
                self.entries += 1
                if entry.name not in SKIP_DIRS and not entry.is_symlink():
                    result.append(entry)
        return result

    def find(self, requests, home):
        found = []
        for req in requests:
            if not self.alive():
                break
            try:
                # Existence checks belong on the worker, not on the hook thread.
                if req.kind != "memory" and os.path.lexists(req.path):
                    continue
                if req.kind == "memory":
                    for filename in (("USER.md",) if req.signature[1] == "user" else ("MEMORY.md",)):
                        path = os.path.join(home, "memories", filename)
                        try:
                            body = self.header(path)
                            entries = re.split(r"\n\s*\n|\n(?=[-*] |\d+[.)] |§)", body)
                            if any(_overlap(req.topic, _tokens(entry)) for entry in entries):
                                found.append((req.signature, Neighbor(path, ("file", path), filename)))
                        except OSError:
                            continue
                elif req.kind in {"skill", "ref"}:
                    # Only immediate skills and one category layer in THIS home.
                    root = os.path.join(home, "skills")
                    directories = self.children(root)
                    skill_paths = []
                    for directory in directories:
                        if not directory.is_dir(follow_symlinks=False):
                            continue
                        direct = os.path.join(directory.path, "SKILL.md")
                        candidates = [direct]
                        if not os.path.lexists(direct):
                            candidates = [os.path.join(e.path, "SKILL.md") for e in self.children(directory.path)
                                          if e.is_dir(follow_symlinks=False)]
                        skill_paths.extend(candidates)
                    if req.kind == "skill" and any(Path(p).parent.name == req.name and os.path.isfile(p) for p in skill_paths):
                        continue  # Existing categorized skill: not a net-new create.
                    if req.kind == "ref":
                        skill_paths = [p for p in skill_paths if Path(p).parent.name == req.name]
                    for path in skill_paths:
                        if req.kind == "ref":
                            target = os.path.join(str(Path(path).parent), req.relative)
                            if os.path.lexists(target):
                                continue
                            for entry in self.children(os.path.dirname(target)):
                                if not entry.is_file(follow_symlinks=False) or Path(entry.name).suffix.casefold() not in DOC_SUFFIXES:
                                    continue
                                try:
                                    body = self.header(entry.path)
                                    if body.strip() and _overlap(req.topic, _tokens(body)):
                                        relative = (str(Path(req.relative).parent / entry.name)).replace(os.sep, "/")
                                        found.append((req.signature, Neighbor(entry.path, ("ref", req.name, relative), entry.name)))
                                except OSError:
                                    continue
                            continue
                        else:
                            try:
                                body = self.header(path)
                                if _overlap(req.topic, _tokens(body)):
                                    name = Path(path).parent.name
                                    found.append((req.signature, Neighbor(path, ("skill", name), name)))
                            except OSError:
                                continue
                else:
                    for entry in self.children(os.path.dirname(req.path)):
                        if not entry.is_file(follow_symlinks=False) or Path(entry.name).suffix.casefold() not in DOC_SUFFIXES:
                            continue
                        try:
                            body = self.header(entry.path)
                            # A filename is not enough: verify a meaningful local header.
                            if body.strip() and _overlap(req.topic, _tokens(body)):
                                found.append((req.signature, Neighbor(entry.path, ("file", entry.path), entry.name)))
                        except OSError:
                            continue
            except OSError:
                continue
        return found[:3]


class Engine:
    """Testable hook implementation; all state and counters are bounded RAM."""
    def __init__(self, profile_home, *, posture="nudge", workspace=None, active_home=None, local_allowed=None):
        self.home = _norm(str(profile_home)) if profile_home else None
        self.posture = posture if posture in {"observe", "nudge", "off"} else "observe"
        self.workspace = _norm(workspace) if workspace else None
        self.active_home = active_home
        self.local_allowed = local_allowed
        self.states = {}
        self.lock = threading.Lock()
        self.worker_slot = threading.BoundedSemaphore(1)
        self.closed = False
        self.stats = {key: 0 for key in ("nudges", "observed", "timeouts", "errors", "busy", "saturated")}

    def _count(self, key):
        self.stats[key] = min(self.stats[key] + 1, (1 << 63) - 1)

    def _key(self, payload):
        if self.closed or not self.home:
            return None
        if self.local_allowed and not self.local_allowed():
            return None
        if self.active_home and _norm(str(self.active_home())) != self.home:
            return None
        explicit = payload.get("profile_home") or payload.get("hermes_home")
        if explicit is not None and _norm(str(explicit)) != self.home:
            return None
        # Missing identifiers must not share an anonymous/global session bucket.
        identity = payload.get("session_id") or payload.get("task_id")
        if not isinstance(identity, str) or not identity or len(identity) > 256:
            return None
        return (self.home, identity)

    def before_llm(self, **payload):
        try:
            if self.posture == "off":
                return None
            key = self._key(payload)
            if key is None or not self.lock.acquire(timeout=0.002):
                return None
            try:
                if key not in self.states:
                    if len(self.states) >= MAX_SESSIONS:
                        self._count("saturated")
                        return None
                    self.states[key] = State(cwd=self.workspace)
                state = self.states[key]
                # The installed hook has no universal cwd field. Accept an explicit
                # adapter cwd or configured workspace; never guess gateway process cwd.
                cwd = payload.get("cwd") or payload.get("working_directory")
                if cwd:
                    state.cwd = _norm(cwd)
                user = _text(payload.get("user_message", ""))
                if user is None:
                    state.bypass = True  # Oversize/unknown user intent must not be ignored.
                    state.intent = ""
                elif user.strip():
                    state.intent = user.casefold()
                    # A later "continue" must never withdraw prior permission.
                    state.bypass = state.bypass or bool(NEW_INTENT.search(user))
                    mentioned = _mentioned(user)
                    if mentioned is None or len(state.mentions | mentioned) > MAX_MENTIONS:
                        state.bypass = True  # Capacity must not erase prior user intent.
                    else:
                        state.mentions.update(mentioned)
            finally:
                self.lock.release()
        except Exception:
            self._count("errors")
        return None  # Never rewrite prompts, history, arguments or tool definitions.

    def _requests(self, tool, args, state):
        if tool == "write_file":
            if not isinstance(args.get("content", ""), str):
                return []
            path = _norm(args.get("path"), state.cwd)
            if not path or Path(path).suffix.casefold() not in DOC_SUFFIXES or _excluded_doc_path(path, self.home):
                return []
            return [Request(("file", path), "doc", path, _tokens(Path(path).stem + " " + str(args.get("content", ""))[:1024]))]
        if tool == "memory":
            ops = args.get("operations")
            if not isinstance(ops, list) or not 1 <= len(ops) <= 16 or args.get("target") not in {"memory", "user"}:
                return []
            if any(not isinstance(op, dict) or op.get("action") != "add" for op in ops):
                return []  # Patch/remove with an add already expresses consolidation.
            if any(not isinstance(op.get("content", ""), str) for op in ops):
                return []
            topic = _tokens(" ".join(op.get("content", "")[:512] for op in ops))
            return [Request(("memory", args["target"]), "memory", self.home, topic)]
        if tool != "skill_manage":
            return []
        ops = args.get("operations")
        if not isinstance(ops, list) or not 1 <= len(ops) <= 16:
            return []
        if any(not isinstance(op, dict) or op.get("action") not in {"create", "write_file"} for op in ops):
            return []
        result = []
        for op in ops:
            name = op.get("name", "")
            if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name):
                return []
            root = os.path.join(self.home, "skills", name)
            if op["action"] == "create":
                topic = _tokens(name + " " + str(op.get("content", ""))[:1024])
                result.append(Request(("skill", name), "skill", root, topic, name))
            else:
                relative = op.get("file_path", "")
                if not isinstance(relative, str) or not relative.startswith("references/"):
                    continue
                path = _norm(os.path.join(root, relative))
                if not path or os.path.commonpath([root, path]) != root or Path(path).suffix.casefold() not in DOC_SUFFIXES:
                    continue
                topic = _tokens(Path(path).stem + " " + str(op.get("file_content", ""))[:1024])
                result.append(Request(("ref", name, relative), "ref", path, topic, name, relative))
        return result

    def _probe(self, requests, deadline):
        if not self.worker_slot.acquire(blocking=False):
            self._count("busy")
            return []
        finished = threading.Event()
        result = []

        def run():
            try:
                # No global home/cwd lookups or tool calls in a bare worker thread.
                result.extend(_Probe(deadline).find(requests, self.home))
            except Exception:
                self._count("errors")
            finally:
                self.worker_slot.release()
                finished.set()

        try:
            threading.Thread(target=run, name="neighbor-probe", daemon=True).start()
        except Exception:
            self.worker_slot.release()
            raise
        wait = min(WAIT_SECONDS, max(0, deadline - time.perf_counter() - 0.003))
        if not finished.wait(wait):
            self._count("timeouts")
            return []
        return result

    def before_tool(self, tool_name=None, args=None, **payload):
        start = time.perf_counter()
        deadline = start + HOOK_SECONDS
        try:
            if tool_name in {"read_file", "skill_view"}:
                # Optimistic credit avoids a false nudge while a same-turn parallel
                # read is still pending. A failed attempt does not revoke that escape.
                return self._credit_read(tool_name, args, **payload)
            if self.posture == "off" or tool_name not in {"write_file", "memory", "skill_manage"} or not isinstance(args, dict):
                return None
            key = self._key(payload)
            if key is None or not self.lock.acquire(blocking=False):
                return None
            try:
                state = self.states.get(key)
                # Do not nudge without first seeing actual pre_llm_call user intent.
                if state is None or state.saturated or state.bypass:
                    return None
                requests = self._requests(tool_name, args, state)
                signatures = _ceilings(requests)
                if not requests or signatures & state.nudged or _overridden(requests, state):
                    return None
            finally:
                self.lock.release()
            matches = self._probe(requests, deadline)
            if not matches or time.perf_counter() >= deadline or not self.lock.acquire(blocking=False):
                return None
            try:
                if self.closed or state.saturated or _overridden(requests, state):
                    return None
                matches = [(sig, item) for sig, item in matches if item.read_key not in state.reads
                           and ("file", item.path) not in state.reads]
                if not matches or signatures & state.nudged:
                    return None
                if self.posture == "observe":
                    self._count("observed")
                    return None
                if len(state.nudged | signatures) > MAX_TARGETS:
                    state.saturated = True  # No LRU eviction: forgetting would permit a loop.
                    self._count("saturated")
                    return None
                state.nudged.update(signatures)  # Whole batch gets ONE nudge, not one per op.
                self._count("nudges")
                # Metadata/paths only: do not promote untrusted neighbor text into instructions.
                paths = "\n".join("- " + repr(item.path) for _, item in matches)
                return {"action": "block", "message": "Pause once: read these related local neighbors first:\n" + paths +
                        "\nUpdate in place if useful; otherwise retry this tool unchanged. "
                        "This scope will not be paused again. No human approval is needed."}
            finally:
                self.lock.release()
        except Exception:
            self._count("errors")
        return None

    def after_tool(self, tool_name=None, args=None, status=None, **payload):
        if status == "ok":
            return self._credit_read(tool_name, args, **payload)
        return None

    def _credit_read(self, tool_name, args, **payload):
        try:
            if self.posture == "off" or not isinstance(args, dict):
                return None
            key = self._key(payload)
            if key is None or not self.lock.acquire(blocking=False):
                return None
            try:
                state = self.states.get(key)
                if state is None or state.saturated:
                    return None
                read = None
                if tool_name == "read_file":
                    path = _norm(args.get("path"), state.cwd)
                    read = ("file", path) if path else None
                elif tool_name == "skill_view" and isinstance(args.get("name"), str):
                    name = args["name"][:64]
                    relative = args.get("file_path")
                    if relative is not None and (not isinstance(relative, str) or len(relative) > MAX_PATH):
                        return None
                    read = ("ref", name, relative) if relative is not None else ("skill", name)
                if read is not None:
                    if len(state.reads) >= MAX_READS:
                        state.saturated = True
                        self._count("saturated")
                    else:
                        state.reads.add(read)
            finally:
                self.lock.release()
        except Exception:
            self._count("errors")
        return None

    def prompt(self, _session_info=None, **_payload):
        try:
            if self.closed or self.posture == "off" or (self.active_home and _norm(str(self.active_home())) != self.home):
                return ""
            if self.local_allowed and not self.local_allowed():
                return ""
            return CUE
        except Exception:
            return ""

    def close(self):
        # No joining a worker that might be blocked in an OS filesystem call.
        self.closed = True


def register(ctx):
    # Only the published hermes_constants helper is imported here. The engine and
    # tests have zero third-party dependencies and honor multiplexed profiles.
    from hermes_constants import get_hermes_home
    engine = Engine(str(get_hermes_home()), posture=ctx.get_config("posture", "nudge"),
                    workspace=ctx.get_config("workspace", ""), active_home=get_hermes_home)
    ctx.register_hook("pre_llm_call", engine.before_llm)
    ctx.register_hook("pre_tool_call", engine.before_tool)
    ctx.register_hook("post_tool_call", engine.after_tool)
    ctx.register_system_prompt_section("neighbor", engine.prompt)
    ctx.on_unload(engine.close)
    return engine
