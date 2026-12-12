# Palimpsest for Hermes

![Palimpsest by ProDyn.ai. Help Hermes update rules without adding duplicates.](docs/media/readme-hero.png)

**When a rule changes, help Hermes update the original.** Palimpsest checks what Hermes is about to save against existing memories, instructions, notes and skills.

Suppose you used to restart a service after every configuration change. Now you want Hermes to reload it and restart only after a binary upgrade. If Hermes tries to add a second rule, Palimpsest points it back to the original so it can revise the rule and keep the exception.

## Get started

Run this in the Hermes profile you use. It installs the latest version from this repository.

```sh
hermes plugins install cygnostik/hermes-neighbor --enable
```

Start a fresh session. **Suggestions are on by default.** A likely repeat pauses the proposed write once and gives Hermes a short hint with the location. Hermes can update the existing text, skip a repeat or retry if both versions belong. You can ask it to keep both or make a separate copy.

## Find old rules and conflicts

Start with `/palimpsest review` in a local Hermes chat. It runs locally without a model call. It lists up to eight pairs of locations, with likely conflicts first. **Reviews never edit your rules.** Ask Hermes to compare a pair and preserve the exceptions that still apply.

In this example, `SOUL.md` says "Always restart the worker after deployment" and `AGENTS.md` says "Never restart the worker after deployment." The review also spots two versions of an email reminder in `MEMORY.md`. Check whether the project has a deliberate exception before changing either instruction.

![Output of /palimpsest review on three sample files. The startup instructions conflict on line 1, and lines 1 and 3 of MEMORY.md might repeat the same rule. No files changed.](docs/media/local-review.png)

**Check startup instructions for conflicts** is on by default. Turn it off to exclude bootstrap files from live checks and both kinds of review. This includes profile and project instructions such as `SOUL.md`, `AGENTS.md`, `HERMES.md`, `CLAUDE.md`, `BOOTSTRAP.md` and Cursor rules. Memory checks still work. The review can compare files even if Hermes currently loads only one of them.

## Catch rules written in different words

“Erase the audit log after seven days” and “Delete the audit log once a week has elapsed” describe the same policy. To catch reworded rules like these, use the optional **Review rules by meaning** setting in **Settings > Plugins > Palimpsest** or `hermes plugins config palimpsest`.

| Setting | What happens |
| --- | --- |
| **off** (default) | Checks stay local. Palimpsest makes no model calls. |
| **manual** | Run `/palimpsest deep` when you want a comparison. |
| **weekly** or **daily** | Hermes also runs the review when idle, after the first interval has elapsed. |

The Hermes Desktop form below shows the defaults. Startup checks are on. Automatic memory updates and model reviews are off.

![Hermes Desktop settings preview with nudge selected, startup checks enabled, automatic updates and reviews by meaning off, and the optional project folder blank.](docs/media/settings.png)

For the last saved meaning-based report, run `/palimpsest results` in a local Hermes chat. It shows possible repeats, revisions and conflicts with file locations. Check the originals before acting. A newer line can be wrong, and a rule for staging can differ from production.

Scheduled reviews check your profile. Set **Project folder** to an absolute path on the Hermes machine to include a project. Manual reviews use the current session folder when available. Restart Hermes or the gateway after changing settings. Check the active mode with `/palimpsest`.

Hermes runs the schedule during idle maintenance, including gateway housekeeping and CLI startup. Exact times vary. To pause or resume a schedule, use `hermes plugins idle-tasks palimpsest --pause rule-review` or replace `--pause` with `--resume`. Disabling the plugin stops its idle task.

### What goes to your model

When enabled, Palimpsest uses the bundled `palimpsest:rule-review` skill and your configured Hermes model provider, which may be remote. Each run requests at most one comparison, with no tools. A batch contains up to 24 passages and 6,000 bytes of passage data. The response limit is 512 tokens. Normal writes never trigger this call.

The plugin skips long passages, common credential patterns and excerpts that Hermes redacts. Sensitive information can still appear in ordinary text. Leave this setting off if those files should stay local. The request labels sources by number and category. Palimpsest accepts only the supplied passage IDs and three finding types from the response.

Reviews save progress, batch fingerprints and a report with locations in the profile's plugin state. They do not save passage text or raw model responses there. Later runs continue with another batch, skipping unchanged batches in the four most recent review scopes. Rules in different batches may never be compared.

## Let Hermes handle routine changes

Leave **When rules overlap** on **nudge**, turn on **Automatically update clear memory settings** and save. This switch is independent of scheduled reviews.

Turn the switch off to return to suggestions. Hermes keeps its own approval rules. A background memory edit can wait in `/memory pending` for approval.

If memory says `Worker reload timeout: 10s` and you say "Set the Worker reload timeout to 30s," Palimpsest can turn a proposed addition into a patch. Up to four matching copies that differ only in formatting can get the same correction. Hermes collapses identical entries on reload and saves that cleanup on the next write.

Automatic changes require a single proposed addition to `MEMORY.md` or `USER.md` and a direct request for the new value. Supported examples include named timeouts, retry counts, package managers and output formats. Conflicting values, exceptions and free-form instructions stay with Hermes for review. File and skill edits always use suggestions.

## Optional settings

- **observe** counts likely matches silently. Use `/palimpsest` to see totals since the plugin loaded.
- **off** under **When rules overlap** stops live and scheduled checks. Local review commands remain available. To disable the whole plugin, run `hermes plugins disable palimpsest`.

## Update an existing installation

Run `hermes plugins update palimpsest`. If Hermes says your version is pinned, copy the full 40-character commit SHA from the [tag you reviewed](https://github.com/cygnostik/hermes-neighbor/tags) and replace `<commit>` below. Hermes requires the commit SHA for `--ref`.

```sh
hermes plugins install https://github.com/cygnostik/hermes-neighbor --force --ref <commit> --enable
```

## How it works

Palimpsest checks additions through `memory`, `patch`, `write_file` and `skill_manage`. It compares words, headings and common synonyms locally. It reads up to 64 KiB per file and waits up to 50 ms for each live search. It can miss an indirect paraphrase or a match late in a large folder. Busy or slow checks let the original call proceed. Shell writes and external memory providers are outside this coverage. A match can be wrong, and Hermes can retry an unchanged addition.

Reviews check the active profile's `memories/MEMORY.md` and `memories/USER.md`, enabled startup instructions, local skills and Markdown or text files directly inside the project's `docs/`, `notes/` and `runbooks/` folders. The local scan has a two-second budget and checks up to 24 files. A partial report means some material was skipped or split across batches.

The plugin starts no shell commands and sends no telemetry. Acting on a suggestion can take another tool call. Automatic updates use the normal Hermes memory tool and its approval checks.

Some Hermes versions log an "unknown manifest field" warning for `provides_middleware`. The plugin validator requires this declaration. The plugin still loads. Run `/palimpsest` to check its mode.

Requires Hermes 0.23.2 or newer. Use a current Hermes build for model reviews and the idle scheduler. If a required feature is missing, local review remains available. To run the offline tests, use `python -B -m unittest discover -s tests`.
