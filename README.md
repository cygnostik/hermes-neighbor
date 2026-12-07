# Neighbor for Hermes

![Neighbor for Hermes: Look nearby. Build on what’s there. Two illustrated notes are connected within a quiet instrument dial.](docs/media/readme-hero.png)

**Look nearby. Build on what’s there.**

Your agent is about to create a note. A related note is already nearby, unread. Neighbor gives the agent a quiet reminder to look before creating another copy. If nothing relevant matches—or you asked for something separate—it should get out of the way.

Neighbor encourages a simple habit: **read what exists, update it when appropriate, and create something new when the task needs it.** It is not an approval workflow, an automatic merge tool, or a security boundary.

## How it works

Neighbor checks narrowly scoped new documentation, note, memory, and skill writes for meaningful overlap with material the agent has not read. With `nudge` enabled, a match returns a short in-loop message naming related paths. The attempted call is **blocked once**, not sent to a person for approval. The agent may read and update the existing material, or retry its original call.

- **Silence when there is no match.** No matching unread neighbor means no nudge. A lexical match is a suggestion, not proof that two items mean the same thing.
- **Your intent comes first.** A request for a named file or skill, or for a new, separate, standalone, snapshot, or backup artifact, passes through and stays sticky across follow-up turns such as “continue.” Recognition is heuristic and cannot understand every implication.
- **One nudge, not a wall.** The same target never triggers repeated pauses. For new documents, Neighbor also limits nudges to one per directory per session, so renaming a proposed file does not produce a loop. That deliberately means other relevant items in that directory pass without a reminder.
- **Parallel-friendly.** Neighbor credits a `read_file` or `skill_view` when it is requested so a same-turn read and write need not wait on the read's completion. This is optimistic: a requested read can fail or may not finish before the write, so credit is not proof the content was successfully read.
- **Light and local.** Bounded lexical matching and RAM-only session state — no extra model call, network service, or disk sidecar. Restarting or losing session state resets remembered nudges and intent.

For example, if an agent proposes `notes/release-checklist-v2.md` while an unread, substantially related `notes/release-checklist.md` exists, Neighbor may name the existing checklist. The reminder does not authorize overwriting it. If you explicitly ask for the new file, the intended behavior is to let it through.

## Install and configure

```sh
hermes plugins install https://github.com/cygnostik/hermes-neighbor --ref <40-character-commit> --enable
```

Use the same named profile if applicable, and start a fresh session after enabling if prompt sections are cached. Configure Neighbor in Hermes Desktop's plugin settings or `config.yaml`:

| Setting | Behavior |
| --- | --- |
| `posture` | `nudge` (default): pause a qualifying call once and tell the agent what to read. `observe`: do not block; count potential matches in bounded RAM only. `off`: disable hook work and prompt cue. |
| `workspace` | Optional absolute workspace path used to resolve relative `write_file` paths when a gateway adapter supplies no session working directory. Unknown relative gateway paths pass silently. |

To stop it, disable the plugin in the same profile with `hermes plugins disable neighbor`. Requires Hermes `>=0.23.2`.

## Verification and performance

- **Test & stress suite:** 79 stdlib unit and Hermes host-contract tests passing on Python 3.9 and Python 3.14 (`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v` in ~0.13s), 1,540 stress executions across 20 runs with zero errors, and `hermes plugins doctor` / `hermes plugins validate` verification (`0 tools, 3 hooks`).
- **Sub-millisecond callback latency:** `0.33 ms` median / `0.53 ms` p95 / `<0.60 ms` max on representative local directory and 2 KB header scans (Python 3.14, Apple Silicon), bounded by a single-flight 3 ms worker wait and a 20 ms callback ceiling.
- **Prompt, token, and write-path efficiency:**
  - **46-byte (~12-token) prompt cue** instead of large instruction blocks that decay across compactions.
  - **Zero extra model calls or disk sidecars:** avoids the ~2x write-path latency and inference overhead of per-write LLM reconciliation passes while preventing duplicate notes, redundant skills, and contradictory memory entries from polluting future `search_files` hits and context windows.

## Scope, timing, and limitations

The intended scope is net-new Markdown/text documentation and notes, overlapping memory additions, skill creation, and new skill references. Existing file safety checks and other plugins still apply. Neighbor does not scan the whole machine, decide semantic equivalence, merge or delete content, or guarantee that duplicate material will be caught. Existing code, tests, fixtures, and scratch work are intended to stay outside its default scope. Matching and override recognition can miss things or occasionally suggest unrelated material.

