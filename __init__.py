"""Palimpsest: check evolving rules at write time and review them on demand or when idle.

No import-time I/O or model calls on the live path. Optional request
middleware proposes native memory patches before Hermes approvals and hooks.
An unqueued, single-flight daemon runs bounded read-only probes so a
stalled filesystem cannot wedge subsequent tool calls.

Covers both net-new sibling artifacts (write_file, V4A Add File, skill_manage create
and new references) and additive appends to existing bootstraps, memories, skills,
and notes (patch replace/V4A, write_file appends, flat/batch memory add, skill_manage
patch/edit). In-place revisions that already replace an overlapping span pass with
zero friction. Nudge messages report only clean paths, 1-based line ranges, entry
indices, and matched terms from the agent's own proposed write — never raw text from
untrusted files on disk.
"""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping
from contextvars import copy_context
from dataclasses import dataclass, field, replace
import os
from pathlib import Path
import re
import stat
import threading
import time
import unicodedata

CUE = "Skip repeats. Revise the existing rule in place, keeping exceptions.\nKeep distinct scopes separate."
MAX_SESSIONS = 32
MAX_TARGETS = 128
MAX_READS = 256
MAX_MENTIONS = 128
MAX_RECENT = 16
MAX_PATH = 1024
MAX_TEXT = 16384
MAX_CONTENT = 65536
MAX_ENTRIES = 64
MAX_HEADERS = 24
HEADER_BYTES = 65536
MAX_SECTIONS = 512
WAIT_SECONDS = 0.050
HOOK_SECONDS = 0.085

DOC_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".rst", ".org", ".mdc"})
BOOTSTRAP_NAMES = frozenset({
    "soul.md", "agents.md", "agents.override.md", "claude.md",
    "hermes.md", ".hermes.md", ".cursorrules", "bootstrap.md",
    "tools.md", "identity.md", "heartbeat.md", "memory.md", "user.md",
})
HOME_BOOTSTRAPS = (
    "SOUL.md", "AGENTS.md", "CLAUDE.md", "HERMES.md", ".hermes.md",
    "BOOTSTRAP.md", "TOOLS.md", "IDENTITY.md", "HEARTBEAT.md",
)
WORKSPACE_BOOTSTRAPS = (
    "AGENTS.override.md", "AGENTS.md", "agents.md", "CLAUDE.md", "claude.md",
    "HERMES.md", ".hermes.md", ".cursorrules", "BOOTSTRAP.md", "SOUL.md", "TOOLS.md",
    "IDENTITY.md", "HEARTBEAT.md",
)
SKIP_DIRS = frozenset({
    ".git", ".venv", ".hub", "venv", "node_modules", "vendor", "__pycache__",
    "tests", "test", "fixtures", "fixture", "cache", "scratch", "tmp",
})

STOP = frozenset((
    "a about above across after again against all almost alone along already also although "
    "always am among an and another any anyone anything anywhere are aren around as at back "
    "be became because become becomes been before began behind being below between beyond "
    "both but by can cannot could couldn current currently did didn do does doesn doing don "
    "done down during each either else ensure ensuring etc even ever every everyone everything "
    "everywhere example existing fact facts file files final first follow following for from "
    "further general generally get gets getting give given gives go goes going gone got had "
    "has hasn have haven having he her here hers herself him himself his how however ie if "
    "implementation in into is isn it its itself just keep keeping keeps kind know known "
    "last later least less let like likely local make makes making many may maybe me might "
    "more most mostly much must mustn my myself near need needed needing needs neither never "
    "new next no none nor not note notes nothing now nowhere of off often on once one only "
    "onto or other others otherwise our ours ourselves out over overview own page pages part "
    "per perhaps place plan plans please prefer preference preferences preferred preferring "
    "prefers prior probably produce produced progress project proper properly provide provided "
    "put puts rather re read readme real really record recorded reference references regarding "
    "related remember remembered remembering report reports requirement requirements result "
    "results right rst rule rules said same saw say saying says section sections see seem "
    "seemed seeming seems seen self set sets shall she should shouldn show since skill "
    "skills small so some somebody someone something somewhere status still step steps such "
    "summary sure take taken takes taking task tasks tell than that the their theirs them "
    "themselves then there therefore these they thing things this those though through thus "
    "to together too toward towards txt under unless until up update updated updates updating "
    "upon us use used useful uses using usually v value values various version versions very "
    "via want wanted wanting wants was wasn way ways we well were weren what whatever when "
    "whenever where wherever whether which while who whole whom whose why will with within "
    "without won work working works would wouldn write writes writing written yet you your "
    "yours yourself yourselves md markdown org mdc doc docs documentation draft copy "
    "guide guides context detail details item items entry entries memory memories user "
    "convention conventions guideline guidelines instruction instructions policy policies"
).split())

ABBREV = {
    "cfg": "config", "cfgs": "config", "conf": "config", "confs": "config",
    "config": "config", "configs": "config", "configuration": "config",
    "configurations": "config", "configurable": "config", "configure": "config",
    "configured": "config", "configuring": "config", "settings": "config", "setting": "config",
    "repo": "repo", "repos": "repo", "repository": "repo", "repositories": "repo",
    "dir": "dir", "dirs": "dir", "directory": "dir", "directories": "dir",
    "folder": "dir", "folders": "dir",
    "env": "env", "envs": "env", "environ": "env", "environment": "env", "environments": "env",
    "db": "database", "dbs": "database", "database": "database", "databases": "database",
    "auth": "auth", "authn": "auth", "authz": "auth", "authenticate": "auth",
    "authenticated": "auth", "authentication": "auth", "authorize": "auth",
    "authorization": "auth", "cred": "auth", "creds": "auth",
    "credential": "auth", "credentials": "auth",
    "cert": "cert", "certs": "cert", "certificate": "cert", "certificates": "cert",
    "dep": "dep", "deps": "dep", "dependency": "dep", "dependencies": "dep",
    "pkg": "package", "pkgs": "package", "package": "package", "packages": "package",
    "packaging": "package",
    "cmd": "command", "cmds": "command", "command": "command", "commands": "command",
    "arg": "arg", "args": "arg", "argument": "arg", "arguments": "arg",
    "param": "param", "params": "param", "parameter": "param", "parameters": "param",
    "opt": "option", "opts": "option", "option": "option", "options": "option",
    "msg": "message", "msgs": "message", "message": "message", "messages": "message",
    "err": "error", "errs": "error", "error": "error", "errors": "error",
    "prod": "prod", "production": "prod",
    "dev": "dev", "development": "dev",
    "init": "init", "initialize": "init", "initialized": "init", "initializing": "init",
    "initialization": "init", "initialise": "init", "initialised": "init",
    "sync": "sync", "synchronize": "sync", "synchronized": "sync", "synchronizing": "sync",
    "synchronization": "sync",
    "async": "async", "asynchronous": "async",
    "exec": "exec", "execute": "exec", "executed": "exec", "executing": "exec", "execution": "exec",
    "spec": "spec", "specs": "spec", "specification": "spec", "specifications": "spec",
    "auto": "auto", "automatic": "auto", "automatically": "auto",
    "k8s": "kubernetes", "kubernetes": "kubernetes",
    "py": "python", "python": "python", "python3": "python",
    "js": "javascript", "javascript": "javascript",
    "ts": "typescript", "typescript": "typescript",
    "pg": "postgres", "postgres": "postgres", "postgresql": "postgres",
    "svc": "servic", "svcs": "servic", "service": "servic", "services": "servic",
    "modification": "modifi", "modifications": "modifi",
    "verification": "verifi", "verifications": "verifi",
}

_RAW_CONCEPTS = {
    "~svc_lifecycle": "restart reload bounce reboot respawn recycle sighup hup systemctl",
    "~modify": "change modify edit alter mutate adjust revise tweak",
    "~tls_cert": "tls ssl cert https x509 letsencrypt acme pem",
    "~cert_renew": "renew rotate expire expiry refresh reissue rollover",
    "~js_pkg": "npm pnpm yarn bun npx packagejson lockfile",
    "~py_pkg": "pip uv poetry pipenv conda venv virtualenv pyproject wheel",
    "~pkg_deps": "package dep library module vendor",
    "~test_run": "test pytest unittest jest vitest mocha suite spec assert regression",
    "~code_style": "lint linter format formatter indent indentation tab tabs space spaces ruff black flake8 eslint prettier oxlint style",
    "~type_check": "typecheck mypy pyright tsc typing annotation annotations",
    "~git_vcs": "git commit push pull merge rebase branch cherrypick worktree stash tag",
    "~deploy_rel": "deploy release rollout ship publish canary staging prod promote promotion",
    "~rollback": "rollback revert downgrade undo restore fallback recover recovery failover",
    "~container": "docker container dockerfile buildkit compose podman oci image layer",
    "~cache": "cache memoize invalidate eviction evict warm stale",
    "~concise_tone": "concise brief terse short succinct direct compact minimal verbose filler fluff",
    "~reply_out": "reply replies response responses answer answers output prose chat explain explanation",
    "~summary_fmt": "bullet bullets recap summary summaries list heading table tldr",
    "~auth_secret": "auth token secret apikey key password passwd pat oauth jwt bearer vault keyring",
    "~http_net": "http request requests endpoint api webhook url uri header payload proxy cors",
    "~timeout_retry": "timeout deadline ttl retry backoff attempt attempts throttle ratelimit",
    "~db_migr": "database sql sqlite postgres mysql migrate migration schema alembic prisma query index",
    "~log_obs": "log logger logging metric metrics trace telemetry debug stderr stdout audit",
    "~build_comp": "build compile bundle artifact binary target make cmake wheel",
    "~sched_bg": "cron schedule timer periodic interval background daemon worker queue job",
}

WORDS = re.compile(r"[^\W_]+", re.UNICODE)
BACKTICK_RE = re.compile(r"`([^`\n]{1,128})`")
CODE_TOKEN_RE = re.compile(r"(?:--[a-zA-Z0-9][a-zA-Z0-9_-]*|\b[a-zA-Z0-9]+(?:[_./-][a-zA-Z0-9]+)+\b|\b[a-z]+[A-Z][a-zA-Z0-9]*\b|\b[A-Z][a-z0-9]+[A-Z][a-zA-Z0-9]*\b)")
PROPER_MID_RE = re.compile(r"(?<=[a-z,;:]\s)([A-Z][a-zA-Z0-9]{2,31})\b")
DURATION_RE = re.compile(r"\b\d+\s*(?:ms|msec|s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\b", re.IGNORECASE)
BYTESIZE_RE = re.compile(r"\b\d+\s*(?:b|byte|bytes|kb|kib|mb|mib|gb|gib|tb|tib)\b", re.IGNORECASE)
MENTIONS = re.compile(r'''`([^`\n]{1,1024})`|"([^"\n]{1,1024})"|'([^'\n]{1,1024})'|([^\s`"'<>()[\]{},;!?]+)''')
SKILL_NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
SKILL_REF_NAME_RE = re.compile(r"(?:[a-z0-9][a-z0-9._-]{0,63}/)?[a-z0-9][a-z0-9._-]{0,63}")
SYSTEM_CWD_RE = re.compile(r"^Current working directory:\s*(.+)$", re.MULTILINE)
HEADING_RE = re.compile(r"^(#{1,6})\s+(\S.*)$")
FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
NT_PREFIX_RE = re.compile(r"^(?:\\\\[?.]\\|\\\?\?\\)")

