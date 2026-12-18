# AGENTS.md

Home Assistant custom integration (Marketplace custom repository) that shows
a Jira Cloud board as to-do lists, with a dashboard card.

## Shared rules

The same in all of Sebastian's repositories.

- **Branches and commits:** Conventional Commits, branch `<type>/<slug>`,
  never push to the default branch. Every change is a pull request.
- **Author:** commits are authored and committed as Sebastian Kornehl with
  his private address. The address is not written in any file of the
  repository: set `user.name` and `user.email` repo-locally from your own
  configuration before the first commit, and ask if you do not have it.
- **No agent lines:** no `Co-Authored-By`, "Generated with" or session link
  in commits, pull request descriptions or comments. The "AI assisted" badge
  in the README says it once for the whole project.
- **Language:** English in code, comments, docs, commits and pull requests;
  other languages only in the translation files. Short, plain sentences: a
  pull request description says what changes and why, not the diff again.
- **Data:** tests, fixtures, examples, screenshots and docs use invented
  values only. Never real names, addresses, meter readings, prices, bills,
  serial numbers, MAC addresses or entity IDs of his home, not even rounded.
- **Automated code reviewers:** judge each finding. Fix real bugs and risks,
  decline the rest with one line, one round. Before a merge, read every
  review, comment and thread, also the ones that came in late.
- **Merge, release, install:** merge only when Sebastian allows it, after
  the checks are green and every review is read. A release, an install into
  his Home Assistant and anything posted in his name (comments, issues, pull
  requests in other repositories) need his explicit word every time.
- **Before pushing:** run the checks CI runs (see below).
- **Any machine:** the work moves between Linux and Windows. Line endings are
  LF (`.gitattributes`), paths in docs and scripts use forward slashes, and
  scripts are Python rather than shell-only tools. No absolute paths of one
  machine.

## This repository

- **Checks:** `pytest -q tests` against the Home Assistant versions in the
  matrix of `.github/workflows/validate.yml`, the coverage check
  (`.github/scripts/check_coverage.py`), `mypy` (strict) and hassfest.
- **Release:** a pull request that only changes `version` in `manifest.json`,
  merged, then `gh release create vX.Y.Z`. `release.yml` attaches
  `jira_board.zip`. The default branch is `master`.
- **Card:** bump `CARD_VERSION` in `__init__.py` with every change to the
  card. Browsers and the Companion App cache the old one otherwise; stored
  dashboard resources are moved to the new `?v=` at setup.
- `strings.json` and `translations/en.json` stay identical; `de.json` and
  `es.json` have the same keys.