The prototype uses a single-flight filesystem probe with no queue: the calling hook waits **at most a requested 3 ms** for the probe, within a **20 ms internal deadline**. Late results are discarded; busy, ambiguous, unsupported, or failed cases are intended to pass through. A blocked OS filesystem operation can occupy the one worker and make subsequent checks pass. These are implementation budgets, **not a hard real-time guarantee or a measured latency result**: scheduler delays and filesystem behavior vary. Stress results, thread safety, fail-open behavior, multi-profile isolation, and the final host integration must be independently verified on the candidate revision.

Session records and diagnostic counters are bounded in RAM. Saturation is intended to fail open rather than forget an earlier nudge. Only trustworthy, distinguishable session/profile context should be used; unknown context should pass rather than share another session’s state. Read tracking is limited to tool events visible to Neighbor and does not establish that the agent understood the contents.

## Why update first?

The project’s source inspection reports an asymmetry in Hermes: `write_file` protects existing files with a full-read check before overwrite, while a nonexistent path bypasses that particular stale-overwrite check. Some skill edits and memory patches also have more guard friction than creation or addition. Those checks protect existing material; they do not prove why a model creates duplicates. Neighbor’s hypothesis is that a targeted reminder can make updating easier to consider without weakening those protections. [1]

Project instruction files provide useful context, while deterministic hooks are a separate mechanism. Neighbor pairs a short prompt cue with a narrowly scoped hook rather than relying on instructions alone. [2, 3]

### Evidence and design choices

1. **Write-guard asymmetry.** Inspection of Hermes `tools/file_tools_write_guards.py` (`_stale_overwrite_blocker`), `tools/memory_tool_store.py`, and `jev-curator`'s `guard.py` shows existing-file overwrites require a full prior read while net-new paths pass that stale-overwrite check. External hooks and memory claims verified via Lenz check `902ce935` ([report 1](https://lenz.io/c/d70e8648), [report 2](https://lenz.io/c/595fad0d)).
2. **Instructions and hooks.** Anthropic describes [project memory and instruction files](https://code.claude.com/docs/en/memory) and separately documents [hooks](https://code.claude.com/docs/en/hooks). Context instructions and deterministic hook actions serve different purposes.
3. **Hermes in-loop hooks.** [PR #9377](https://github.com/NousResearch/hermes-agent/pull/9377), merged 14 April 2026, describes returning a block as a tool result to the agent. See [Hermes event hooks](https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks), [write-gate](https://hermes-agent.nousresearch.com/marketplace/write-gate), and [memory-shield](https://hermes-agent.nousresearch.com/docs/plugins/memory-shield). Neighbor's one-time read-first purpose is different from those examples’ policies.
4. **Memory and latency tradeoffs.** The [2025 Mem0 paper](https://arxiv.org/abs/2504.19413) describes memory reconciliation. The [Mem0 Python SDK v2.0.0 release](https://github.com/mem0ai/mem0/releases/tag/v2.0.0), 16 April 2026, reports roughly half the latency for single-pass ADD-only extraction, with exact hash deduplication and retrieval ranking rather than a separate UPDATE/DELETE pass; see also [Mem0’s algorithm discussion](https://mem0.ai/blog/mem0-the-token-efficient-memory-algorithm). Loss of write-time reconciliation creates a possible duplicate/contradiction tradeoff—not a measured drift rate, nor a claim that Mem0 has no deduplication. Its vendor-reported latency is not a Neighbor benchmark.
5. **Layered retrieval.** [Graphiti’s search documentation](https://help.getzep.com/graphiti/graphiti/searching) and [Zep’s search explanation](https://getzep.com/blog/how-do-you-search-a-knowledge-graph) describe full-text, semantic and graph signals. Neighbor's lexical checks are a small, different approach inspired by combining signals—not Graphiti, semantic search, or equivalent retrieval.
6. **Avoiding sidecar notes.** [look-before-you-code](https://github.com/KemalG-u/look-before-you-code) describes a fail-open code gate using `.prior-art/` Markdown notes and a default 30-line threshold. Neighbor instead aims to keep its state in RAM and consider in-scope new documents regardless of length. The tools address different scopes.

## Catalog description

A gentle, local read-first reminder when a new note, memory, or skill overlaps something nearby. One in-loop nudge points the agent to unread material; an intentional retry continues. `nudge` is the default, with `observe` and `off` options. Disclosure: a nudge blocks that one attempted tool call inside the agent loop—not a human approval dialog—and relies on bounded, heuristic local matching and RAM-only session state. It does not merge files or guarantee duplicate detection.
