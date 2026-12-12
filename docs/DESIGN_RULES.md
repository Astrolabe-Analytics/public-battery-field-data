# Design rules

Maintainer, 2026-12-08. These rules apply to every contributor, human or automated, who changes this repository. They exist so that problems get one global fix instead of many local patches. If a task cannot follow a rule, stop and ask; do not work around it.

## 1. Each dataset's special handling lives in one place

Anything specific to one release goes in that release's own loader file or its own row in a table. Shared code (`fielddata/_standard.py`, `fielddata/processed.py` and other shared modules) never names a release (no `if package == "..."` branches).

Why: a change for one release must not change behaviour, fingerprints or verified copies for any other release.

Check: `scripts/checks/design_rules.py` fails if shared code names a release.

## 2. Conventions are defined once

Time is UTC. Current is charge-positive. Units, column names and status words follow `docs/STANDARD.md`. Analysis definitions (rest, load, thresholds) are defined once. A release that differs is converted in its own loader, with the reason written in its schema note. Shared code is never bent to fit one release.

## 3. Every release gets the same treatment

Every admitted release has all of the following, or a written reason why an item does not apply:

- a loader and a schema note;
- a standard view, or a recorded reason it is blocked;
- a validated data card with every template item filled (no "Not yet checked");
- a copy policy (small or large);
- a verified Parquet copy if it is large.

Check: `scripts/checks/release_completeness.py` lists every release with any missing item and fails if one is missing without a recorded reason.

## 4. Changing shared code

Before editing shared code, a contributor lists which releases the change affects and runs both checks above. If it meets a one-release special case, it proposes the general fix and asks before patching. If a shared-code change makes verified copies stale (their loader fingerprint changes), the same contributor recertifies them, or adds a queue item to do so before it finishes.

## 5. What users can rely on between versions

Column names, units, sign conventions and published counts change only in a numbered version, with a CHANGELOG entry saying what changed and why. A fix that changes values (for example a time-zone correction) is always listed in the CHANGELOG, even when small.

## 6. Messages are written for the person reading them

Every warning or error the package prints says, in plain words, what happened and gives the one command or setting that fixes it. The repository is meant to be easy to use for its maintainers and for outside users alike.