DOC_ARTIFACT = r"(?:files?|artifacts?|documents?|docs?|reports?|snapshots?|backups?|archives?|notes?|plans?|runbooks?|skills?|references?)"
ENTRY_ARTIFACT = r"(?:entr(?:y|ies)|memor(?:y|ies)|facts?|rules?|sections?|items?)"
QUALIFIER = r"(?:separate|standalone|distinct|additional|independent|another|fresh|second|parallel|side-by-side)"

NEW_DOC_INTENT = re.compile(
    r"\b(?:create|write|make|build|produce|generate|save|draft|add|want|need|give)\b"
    r"[^\n.!?]{0,96}\b(?:new|" + QUALIFIER + r")\b"
    r"[^\n.!?]{0,48}\b" + DOC_ARTIFACT + r"\b"
    r"|\b(?:create|write|make|produce|generate|save|draft)\b[^\n.!?]{0,48}"
    r"\b(?:reports?|snapshots?|backups?|archives?|cop(?:y|ies))\b"
    r"|\b(?:new|" + QUALIFIER + r")\s+" + DOC_ARTIFACT + r"\b"
    r"|\b(?:do\s+not|don't|never)\s+(?:overwrite|replace|modify|edit|touch)\b",
    re.IGNORECASE,
)
SEPARATE_ENTRY_INTENT = re.compile(
    r"\b" + QUALIFIER + r"\s+" + ENTRY_ARTIFACT + r"\b"
    r"|\b(?:create|write|make|add|keep|save)\b[^\n.!?]{0,64}\b" + QUALIFIER + r"\b[^\n.!?]{0,32}\b" + ENTRY_ARTIFACT + r"\b"
    r"|\b(?:keep\s+both|do\s+not\s+(?:overwrite|replace|merge|consolidate)|don't\s+(?:overwrite|replace|merge|consolidate)|leave\s+(?:the\s+)?(?:old|existing)\s+(?:rule|entry|note|section))\b",
    re.IGNORECASE,
)
CONTINUATION_RE = re.compile(
    r"^\s*(?:go\s+ahead|continue|proceed|yes|yep|yeah|ok|okay|sure|do\s+it|please\s+do|keep\s+going|retry|approved?|ship\s+it|sounds\s+good)[.!]?\s*$",
    re.IGNORECASE,
)

_V4A_BEGIN_RE = re.compile(r"^\*\*\*\s*Begin\s+Patch\s*$")
_V4A_END_RE = re.compile(r"^\*\*\*\s*End\s+Patch\s*$")
_V4A_OP_RE = re.compile(r"^\*\*\*\s*(Update|Add|Delete|Move)\s+File:\s*(.+)$")


def _stem(word: str) -> str:
    mapped = ABBREV.get(word)
    if mapped is not None:
        return mapped
    n = len(word)
    if n <= 3:
        return word
    for suf, rep, min_root in (
        ("ational", "ate", 2), ("tional", "tion", 2),
        ("ization", "ize", 2), ("isation", "ize", 2),
        ("izing", "ize", 2), ("ising", "ize", 2),
        ("ized", "ize", 2), ("ised", "ize", 2),
        ("iveness", "ive", 2), ("fulness", "ful", 2), ("ousness", "ous", 2),
        ("ments", "", 4), ("ment", "", 4),
        ("ations", "", 3), ("ation", "", 3),
        ("ities", "iti", 2), ("ity", "iti", 2),
    ):
        if word.endswith(suf) and n - len(suf) >= min_root:
            word = word[: n - len(suf)] + rep
            n = len(word)
            break
    else:
        if word.endswith("ies") and n > 4:
            return word[:-3] + "i"
        if word.endswith("ied") and n > 4:
            return word[:-3] + "i"
        for suf in ("ings", "ing", "edly", "ed"):
            if word.endswith(suf) and n - len(suf) >= 3:
                base = word[: n - len(suf)]
                if len(base) >= 3 and base[-1] == base[-2] and base[-1] not in "lsz":
                    base = base[:-1]
                word = base
                n = len(word)
                break
        else:
            if word.endswith("es") and n > 4 and not word.endswith(("sses", "uses", "ises")):
                word = word[:-2]
                n = len(word)
            elif word.endswith("s") and n > 3 and not word.endswith(("ss", "us", "is")):
                word = word[:-1]
                n = len(word)
    if len(word) >= 5 and word.endswith("y"):
        return word[:-1] + "i"
    if len(word) >= 5 and word.endswith("e") and not word.endswith("ee"):
        return word[:-1]
    return word


def _build_concept_map() -> dict[str, frozenset[str]]:
    mapping: dict[str, set[str]] = {}
    for tag, words in _RAW_CONCEPTS.items():
        for w in words.split():
            s = _stem(w.casefold())
            mapping.setdefault(s, set()).add(tag)
    return {k: frozenset(v) for k, v in mapping.items()}


STEM_CONCEPTS = _build_concept_map()


@dataclass(frozen=True)
class Topic:
    stems: frozenset = frozenset()
    anchors: frozenset = frozenset()
    concepts: frozenset = frozenset()
    stem_concepts: tuple = ()  # sorted ((concept, frozenset_of_stems), ...)
    raw_map: tuple = ()        # sorted ((feature, display_word), ...)

    def concept_stems(self, concept: str) -> frozenset:
        for key, vals in self.stem_concepts:
            if key == concept:
                return vals
        return frozenset()

    def display_for(self, feature: str) -> str:
        for key, word in self.raw_map:
            if key == feature:
                return word
        return feature.lstrip("~")


PHRASE_NORMS = (
    (re.compile(r"\broll(?:ed|ing|s)?\s+back\b", re.IGNORECASE), "rollback"),
    (re.compile(r"\bset\s+up\b", re.IGNORECASE), "setup"),
    (re.compile(r"\blog(?:ged|ging|s)?\s+in\b", re.IGNORECASE), "login"),
    (re.compile(r"\bback(?:ed|ing|s)?\s+up\b", re.IGNORECASE), "backup"),
)


def _extract_words(text: str) -> list[str]:
    for rx, rep in PHRASE_NORMS:
        text = rx.sub(rep, text)
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return WORDS.findall(split.casefold())


def _analyze(text: str, title: str = "", *, boost_only: bool = False) -> Topic:
    bounded = str(text or "")[:4096]
    bounded_title = str(title or "")[:256]
    stems: set[str] = set()
    anchors: set[str] = set()
    concepts: set[str] = set()
    c_stems: dict[str, set[str]] = {}
    raw: dict[str, str] = {}
    title_stems: set[str] = set()

    def _add_word(w: str, *, is_anchor: bool = False) -> None:
        if len(w) <= 1 or w.isdecimal() or w in STOP:
            return
        s = _stem(w)
        if len(s) <= 1 or s in STOP:
            return
        stems.add(s)
        raw.setdefault(s, w)
        if is_anchor or s in title_stems:
            anchors.add(s)
        for tag in STEM_CONCEPTS.get(s, ()):
            concepts.add(tag)
            c_stems.setdefault(tag, set()).add(s)
            raw.setdefault(tag, w)

    for w in _extract_words(bounded_title)[:32]:
        if len(w) > 1 and not w.isdecimal() and w not in STOP:
            s = _stem(w)
            if len(s) > 1 and s not in STOP:
                if boost_only:
                    title_stems.add(s)
                else:
                    _add_word(w, is_anchor=True)

    for span in BACKTICK_RE.findall(bounded)[:32]:
        for w in _extract_words(span)[:16]:
            _add_word(w, is_anchor=True)
    for span in CODE_TOKEN_RE.findall(bounded)[:48]:
        for w in _extract_words(span)[:12]:
            _add_word(w, is_anchor=True)
    for span in PROPER_MID_RE.findall(bounded)[:32]:
        for w in _extract_words(span)[:4]:
            _add_word(w, is_anchor=True)

    duration_tokens: set[str] = set()
    for m in DURATION_RE.finditer(bounded):
        stems.add("~duration")
        raw.setdefault("~duration", m.group(0).strip().lower())
        duration_tokens.update(_extract_words(m.group(0)))
    for m in BYTESIZE_RE.finditer(bounded):
        stems.add("~bytesize")
        raw.setdefault("~bytesize", m.group(0).strip().lower())
        duration_tokens.update(_extract_words(m.group(0)))

    for w in _extract_words(bounded)[:192]:
        if len(stems) >= 128:
            break
        if w in duration_tokens:
            continue
        _add_word(w, is_anchor=False)

    return Topic(
        stems=frozenset(stems),
        anchors=frozenset(anchors),
        concepts=frozenset(concepts),
        stem_concepts=tuple(sorted((k, frozenset(v)) for k, v in c_stems.items())),
        raw_map=tuple(sorted(raw.items())),
    )


def _tokens(text: str) -> frozenset:
    return _analyze(text).stems


def _match_score(proposal: Topic, candidate: Topic) -> tuple[float, tuple[str, ...]]:
    if not proposal.stems or not candidate.stems:
        return 0.0, ()
    common_stems = proposal.stems & candidate.stems
    bridges = [
        c for c in (proposal.concepts & candidate.concepts)
        if not (proposal.concept_stems(c) & candidate.concept_stems(c))
    ]
    n_matched = len(common_stems) + len(bridges)
    if n_matched < 2:
        return 0.0, ()

    def _w(topic: Topic, s: str) -> float:
        return 1.75 if s in topic.anchors else 1.0

    prop_total = sum(_w(proposal, s) for s in proposal.stems)
    cand_total = sum(_w(candidate, s) for s in candidate.stems)
    prop_hit = sum(_w(proposal, s) for s in common_stems) + 0.95 * len(bridges)
    cand_hit = sum(_w(candidate, s) for s in common_stems) + 0.95 * len(bridges)
    prop_cov = min(1.0, prop_hit / max(1.0, prop_total))
    cand_cov = min(1.0, cand_hit / max(1.0, cand_total))
    focused_cov = max(prop_cov, cand_cov)
    broad_cov = min(prop_cov, cand_cov)

    anchor_hits = len(common_stems & (proposal.anchors | candidate.anchors))
    both_anchors = len(common_stems & proposal.anchors & candidate.anchors)

    if n_matched >= 4:
        ok = focused_cov >= 0.36 and broad_cov >= 0.16
    elif n_matched == 3:
        ok = focused_cov >= (0.38 if anchor_hits else 0.44) and broad_cov >= 0.20
    else:
        ok = focused_cov >= (0.48 if both_anchors else 0.52 if anchor_hits else 0.60) and broad_cov >= 0.25

    if not ok:
        return 0.0, ()

    terms = sorted({proposal.display_for(s) for s in common_stems} | {proposal.display_for(c) for c in bridges})
    score = 0.65 * focused_cov + 0.35 * broad_cov + min(0.20, 0.03 * n_matched)
    return score, tuple(terms[:6])


def _overlap(left, right) -> bool:
    if isinstance(left, Topic) and isinstance(right, Topic):
        return _match_score(left, right)[0] > 0.0
    common = frozenset(left) & frozenset(right)
    return len(common) >= 2 and len(common) / max(1, min(len(left), len(right))) >= 0.55


