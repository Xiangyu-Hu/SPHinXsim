---
name: json-editor
description: "Guidance for the SPHinXsim preview JSON configuration editor and JSON formatting. Use when changing or debugging sphinxsim/json_editor, its CLI or desktop integration, editor state, or JSON round-tripping."
---

# SPHinXsim JSON Editor

Use this skill when changing the preview configuration editor, its JSON formatting
and round-tripping behavior, or code that integrates with the editor.

## Scope

- `sphinxsim/json_editor/editor.py` — Qt editor UI, state, editing actions,
  validation, saving, refresh, and editor hooks.
- `sphinxsim/json_editor/json_format.py` — JSON layout preservation and raw
  floating-point formatting.
- `sphinxsim/json_editor/__init__.py` — package exports.
- `sphinxsim/cli.py` — `_ShellPreviewRuntime` integration.
- `sphinxsim/visualization/preview_runtime.py` — persistent preview window,
  live particle playback, and shell preview lifecycle.
- `sphinxsim/desktop/` — desktop session and presentation integration.
- `tests/test_cli.py`, `tests/runtime/test_desktop.py`, and relevant
  visualization tests.

## Architecture and behavior

- The preview runtime inherits `JsonEditorMixin`; keep editor UI and editor-only
  helpers in the `sphinxsim.json_editor` package rather than growing `cli.py`.
- The package exposes `JsonEditorMixin` and JSON formatting utilities through
  `sphinxsim.json_editor`. Prefer these package imports for new consumers.
- The desktop layer also accesses the editor hooks and tree. Check both CLI and
  desktop call sites before changing the `_json_editor` hook shape or refresh
  behavior.
- The shell preview's "Simulation Properties" dock has separate "Preview ▾"
  and "Run Simulation ▾" menus above the filter. Preview offers geometry and
  particle generation; Run Simulation offers **Run**, which generates
  particles when no matching retained simulation exists, initializes only
  when needed, then starts the solver, and **Initialize only**. Disable Run
  while a solver is already active. Keep them distinct from the tree-header
  "Setting ▾" menu and wire them only for the shell preview runtime; native
  desktop and Workbench have separate controls.
- Qt is optional and is imported lazily when installing the editor. Preserve
  graceful operation when Qt is unavailable.
- Preserve sparse source JSON when saving: only apply actual edits, avoid adding
  schema defaults or omitted `null` values, and retain existing float text and
  object layout when possible.
- The tree-header "Setting" menu offers omitted top-level schema fields through
  "Add Property". Populate those entries through the existing schema-aware
  property-add path so sparse JSON and undo behavior remain intact.
- Keep validation before writing, preserve the current error/status feedback,
  and use the runtime's configured writer for saved content.
- Preserve editor state behavior, including undo/revert, dirty-state handling,
  reload/discard confirmation, list editing, and preview refresh cancellation.
- When rebuilding the property tree, remove and schedule deletion of each old
  item widget before clearing its rows. Clearing `QTreeWidget` items alone does
  not destroy detached cell widgets; they can remain visible over new entries.
- Bind callbacks from application-wide Qt signals through a `QObject` receiver
  parented to the target widget; direct Python closures can outlive the editor
  and access deleted Qt wrappers.
- Keep per-actor annotation and visualization visibility out of the JSON
  editor's tree context menu. Use the preview's Visibility context menu for
  bodies, shapes, oriented boxes, and their associated annotations.
- Annotation hover and click links are installed by the preview runtime; clicking
  reveals the linked tree entry. The Workbench does not currently bind these
  annotation links to its separate canvas.

## Workflow

1. Read the relevant editor and formatter code, then trace its CLI and desktop
   consumers before changing interfaces.
2. Reuse existing helpers and package exports. Keep Qt-specific code inside the
   editor implementation and avoid introducing a Qt dependency into formatting
   utilities.
3. Add or update focused tests for the behavior change. Cover both serialization
   and editor state when the change affects saving or refresh.
4. Run the focused tests with the project virtual environment, for example:

   ```sh
   ./.venv/bin/pytest tests/test_cli.py tests/runtime/test_desktop.py -q
   ```

5. Run `./.venv/bin/python -m compileall -q sphinxsim/json_editor sphinxsim/cli.py`
   and `git diff --check` for code changes.
