---
name: documentation
description: "SPHinXsim documentation maintenance workflow, with mandatory broken-link checks after changes to mkdocs.yml or docs navigation. Invoke when editing docs structure, MkDocs config, or tutorial page links."
---

# SPHinXsim documentation

## Purpose

Use this skill when changing documentation structure or links, especially
`mkdocs.yml` navigation entries and pages under `docs/`.

## Invocation Triggers

- The task edits `mkdocs.yml`.
- The task adds, removes, renames, or moves files under `docs/`.
- The task updates `nav` entries or in-doc links.
- The task fixes documentation link issues.

## Required link-safety workflow

1. Inspect the changed `nav` entries in `mkdocs.yml` and confirm each target
   file exists under `docs/` with matching case and extension.
2. If a docs file was renamed or moved, update all related references in
   `mkdocs.yml` and documentation pages.
3. Run a focused check before finishing:
   - `python3 -m mkdocs build --strict`
4. Treat any warning or error about unresolved links, missing pages, or invalid
   nav targets as a blocking issue and fix it before concluding the task.
5. Report in the final response that the docs link check was run and whether it
   passed.

## Practical checks

- Prefer workspace searches for stale paths after renames.
- Keep tutorial index ordering consistent with the navigation section.
- Avoid introducing links to files outside `docs/` unless intentionally
  supported by MkDocs configuration.

## Verification

- Minimum verification for docs-link-related changes:
  - `python3 -m mkdocs build --strict`
- If local environment cannot run MkDocs, clearly report that the check could
  not be executed and why.
