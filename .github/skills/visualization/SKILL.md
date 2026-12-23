---
name: visualization
description: "SPHinXsim visualization guidance for preview architecture, rendering modes, annotations, constraints, and testing patterns. Invoke by default for any task that edits or debugs files under sphinxsim/visualization."
---

# SPHinXsim Visualization

## Purpose
Use this skill when working on preview and rendering behavior in SPHinXsim, especially under `sphinxsim/visualization`.

## Invocation Triggers
Invoke this skill by default when any of the following is true:
- The task modifies any file under `sphinxsim/visualization`.
- The task debugs preview behavior, plotting behavior, camera/view mode, labels, or legend content.
- The task touches visualization tests in `tests/test_visualization.py`.

Do not skip this skill for visualization-path changes, even if the user request is brief.

## Scope
Covers:
- Rendering pipeline and fallback behavior
- `ConfigVisualizer` rendering flow
- Persistent interactive preview runtime and particle playback
- Annotation/label conventions
- Body constraints and observer visualization
- 2D vs 3D preview behavior
- Visualization testing patterns

Does not cover:
- General C++ solver runtime debugging unrelated to preview
- New project scaffolding
- Non-visualization CLI features

## Architecture

### Rendering pipeline (priority order)
1. VTP mode (preferred)
- C++ `buildGeometries()` generates `.vtp` polygon meshes.
- PyVista loads meshes for rendering.
- Preferred for geometry fidelity.

2. C++ bounds fallback
- If VTP meshes are unavailable, query bounds from `GeometryBuilder.getShapeBounds()`.
- Render bounding boxes as fallback.

Design rule:
- Preview always rebuilds geometry from the current config.
- There is no `use_cpp` / `--no-cpp` switch; fallback to cached bounds is automatic when VTP meshes are not produced.
- Prefer VTP/VTK objects for visualization.
- Avoid constructing ad-hoc meshes from config-only geometry when VTP/VTK path is expected.

## Core files
- `sphinxsim/visualization/preview.py`
- `sphinxsim/visualization/preview_runtime.py`
- `sphinxsim/visualization/time_series.py`
- `sphinxsim/visualization/particle_visibility.py`
- `sphinxsim/visualization/annotations.py`
- `sphinxsim/visualization/cycles_export.py`
- `sphinxsim/visualization/blender_cycles_worker.py`
- `sphinxsim/visualization/cycles_runner.py`
- `sphinxsim/visualization/cycles_overlay.py`
- `tests/test_visualization.py`
- `tests/test_particle_visibility.py`
- `tests/test_cycles_visualization.py`
- `tests/runtime/test_desktop.py`

### Time-series plots
- Keep observer/reduced-quantity charts separate from the PyVista spatial scene;
  present them in a full-size Qt tab rather than adding them as 3D actors or
  narrowing the preview into a side panel.
- Share `.dat` parsing and figure population with `sphinxsim/results.py`. Use
  explicit `FigureCanvasQTAgg` and `FigureCanvasAgg` canvases for interactive
  and file output respectively; do not switch Matplotlib's global backend in
  the persistent shell process.
- Keep figure, axes, ticks, grid, legend, line colors and the Qt tab/toolbar styled as
  one high-contrast dark theme.
- Keep the JSON editor dock visible when full-size preview tabs are active.
  Replacing the central widget can change Qt's dock sizing; preserve visible
  horizontal dock widths and restore them after the new tab layout is applied.
- Create the shell's preview tab host before showing the VTK viewport. Keep the
  viewport mounted in that host and add time-series tabs without replacing the
  central widget after interaction begins.
- Place Matplotlib's navigation toolbar in the camera toolbar's top area. Hide
  the PyVista camera and replay toolbars while the time-series tab is active;
  restore their pre-tab visibility when returning to the spatial view.
- Style the QTabBar background as well as individual tab buttons so the unused
  header strip stays dark on platform styles that otherwise paint it light.

