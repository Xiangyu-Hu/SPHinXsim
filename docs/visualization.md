# Visualization & Blender Cycles Rendering

SPHinXsim provides complementary visualization layers:

1. **Interactive Qt/PyVista Preview & Inspector**: Pre-run geometry, boundary-condition annotations, particle generation/relaxation, live solver VTP streaming (`--watch`, `continue-to-run`), docked JSON property editing, and particle styling.
2. **Interactive Time-Series Analysis**: In the shell, `plot` opens saved observer and reduced-quantity `.dat` recordings in a full-size tab alongside the spatial preview, without mixing their time axis into the 3D scene.
3. **High-Quality Blender Cycles & Scene Bundles**: Isolated, path-traced scientific rendering (`--renderer cycles`) and portable `scene.json` + `.bin` bundle export (`--save-bundle`) that work across workstations and headless compute nodes.

---

## Requirements

* **Interactive preview & VTK screenshots**: Install the `visualization` extra (`pyvista`, `pyvistaqt`, `matplotlib`, `vtk`):
  ```bash
  python -m pip install -e ".[visualization]"
  ```
  (`PySide6` and `qtpy` are installed with base `sphinxsim`.)
* **Headless results without Qt**: Install the `results` extra (`vtk`, `manifold3d`).
* **Animation video encoding (`--video FILE`)**: Install `ffmpeg` and ensure it is on `PATH`, or pass `--ffmpeg /path/to/ffmpeg`. This is required for both VTK and Blender Cycles MP4 output. PNG-only output remains available with `--sequence-dir DIR` and does not require `ffmpeg`.
* **Compiled C++ bindings (`_sphinxsys_core_2d` / `_sphinxsys_core_3d`)**: Required for `buildGeometries()` and `generateParticles()`.
* **Blender Cycles rendering (`--renderer cycles`)**: Install [Blender](https://www.blender.org/) 3.6 LTS or later and ensure `blender` is on `PATH` (or set `SPHINXSIM_BLENDER_EXECUTABLE=/path/to/blender`, or pass `--blender PATH`). `SPHINXSIM_CYCLES_DEVICE=AUTO` is the default: Blender 5+ automatically probes and uses a compatible GPU; older Blender releases default to CPU. Set it to `GPU` to force probing or `CPU` to disable GPU use. If a render-device or denoiser backend fails, the worker retries once on CPU without denoising.
* **Portable Cycles bundle export (`--save-bundle DIR`)**: Works with base `sphinxsim` alone—no Blender or PyVista installation required.

---

## Pre-Run Geometry & Boundary-Condition Preview

```bash
sphinxsim preview path/to/config.json
sphinxsim preview path/to/config.json --with-particles
sphinxsim preview path/to/config.json --screenshot preview.png
```

### Visual Elements

| Element | Visual Style | Default Color |
| --- | --- | --- |
| Fluid body shapes | Solid surface | Blue |
| Solid body shapes | Solid surface | Grey |
| Continuum body shapes | Solid surface | Amber |
| Other defined shapes | Wireframe | Green |
| Inlet / outlet oriented boxes | Wireframe + directional arrow glyphs | Red |
| Constraint region oriented boxes | Wireframe | Yellow |
| System domain bounding box | Wireframe | White (10% opacity) |
| Generated / solver particles | Points (optional sphere splats) | Per-body color or active field colormap |

Each shape and oriented box displays an annotation summarizing its material parameters, boundary condition type/speed/pressure, or constraints, and a gravity indicator appears in the lower-left corner when `gravity` is configured.
The preview coordinate grid labels each axis with an SI length unit chosen for the scene bounds (for example, **mm** for millimetre-scale geometry). Tick values are scaled to that unit and formatted to two significant digits, keeping small coordinate values visible without exposing floating-point noise.

Preview checks the AABBs of each pair of configured bodies, ignoring pairs
where one box fully contains the other. For other intersecting boxes, it reports
a warning when the largest shared-axis extent is at most one global particle
spacing, or an error when it is larger. The diagnostic appears in the preview
status bar and on CLI stderr; it does not prevent the preview from opening.
This is a bounding-box check, so overlapping boxes can be reported even when
the actual body geometries do not intersect. When spacing is derived from a
characteristic length or first-shape particle count, the configured
length/count values are used.

In the Qt-backed shell Preview, desktop session, and Workbench:

* Hovering an annotation enlarges it.
* Clicking an annotation reveals and selects the matching entry in the docked property tree (expanding ancestors and clearing the filter if needed; in Workbench, switches to **JSON Editor → Properties** during draft preview).
* Right-clicking a gravity, oriented-box, or observer annotation (or its 3D arrow, box, or observer points) opens a context menu summarizing its settings and providing **Edit in JSON editor** to jump to its configuration entry.
* Clicking a rendered shape, oriented box, gravity arrow, or observer point also reveals and selects its corresponding JSON entry, expanding collapsed ancestors as needed.
* Drag a label to reposition it within the projected bounds of its annotated object. Position is retained when the same preview is rebuilt. Labels associated with a body, shape, or region follow that item's toggle in the view's **Visibility** context menu. The JSON editor does not provide per-actor visibility controls.

## Composite surfaces and offset references

The visibility list distinguishes reference surfaces, empty geometry and
unavailable surfaces, including auxiliary shapes. Hover an unavailable item to
read its native diagnostic; an enabled checkbox alone does not mean a surface
could be drawn.

`complex_shape` exports the final filled region in 2D and the final boundary
mesh in 3D for ordered union/subtraction of disjoint or strictly contained
components. Internal union faces are omitted; subtraction cavities have inward
facing boundary triangles. The 2D path reuses the native polygon operations and
hole-aware triangulator. The 3D path selects component mesh boundaries without
volumetric sampling or a mandatory C++ VTK dependency.

Partially intersecting, touching, coincident, open or inconsistently oriented
3D component surfaces are not supported by this exporter. Relation checks have
bounded work; unsupported or over-budget surfaces produce a diagnostic rather
than a misleading mesh. Display failure does not change the solver geometry or
cancel particle generation. This is not a general CAD validator or repair tool.

`extrude_shape` means a surface offset, not directional CAD extrusion. Its
preview shows the **original reference surface**, with the resolved offset
thickness and direction. The original shape name remains stable. Positive
thickness expands, negative thickness contracts, and `"boundary"` resolves to
four particle spacings. Finite integer and floating-point thickness values are
accepted; numeric strings, booleans and arbitrary strings are rejected.
The configuration compiler also accepts explicit length quantities such as
`{"value": 10, "unit": "cm"}` for thickness. `expanded_box` instead enlarges
a box on each side and must not be substituted for a general normal offset.

Actual offset geometry still comes from the existing level-set particle
generation/relaxation algorithm. A composite depending on an offset also displays
an explicitly labelled construction reference; for example,
`extrude(STL) - STL` is not presented as a resolved wall mesh. Use particle preview
to inspect the actual wall. This change does not accelerate level-set generation.

The build writes `geometry-surfaces.json` beside the `Shape<Name>.vtp` files.
Entries use `representation: "actual"`, `"reference"` or `"unsupported"`, with
an optional diagnostic `message`, offset `original`/`thickness`, or `empty: true`
for a resolved empty region. Coordinates and thickness use the existing physical
length scaling. Copy this metadata together with the VTPs when consuming native
geometry outside the preview; a VTP filename alone cannot certify a final offset
surface. `actual` describes the input mesh representation, not a guarantee of
physical accuracy or an exact analytic curved surface.

Runtime geometry export preserves these optional fields. Reference surfaces are
excluded from solid-penetration checks and reported as unavailable for that
check. Legacy output without the metadata remains readable under its previous
contract; it does not become newly certified by the absence of a reference flag.

### Visibility

In the persistent Qt preview, right-click an empty area of the view to open the
**Visibility** context menu. It has an individual toggle for each body,
auxiliary shape and oriented box, plus an **Axes and grid** toggle. Hiding an
item also hides its associated in-scene annotations. Construction-only inputs
are initially hidden when a final body uses them; they remain available in the
menu. Plain PyVista windows provide per-item checkboxes instead. Screenshot
mode does not add these interactive controls. The legend names each fluid,
solid, and continuum body in category order, preserving each category's
configuration order; body colors still follow their existing visual categories. Particle-mode entries use the
same body order for the bodies with generated particles. When particle
snapshots are displayed, geometry surfaces start hidden but remain available in
the menu to turn on individually. Right-click a body entry to toggle its
particles and independently enable that body's geometry.

Refreshing the same resolved configuration path in the persistent shell preserves
camera and display choices by stable shape, region, and body name, including
across edits to the JSON at that path. New items receive defaults; choices for
items no longer present have no effect. Loading a different resolved path starts
with default display choices, even if its filename or contents match. A spatial
dimension change selects the appropriate default camera. Visibility does not
edit the configuration, regenerate particles or affect computation. In particle
mode, geometry and particle visibility are independent. Particle display choices
remain in effect across refreshes and live actor replacements for the same path.

### Reproducible hollow-container example

```bash
sphinxsim preview examples/surface_visualization/hollow-box.json
sphinxsim preview examples/surface_visualization/hollow-box.json --screenshot hollow-box.png
```

The example subtracts an explicitly defined inner box from an outer box. Its
hollow surface is independent of offset references. In the persistent window,
hide `Liquid` to inspect the cavity and toggle `InspectionRegion` to verify that
the region and its label disappear together. Use `--with-particles` separately to
inspect particle distribution; it can take longer than geometry preview.

### Native geometry sources

1. **VTP geometry (preferred)**: Passes the configuration to `SPHSimulation.buildGeometries()`, which writes `Shape<Name>.vtp` files under `.build-temp/preview_geometry/output/` for exact meshes (rotations, multipolygons, STL/OBJ meshes).
2. **Bounds fallback**: Primitive shapes without a VTP can use the C++ bounds. Derived shapes require a native surface.

| Shape Type | VTP Written by C++? |
| --- | --- |
| `bounding_box` | Yes |
| `box` (with transform/rotation) | Yes |
| `expanded_box` | Yes |
| `multipolygon` (2D) | Yes |
| `triangle_mesh` (3D) | Yes |
| `complex_shape` | Yes for supported disjoint or strictly contained components |

If geometry generation fails or a shape produces neither a VTP mesh nor bounds, `preview` exits with an explicit error instead of displaying a misleading partial scene.

---

## Live Watching & Interactive Shell Controls

### Disk & VTP Watching (`--watch`)

```bash
sphinxsim preview path/to/config.json --watch
sphinxsim preview path/to/config.json --watch --watch-output-dir runs/run_01
```

* External edits to `config.json` (from your IDE, `sphinxsim ask`, `update`, or `agent promote`) automatically reload the property tree and refresh the 3D scene whenever the editor has no unsaved local changes.
* If the editor has unsaved local edits, your draft is preserved and a status notice is shown.
* When `--watch-output-dir` is given (or when running `run --output-dir` / `run --detach` inside `sphinxsim shell` while `--watch` is active), new solver VTP frames stream onto the canvas automatically.

### Shell Interactive Preview & Replay Lifecycle

Inside `sphinxsim shell`, `preview` opens a persistent Qt window and returns control to the prompt:

```text
sphinxsim> load case.json
sphinxsim> preview --with-particles   # generates particles & replays _ite_ relaxation frames
sphinxsim> initialize-simulation      # builds/initializes retained instance & shows t=0
sphinxsim> continue-to-run            # runs solver & polls latest VTP per body every 75 ms
sphinxsim> replay                     # replays simulation frames, including output from failed runs
sphinxsim> plot                       # opens recorded .dat series beside the spatial view
```

* `run --with-animation` runs `preview --with-particles`, `initialize-simulation`, and `continue-to-run` in one command. After a successful run, the shell adds a **Time Series** tab when `.dat` recordings are available but leaves the current view selected; users can switch to the new tab or run `plot` to open it immediately.
* `replay --relaxation` replays `_ite_` particle-relaxation frames while preserving the retained simulation instance before `initialize-simulation`.
* The replay toolbar appears during automatic relaxation playback and after an animated run. Its **Simulation / Particle relaxation** selector switches between available saved sequences, pauses playback, and displays the first step. Unavailable sequences are disabled; simulation replay requires a finished run. Use the play/pause, step, slider, and loop controls for either sequence. The shell replay commands select and play their respective sequences as before.
* Both sequences use the shared output directory, which may contain older matching snapshots. The mode selector does not isolate snapshots from a particular run.
* `continue-to-run` always renders each body's latest complete VTP file (skipping intermediate backlog frames and retrying incomplete writes on the next 75 ms tick).
* `plot [--output-dir DIR]` opens completed observer and reduced-quantity `.dat` recordings in a **Time Series** tab that fills the main preview area. Switch to **3D Preview** to return to geometry and particles. The JSON editor dock is hidden while using these full-view tabs; restore it from **Simulation → View → Properties**. The command defaults to the current shell run's output directory; if no preview window is open, it creates the Qt preview host. This command does not tail files while a simulation runs.
* In **Investigation → Manage runs**, enable **Overlay matching variables on shared axes** before choosing **Time series** to plot each same-named variable from selected runs together. Curves retain their own time samples; without the option, files remain in separate plots.
* The preview workspace has **Simulation**, **Investigation**, and **Help** top-level menus. Use **Simulation → Project** to load a project/configuration; Preview, Run Simulation, Render, configuration, and view actions are grouped in the **Simulation** menu. Investigation actions are available when the workspace is launched from `sphinxsim shell` with a loaded configuration.
* The shell preview window creates its tab host before displaying the VTK viewport. The 3D view stays mounted while time-series tabs are added, so switching views does not replace the active render window.
* In **Time Series**, Matplotlib's navigation toolbar occupies the top toolbar position used by the camera controls; the camera-position and replay toolbars are hidden. Returning to **3D Preview** restores the previous camera/replay toolbar visibility.
* The full tab-header strip, including unused space to the right of the tabs, uses the dark preview background.
* `results --plot-time-series [FILE]` remains the headless-friendly PNG export path. Both interactive plots and exported PNGs use a high-contrast dark theme and the `visualization` extra (`matplotlib`).

---

## JSON Editor Menus

Both the Qt-backed shell Preview (**Simulation Properties** dock) and [AI Workbench](workbench.md) provide a searchable **Setting / Value** property tree.
Observer positions are editable as bracketed vectors, such as `[0.1, 0.2]`;
the enclosing positions list can still contain multiple points.

In the shell Preview dock, two action menus sit above the tree:

* **Preview ▾**: **With geometry** displays the configuration geometry;
  **With particles** generates and displays particles.
* **Run Simulation ▾**: **Run** generates particles when there is no matching
  retained simulation, initializes only if needed, then starts the simulation;
  **Initialize only** builds and initializes the retained solver state. Use
  **Run** again to start an initialized simulation.
* **Render ▾**: **Render with Cycles…**, **Render fluid surface with Cycles…**, **Export Cycles scene bundle…** (capturing the live camera, hidden bodies, clip planes, active `Color by` field, palette, and rescale range).

Replay is controlled separately from the Simulation menu. Once simulation
snapshots are available, the replay toolbar appears paused; it does not start
playing automatically. Use **Play / Pause**, the step buttons, the loop toggle,
or the step slider to choose whether and how to replay.

### Right-Click Context Menu

Right-click any tree row for typed actions (unavailable items are dimmed):

| Action | Behavior |
| --- | --- |
| **Copy value** | Copy a field or object as JSON. |
| **Paste value** | Paste a compatible JSON value (or plain string for text fields); vector lengths are checked. |
| **Add property** / **Remove property** | Add an optional schema field or remove a non-required property. |
| **Add** / **Add as** | Append a list item (selecting variant type when polymorphic). |
| **Duplicate** / **Remove** / **Move up** / **Move down** | Manage list entries. |

### Tree Header Menu, Undo & Saving

Click **Setting ▾** in the column header for **Expand**, **Collapse**, **Revert** (`Ctrl+Z`), and **Reload**.

* **Shell Preview**: Press `Ctrl+S` to validate, save (preserving JSON layout, numeric spelling, and LF/CRLF endings), and rebuild the scene.
* **Workbench**: Use **Validate**, **Preview draft** (visualizes valid unsaved edits), or **Save + Preview** (`Ctrl+S`).

---

## Particle Legend Context Menu

In the Qt-backed shell Preview or Workbench canvas, right-click (without dragging) a body's legend entry:

* **Show particles**: Toggle visibility of that body's particle cloud without altering simulation outputs. A shared color legend remains visible while any matching visible body uses that variable.
* **Show body geometry**: In particle previews where the body surface is available, toggle its geometry independently of the particles.
* **Representation → Points / Sphere splats**: Render shaded circular splats with radius `0.5 * body_particle_spacing`. For solid bodies, particle spacing accounts for `particle_generation.bodies[].solid_body.refinement_to_global`; if global spacing is unspecified, radius is estimated from bounds/count.
* **Transparency → Opaque (0%) / 5% transparent**: Default is 5% transparent.
* **Clipping → Enable particle clipping / Enable body geometry clipping / Configure clip plane...**: Configure one per-body clip plane (origin, normal via **+X** / **+Y** / **+Z**, keep-opposite toggle). Particle and geometry clipping are enabled independently. Particle clipping operates on particle centers; sphere splats remain whole. Geometry clipping cuts the body's surface mesh.
* **Threshold view...**: Select a numeric scalar field and inclusive minimum/maximum values to show only particles in that range. The filter applies to this body only and composes with clipping. Select **Clear threshold** in the same menu to restore all particles.
* **Color by**: Choose **Body color** or any numeric scalar/vector point-data array (vectors color by magnitude) present in the solver VTP frames.
  * Right-click a visible color bar to pick **Color preset** (**Blue to red**, **Viridis**, **Grayscale**) or **Rescale** (**Current range** or **Prescribed range**).
  * Bodies using the same field name and scalar/vector type share one color legend, titled only with the variable name (and vector magnitude where applicable), plus the same preset and range. **Current range** uses finite values pooled across those bodies.
* **Vector arrows**: Overlay 3D directional arrow glyphs for any 2D/3D vector field (e.g. `Velocity`), scaled linearly with magnitude up to the scaling reference (or per-frame max) and bounded by a configurable multiple of the particle spacing (`3×` by default).
  * Choose **Arrow color → By magnitude** (sharing the variable's legend when available) or **Solid color**, and adjust max length multiplier or particle stride via **Arrow settings...**.
  * Arrows follow per-body particle clipping and remain visible even when **Show particles** is unchecked.

Right-click a particle in the viewport (not the legend or color bar) to open a
value list for the picked point. It includes the body, `OriginalID` when
available, position, and numeric scalar or 2D/3D vector point-data values. This
is a direct particle pick, not an interpolation; displayed values correspond
to the currently visible particle data, including any active threshold or clip.

### Particle Scaling Metadata

Particle VTP files written by SPHinXsim store `Float64` field-data values named `ScalingReference_<variable>` (plus `ScalingReference_Position`). By default, scalar attributes use `[-reference, reference]` and vector magnitudes use `[0, reference]`, where the largest available reference for the same field and type is shared across bodies. Fields without a scaling reference default to `[0, 1]`. Particle values inside VTP files remain in physical units.

## Recorded Time-Series Plots

Observation and reduced-quantity recorders configured in the simulation JSON
write `.dat` histories. Plot those saved results through the same results
operation used by the CLI and agent:

```bash
sphinxsim results case.json --output-dir runs/run_01 --plot-time-series
# Or select the PNG path explicitly
sphinxsim results case.json --output-dir runs/run_01 \
  --plot-time-series plots/dam_break_series.png
```

By default, the chart is written to `time_series.png` in the output directory.
Each `.dat` file gets its own subplot, with time on the x-axis and one line per
data column. This keeps unrelated quantities or units on separate axes. Only
series already recorded by the JSON configuration are plotted; the chart
feature does not define a second set of observables. The optional
`results_summary` agent operation accepts the same workspace-relative output
path as `plot_time_series` and returns the PNG for visual inspection. Plotting
requires `matplotlib` from the `visualization` extra.

---

## High-Quality Ray-Traced Rendering with Blender Cycles

Both `sphinxsim results` and `sphinxsim preview` (as well as `results_summary` and `results_render` MCP tools and the shell **Render ▾** menu) support Blender Cycles via an isolated binary **Scene Bundle** (`scene.json` + content-addressed `.bin` buffers). Because `bpy` is never imported into the SPHinXsim process, there are no Python or native library conflicts.

### CLI Examples

```bash
# Ray-trace analytical particle spheres colored by Velocity magnitude
sphinxsim results case.json --output-dir runs/run_01 \
  --renderer cycles --screenshot velocity_cycles.png \
  --color-by Velocity --samples 128 --resolution 1920x1080

# Smooth refractive fluid surface via Geometry Nodes + transparent alpha + .blend output
sphinxsim results case.json --output-dir runs/run_01 \
  --renderer cycles --fluid-surface --transparent-bg \
  --screenshot dam_break_water.png --save-blend dam_break.blend

# Render all solver snapshots as an animation frame sequence (VTK or Cycles)
sphinxsim results case.json --output-dir runs/run_01 \
  --renderer vtk --frame all --screenshot renders/sequence

# Fast interactive-quality animation using VTK/PyVista (requires ffmpeg)
sphinxsim results config.json --output-dir run_01 --renderer vtk \
  --video animation-vtk.mp4 --fps 30

# High-quality ray-traced animation using Blender Cycles (requires Blender + ffmpeg)
sphinxsim results config.json --output-dir run_01 --renderer cycles \
  --video animation-cycles.mp4 --fps 30

# Keep the PNG sequence as well as the encoded video
sphinxsim results config.json --output-dir run_01 --renderer cycles \
  --frame all --sequence-dir rendered_frames --video animation.mp4

# Export a portable scene bundle on a headless cluster (no Blender required)
sphinxsim results case.json --output-dir runs/run_01 \
  --save-bundle ./cycles_bundle --color-by Pressure
```

For both renderers, solver snapshots are ordered by each body's VTP
`TimeValue` and aligned by frame index. A body with fewer frames holds its last
frame for the remainder of the sequence; relaxation snapshots are excluded.
`--frame all --screenshot` writes a directory of PNGs (a `.png` suffix is
removed from the directory name). Video-only rendering uses temporary PNGs,
which are deleted after encoding; add `--sequence-dir` to retain them.

Multi-frame Cycles animation renders have no process timeout. The 900-second
timeout remains for single-frame Cycles renders so a stalled individual image
does not wait indefinitely.

### Cycles Visual Parity

* **Camera**: Maps VTK `(camera_position, focal_point, view_up)` and vertical frustum (`sensor_fit="VERTICAL"`) 1-to-1 to Cycles (`ORTHO` for 2D, `PERSP` for 3D). While an interactive shell preview window is open, `preview --renderer cycles -s out.png` captures the live camera and clip/visibility state.
* **Particles & Surfaces**: Uses native Cycles `PointCloud` analytical BVH spheres (`radius = 0.5 * particle_spacing`, with `Mesh to Points` fallback on Blender 3.6 LTS) and `Attribute → Map Range → ColorRamp → Principled BSDF` shaders. With `--fluid-surface`, `fluid_bodies` use procedural `Points to Volume → Volume to Mesh` refractive water shaders.
* **Walls, Lighting & HUD**: Enclosing solid walls use translucent acrylic shaders so interior particles stay illuminated, paired with studio lighting, a ground shadow catcher, and a 2D Qt colorbar/timestamp HUD (`--no-overlay` to omit).

---

## Python API

```python
from pathlib import Path
import json
from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.visualization.preview import ConfigVisualizer

config_path = Path("my_config.json")
config = SimulationConfig(**json.loads(config_path.read_text()))

viz = ConfigVisualizer(config, project_root=Path("."), config_path=config_path)
viz.preview(title="My setup")               # interactive window
viz.preview(screenshot_path="preview.png")  # off-screen PNG

print(viz.used_cpp_geometry, viz.used_cpp_bounds)
```

Standalone label helpers in `sphinxsim.visualization.annotations` (`body_label`, `oriented_box_label`, `gravity_label`) can also be used without PyVista.
