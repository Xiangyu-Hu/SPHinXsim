---
name: issue-solving
description: "Repository-wide workflow for solving coding issues and carrying verified, reusable lessons into the relevant project skill. Invoke for coding issue investigations and fixes."
---

# Issue-solving workflow

## Purpose

Use this skill for coding issue investigations and fixes across SPHinXsim. It
complements focused skills such as `ci`, `visualization`, and `config`; it does
not replace their domain-specific instructions.

## Workflow

1. Understand the reported behavior and inspect the relevant code, tests, and
   documentation before changing anything.
2. Check `.github/skills/` for a skill covering the affected area. Follow a
   relevant skill's instructions and use its testing guidance.
3. Implement a focused fix that addresses the root cause without unrelated
   changes. Update directly related documentation and tests as appropriate.
   For multi-step revisions or bug fixes, break the work into coherent steps;
   add or update targeted regression coverage and run the narrowest meaningful
   test after each step before starting the next. Fix failures in that step
   first, then run broader relevant checks after the individual steps pass.
4. Verify the behavior with the narrowest meaningful test or check, and report
   what was and was not verified.
   Before treating a test result as evidence about the code, check that the
   execution environment satisfies that test's requirements. For GUI and
   rendering tests, confirm the runner has the required display and graphics
   backend (for example, the CI job's Xvfb/software-rendering setup); do not
   assume a headless runner can execute a real desktop test.
   For subprocess-driven desktop tests, check child-process exit status promptly
   and include its diagnostic logs in assertion output. When a worker's workspace
   is outside the project checkout, use its explicit writable workspace as the
   execution root; a common path can unexpectedly resolve to `/`. When launching
   a Python worker by file path, explicitly include the project root in
   `PYTHONPATH` so source-tree imports do not depend on an editable install.
   Diagnose the earliest concrete failure from assertions and subprocess logs;
   nearby display or graphics warnings may be incidental, and a dependency or
   service startup error is not proof of a headless-runner problem. If the
   failure plausibly reflects intermittent infrastructure, rerun the narrow
   failing test under the same intended setup when feasible. Preserve and report
   both outcomes; a passing retry does not erase the initial failure.
5. After reaching and verifying a conclusion, perform a bounded consistency
   check against the skill guidance relevant to the work:
   - Re-read the directly relevant skill and compare its instructions with the
     verified behavior, root cause, and any durable lesson from this task.
     Check another skill only when the lesson clearly crosses that skill's
     domain; do not scan unrelated skills.
   - If the conclusion reveals a verified, reusable gap or contradiction,
     update the relevant skill(s) with concise guidance. Preserve existing
     instructions that remain correct, and do not add temporary details,
     speculation, or facts already covered.
   - If guidance conflicts and the correct resolution is not established by
     evidence or is outside the task's scope, do not silently choose a policy.
     Describe the inconsistency and a suggested follow-up in the final
     discussion. Do not create an external issue unless the user asks.
   - If there is no durable lesson or inconsistency, leave skills unchanged.
   - If no relevant skill exists but a durable lesson merits one, ask the user
     whether they want a new focused skill before creating it. Do not create a
     skill automatically.

## Boundaries

- Skill updates are for reusable repository guidance, not a changelog of every
  issue or a substitute for tests and code fixes.
- Keep each skill focused. If a lesson belongs to a different area, update that
  area's skill rather than expanding this general workflow.
- Do not overwrite or discard unrelated user changes when updating a skill.