### Preview responsibilities
- `preview.py` owns `ConfigVisualizer`: geometry preparation, plotter
  population, rendering modes, camera setup, labels, and screenshots.
- `preview_runtime.py` owns `_ShellPreviewRuntime`: persistent window lifecycle,
  preview refresh, annotation hover interaction, retained particle simulations,
  and live/replayed particle snapshots.
- A `default` shape has no explicit polygon surface by design. Mark it as
  implicit rather than unsupported, and do not report its missing surface as a
  preview failure.
- The runtime is imported and re-exported by `sphinxsim.cli` for CLI and existing
  callers. Keep runtime lifecycle logic in `preview_runtime.py`; keep rendering
  and scene-population logic in `preview.py`.
- In the shell workspace, File > Exit and closing the window both request shell
  shutdown. Service that request while waiting for terminal input or a
  foreground solver, and test process exit with stdin still open under a real
  desktop display. On POSIX, test terminal restoration with a real
  pseudo-terminal and active readline; pipe-based stdin does not expose
  readline leaving echo and canonical mode disabled on GUI exit.
- The runtime uses `JsonEditorMixin` for the preview configuration dock. See the
  `json-editor` skill for editor UI and JSON round-tripping details.
- Foreground particle preview and default synchronous runs share the workspace
  `.sphinxsim/staging` root. A new staged trial explicitly clears prior
  `output/` and log data (and restart/reload data unless restart is configured),
  then constructs native simulations with `keep_existing=True`; do not rely on
  the native constructor to clean a shared trial root. Mark a trial successful
  only after solver completion and worker shutdown. Investigation adoption
  requires the saved config and asset snapshot to match exactly, and transfers
  the completed output under the workspace lock. Preview-only, failed, or
  mismatched trials are not adoptable; explicit output directories and detached
  jobs remain isolated.
- When a persistent preview is rebuilt for the same resolved config path and
  spatial dimension, preserve the current camera position and projection so
  actions such as `preview --with-particles` do not unexpectedly reset the
  user's view. A different resolved config path starts with default display
  choices; a dimension change selects its appropriate default view.
- Keep per-actor annotation and visualization visibility out of the JSON
  editor. The persistent preview's empty-view right-click Visibility menu
  controls bodies, shapes, oriented boxes, and their associated annotations.
- PyVista point labels use `vtkLabelPlacementMapper` with the text property on
  its input `vtkPointSetToLabelHierarchy`. Resize those labels in place; if a
  hover fallback replaces an actor, preserve its styling and visibility.
  Hidden labels must not respond to hover or click.
  Annotation visibility and all associated shape/region visibility choices
  must be combined, including after a preview rebuild or actor replacement.
- Annotation interaction belongs to `_ShellPreviewRuntime`: use a Qt event
  filter on the preview widget (as for particle legends) for left-drag and
  click, mapping widget coordinates to VTK display coordinates. Preserve the
  initial grab offset, clamp the label anchor to its object's projected bounds,
  and consume the drag so VTK's interactor style cannot take it over.
  Observer labels are fixed and must not be draggable; their positions
  represent configured observation points.
  Click-to-reveal occurs on release only if no drag happened. Right-clicking a
  gravity, oriented-box, or observer annotation or its 3D glyph opens a
  settings context menu with an **Edit in JSON editor** action (deferred via
  `QTimer.singleShot(0, ...)` without consuming the press/release from VTK, and
  suppressing the empty-view Visibility and particle probe menus); empty-view
  right-click remains reserved for the Visibility menu. Preserve moved anchors
  across rebuilds for the same config path, and clear them when the preview
  session closes or switches config.
- Left-clicking a rendered shape or oriented box should reveal its canonical
  config entry in the JSON editor. Pick the rendered actor, and only reveal
  after a click (not a drag); preserve annotation drag and click-to-reveal.
- Particle legend representation changes swap the mapper on the existing actor
  so particle visibility state survives. VTK 9.3's Gaussian mapper requires
  direct RGBA colors; mapped scalar colors can crash during rendering. Preserve
  the color transfer function for the scalar bar when converting particle
  values to RGBA.
