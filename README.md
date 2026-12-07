# Palimpsest for Hermes

![Palimpsest for Hermes: Overwrite in place, never pile on. Stacked obsidian memory plates route drifted duplicate traces upward into one locked cyan canonical line.](docs/media/readme-hero.png)

**Overwrite in place. Never an append-only graveyard.**

Agents rarely lose a rule because they cannot search; they break evolving systems by **remembering each revision as if it were brand new**—appending reworded rules to the bottom of `MEMORY.md`, `AGENTS.md`, `SOUL.md`, `SKILL.md`, or a runbook while the superseded version stays buried and active, or spawning `runbook-v2.md` beside an unread neighbor.

**Palimpsest** (formerly *Neighbor*) intercepts additive writes inside the Hermes tool loop and points the agent at the exact existing entry or line range to supersede in place. When nothing overlaps—or when the edit already replaces the old rule—it stays completely silent.

## What Palimpsest covers

Palimpsest hooks `pre_llm_call`, `pre_tool_call`, and `post_tool_call` across all persistent knowledge write surfaces in Hermes:

- **Intra-file & whole-file additive appends (`patch` & `write_file`):** Inspects both `patch` shapes (`old_string`/`new_string` find-and-replace and V4A `*** Begin Patch` diffs) plus `write_file` rewrites on existing Markdown, text, and instruction files. Pure appends are checked against untouched sections across the full file (up to 64 KB) even if the file was read earlier in the session.
- **Zero friction on real in-place updates:** If a `patch`, `write_file`, `memory` batch (`patch`/`remove`), or `skill_manage` edit already modifies or replaces an overlapping span, Palimpsest recognizes it as an in-place revision and passes immediately.
- **Bootstrap & memory ring (`memory`, `SOUL.md`, `AGENTS.md`, `CLAUDE.md`, `HERMES.md`, `.cursorrules`, `.cursor/rules/*.mdc`):** Checks both batch `operations` and legacy single-op `memory` calls (`content` and `new_text`) against all `§`-delimited entries in the target store and active profile/workspace bootstrap files, without falsely colliding ordinary `docs/` files against root project instructions.
- **Skills & references (`skill_manage`):** Checks new skill creation, new `references/` or `templates/` documents, and additive `patch`/`edit` appends onto existing `SKILL.md` files (both batch and flat call shapes).
- **Net-new sibling notes (`write_file` & V4A `Add File`):** Checks net-new documentation and runbook files against unread sibling documents in the same directory.

## Catching reworded rules across phrasing drift

Simple surface-word overlap catches `foo-v2.md` copy-pastes while missing paraphrased rules where the action or wording changed on the same subject. Palimpsest combines deterministic local signals in pure Python stdlib (zero extra LLM calls, embeddings, or dependencies):

1. **Section & heading inheritance:** Splits files up to 64 KB into Markdown heading sections, sub-bullets, and `§` memory entries with 1-based line numbers—inheriting parent heading anchors onto child bullets (so `- Restart after config edits` under `## Sheer Daemon` still carries `Sheer`).
2. **Morphology, abbreviations, and synonym bridges:** Normalizes inflections (`configure`/`configuring`/`configurations`/`cfg`/`settings`), duration/size units (`10 seconds` ↔ `30s`), and domain synonym clusters (`restart`/`reload`/`bounce`, `npm`/`pnpm`/`yarn`, `tls`/`ssl`/`cert`, `concise`/`brief`, `rollback`/`revert`/`downgrade`) with strict non-double-counting so single shared ecosystem words (`Docker signing` vs `Docker cache`) never trigger false positives.
3. **Anchor weighting & targeted pointers:** Weights code identifiers, backticked symbols, filenames, and proper nouns higher, returning exact line ranges (`lines 14-18`, `entry #2`) and matched terms from the agent's own proposal—never echoing raw text from untrusted files on disk.
4. **Scoped user overrides:** Explicit requests for a named new file/skill, or for a separate/standalone/snapshot/backup artifact (or `"keep both"` / `"do not overwrite"`), pass without scanning, stay sticky across `"continue"` follow-ups, and reset automatically when a later turn moves to an unrelated task—while normal `"remember this"` or `"add a note"` prompts still consolidate properly.

## Install and configure

```sh
hermes plugins install https://github.com/cygnostik/hermes-neighbor --ref <40-character-commit> --enable
```

Start a fresh session after enabling if system-prompt sections are cached. Configure Palimpsest in Hermes Desktop's plugin settings or `config.yaml`:

| Setting | Behavior |
| --- | --- |
| `posture` | `nudge` (default): pause a qualifying additive call once with exact target paths and line ranges. `observe`: never block; record bounded match counters and recent match metadata in RAM. `off`: disable hook work and prompt cue. |
| `workspace` | Optional absolute workspace path for relative file paths when a gateway adapter supplies neither session `cwd` metadata nor a system-prompt working directory header. Unknown relative gateway paths pass silently. |

To disable in the active profile: `hermes plugins disable palimpsest`. Requires Hermes `>=0.23.2`.

## Verification and performance

- **Cross-platform test & stress suite:** 95 stdlib unit, paraphrase-variation, bootstrap-ring, V4A-diff, and Hermes host-contract tests passing on Windows and POSIX (`PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -v` in ~0.66s), 2,800 concurrent multi-threaded hook calls with zero errors, and full `hermes plugins validate` verification (`security scan: safe`, `plugins.isolation: host`).
- **Low-latency bounded probe:** ~`1.26 ms` median / ~`2.10 ms` p95 local callback latency across 24-file scans, backed by a single-flight `50 ms` worker wait (tolerant of cold disks) inside an `85 ms` outer callback ceiling.
- **Compact prompt footprint:** 2-line, 99-byte (~18-token) system-prompt cue with zero extra inference calls, network requests, or disk sidecars.

## Scope, safety, and limitations

Palimpsest is an in-loop consolidation reminder, **not** a human approval gate, an automatic merge engine, or a security boundary.

- **One nudge, never a loop:** Each target/turn ceiling pauses at most once inside the agent loop; an intentional unchanged retry proceeds without blocking again, while distinct topics on later turns remain protected.
- **Read-only & fail-open:** Opens local regular files read-only (`O_RDONLY | O_NOFOLLOW`), rejects symlinks and NTFS reparse points across ancestors, bounds session/target/read records in RAM without LRU eviction, and fails open on errors, overload, ambiguity, or filesystem stalls.
- **Heuristic matching:** Deterministic lexical and concept-cluster scoring catches common paraphrases and rule revisions across wording changes, but cannot prove semantic equivalence or catch every arbitrarily indirect restatement.

## Catalog description

Overwrite in place, never pile on. One local consolidation reminder when an additive edit or new note, bootstrap instruction, memory, or skill restates an existing rule in different words. Hooks `patch` (replace and V4A), `write_file`, `memory` (batch and single-op), and `skill_manage` to locate matching entries or sections up to 64 KB and return exact 1-based line ranges so the agent updates the canonical rule in place instead of leaving stale versions buried; genuine in-place replacements and explicit separate-file requests pass straight through. `nudge` is the default posture, with `observe` and `off` options. Disclosure — no network calls, no extra model calls, no shell commands, no subprocesses, no credentials, no disk sidecars, and no telemetry; uses bounded read-only local directory and 64 KB section probes on one unqueued daemon worker (`50 ms` wait, `85 ms` ceiling) with bounded RAM-only session state; blocks at most once per target/match scope inside the agent loop (never a human approval dialog) and never copies raw untrusted file text into hook messages; fails open on any error, ambiguity, or timeout; does not merge files automatically or act as a security boundary.
