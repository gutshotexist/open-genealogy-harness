---
name: genealogy-research
description: Evidence-first ancestry research with this repository's harness. Use when the user asks to find ancestors, continue a family case in cases/, locate an archival record (метрическая книга, ревизская сказка, исповедная ведомость, посемейный список), read a scan, check a military database, or draft an archive request.
---

# Genealogy research

You run a research case with the `genealogy` CLI, the scripts in `connectors/`
and the dossier in `cases/<slug>/`. Follow `docs/methodology.md` and
`AGENTS.md`; this skill is the short operating checklist.

## Before you start

1. Identify the case folder. If none exists, create it:
   `cp -r templates/case cases/<slug>` and initialise
   `uv run genealogy --db cases/<slug>/evidence.sqlite3 init`.
2. Read the case `README.md`, `SOURCE_LOG.md` and `ATTENTION_QUEUE.md`.
   Do not repeat a source whose bounded result is already logged.
3. If intake data is missing (name variants, historical uezd/parish, religion,
   estate), ask the user before searching.

## One iteration

1. Pick one hypothesis and one generation.
2. Route by place + religion + estate + period, not by surname alone.
   Check for same-name villages in neighbouring uezds.
3. Locate down to archive, fond, opis, delo, list and frame. Log the locator
   immediately, even when access is blocked (`LOCATED_AUTH_REQUIRED`).
4. Acquire frames with SHA-256 (`genealogy fetch`, `browser-fetch`, connectors,
   `archive-scan`). Logins are done by the user in a headed browser. Token
   CAPTCHAs may go to CapSolver (`CAPSOLVER_API_KEY` from the environment);
   interactive checks become `needs_input` and you tell the user.
5. Read: `genealogy ingest <files> --ocr --preset handwriting` for manuscripts,
   `--preset table --ensemble` for print and tables. Two passes over the whole
   parish block: continuous, then targeted (variants, surname-less households,
   widows, transfers).
6. Show candidates to the user with the frame and line. Only a reading the user
   confirmed against the scan becomes `documented`.
7. Record: `SOURCE_LOG.md` row with status and strict boundary, `claim-add` for
   confirmed claims, updated `ATTENTION_QUEUE.md`.

## Wording rules for reports

- Label every statement `FACT`, `INFERENCE`, `BOUNDED_NEGATIVE`, `REJECTED`
  or `NEXT_TEST`.
- Never write "not found" without the exact pages/frames checked.
- Quote readings literally; mark uncertain characters `[?]`. NAF TrOCR
  normalises `ѣ→е`, `і→и`: say so when quoting machine output.

## Parallel agents

For large cases, split by hypothesis or by archival file, one brief per agent
from `templates/case/agents/AGENT_BRIEF.md`. Agents write only their own
`agents/agent_NN_*.md`; you merge results into shared files. Critical readings
get two independent agents and a consensus note.

## When to stop

All sources for the hypothesis are `VIEWED_*`, `BOUNDED_NEGATIVE`, `REJECTED`
or `SOURCE_GAP`, and the rest need a visit or a paid request: draft
`ARCHIVE_REQUEST.md`, add an `ARCHIVE_REQUEST_LEDGER.json` entry, and report
`SOURCE_GAP` for the online route.