- Live/replay updates should reuse particle, time-overlay, and scalar-bar actors:
  update particle inputs and labels in place, rendering once per frame batch.
  Remove scalar bars only when field coloring is disabled or unavailable.
- Animation exports share the results frame collector: order solver snapshots
  by each body's VTP TimeValue, align by frame index, and hold the last frame
  of shorter body sequences. Exclude relaxation snapshots.
- In Cycles preview exports, `surface:<body>` controls geometry independently
  of particles: surface visibility defaults to false when particles are shown.
  Do not treat a hidden surface as a hidden particle body. Exercise this with a
  real Blender render and check scene contents and pixels, not just file output.
- Reused off-screen VTK plotters need an explicit render after updating frame
  actors and before each subsequent screenshot. Test image changes, not just
  screenshot calls; video-only temporary PNGs must not be reported as saved.
- `ParticleVisibility` keeps each body's visibility, representation, opacity,
  field, and clipping across replacement actors and frame updates in the same
  scene; a new scene resets these choices. Palette and rescale settings are
  shared by variable name and scalar/vector type across bodies. One scalar bar
  is shared per variable and its title omits the body name. Default ranges use
  the largest available scaling reference for that variable, and
  current-range rescaling pools finite data extrema across matching bodies
  (vector magnitudes for vectors), not the current mapper range or scaling
  reference.
- Keep particle legend entries, swatch-color updates, and row hit-testing on
  the same configured-body order helper (fluids, solids, then continuum
  bodies); do not independently sort those body names. Test mixed-category,
  non-alphabetical configurations in both headless and desktop coverage.
- In the persistent shell preview, use the resolved config path as the scene
  identity for particle display choices. Rebuilding or editing the config at
  that path must not reset particle controls; switching paths starts a new
  scene and restores defaults.
  Clipping is display-only, applies to particle mappers only, and follows actor
  replacements and representation changes. The Qt event filter maps widget
  coordinates to VTK legend/color-bar coordinates and preserves right-drag.
  When opening a particle probe from a right-click, defer the popup until after
  the release event and let that release reach VTK; consuming it after VTK saw
  the press leaves the interactor in an active dolly/zoom state.
  Palette and range changes must update both the particle mapper and its scalar
  bar. Parent particle context menus to the top-level Qt window, not the native
  VTK child widget: Qt can otherwise reject the menu's transient parent on Windows.
- When changing runtime behavior, inspect the CLI, desktop session, and
  visualization test call sites. Prefer focused tests in
  `tests/test_visualization.py` and `tests/runtime/test_desktop.py` as
  appropriate.

## Key conventions

### `ConfigVisualizer` responsibilities
- Resolve spatial dimension / view mode.
- Populate plotter with shapes, oriented boxes, constraints, observers, and annotations.
- Keep rendering robust when PyVista or mesh assets are unavailable.
- Support screenshot output via `screenshot_path` parameter on `preview()`.
- Rebuild geometry on each preview run and refresh the shape-bounds cache from the builder.
- For shell `preview --with-particles`, transfer the generated `SPHSimulation`
  and its temporary runtime config to `_ShellPreviewRuntime`. The runtime keeps
  both alive through `replay --relaxation`, `initialize-simulation`, and
  `continue-to-run`. Play `_ite_` relaxation snapshots after particle preview;
  stop that timer before showing initialized solver output.
  `initialize-simulation` calls `buildSimulation()` and `initializeSimulation()`
  and displays the initialized body-state snapshots; `continue-to-run` calls
  `run()` without reinitializing.
- `continue-to-run` runs the solver in a worker thread and, for a Qt-backed
  persistent preview, uses a GUI-thread timer to refresh each body's latest
  complete VTP snapshot every 75 ms. It uses `ResultCatalog` and
  `refresh_particle_actors`, does not queue stale live frames, and stops
  polling when the solver thread ends.
