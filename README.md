# Palimpsest for Hermes

**When a rule changes, help Hermes update the original.** Palimpsest checks what Hermes is about to save against existing memories, instructions, notes and skills.

![Palimpsest points Hermes back to an earlier rule so it can revise that rule in place.](docs/media/readme-hero.png)

Say you first tell Hermes to restart a service after every configuration change. Later, you tell it to reload instead and restart only after a binary upgrade. If Hermes tries to add a second rule, Palimpsest points it to the first one so it can keep the exception and revise the old instruction.

## Get started

Run this in the Hermes profile you use. It installs the latest version from this repository.

```sh
hermes plugins install cygnostik/hermes-neighbor --enable
```

Start a fresh session. **Suggestions are on by default.** A likely repeat pauses the proposed write once and gives Hermes a short hint with the location. Hermes can update the existing text, skip a repeat or retry if both versions belong. You can ask it to keep both or make a separate copy.

## Check what you already have

Run `/palimpsest review` in a local Hermes chat. It shows up to eight pairs of locations worth comparing in profile memory, instructions, local skills and project notes. **The review makes no changes.** You can ask Hermes to compare a pair and keep any exceptions that still apply.

The review looks for Markdown and text files directly inside the project's `docs/`, `notes/` and `runbooks/` folders. It checks up to 24 files in about two seconds. A partial report means some material could not be checked.

## Let Hermes handle routine changes

In **Settings > Plugins > Palimpsest**, leave **When rules overlap** on **nudge**, turn on **Automatically update clear memory settings** and save. In a terminal, use `hermes plugins config palimpsest` for the same options.

Turn the switch off to return to suggestions. Check the active mode with `/palimpsest`. If it still shows the previous setting, restart Hermes or the gateway. Hermes keeps its own approval rules. A background memory edit can wait in `/memory pending` for approval.

If memory says `Worker reload timeout: 10s` and you say "Set the Worker reload timeout to 30s," Palimpsest can turn a proposed addition into a patch. Up to four matching copies that differ only in formatting can get the same correction. Hermes collapses identical entries on reload and saves that cleanup on the next write.

Automatic changes require a single proposed addition to `MEMORY.md` or `USER.md` and a direct request for the new value. Supported examples include named timeouts, retry counts, package managers and output formats. Conflicting values, exceptions and free-form instructions stay with Hermes for review. File and skill edits always use suggestions.

## Optional settings

- **observe** counts likely matches silently. Use `/palimpsest` to see totals since the plugin loaded.
- **off** stops ongoing checks. To disable the whole plugin, run `hermes plugins disable palimpsest`.
- **Project folder** is a fallback for sessions without a known working directory. For a remote gateway, use a full path on that server.

## Update an existing installation

Run `hermes plugins update palimpsest`. If Hermes says your version is pinned, copy the full 40-character commit SHA from the [tag you reviewed](https://github.com/cygnostik/hermes-neighbor/tags) and replace `<commit>` below. Hermes requires the commit SHA for `--ref`.

```sh
hermes plugins install https://github.com/cygnostik/hermes-neighbor --force --ref <commit> --enable
```

## How it works

Palimpsest checks additions through `memory`, `patch`, `write_file` and `skill_manage`. It compares words, headings and common synonyms locally. It reads up to 64 KiB per file and waits up to 50 ms for each live search. It can miss an indirect paraphrase or a match late in a large folder. Busy or slow checks let the original call proceed. Shell writes and external memory providers are outside this coverage. A match can be wrong, and Hermes can retry an unchanged addition.

The plugin reads the active profile’s built-in memory and instructions, local skills and nearby documents. A short-lived worker handles file reads. The plugin makes no network requests, starts no shell commands and stores no index or telemetry. Matching uses no extra model call. Acting on a suggestion can take another tool call. Automatic updates use the normal Hermes memory tool and its approval checks.

Some Hermes versions log an "unknown manifest field" warning for `provides_middleware`. The plugin validator requires this declaration. The plugin still loads. Run `/palimpsest` to check its mode.

Requires Hermes 0.23.2 or newer. To run the offline tests, use `python -B -m unittest discover -s tests`.