def _name_key(name: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", str(name)).casefold())


def _path_key(path: str) -> str:
    return unicodedata.normalize("NFC", os.path.normcase(os.path.normpath(path)))


def _same_regular_file(left: str, right: str) -> bool:
    try:
        a, b = os.lstat(left), os.lstat(right)
        return bool(a.st_ino and stat.S_ISREG(a.st_mode) and os.path.samestat(a, b))
    except OSError:
        return False


def _workspace_paths(directory: Path):
    # Check the preferred spelling first, even when its read policy denies it.
    # A second spelling may be a distinct file on a case-sensitive volume.
    names = {}
    for name in WORKSPACE_BOOTSTRAPS:
        path = str(directory / name)
        first = names.setdefault(name.casefold(), path)
        if path == first or not _same_regular_file(first, path):
            yield path


def _clean_path(path, cwd: str | None = None, *, allow_tilde: bool = True) -> str | None:
    if not isinstance(path, str) or not path or len(path) > MAX_PATH or "\x00" in path:
        return None
    if NT_PREFIX_RE.match(path) or path.startswith(("//", "\\\\")):
        return None
    if path == "~" or path.startswith(("~/", "~\\")):
        if not allow_tilde:
            return None
        expanded = os.path.expanduser(path)
        if expanded.startswith("~") or not os.path.isabs(expanded):
            return None
        path = expanded
    elif not os.path.isabs(path):
        if not cwd or os.path.splitdrive(path)[0]:
            return None
        path = os.path.join(cwd, path)
    return os.path.normpath(path)


def _norm(path, cwd: str | None = None) -> str | None:
    clean = _clean_path(path, cwd, allow_tilde=False)
    return _path_key(clean) if clean else None


def _safe_display(path: str) -> str:
    return "'" + CTRL_RE.sub("?", str(path)) + "'"


def _is_bootstrap_path(path: str) -> bool:
    p = Path(path)
    if _name_key(p.name) in BOOTSTRAP_NAMES:
        return True
    return (
        p.suffix.casefold() == ".mdc"
        and _name_key(p.parent.name) == "rules"
        and _name_key(p.parent.parent.name) == ".cursor"
    )


def _excluded_doc_path(path: str, home_key: str | None) -> bool:
    p = Path(path)
    key = _path_key(path)
    parent_names = {_name_key(p.parent.name), _name_key(p.parent.parent.name)}
    if parent_names & SKIP_DIRS:
        return True
    prefixes = [_path_key(pref).rstrip(os.sep) + os.sep for pref in (
        "/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/"
    )]
    for env_key in ("TMPDIR", "TEMP", "TMP"):
        raw_tmp = os.environ.get(env_key, "")
        if raw_tmp:
            clean_tmp = _clean_path(raw_tmp)
            if clean_tmp:
                prefixes.append(_path_key(clean_tmp).rstrip(os.sep) + os.sep)
    if home_key:
        prefixes.append(os.path.join(home_key, "cache") + os.sep)
    return any(key.startswith(pref) for pref in prefixes)


def _in_doc_scope(path: str | None, home_key: str | None) -> bool:
    if not path or _excluded_doc_path(path, home_key):
        return False
    return Path(path).suffix.casefold() in DOC_SUFFIXES or _is_bootstrap_path(path)


def _text(value) -> str | None:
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


def _mentioned(user: str) -> set[str] | None:
    """Bounded literal filenames/skill identifiers mentioned by the user."""
    result: set[str] = set()
    for match in MENTIONS.finditer(user):
        value = next(part for part in match.groups() if part is not None).strip(" .:")
        name = re.split(r"[/\\]", value)[-1]
        key = _name_key(name)
        if len(key) <= MAX_PATH and (
            Path(key).suffix in DOC_SUFFIXES
            or key in BOOTSTRAP_NAMES
            or SKILL_NAME_RE.fullmatch(key)
        ):
            result.add(key)
        if len(result) > MAX_MENTIONS:
            return None
    return result


def _extract_system_cwd(history) -> str | None:
    if not isinstance(history, list) or not history:
        return None
    first = history[0]
    if not isinstance(first, dict) or first.get("role") != "system":
        return None
    content = first.get("content")
    if not isinstance(content, str):
        return None
    m = SYSTEM_CWD_RE.search(content[:12288])
    if not m:
        return None
    return _clean_path(m.group(1).strip())


def _line_norm(line: str) -> str:
    stripped = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line.strip())
    return " ".join(stripped.split()).casefold()


def _diff_lines(old_text: str, new_text: str, *, untouched: set[int] | None = None) -> tuple[list[str], list[str]]:
    """Match each unchanged line once, even in repetitive or reordered notes."""
    remaining = {}
    positions = defaultdict(deque)
    for i, line in enumerate(old_text[:MAX_CONTENT].splitlines(), 1):
        if line.strip():
            remaining[i] = line
            positions[_line_norm(line)].append(i)
    added: list[str] = []
    for line in new_text[:MAX_CONTENT].splitlines():
        if not line.strip():
            continue
        matches = positions.get(_line_norm(line))
        if not matches:
            added.append(line)
            continue
        i = matches.popleft()
        del remaining[i]
        if untouched is not None:
            untouched.add(i)
    removed = list(remaining.values())
    if removed and added:
        if len(removed) + len(added) > MAX_SECTIONS:
            return [], []  # Skip large rewrites rather than analyzing thousands of lines.
        rem_stems = [_analyze(ln).stems for ln in removed]
        add_stems = [_analyze(ln).stems for ln in added]
        removed_topics, added_topics = set(rem_stems), set(add_stems)
        filtered_add = [ln for ln, st in zip(added, add_stems) if st and st not in removed_topics]
        filtered_rem = [ln for ln, st in zip(removed, rem_stems) if st and st not in added_topics]
        return filtered_add, filtered_rem
    return added, removed


def _is_in_place_revision(added_lines: list[str], removed_lines: list[str]) -> bool:
    if not removed_lines or not added_lines:
        return False
    if len(added_lines) > len(removed_lines):
        return False  # A replacement plus a separate append still needs inspection.
    add_topic = _analyze("\n".join(added_lines[:64]))
    rem_topic = _analyze("\n".join(removed_lines[:64]))
    if not add_topic.stems or not rem_topic.stems:
        return True
    if _match_score(add_topic, rem_topic)[0] > 0.0:
        return True
    shared_anchors = add_topic.anchors & rem_topic.anchors
    if shared_anchors and (len(add_topic.stems & rem_topic.stems) >= 1):
        return True
    return False


def _proposal_topics(text: str, title: str = "") -> tuple[Topic, ...]:
    bounded = text[:MAX_CONTENT]
    whole = _analyze(bounded[:4096], title=title, boost_only=True)
    topics = [whole] if whole.stems else []
    for sec in _doc_sections(bounded, title, title_is_filename=True)[:8]:
        if sec.topic.stems and sec.topic.stems != whole.stems:
            topics.append(sec.topic)
    return tuple(topics[:8])


@dataclass(frozen=True)
class Section:
    start_line: int
    end_line: int
    label: str
    topic: Topic
    raw: str = ""


def _memory_sections(body: str, *, keep_raw=False) -> list[Section]:
    lines = body.splitlines()
    if not lines:
        return []
    has_delim = any(ln.strip() == "§" or ln.lstrip().startswith("§ ") for ln in lines)
    chunks: list[tuple[int, int, list[str]]] = []
    cur: list[str] = []
    start = 1
    for idx, ln in enumerate(lines, 1):
        stripped = ln.strip()
        if has_delim:
            if stripped == "§":
                if cur:
                    chunks.append((start, idx - 1, cur))
                    cur = []
                start = idx + 1
                continue
            if ln.lstrip().startswith("§ ") and cur:
                chunks.append((start, idx - 1, cur))
                cur = [ln.lstrip()[2:]]
                start = idx
                continue
        else:
            is_bullet = bool(re.match(r"^\s*(?:[-*+]|\d+[.)])\s+\S", ln))
            if not stripped:
                if cur:
                    chunks.append((start, idx - 1, cur))
                    cur = []
                start = idx + 1
                continue
            if is_bullet and cur:
                chunks.append((start, idx - 1, cur))
                cur = []
                start = idx
        if not cur:
            start = idx
        cur.append(ln.lstrip()[2:] if ln.lstrip().startswith("§ ") else ln)
    if cur:
        chunks.append((start, len(lines), cur))

    sections: list[Section] = []
    entry_no = 0
    for s_line, e_line, block in chunks:
        raw = "\n".join(block).strip()
        if not raw:
            continue
        entry_no += 1
        topic = _analyze(raw)
        if topic.stems or keep_raw:
            sections.append(Section(s_line, e_line, f"entry #{entry_no}", topic, raw))
    return sections


def _doc_sections(body: str, title_hint: str = "", *, title_is_filename: bool = True, keep_raw=False) -> list[Section]:
    lines = body.splitlines()
    if not lines:
        return []
    sections: list[Section] = []
    idx = 0
    if lines and lines[0].lstrip("\ufeff").strip() == "---":
        end_fm = next((i for i in range(1, min(len(lines), 80)) if lines[i].strip() == "---"), -1)
        if end_fm > 0:
            fm_raw = "\n".join(lines[1:end_fm]).strip()
            if fm_raw:
                t = _analyze(fm_raw, title=title_hint, boost_only=title_is_filename)
                if t.stems:
                    sections.append(Section(1, end_fm + 1, "frontmatter", t, fm_raw))
            idx = end_fm + 1

    fenced = False
    heading = title_hint
    heading_is_filename = title_is_filename
    heading_line = max(1, idx + 1)
    sec_lines: list[tuple[int, str]] = []

    def _flush_section(h_text: str, h_line: int, collected: list[tuple[int, str]], is_fn: bool) -> None:
        if len(sections) >= MAX_SECTIONS:
            return
        non_empty = [(ln_no, ln) for ln_no, ln in collected if ln.strip()]
        if not non_empty and (not h_text or is_fn):
            return
        s_no = h_line if not is_fn else (non_empty[0][0] if non_empty else h_line)
        e_no = non_empty[-1][0] if non_empty else h_line
        full_raw = "\n".join(ln for _, ln in non_empty)
        whole_topic = _analyze(full_raw, title=h_text, boost_only=is_fn)
        if whole_topic.stems or (keep_raw and full_raw):
            sections.append(Section(s_no, e_no, h_text or "section", whole_topic, full_raw))

        if len(non_empty) > 1 and len(sections) < MAX_SECTIONS:
            para: list[tuple[int, str]] = []
            for ln_no, ln in collected:
                is_bullet = bool(re.match(r"^\s*(?:[-*+]|\d+[.)])\s+\S", ln))
                if not ln.strip():
                    if para:
                        _emit_sub(h_text, para, is_fn)
                        para = []
                    continue
                if is_bullet and para:
                    _emit_sub(h_text, para, is_fn)
                    para = []
                para.append((ln_no, ln))
            if para:
                _emit_sub(h_text, para, is_fn)

    def _emit_sub(h_text: str, para: list[tuple[int, str]], is_fn: bool) -> None:
        if len(sections) >= MAX_SECTIONS:
            return
        raw_sub = "\n".join(ln for _, ln in para).strip()
        if not raw_sub:
            return
        sub_topic = _analyze(raw_sub, title=h_text, boost_only=is_fn)
        if sub_topic.stems or keep_raw:
            sections.append(Section(para[0][0], para[-1][0], h_text or "item", sub_topic, raw_sub))

    for line_no in range(idx + 1, len(lines) + 1):
        ln = lines[line_no - 1]
        if FENCE_RE.match(ln):
            fenced = not fenced
        if not fenced:
            hm = HEADING_RE.match(ln.strip())
            if hm:
                if sec_lines or not heading_is_filename:
                    _flush_section(heading, heading_line, sec_lines, heading_is_filename)
                heading = hm.group(2).strip().rstrip("#").strip()
                heading_is_filename = False
                heading_line = line_no
                sec_lines = []
                continue
        sec_lines.append((line_no, ln))
    if sec_lines or not heading_is_filename:
        _flush_section(heading, heading_line, sec_lines, heading_is_filename)

    if not sections:
        fallback = _analyze(body[:4096], title=title_hint, boost_only=title_is_filename)
        if fallback.stems:
            sections.append(Section(1, len(lines), title_hint or "document", fallback, body[:4096]))
    return sections[:MAX_SECTIONS]