- Live simulation playback and plain `replay` exclude `_ite_` snapshots;
  `replay --relaxation` selects only `_ite_` snapshots and does not require
  a completed simulation. Plain replay is available after a continued run ends,
  even if the solver failed, so partial snapshots can be inspected. Both read
  the shared output directory, which can contain older files of the same kind.
- Show replay controls during automatic relaxation playback. Keep their mode
  selector in sync with shell replay commands; disable unavailable sequences
  and pause and show the first step when switching in the GUI. A GUI switch
  must not discard the retained simulation or interrupt a running solver.
- Other shell commands release the retained simulation and delete its temporary
  runtime config. Replacing a preview also releases the previous simulation
  and config before adopting a newly generated one.
- Treat each temporary runtime config as an owned resource: record its path
  immediately after creation, close the file before cleanup, and remove it on
  failure or when its simulation is discarded or finishes. Transfer ownership
  explicitly when retaining a particle simulation; report cleanup failures.

### Persistent preview runtime responsibilities
- `_ShellPreviewRuntime` is implemented in
  `sphinxsim/visualization/preview_runtime.py` and manages the interactive
  preview across shell commands.
- Keep plotter/window state, preview refresh decisions, hover observers, and
  particle animation/playback lifecycle in the runtime; keep scene construction
  in `ConfigVisualizer`.
- Preserve its CLI re-export from `sphinxsim.cli` unless all callers and tests
  are deliberately migrated together.

### Annotation functions
Keep annotation formatting centralized in `annotations.py`:
- `body_label(...)`
- `oriented_box_label(...)`
- `observer_label(...)`
- `body_constraint_label(...)`
- `gravity_label(...)`

Guidelines:
- Use compact, readable multiline labels.
- Keep display fields stable to avoid test churn.

### Color palette
Use fixed semantic color constants in `preview.py` for element classes (fluid, solid, continuum, region, observer, constraint, etc.).

## Body constraints rendering pattern
For each constraint nested under `continuum_bodies` or `solid_bodies` (and applicable project `extra_constraints`):
- Build labels with `body_constraint_label(...)`, passing the owning body name for nested constraints.
- If constraint has a valid `region` referencing an oriented box:
  - render region overlay (wireframe style, constraint color).
  - place label at overlay center.
- Else:
  - resolve target body shape by name.
  - place label at body mesh center when mesh is available.

## 2D rendering notes
- 2D mode should use orthographic XY-style view behavior.
- Keep controls and camera defaults consistent with dimension inference.
- Ensure labels and overlays remain legible in planar mode.

## Screenshot output
`preview()` accepts an optional `screenshot_path` parameter:
- When provided, forces off-screen rendering (`off_screen = True`).
- Calls `plotter.screenshot(str(screenshot_path))` instead of `plotter.show()`.
- No interactive window is opened.
- CLI exposes this via `--screenshot FILE` / `-s FILE` on both direct and shell `preview` commands.
- Shell mode parses `--screenshot`/`-s` from the input line and passes it through `argparse.Namespace` to `cmd_preview`.
- On success, CLI prints `📸 Screenshot saved to: {path}`.

## Testing playbook
Use `tests/test_visualization.py`.

0. Run pytest tasks that share the same repository/temp environment serially.
- Do not launch multiple pytest commands in parallel: the configured shared
  pytest temporary root can be removed or reused by concurrent runs, causing
  unrelated `tmp_path` setup failures such as `FileNotFoundError`.
- Run one test command to completion before starting the next. If separate
  suites need independent parallel runs, first give each invocation a distinct
  `--basetemp` directory and ensure those directories are not shared.

1. Label unit tests
- Validate generated text content for each annotation function.
- Prefer strict substring assertions for critical fields.

2. Preview rendering tests
- Use mocked PyVista objects and fake plotter methods.
- Fake plotters returning actors must retain them like a real renderer, especially
  when testing address-based picking; collected actors can reuse addresses.
- Assert rendering flow does not raise.
- Assert expected plotting calls when behavior is deterministic.

