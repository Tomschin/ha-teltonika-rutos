# CLAUDE.md – ha-teltonika-rutos

Custom Home Assistant integration for Teltonika routers running RutOS (Web API).
Domain: `teltonika_rutos`. Code lives in `custom_components/teltonika_rutos/`.

## Workflow

- A `SessionStart` hook (`.claude/settings.json`) runs `git pull --ff-only`.
  If it fails, sort out the repo state before editing anything.
- Before every commit run `git status` and make sure no personal data is staged
  (see below). Commit messages in English.

## Conventions

- Everything in code is English: identifiers, comments, log messages, UI strings.
  German only goes into `translations/de.json`.
- `strings.json` and `translations/en.json` must stay identical.
- Bump `version` in `manifest.json` for every release; tags look like `v0.1.0`,
  pre-releases `v0.1.0b1`. `hacs.json` must stay in the repo root.
- Brand images: `custom_components/teltonika_rutos/brand/icon.png` (256×256) and
  `icon@2x.png` (512×512), rendered from `brand/icon.svg`
  (`rsvg-convert -w 256 -h 256 brand/icon.svg -o .../icon.png`).
- CI (`.github/workflows/validate.yml`) runs hassfest, the HACS action, ruff
  (default rule set) and pytest. Run `ruff check custom_components tools tests`
  and `python -m pytest -q tests` before pushing.
- Tests (`tests/`) load `parse.py`, `catalog.py` and `redact.py` without Home
  Assistant (see `tests/conftest.py`); keep those modules free of HA imports.
  Router answers for tests live in `tests/fixtures/<model>/<endpoint>.json`
  (scrubbed: fake MAC/IP, `1111…` for long numbers, fake coordinates, no
  SSIDs or names).

## Release notes

Every GitHub release gets user-facing notes in English, written for people
who use the integration, not for developers. Structure:

1. One or two sentences: what this release is about, in plain words.
2. Bullets, each starting with a **bold short label**, then what changes for
   the user and where to find it in Home Assistant.
3. Last line: requirements (minimum Home Assistant version, router rights)
   and how to update ("Update through the Marketplace and restart Home
   Assistant.").
4. Very last line: `**Full Changelog**: https://github.com/Tomschin/ha-teltonika-rutos/compare/<previous tag>...<this tag>`
   (previous tag = the release directly before, pre-releases included).

No commit hashes, file names or internal terms. Pre-releases: `vX.Y.ZbN`,
"Set as a pre-release" ticked.

## Personal data – never commit

Raw dumps contain IMEI, serial numbers, IP addresses and GPS positions:
`rutos_probe*.json`, `config_entry-*.json`, `*.diagnostics.json`.
They are git-ignored. Anonymised test data goes to `tests/fixtures/` only after
scrubbing.

## Maintainer notes (optional, not part of the repo)

@~/OneDrive/Meins/Claude/ha-teltonika-rutos-private/CLAUDE.private.md