def _parse_v4a_ops(patch_text: str) -> list[tuple[str, str, list[str], list[str], list[str]]]:
    lines = [ln.removesuffix("\r") for ln in patch_text[:MAX_CONTENT].split("\n")]
    start = -1
    end = len(lines)
    for i, ln in enumerate(lines):
        if _V4A_BEGIN_RE.match(ln):
            start = i
        elif _V4A_END_RE.match(ln):
            end = i
            break
    ops: list[tuple[str, str, list[str], list[str], list[str]]] = []
    cur_kind = ""
    cur_path = ""
    added: list[str] = []
    removed: list[str] = []
    ctx: list[str] = []

    def _flush() -> None:
        if cur_kind in ("Add", "Update") and cur_path:
            ops.append((cur_kind, cur_path, list(added), list(removed), list(ctx)))

    for ln in lines[start + 1 : end]:
        m = _V4A_OP_RE.match(ln)
        if m:
            _flush()
            if len(ops) >= 16:
                return ops
            cur_kind = m.group(1)
            cur_path = m.group(2).strip()
            added, removed, ctx = [], [], []
            continue
        if not cur_kind or cur_kind in ("Delete", "Move") or ln.startswith("@@") or not ln:
            continue
        if ln[0] == "+":
            added.append(ln[1:])
        elif ln[0] == "-":
            removed.append(ln[1:])
            ctx.append(ln[1:])
        elif ln[0] == " ":
            ctx.append(ln[1:])
    _flush()
    return ops


@dataclass
class State:
    cwd: str | None = None
    turn_seq: int = 0
    turn_id: str = ""
    intent: str = ""
    user_message: str = ""
    doc_bypass: bool = False
    entry_bypass: bool = False
    bypass_topic: Topic = field(default_factory=Topic)
    saturated: bool = False
    mentions: set = field(default_factory=set)
    reads: set = field(default_factory=set)
    pending_reads: set = field(default_factory=set)
    nudged: set = field(default_factory=set)

    @property
    def bypass(self) -> bool:
        return self.doc_bypass or self.entry_bypass


@dataclass(frozen=True)
class Request:
    signature: tuple
    kind: str  # "new_doc" | "append_doc" | "memory" | "skill" | "ref" | "append_skill"
    path: str
    path_key: str
    topics: tuple  # tuple[Topic, ...]
    name: str = ""
    relative: str = ""
    is_bootstrap: bool = False
    excluded: tuple = ()
    new_content: str = ""
    target_store: str = ""
    cwd: str | None = None
    seen: frozenset = frozenset()
    proposal_texts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Neighbor:
    path: str
    read_key: tuple
    label: str
    start_line: int = 1
    end_line: int = 1
    terms: tuple = ()
    same_file: bool = False
    entry_label: str = ""
    conflict: str = ""


def _pre_probe_ceilings(req: Request, turn_seq: int) -> set[tuple]:
    sigs = {req.signature}
    if req.kind == "new_doc":
        sigs.add(("dir_turn", turn_seq, os.path.dirname(req.path_key), req.topics[0].stems))
    return sigs


def _req_overridden(req: Request, state: State) -> bool:
    if state.entry_bypass:
        return True
    if req.kind not in {"new_doc", "skill", "ref"}:
        return False
    if state.doc_bypass:
        return True
    if req.kind == "skill":
        sk = _name_key(req.name)
        return sk in state.mentions or (bool(sk) and sk in state.intent)
    if req.is_bootstrap:
        return False
    base = _name_key(Path(req.path).name)
    return base in state.mentions or (bool(base) and base in state.intent)


def _overridden(requests: list[Request], state: State) -> bool:
    return bool(requests) and all(_req_overridden(req, state) for req in requests)