3. Screenshot tests
- Mock plotter must expose `screenshot()` method and `window_size` attribute.
- Use `__getattr__` fallback on mock plotter to absorb arbitrary method calls (e.g. `add_axes`, `show_grid`, `add_radio_button_widget`).
- Assert `plotter.screenshot()` is called when `screenshot_path` is set, and `plotter.show()` is called otherwise.
- Assert `off_screen` is forced on when `screenshot_path` is provided.
- CLI tests should verify `--screenshot`/`-s` flag passes the path through `argparse.Namespace`.
- Shell tests should verify `--screenshot`/`-s` parsing from the input line.

4. Config validation-aware fixtures
- Build test config via `SimulationConfig(**data)`.
- Respect schema requirements:
  - region oriented box requires `half_size` and `transform`.
  - simbody constraints require `config.restart`.

5. Shell particle-preview continuation
- Shell command-routing tests should control whether stdin is interactive and
  isolate workspace startup. A real Qt window may emit its close signal during
  `close()`, causing cleanup to run again; verify resource cleanup separately
  rather than asserting a terminal-dependent number of discard calls.
- Mock startup preview rendering in shell tests that mock `subprocess.Popen`:
  the patch also affects the preview geometry worker, which can otherwise wait
  indefinitely for a fake process. Cover both interactive and noninteractive
  stdin when startup behavior differs.
- Test that `initialize-simulation` calls `buildSimulation()` and
  `initializeSimulation()`, displays the initial snapshots without running,
  and that `continue-to-run` then calls `run()` on the same simulation.
- Test that the retained temporary runtime config remains available through the
  continued run and is deleted afterward.
- Test that another shell command releases the retained simulation instead of
  allowing it to survive into a later workflow.
- Test that `continue-to-run` uses a fixed 75 ms refresh interval and rejects
  the removed `--refresh-interval` option.
- Mock the GUI timer and VTP reader when testing live refresh. Do not mutate
  PyVista/VTK actors from the solver worker thread; timer callbacks own actor
  updates on the Qt GUI thread.

6. Particle legend and color-bar controls
- Use `tests/test_visualization.py` for mapper, rendered output and replay
  coverage. Verify per-body state across replacement actors and scene changes.
- Use `tests/test_particle_visibility.py` with `SPHINXSIM_DESKTOP_TESTS=1`
  and a real Qt/VTK display for menu hit testing, right-drag and both shell and
  Workbench surfaces. Linux desktop CI provides Xvfb; on Windows use the
  native Qt platform rather than the offscreen plugin for these menu tests.

## Common failure patterns
- Missing import in local `annotations` import block inside `_populate_plotter`.
- Invalid oriented box schema in tests (`center/normal/radius` used for region type).
- Simbody test configs missing restart section.
- Mismatch between expected label text and annotation formatter.
- Mock plotter missing methods called by `preview()` (e.g. `add_axes`, `show_grid`, `add_radio_button_widget`). Use `__getattr__` fallback returning a no-op lambda to avoid whack-a-mole.
- Mock plotter missing `window_size` attribute — this is a property access, not a method call, so `__getattr__` won't catch it. Set it as a class attribute.

## Implementation checklist
When adding a new visualization element:
1. Add or extend schema model/validation if needed.
2. Add annotation helper in `annotations.py`.
3. Add render block in `_populate_plotter` with semantic color constant.
4. Update legend entries.
5. Add label tests and preview tests.
6. Run visualization test file.

When adding output modes (e.g. screenshot, animation):
1. Add parameter to `preview()` method.
2. Wire CLI flag in `cmd_preview()` (direct command subparser).
3. Wire shell-mode parsing in the shell `preview` handler.
4. Update mock plotter classes in tests with `__getattr__` fallback and any needed class attributes.
5. Add tests for the new output path.
6. Update `docs/visualization.md` and `docs/cli-usage.md`.
7. Run visualization test file.

## Verification command
From repo root:

```bash
.venv/bin/python -m pytest tests/test_visualization.py -v
```