class _Probe:
    """Budgeted read-only filesystem probe executed exclusively on the worker thread."""

    def __init__(self, deadline: float, *, read_blocked=None, bootstrap=True):
        self.read_blocked = read_blocked
        self.bootstrap = bootstrap
        self.deadline = deadline
        self.entries = 0
        self.headers = 0
        self.incomplete = False

    def alive(self) -> bool:
        return time.perf_counter() < self.deadline

    @staticmethod
    def instruction_file(path):
        return _is_bootstrap_path(path) and _name_key(Path(path).name) not in {"memory.md", "user.md"}

    def _is_link_or_reparse(self, st) -> bool:
        if stat.S_ISLNK(st.st_mode):
            return True
        attrs = getattr(st, "st_file_attributes", 0)
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        return bool(attrs and reparse and (attrs & reparse))

    def safe(self, path: str, *, directory: bool = False) -> bool:
        current = Path(path)
        for _ in range(64):
            if not self.alive():
                return False
            try:
                st = os.lstat(current)
            except (FileNotFoundError, NotADirectoryError):
                # Optional files and folders need not exist.
                return False
            except OSError:
                self.incomplete = True
                return False
            if self._is_link_or_reparse(st) or (directory and not stat.S_ISDIR(st.st_mode)):
                return False
            if current == current.parent:
                return self.alive()
            current = current.parent
        return False

    def header(self, path: str, *, complete: bool = False) -> str:
        if self.headers >= MAX_HEADERS or not self.alive() or path.startswith(("//", "\\\\")):
            return ""
        if not self.bootstrap and self.instruction_file(path):
            return ""
        if self.read_blocked and self.read_blocked(path):
            return ""
        if not self.safe(path):
            return ""
        self.headers += 1
        flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or (complete and info.st_size > HEADER_BYTES):
                return ""
            data = os.read(fd, HEADER_BYTES)
            if complete and not (len(data) == info.st_size == os.fstat(fd).st_size):
                return ""
            return data.decode("utf-8-sig", errors="replace")
        finally:
            os.close(fd)

    def children(self, directory: str) -> list:
        if not self.alive() or directory.startswith(("//", "\\\\")):
            return []
        if not self.safe(directory, directory=True):
            return []
        result = []
        try:
            if self.read_blocked and self.read_blocked(directory):
                self.incomplete = True
                return []
            with os.scandir(directory) as entries:
                for entry in entries:
                    if self.entries >= MAX_ENTRIES or not self.alive():
                        self.incomplete = True
                        break
                    self.entries += 1
                    if _name_key(entry.name) not in SKIP_DIRS and not entry.is_symlink():
                        result.append(entry)
        except OSError:
            self.incomplete = True
            return []
        return result

    def _best_section_match(
        self,
        proposals: tuple[Topic, ...],
        sections: list[Section],
        *,
        excluded_spans: list[tuple[int, int]] | None = None,
        excluded_norms: set[str] | None = None,
        rule_text: str = "",
    ) -> tuple[float, Section | None, tuple[str, ...], str]:
        best_score = 0.0
        best_sec: Section | None = None
        best_terms: tuple[str, ...] = ()
        rules = []
        if rule_text:
            from .conflict import conflict_reason

            # Compare individual additions, never the unchanged body of a rewrite.
            if "\n" not in rule_text and proposals:
                rules = [Section(1, 1, "section", proposals[0], rule_text)]
            else:
                rules = [s for s in _doc_sections(rule_text[:4096]) if s.raw][:8]
        for sec in sections:
            if not self.alive():
                break
            if excluded_spans and any(
                not (sec.end_line < s or sec.start_line > e) for s, e in excluded_spans
            ):
                continue
            if excluded_norms and _line_norm(sec.raw) in excluded_norms:
                continue
            for rule in rules:
                if rule.topic.stems.isdisjoint(sec.topic.stems) and len(rule.raw.split()) > 3:
                    continue
                if rule.label not in {"section", "item"} and rule.label != sec.label:
                    continue
                reason = conflict_reason(sec.raw, rule.raw)
                if reason:
                    _, terms = _match_score(rule.topic, sec.topic)
                    return 1.25, sec, terms, reason
            for prop in proposals:
                score, terms = _match_score(prop, sec.topic)
                if score > best_score:
                    best_score = score
                    best_sec = sec
                    best_terms = terms
        return best_score, best_sec, best_terms, ""

    @staticmethod
    def _untouched_entries(sections, edited):
        """Ignore only entries the batch actually targets, using Hermes's exact-first order."""
        untouched = {s.start_line: s for s in sections}
        for action, old_text in edited:
            exact = [s for s in sections if s.raw == old_text]
            selected = exact or [s for s in sections if old_text in s.raw]
            if len(selected) == 1:
                line = selected[0].start_line
                if line not in untouched:
                    continue
                current = untouched.pop(line)
                if action == "patch":
                    rest = current.raw.replace(old_text, " ", 1).strip()
                    if rest:
                        untouched[line] = replace(current, raw=rest, topic=_analyze(rest))
        return list(untouched.values())

    def _locate_excluded_spans(self, body: str, excluded_texts: tuple[str, ...]) -> tuple[list[tuple[int, int]], set[str]]:
        spans: list[tuple[int, int]] = []
        norms: set[str] = set()
        if not excluded_texts:
            return spans, norms
        body_lines = body.splitlines()
        body_norms = [_line_norm(ln) for ln in body_lines]
        for chunk in excluded_texts:
            if not chunk:
                continue
            idx = body.find(chunk)
            if idx != -1:
                s_line = body.count("\n", 0, idx) + 1
                e_line = s_line + chunk.count("\n")
                spans.append((s_line, e_line))
            c_norms = [_line_norm(ln) for ln in chunk.splitlines() if ln.strip()]
            norms.update(n for n in c_norms if n)
            if c_norms and idx == -1:
                win = len(c_norms)
                for i in range(0, max(0, len(body_norms) - win + 1)):
                    if [n for n in body_norms[i : i + win] if n] == c_norms:
                        spans.append((i + 1, i + win))
                        break
        return spans, norms

    def _bootstrap_ring(self, home: str, cwd: str | None, *, include_user_mem: bool = False, include_agent_mem: bool = True) -> list[str]:
        if not self.bootstrap:
            return []
        candidates: list[str] = []
        seen: set[str] = set()

        def _push(p: str) -> None:
            k = _path_key(p)
            if k not in seen:
                seen.add(k)
                candidates.append(p)

        if include_agent_mem:
            _push(os.path.join(home, "memories", "MEMORY.md"))
        if include_user_mem:
            _push(os.path.join(home, "memories", "USER.md"))
        for name in HOME_BOOTSTRAPS:
            _push(os.path.join(home, name))

        if cwd and self.safe(cwd):
            cur = Path(cwd)
            chain = [cur]
            for parent in list(cur.parents)[:4]:
                if os.path.lexists(cur / ".git"):
                    break
                chain.append(parent)
                cur = parent
            for directory in chain:
                for candidate in _workspace_paths(directory):
                    _push(candidate)
                rules_dir = directory / ".cursor" / "rules"
                if os.path.isdir(rules_dir):
                    for entry in self.children(str(rules_dir)):
                        if entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.casefold() == ".mdc":
                            _push(entry.path)
        return candidates

    def _memory_candidates(self, primary, home, cwd):
        # Defer all directory work until the store itself has been checked.
        yield primary
        if self.bootstrap:
            yield from self._bootstrap_ring(home, cwd, include_agent_mem=False)

    def _related_instruction(self, req: Request, home: str) -> Neighbor | None:
        """Check additions against other instruction files, including previously read ones."""
        if not self.bootstrap or not req.is_bootstrap:
            return None
        user_scope = _name_key(Path(req.path).name) in {"soul.md", "user.md", "identity.md"}
        for path in self._bootstrap_ring(home, req.cwd, include_user_mem=user_scope):
            if not self.alive() or self.headers >= MAX_HEADERS:
                break
            key = _path_key(path)
            if key == req.path_key or not os.path.lexists(path):
                continue
            try:
                body = self.header(path)
            except OSError:
                continue
            if not body.strip():
                continue
            is_mem = _name_key(Path(path).name) in {"memory.md", "user.md"}
            sections = _memory_sections(body) if is_mem else _doc_sections(body, Path(path).stem)
            _, sec, terms, reason = self._best_section_match(req.topics, sections, rule_text=req.new_content)
            if sec:
                return Neighbor(path, ("intra", key, sec.start_line), Path(path).name, sec.start_line,
                                sec.end_line, terms, entry_label=sec.label, conflict=reason)
        return None

    def _scan_same_file_overwrite(self, req: Request, old_body: str, home=None) -> Neighbor | None:
        if not req.new_content.strip():
            return None
        if not old_body.strip():
            return self._related_instruction(req, home) if home else None
        untouched_lines: set[int] = set()
        added_lines, removed_lines = _diff_lines(old_body, req.new_content, untouched=untouched_lines)
        if not added_lines or _is_in_place_revision(added_lines, removed_lines):
            return None
        if not untouched_lines:
            return None
        is_mem = _name_key(Path(req.path).name) in {"memory.md", "user.md"}
        sections = _memory_sections(old_body) if is_mem else _doc_sections(old_body, Path(req.path).stem)
        untouched_secs = [
            s for s in sections
            if any(ln in untouched_lines for ln in range(s.start_line, s.end_line + 1))
        ]
        additions = "\n".join(added_lines[:96])
        proposals = _proposal_topics(additions)
        score, sec, terms, reason = self._best_section_match(
            proposals, untouched_secs, rule_text=additions if req.is_bootstrap else ""
        )
        if score <= 0.0 or sec is None:
            if home and req.is_bootstrap:
                return self._related_instruction(replace(req, topics=proposals, new_content=additions), home)
            return None
        return Neighbor(
            req.path, ("intra", req.path_key, sec.start_line), Path(req.path).name,
            sec.start_line, sec.end_line, terms, same_file=True, entry_label=sec.label, conflict=reason,
        )

    def _scan_same_file_append(self, req: Request, body: str) -> Neighbor | None:
        if not body.strip():
            return None
        spans, norms = self._locate_excluded_spans(body, req.excluded)
        is_mem = _name_key(Path(req.path).name) in {"memory.md", "user.md"}
        sections = _memory_sections(body) if is_mem else _doc_sections(body, Path(req.path).stem)
        score, sec, terms, reason = self._best_section_match(
            req.topics, sections, excluded_spans=spans, excluded_norms=norms,
            rule_text=req.new_content if req.is_bootstrap else "",
        )
        if score <= 0.0 or sec is None:
            return None
        return Neighbor(
            req.path, ("intra", req.path_key, sec.start_line), Path(req.path).name,
            sec.start_line, sec.end_line, terms, same_file=True, entry_label=sec.label, conflict=reason,
        )

    def _subdirectories(self, path: str):
        for entry in self.children(path):
            try:
                if entry.is_dir(follow_symlinks=False):
                    yield entry
            except OSError:
                self.incomplete = True

    def _resolve_skill_roots(self, home: str) -> list[tuple[str, str]]:
        root = os.path.join(home, "skills")
        skills: list[tuple[str, str]] = []
        for directory in self._subdirectories(root):
            direct = os.path.join(directory.path, "SKILL.md")
            if os.path.lexists(direct):
                skills.append((directory.name, direct))
            else:
                for sub in self._subdirectories(directory.path):
                    cand = os.path.join(sub.path, "SKILL.md")
                    if os.path.lexists(cand):
                        skills.append((sub.name, cand))
        return skills

    @staticmethod
    def _priority(name, req):
        # Cheap ordering only. A filename is never evidence for a nudge.
        return len(_tokens(name) & req.topics[0].stems)

    def find(self, requests: list[Request], home: str) -> list[tuple[tuple, Neighbor]]:
        scored: list[tuple[float, tuple, Neighbor]] = []
        for req in requests:
            if not self.alive():
                break
            cwd = req.cwd
            try:
                if req.kind == "memory":
                    primary_name = "USER.md" if req.target_store == "user" else "MEMORY.md"
                    primary_path = os.path.join(home, "memories", primary_name)
                    remaining = dict(enumerate(req.topics))
                    for cand in self._memory_candidates(primary_path, home, cwd):
                        if not self.alive() or not os.path.lexists(cand):
                            continue
                        try:
                            body = self.header(cand)
                        except OSError:
                            continue
                        if not body.strip():
                            continue
                        is_store = _path_key(cand) == _path_key(primary_path)
                        secs = _memory_sections(body) if is_store else _doc_sections(body, Path(cand).stem)
                        if is_store and req.excluded:
                            secs = self._untouched_entries(secs, req.excluded)
                        for index, topic in tuple(remaining.items()):
                            text = req.proposal_texts[index] if index < len(req.proposal_texts) else ""
                            score, sec, terms, reason = self._best_section_match((topic,), secs, rule_text=text)
                            if not sec:
                                continue
                            del remaining[index]
                            ck = _path_key(cand)
                            scored.append((
                                score + (0.05 if is_store else 0.0),
                                req.signature,
                                Neighbor(
                                    cand, ("mem_entry", ck, sec.start_line), Path(cand).name,
                                    sec.start_line, sec.end_line, terms,
                                    same_file=is_store, entry_label=sec.label, conflict=reason,
                                ),
                            ))
                        if not remaining:
                            break  # Only check distant sources for still-unmatched additions.
                    continue

                if req.kind in {"skill", "ref", "append_skill"}:
                    skills = self._resolve_skill_roots(home)
                    base_name = Path(req.name).name
                    if req.kind == "skill":
                        if any(_name_key(n) == _name_key(base_name) and os.path.isfile(p) for n, p in skills):
                            continue
                        for s_name, s_path in sorted(skills, key=lambda pair: -self._priority(pair[0], req)):
                            if ("skill", _name_key(s_name)) in req.seen or ("file", _path_key(s_path)) in req.seen:
                                continue
                            try:
                                body = self.header(s_path)
                            except OSError:
                                continue
                            if not body.strip():
                                continue
                            secs = _doc_sections(body, s_name)
                            score, sec, terms, _ = self._best_section_match(req.topics, secs)
                            if score > 0.0 and sec is not None:
                                scored.append((
                                    score, req.signature,
                                    Neighbor(
                                        s_path, ("skill", _name_key(s_name)), s_name,
                                        sec.start_line, sec.end_line, terms, entry_label=sec.label,
                                    ),
                                ))
                                break
                        continue

                    matching_skills = [p for n, p in skills if _name_key(n) == _name_key(base_name)]
                    if req.kind == "append_skill":
                        for s_path in matching_skills:
                            target = os.path.normpath(os.path.join(str(Path(s_path).parent), req.relative)) if req.relative else s_path
                            if not os.path.isfile(target):
                                continue
                            try:
                                body = self.header(target)
                            except OSError:
                                continue
                            hit = (
                                self._scan_same_file_overwrite(
                                    Request(req.signature, req.kind, target, _path_key(target), req.topics, new_content=req.new_content),
                                    body,
                                )
                                if req.new_content
                                else self._scan_same_file_append(
                                    Request(req.signature, req.kind, target, _path_key(target), req.topics, excluded=req.excluded),
                                    body,
                                )
                            )
                            if hit is not None:
                                scored.append((1.0, req.signature, hit))
                        continue

                    # req.kind == "ref"
                    for s_path in matching_skills:
                        skill_root = str(Path(s_path).parent)
                        target = os.path.normpath(os.path.join(skill_root, req.relative))
                        if os.path.lexists(target):
                            try:
                                old_body = self.header(target)
                            except OSError:
                                old_body = ""
                            hit = self._scan_same_file_overwrite(
                                Request(req.signature, req.kind, target, _path_key(target), req.topics, new_content=req.new_content),
                                old_body,
                            )
                            if hit is not None:
                                scored.append((1.0, req.signature, hit))
                            continue
                        siblings = self.children(os.path.dirname(target))
                        for entry in sorted(siblings, key=lambda e: -self._priority(Path(e.name).stem, req)):
                            if not entry.is_file(follow_symlinks=False) or Path(entry.name).suffix.casefold() not in DOC_SUFFIXES:
                                continue
                            rel = str(Path(req.relative).parent / entry.name).replace("\\", "/")
                            if (("ref", _name_key(base_name), rel.casefold()) in req.seen
                                    or ("file", _path_key(entry.path)) in req.seen):
                                continue
                            try:
                                body = self.header(entry.path)
                            except OSError:
                                continue
                            if not body.strip():
                                continue
                            secs = _doc_sections(body, Path(entry.name).stem)
                            score, sec, terms, _ = self._best_section_match(req.topics, secs)
                            if score > 0.0 and sec is not None:
                                scored.append((
                                    score, req.signature,
                                    Neighbor(
                                        entry.path, ("ref", _name_key(base_name), rel.casefold()), entry.name,
                                        sec.start_line, sec.end_line, terms, entry_label=sec.label,
                                    ),
                                ))
                                break
                    continue

                # Document / Bootstrap paths ("new_doc" or "append_doc")
                if os.path.lexists(req.path):
                    before = self.headers
                    try:
                        body = self.header(req.path)
                    except OSError:
                        continue
                    if self.headers == before:
                        continue  # An unreadable or denied target is not an empty file.
                    if req.kind == "append_doc":
                        hit = self._scan_same_file_append(req, body) or self._related_instruction(req, home)
                    else:
                        hit = self._scan_same_file_overwrite(req, body, home)
                    if hit is not None:
                        scored.append((1.1, req.signature, hit))
                    continue
                if req.kind == "append_doc":
                    continue

                hit = self._related_instruction(req, home)
                if hit:
                    scored.append((1.0, req.signature, hit))
                    continue

                # Net-new file: scan sibling docs in the target directory
                seen_keys = {req.path_key}
                siblings = self.children(os.path.dirname(req.path))
                for entry in sorted(siblings, key=lambda e: -self._priority(Path(e.name).stem, req)):
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if not req.is_bootstrap and _is_bootstrap_path(entry.path):
                        continue
                    if Path(entry.name).suffix.casefold() not in DOC_SUFFIXES and not _is_bootstrap_path(entry.path):
                        continue
                    ek = _path_key(entry.path)
                    if ek in seen_keys or ("file", ek) in req.seen:
                        continue
                    if any(key[0] == "file" and key[1].casefold() == ek.casefold()
                           and self.alive() and _same_regular_file(key[1], entry.path)
                           for key in req.seen):
                        continue
                    seen_keys.add(ek)
                    try:
                        body = self.header(entry.path)
                    except OSError:
                        continue
                    if not body.strip():
                        continue
                    secs = _doc_sections(body, Path(entry.name).stem)
                    score, sec, terms, reason = self._best_section_match(
                        req.topics, secs, rule_text=req.new_content if req.is_bootstrap else ""
                    )
                    if score > 0.0 and sec is not None:
                        scored.append((
                            score, req.signature,
                            Neighbor(
                                entry.path, ("file", ek), entry.name,
                                sec.start_line, sec.end_line, terms, entry_label=sec.label, conflict=reason,
                            ),
                        ))
                        break

            except OSError:
                continue

        scored.sort(key=lambda item: -item[0])
        deduped: list[tuple[tuple, Neighbor]] = []
        seen_neighbors: set[tuple] = set()
        for _sc, sig, item in scored:
            nk = (_path_key(item.path), item.start_line if item.same_file else 0)
            if nk not in seen_neighbors:
                seen_neighbors.add(nk)
                deduped.append((sig, item))
            if len(deduped) >= 3:
                break
        return deduped


def _format_nudge(tool_name: str | None, matches: list[tuple[tuple, Neighbor]]) -> str:
    lines: list[str] = []
    has_intra = any(item.same_file or item.read_key[0] in {"intra", "mem_entry"} for _, item in matches)
    for _sig, item in matches:
        span = (
            f"line {item.start_line}" if item.start_line == item.end_line
            else f"lines {item.start_line}-{item.end_line}"
        )
        prefix = f"{item.entry_label}, {span}" if item.entry_label.startswith("entry #") else span
        tag = " [same file]" if item.same_file else ""
        if item.conflict:
            tag += f" [possible conflict: {item.conflict}]"
        path = item.label if item.same_file and tool_name == "memory" else _safe_display(item.path)
        lines.append(f"- {path} ({prefix}){tag}")

    body = "\n".join(lines)
    if any(item.conflict for _, item in matches):
        return (
            "Palimpsest found rules that may conflict.\n" + body
            + "\nCheck scope and exceptions. Update only a superseded rule. "
            "If precedence is unclear, ask before changing it. Retry for separate scopes."
        )
    if tool_name == "memory":
        return (
            "Palimpsest found a possible repeat. Check:\n"
            + body
            + "\nSkip repeats. For a changed memory, use memory patch with exact old_text and content. "
            "Keep exceptions and other batch edits. Retry only for distinct rules."
        )
    if has_intra or tool_name == "patch":
        return (
            "Palimpsest found a related section:\n"
            + body
            + "\nCheck those lines. Skip repeats or update in place, keeping exceptions. Retry for distinct rules."
        )
    return (
        "Palimpsest found related material:\n"
        + body
        + "\nCheck it first. Update if appropriate, otherwise retry this tool unchanged."
    )


class Engine:
    """Testable hook implementation; all state and counters live in bounded RAM."""

    def __init__(self, profile_home, *, posture="nudge", workspace=None, active_home=None,
                 local_allowed=None, automatic=False, read_blocked=None, fork_origin=None,
                 session_cwd=None, bootstrap=True, semantic_review="off", context=None):
        clean_home = _clean_path(str(profile_home)) if profile_home else None
        self.home = clean_home
        self.home_key = _path_key(clean_home) if clean_home else None
        self.posture = posture if posture in {"observe", "nudge", "off"} else "observe"
        self.workspace = _clean_path(workspace) if workspace else None
        self.workspace_requested = workspace not in (None, "")
        self.active_home = active_home
        self.local_allowed = local_allowed
        self.automatic = automatic is True and self.posture == "nudge"
        self.read_blocked = read_blocked
        self.fork_origin = fork_origin
        self.session_cwd = session_cwd
        self.bootstrap = bootstrap is True
        self.context = context
        self.semantic_review = semantic_review if semantic_review in ("manual", "weekly", "daily") else "off"
        self.idle_registered = False
        self.states: dict[tuple[str, str], State] = {}
        self.turns: dict[tuple, State] = {}
        self.session_cwds: dict[str, str] = {}
        self.recent: deque = deque(maxlen=MAX_RECENT)
        self.lock = threading.Lock()
        self.worker_slot = threading.BoundedSemaphore(1)
        self.closed = False
        self.stats = {
            key: 0 for key in (
                "nudges", "observed", "intra_file", "bootstrap", "memory",
                "skill", "doc", "timeouts", "errors", "busy", "saturated",
            )
        }

    def _count(self, key: str) -> None:
        self.stats[key] = min(self.stats[key] + 1, (1 << 63) - 1)

    def _key(self, payload: dict) -> tuple[str, str] | None:
        if self.closed or not self.home_key:
            return None
        if self.local_allowed and not self.local_allowed():
            return None
        if self.active_home:
            active_clean = _clean_path(str(self.active_home()))
            if not active_clean or _path_key(active_clean) != self.home_key:
                return None
        explicit = payload.get("profile_home") or payload.get("hermes_home")
        if explicit is not None:
            exp_clean = _clean_path(str(explicit))
            if not exp_clean or _path_key(exp_clean) != self.home_key:
                return None
        identity = payload.get("session_id") or payload.get("task_id")
        if not isinstance(identity, str) or not identity or len(identity) > 256:
            return None
        return (self.home_key, identity)

    def state_for(self, session_id: str) -> State | None:
        if not self.home_key:
            return None
        return self.states.get((self.home_key, session_id))

    def _turn(self, key, payload):
        turn_id = payload.get("turn_id")
        if turn_id:
            return self.turns.get((key, turn_id))
        return self.states.get(key)

    def _current_cwd(self, supplied=None):
        """Only a missing folder permits fallback. Never reuse a refused or invalid one."""
        if not supplied and self.session_cwd:
            try:
                supplied = self.session_cwd()
            except Exception:
                self._count("errors")
                return None, False
        return _clean_path(supplied), not supplied

    def finalize(self, **payload):
        key = self._key(payload)
        if key:
            with self.lock:
                self.states.pop(key, None)
                self.session_cwds.pop(key[1], None)
                for turn in list(self.turns):
                    if turn[0] == key:
                        del self.turns[turn]

    def before_llm(self, **payload):
        try:
            if self.posture == "off":
                return None
            key = self._key(payload)
            if key is None:
                return None
            fork = self.fork_origin() if self.fork_origin else ""
            turn_id = payload.get("turn_id") or ""
            # Hermes supplies the current folder through the context on resumed
            # sessions. The prompt and configured workspace can both be stale.
            cwd, fallback = self._current_cwd(payload.get("cwd") or payload.get("working_directory"))
            if not self.lock.acquire(timeout=0.005):
                return None
            try:
                identity = key[1]
                if key not in self.states:
                    if len(self.states) >= MAX_SESSIONS:
                        self.states.pop(next(iter(self.states)))
                    seeded_cwd = self.session_cwds.get(identity) or self.workspace
                    self.states[key] = State(cwd=seeded_cwd)
                previous = self.states[key]
                if turn_id and (key, turn_id) in self.turns:
                    return None
                # A review fork can share a session with an active user turn.
                # Its generated review instructions are not user overrides.
                if fork:
                    state = State(cwd=previous.cwd)
                else:
                    # A full read history must not disable checks on every later turn.
                    reads = set(previous.reads) if len(previous.reads) < MAX_READS else set()
                    state = replace(previous, nudged=set(), pending_reads=set(), saturated=False,
                                    mentions=set(previous.mentions), reads=reads)
                state.turn_seq = previous.turn_seq + 1
                state.turn_id = turn_id
                if turn_id:
                    if len(self.turns) >= MAX_SESSIONS * 2:
                        self.turns.pop(next(iter(self.turns)))
                    self.turns[key, turn_id] = state
                if not fork or not turn_id:
                    self.states[key] = state
                if not fallback:
                    state.cwd = cwd
                elif self.session_cwd:
                    state.cwd = self.session_cwds.get(identity) or self.workspace
                if fallback and state.cwd is None:
                    sys_cwd = _extract_system_cwd(payload.get("conversation_history"))
                    if sys_cwd:
                        state.cwd = sys_cwd

                user = "" if fork else _text(payload.get("user_message", ""))
                state.user_message = user or ""
                if user is None:
                    state.doc_bypass = True
                    state.entry_bypass = True
                    state.intent = ""
                elif user.strip():
                    state.intent = user.casefold()
                    is_cont = bool(CONTINUATION_RE.match(user))
                    new_doc = bool(NEW_DOC_INTENT.search(user))
                    sep_entry = bool(SEPARATE_ENTRY_INTENT.search(user))
                    user_topic = _analyze(user)

                    if sep_entry:
                        state.entry_bypass = True
                        state.doc_bypass = True
                        if user_topic.stems:
                            state.bypass_topic = user_topic
                    elif new_doc:
                        state.doc_bypass = True
                        if user_topic.stems:
                            state.bypass_topic = user_topic
                    elif not is_cont:
                        same_topic = (
                            bool(state.bypass_topic.stems)
                            and bool(user_topic.stems)
                            and (
                                _match_score(user_topic, state.bypass_topic)[0] > 0.0
                                or len(user_topic.stems & state.bypass_topic.stems) >= 2
                            )
                        )
                        if not same_topic:
                            state.doc_bypass = False
                            state.entry_bypass = False
                            state.bypass_topic = Topic()

                    mentioned = _mentioned(user)
                    if mentioned is None or len(state.mentions | mentioned) > MAX_MENTIONS:
                        state.doc_bypass = True
                    else:
                        state.mentions.update(mentioned)
            finally:
                self.lock.release()
        except Exception:
            self._count("errors")
        return None

    def _requests(self, tool: str, args: dict, state: State) -> list[Request]:
        def check_document(path):
            return _in_doc_scope(path, self.home_key) and (self.bootstrap or not _Probe.instruction_file(path))

        if tool == "write_file":
            content = args.get("content", "")
            if not isinstance(content, str):
                return []
            path = _clean_path(args.get("path"), state.cwd)
            if not check_document(path):
                return []
            pk = _path_key(path)
            boot = _is_bootstrap_path(path)
            topics = _proposal_topics(content, title=Path(path).stem)
            if not topics:
                return []
            return [Request(
                ("file", pk, hash(content[:MAX_CONTENT])), "new_doc", path, pk, topics,
                is_bootstrap=boot, new_content=content[:MAX_CONTENT], cwd=state.cwd,
            )]

        if tool == "patch":
            v4a = args.get("patch")
            has_v4a = isinstance(v4a, str) and bool(v4a.strip())
            has_rep = bool(args.get("path")) or bool(args.get("old_string"))
            use_v4a = has_v4a and (not has_rep or args.get("mode") == "patch")
            out: list[Request] = []
            if use_v4a:
                for kind, raw_path, added, removed, ctx in _parse_v4a_ops(v4a):
                    path = _clean_path(raw_path, state.cwd)
                    if not added or not check_document(path):
                        continue
                    pk = _path_key(path)
                    boot = _is_bootstrap_path(path)
                    if kind == "Add":
                        body = "\n".join(added)
                        topics = _proposal_topics(body, title=Path(path).stem)
                        if topics:
                            out.append(Request(("file", pk, hash(body)), "new_doc", path, pk, topics, is_bootstrap=boot, new_content=body, cwd=state.cwd))
                    else:
                        f_add, f_rem = _diff_lines("\n".join(removed), "\n".join(added))
                        if not f_add or _is_in_place_revision(f_add, f_rem):
                            continue
                        additions = "\n".join(f_add)
                        topics = _proposal_topics(additions)
                        if topics:
                            out.append(Request(
                                ("append", pk, hash(additions)), "append_doc", path, pk, topics,
                                is_bootstrap=boot, excluded=tuple(f_rem), new_content=additions, cwd=state.cwd,
                            ))
                return out

            path = _clean_path(args.get("path"), state.cwd)
            old_s = args.get("old_string")
            new_s = args.get("new_string")
            if not check_document(path) or not isinstance(old_s, str) or not isinstance(new_s, str):
                return []
            added, removed = _diff_lines(old_s, new_s)
            if not added or _is_in_place_revision(added, removed):
                return []
            additions = "\n".join(added)
            topics = _proposal_topics(additions)
            if not topics:
                return []
            pk = _path_key(path)
            return [Request(
                ("append", pk, hash(additions)), "append_doc", path, pk, topics,
                is_bootstrap=_is_bootstrap_path(path), excluded=tuple(removed), new_content=additions, cwd=state.cwd,
            )]

        if tool == "memory":
            target = args.get("target")
            ops = args.get("operations")
            if ops is None and isinstance(args.get("action"), str):
                if target is None:
                    target = "memory"
                ops = [{
                    "action": args["action"],
                    "content": args.get("content") if args.get("content") else args.get("new_text", ""),
                    "old_text": args.get("old_text", ""),
                }]
            if target not in {"memory", "user"} or not isinstance(ops, list) or not (1 <= len(ops) <= 128):
                return []
            texts: list[str] = []
            edited: list[tuple[str, str]] = []
            for op in ops:
                if not isinstance(op, dict):
                    return []
                action = op.get("action")
                if action in {"patch", "remove"}:
                    old = op.get("old_text")
                    if isinstance(old, str) and old.strip():
                        new = op.get("content") or op.get("new_text")
                        if action == "patch" and isinstance(new, str) and old in new:
                            extra = new.replace(old, "", 1).strip()
                            if extra:
                                texts.append(extra[:2048])
                        else:
                            edited.append((action, old))
                    continue
                if action != "add":
                    continue
                val = op.get("content") if op.get("content") else op.get("new_text", "")
                if not isinstance(val, str):
                    return []
                if val.strip():
                    texts.append(val[:2048])
            if not texts:
                return []
            proposals = [(topic, txt) for txt in texts if (topic := _analyze(txt)).stems]
            if not proposals:
                return []
            topics, raw_texts = zip(*proposals)
            return [Request(
                ("memory", target, hash(tuple(texts))), "memory", self.home, self.home_key,
                topics, is_bootstrap=True, target_store=target, cwd=state.cwd, excluded=tuple(edited),
                proposal_texts=raw_texts,
            )]

        if tool != "skill_manage":
            return []

        ops = args.get("operations")
        default_name = args.get("name", "") if isinstance(args.get("name"), str) else ""
        if ops is None and isinstance(args.get("action"), str):
            ops = [{
                "action": args["action"],
                "name": default_name,
                "content": args.get("content", ""),
                "file_path": args.get("file_path", ""),
                "file_content": args.get("file_content", ""),
                "old_string": args.get("old_string"),
                "new_string": args.get("new_string"),
            }]
        if not isinstance(ops, list) or not (1 <= len(ops) <= 16):
            return []
        allowed_actions = {"create", "write_file", "patch", "edit"}
        if any(not isinstance(op, dict) or op.get("action") not in allowed_actions for op in ops):
            return []
        result: list[Request] = []
        for op in ops:
            act = op["action"]
            raw_name = op.get("name") or default_name
            if not isinstance(raw_name, str):
                return []
            norm_name = raw_name.strip().replace("\\", "/")
            if act == "create":
                if not SKILL_NAME_RE.fullmatch(norm_name):
                    return []
                root = os.path.join(self.home, "skills", norm_name)
                content = op.get("content", "")
                if not isinstance(content, str):
                    return []
                topics = _proposal_topics(content, title=norm_name)
                if topics:
                    result.append(Request(("skill", _name_key(norm_name)), "skill", root, _path_key(root), topics, norm_name))
            elif act == "write_file":
                if not SKILL_REF_NAME_RE.fullmatch(norm_name):
                    return []
                base_skill = Path(norm_name).name
                relative = op.get("file_path", "")
                if not isinstance(relative, str):
                    continue
                rel_norm = relative.replace("\\", "/")
                if not rel_norm.startswith(("references/", "templates/")):
                    continue
                root = _clean_path(os.path.join(self.home, "skills", base_skill))
                target = _clean_path(os.path.join(root, rel_norm)) if root else None
                if not root or not target or os.path.commonpath([_path_key(root), _path_key(target)]) != _path_key(root):
                    continue
                if Path(target).suffix.casefold() not in DOC_SUFFIXES:
                    continue
                if not self.bootstrap and _Probe.instruction_file(target):
                    continue
                fc = op.get("file_content", "")
                if not isinstance(fc, str):
                    continue
                topics = _proposal_topics(fc, title=Path(target).stem)
                if topics:
                    result.append(Request(
                        ("ref", _name_key(base_skill), rel_norm.casefold()), "ref",
                        target, _path_key(target), topics, base_skill, rel_norm, new_content=fc[:MAX_CONTENT],
                    ))
            elif act in {"patch", "edit"}:
                if not SKILL_REF_NAME_RE.fullmatch(norm_name):
                    return []
                base_skill = Path(norm_name).name
                relative = op.get("file_path") or ""
                if relative and not isinstance(relative, str):
                    continue
                rel_norm = relative.replace("\\", "/")
                if rel_norm and (
                    not rel_norm.startswith(("references/", "templates/"))
                    or Path(rel_norm).suffix.casefold() not in DOC_SUFFIXES
                ):
                    continue
                root = _clean_path(os.path.join(self.home, "skills", base_skill))
                target = _clean_path(os.path.join(root, rel_norm or "SKILL.md")) if root else None
                if not root or not target or os.path.commonpath([_path_key(root), _path_key(target)]) != _path_key(root):
                    continue
                if not self.bootstrap and _Probe.instruction_file(target):
                    continue
                old_s = op.get("old_string")
                new_s = op.get("new_string")
                full_c = op.get("content")
                if isinstance(full_c, str) and full_c.strip() and old_s is None and new_s is None:
                    topics = _proposal_topics(full_c, title=base_skill)
                    if topics:
                        result.append(Request(
                            ("append_skill", _name_key(base_skill), rel_norm.casefold(), topics[0].stems),
                            "append_skill", target, _path_key(target), topics, base_skill, rel_norm,
                            new_content=full_c[:MAX_CONTENT],
                        ))
                elif isinstance(old_s, str) and isinstance(new_s, str):
                    added, removed = _diff_lines(old_s, new_s)
                    if not added or _is_in_place_revision(added, removed):
                        continue
                    topics = _proposal_topics("\n".join(added))
                    if topics:
                        result.append(Request(
                            ("append_skill", _name_key(base_skill), rel_norm.casefold(), topics[0].stems),
                            "append_skill", target, _path_key(target), topics, base_skill, rel_norm,
                            excluded=tuple(removed),
                        ))
        return result

    def _run_probe(self, operation, deadline):
        if not self.worker_slot.acquire(blocking=False):
            self._count("busy")
            return None
        finished = threading.Event()
        result = None

        def run() -> None:
            nonlocal result
            try:
                result = operation(_Probe(deadline, read_blocked=self.read_blocked, bootstrap=self.bootstrap))
            except Exception:
                self._count("errors")
            finally:
                self.worker_slot.release()
                finished.set()

        try:
            threading.Thread(target=copy_context().run, args=(run,), name="neighbor-probe", daemon=True).start()
        except Exception:
            self.worker_slot.release()
            raise
        wait = min(WAIT_SECONDS, max(0.0, deadline - time.perf_counter() - 0.003))
        if not finished.wait(wait):
            self._count("timeouts")
            return None
        return result

    def _automatic_enabled(self):
        """An opt-out takes effect even before the host reloads the plugin."""
        return self.automatic and (self.context is None or (
            self.context.get_config("automatic", False) is True
            and self.context.get_config("posture", "nudge") == "nudge"
        ))

    def prepare_memory(self, tool_name=None, args=None, **payload):
        """Return an ordinary patch before Hermes checks permissions on the effective call."""
        if not self.automatic or tool_name != "memory" or not isinstance(args, dict):
            return None
        target = args.get("target")
        if target not in ("memory", "user"):
            return None
        key = self._key(payload)
        if not key or not self.lock.acquire(blocking=False):
            return None
        try:
            state = self._turn(key, payload)
            if not state or state.bypass or not state.user_message or state.saturated:
                return None
            message = state.user_message
        finally:
            self.lock.release()
        from .automatic import plan_memory, requested_setting

        if not requested_setting(args, message):
            return None
        name = "MEMORY.md" if target == "memory" else "USER.md"
        path = os.path.join(self.home, "memories", name)
        deadline = time.perf_counter() + HOOK_SECONDS

        def plan(probe):
            # A detached review may share the foreground session without
            # receiving its own pre_llm_call. It has no direct user request.
            if self.fork_origin and self.fork_origin():
                return None
            if not os.path.lexists(path):
                return None
            effective = plan_memory(args, probe.header(path, complete=True), message)
            return effective if effective and self._automatic_enabled() else None

        effective = self._run_probe(plan, deadline)
        if not effective or time.perf_counter() >= deadline or self._key(payload) != key:
            return None
        if self._turn(key, payload) is not state:
            return None
        return {"args": effective, "source": "neighbor", "reason": "Update an explicitly changed memory setting"}

    def _is_read_credited(self, item: Neighbor, state: State) -> bool:
        if item.same_file or item.read_key[0] in {"intra", "mem_entry"}:
            return False  # Appending a duplicate rule inside an existing file/store is never excused by prior reads.
        active_reads = state.reads | state.pending_reads
        return item.read_key in active_reads or ("file", _path_key(item.path)) in active_reads

    def before_tool(self, tool_name=None, args=None, **payload):
        start = time.perf_counter()
        deadline = start + HOOK_SECONDS
        try:
            if tool_name in {"read_file", "skill_view"}:
                return self._credit_read(tool_name, args, pending=True, **payload)
            if self.posture == "off" or tool_name not in {"write_file", "patch", "memory", "skill_manage"} or not isinstance(args, dict):
                return None
            key = self._key(payload)
            if key is None or not self.lock.acquire(blocking=False):
                return None
            try:
                state = self._turn(key, payload)
                if state is None or state.saturated:
                    return None
            finally:
                self.lock.release()

            def search(probe):
                # Parsing a large patch or a batch of proposals belongs inside
                # the same single-flight wait budget as reading candidate files.
                requests = self._requests(tool_name, args, state)
                if not requests or not probe.alive() or not self.lock.acquire(blocking=False):
                    return None
                try:
                    if self.closed or self._turn(key, payload) is not state or state.saturated:
                        return None
                    active = [r for r in requests if not _req_overridden(r, state)
                              and not (_pre_probe_ceilings(r, state.turn_seq) & state.nudged)]
                    if not active:
                        return None
                    if state.reads or state.pending_reads:
                        seen = frozenset(state.reads | state.pending_reads)
                        active = [replace(r, seen=seen) for r in active]
                finally:
                    self.lock.release()
                return active, probe.find(active, self.home)

            result = self._run_probe(search, deadline)
            if not result:
                return None
            active_reqs, matches = result
            if not matches or time.perf_counter() >= deadline or not self.lock.acquire(blocking=False):
                return None
            try:
                if self.closed or self._turn(key, payload) is not state or state.saturated or _overridden(active_reqs, state):
                    return None
                filtered: list[tuple[tuple, Neighbor]] = []
                post_sigs: set[tuple] = set()
                req_by_sig = {req.signature: req for req in active_reqs}
                for sig, item in matches:
                    if self._is_read_credited(item, state):
                        continue
                    match_ceil = ("match", item.read_key)
                    if item.read_key[0] in {"file", "ref", "skill"} and match_ceil in state.nudged:
                        continue
                    req = req_by_sig.get(sig)
                    req_ceils = _pre_probe_ceilings(req, state.turn_seq) if req else {sig}
                    if req_ceils & state.nudged:
                        continue
                    filtered.append((sig, item))
                    post_sigs.update(req_ceils)
                    post_sigs.add(match_ceil)

                if not filtered:
                    return None

                for sig, item in filtered:
                    req = req_by_sig.get(sig)
                    self.recent.append((
                        req.kind if req else tool_name,
                        Path(req.path).name if req else "",
                        Path(item.path).name,
                        (item.start_line, item.end_line),
                        item.terms,
                    ))

                if self.posture == "observe":
                    self._count("observed")
                    return None
                if len(state.nudged | post_sigs) > MAX_TARGETS:
                    state.saturated = True
                    self._count("saturated")
                    return None
                state.nudged.update(post_sigs)
                self._count("nudges")
                kinds = {req_by_sig[sig].kind for sig, _ in filtered if sig in req_by_sig}
                if any(item.same_file for _, item in filtered):
                    self._count("intra_file")
                if any(_is_bootstrap_path(item.path) for _, item in filtered):
                    self._count("bootstrap")
                if "memory" in kinds:
                    self._count("memory")
                if kinds & {"skill", "ref", "append_skill"}:
                    self._count("skill")
                if kinds & {"new_doc", "append_doc"}:
                    self._count("doc")
                return {"action": "block", "message": _format_nudge(tool_name, filtered)}
            finally:
                self.lock.release()
        except Exception:
            self._count("errors")
        return None

    def after_tool(self, tool_name=None, args=None, status=None, **payload):
        if tool_name in {"read_file", "skill_view"}:
            return self._credit_read(tool_name, args, pending=False, ok=(status == "ok"), **payload)
        return None

    def _credit_read(self, tool_name, args, *, pending: bool = False, ok: bool = False, **payload):
        try:
            if self.posture == "off" or not isinstance(args, dict):
                return None
            key = self._key(payload)
            if key is None or not self.lock.acquire(blocking=False):
                return None
            try:
                state = self._turn(key, payload)
                if state is None or state.saturated:
                    return None
                read = None
                if tool_name == "read_file":
                    clean = _clean_path(args.get("path"), state.cwd)
                    read = ("file", _path_key(clean)) if clean else None
                elif tool_name == "skill_view" and isinstance(args.get("name"), str):
                    base = _name_key(Path(args["name"][:64].replace("\\", "/")).name)
                    relative = args.get("file_path")
                    if relative is not None:
                        if not isinstance(relative, str) or len(relative) > MAX_PATH:
                            return None
                        read = ("ref", base, relative.replace("\\", "/").casefold())
                    else:
                        read = ("skill", base)
                if read is None:
                    return None
                if pending:
                    if len(state.pending_reads) < MAX_READS:
                        state.pending_reads.add(read)
                else:
                    state.pending_reads.discard(read)
                    if ok:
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

    def prompt(self, session_info=None, **_payload) -> str:
        try:
            if self.closed or self.posture == "off":
                return ""
            if self.active_home:
                active_clean = _clean_path(str(self.active_home()))
                if not active_clean or _path_key(active_clean) != self.home_key:
                    return ""
            if self.local_allowed and not self.local_allowed():
                return ""
            if isinstance(session_info, Mapping):
                sid = session_info.get("session_id") or session_info.get("conversation_id")
                raw_cwd = session_info.get("cwd")
                clean_cwd = _clean_path(raw_cwd) if isinstance(raw_cwd, str) and raw_cwd else None
                if isinstance(sid, str) and sid and len(sid) <= 256 and clean_cwd:
                    if self.lock.acquire(blocking=False):
                        try:
                            if len(self.session_cwds) >= MAX_SESSIONS and sid not in self.session_cwds:
                                self.session_cwds.pop(next(iter(self.session_cwds)))
                            self.session_cwds[sid] = clean_cwd
                            st = self.states.get((self.home_key, sid)) if self.home_key else None
                            if st is not None and st.cwd is None:
                                st.cwd = clean_cwd
                        finally:
                            self.lock.release()
            return CUE if self.posture == "nudge" else ""
        except Exception:
            return ""

    def close(self) -> None:
        self.closed = True

    def _deep(self, cwd, *, scheduled=False, project_requested=False):
        import sys
        from .semantic import run_review

        return run_review(self, sys.modules[__name__], cwd, scheduled=scheduled, project_requested=project_requested)

    def idle_review(self, run):
        # A scheduled run has no chat or trusted session working directory.
        return self._deep(self.workspace, scheduled=True, project_requested=self.workspace_requested)

    def command(self, raw_args="", *, platform="", session_id="", **_kwargs):
        if (platform not in {"cli", "local", "tui", "desktop"} or self.closed
                or (self.local_allowed and not self.local_allowed())):
            return "Use /neighbor in a local Hermes chat."
        if self.active_home and _norm(str(self.active_home())) != self.home_key:
            return "Open this command in the active profile."
        action = raw_args.strip().casefold()
        if action == "results":
            from .semantic import last_report
            return last_report(self.context)
        if action in {"review", "deep"}:
            import sys
            from .review import review_existing

            # Trust the current host scope over prompt history or a previous chat.
            cwd, fallback = self._current_cwd()
            # An invalid host path and an intentionally empty scope both normalize to None.
            project_requested = not fallback or self.workspace_requested
            if fallback:
                cwd = self.session_cwds.get(session_id) or self.workspace
            if action == "deep":
                return self._deep(cwd, project_requested=project_requested)
            return review_existing(self.home, cwd, api=sys.modules[__name__],
                                   read_blocked=self.read_blocked, bootstrap=self.bootstrap,
                                   project_requested=project_requested)
        if not action or action == "status":
            mode = "automatic memory updates" if self._automatic_enabled() else self.posture
            semantic = self.semantic_review
            if semantic in {"weekly", "daily"} and not self.idle_registered:
                semantic += " (schedule inactive)"
            if self.context and self.context.get_config("semantic_review", "off") != self.semantic_review:
                semantic = "inactive (settings changed, restart Hermes)"
            return (
                f"Palimpsest · {mode}\n"
                f"Startup instructions {'on' if self.bootstrap else 'off'}. Review by meaning {semantic}.\n"
                f"Since loading: {self.stats['nudges']} reminders, {self.stats['observed']} silent matches. "
                f"Skipped {self.stats['timeouts']} slow checks and {self.stats['busy']} busy checks.\n"
                "/neighbor review for local checks, /neighbor deep for meaning, /neighbor results for the last report."
            )
        return "Use /neighbor for status, or add review, deep or results."


def register(ctx):
    from hermes_constants import get_hermes_home
    from agent.file_safety import get_read_block_error

    home = str(get_hermes_home())
    engine = Engine(
        home,
        posture=ctx.get_config("posture", "nudge"),
        workspace=ctx.get_config("workspace", ""),
        active_home=get_hermes_home,
        automatic=ctx.get_config("automatic", False),
        read_blocked=get_read_block_error,
        fork_origin=getattr(ctx, "fork_origin", None),
        session_cwd=getattr(ctx, "session_cwd", None),
        bootstrap=ctx.get_config("bootstrap", True),
        semantic_review=ctx.get_config("semantic_review", "off"),
        context=ctx,
    )
    # Hermes lazily imports its path guards. Pay that one-time cost at load,
    # outside the first write's short deadline. Never cache an access decision.
    if engine.posture != "off":
        get_read_block_error(os.path.join(home, "memories", "MEMORY.md"))
    ctx.register_middleware("tool_request", engine.prepare_memory)
    ctx.register_hook("pre_llm_call", engine.before_llm)
    ctx.register_hook("pre_tool_call", engine.before_tool)
    ctx.register_hook("post_tool_call", engine.after_tool)
    ctx.register_hook("on_session_finalize", engine.finalize)
    ctx.register_command("neighbor", handler=engine.command,
                         description="Check rules for repeats and conflicts. Use review, deep or results.")
    if callable(getattr(ctx, "register_skill", None)):
        ctx.register_skill("rule-review", Path(__file__).parent / "skills" / "rule-review" / "SKILL.md",
                           description="Compare rules for paraphrases, changes and conflicts.")
    if (engine.semantic_review in {"weekly", "daily"} and engine.posture != "off"
            and callable(getattr(ctx, "register_idle_task", None))
            and callable(getattr(ctx, "redact_text", None))
            and callable(getattr(getattr(ctx, "llm", None), "complete_structured", None))
            and hasattr(ctx, "state")):
        ctx.register_idle_task("rule-review", engine.idle_review,
                               interval_hours=168 if engine.semantic_review == "weekly" else 24,
                               min_idle_hours=2, first_run="defer")
        engine.idle_registered = True
    ctx.register_system_prompt_section("neighbor", engine.prompt)
    ctx.on_unload(engine.close)
    return engine
