# Visualization

SPHinXsim includes a pre-run configuration visualizer that renders your simulation
setup — geometries, bodies, boundary conditions, and physics annotations — before
the expensive C++ solver starts.  This lets you catch setup mistakes early and build
an intuitive picture of what the simulation will run.

## Requirements

PyVista is required:

```bash
pip install sphinxsim[visualization]
```

For responsive persistent preview in interactive shell mode, install
`pyvistaqt` with a Qt binding backend:

```bash
pip install pyvistaqt PySide6
# alternatively: pip install pyvistaqt PyQt5
```

The compiled C++ extension (`_sphinxsys_core_2d` or `_sphinxsys_core_3d`) is
required for preview geometry generation. The preview always attempts to build
VTP meshes first and automatically falls back to cached shape bounds when VTP
files are not produced for a basic shape. Derived shapes never fall back to a
bounding box: an unavailable surface is reported explicitly.

## What it shows

| Element | Visual style | Colour |
|---|---|---|
| Fluid body shapes | Solid surface | Blue |
| Solid body shapes | Solid surface | Grey |
| Continuum body shapes | Solid surface | Amber |
| Other defined shapes | Wireframe | Green |
| Inlet/Outlet oriented boxes | Wireframe | Red |
| Constraint region oriented boxes | Wireframe | Yellow |
| System domain bounding box | Wireframe | White (10 % opacity) |
| Generated particles (`--with-particles`) | Points | White (per-body colour) |

Each shape and oriented box is labelled with an annotation that includes:

- **Body shapes**: material type, density, sound speed, thermal boundary type (when applicable).
- **Oriented boxes**: BC type (emitter, bi-directional), inflow speed or pressure, and particle-relaxation constraints targeting that oriented box.
- **Gravity**: shown in the lower-left corner when a gravity vector is defined.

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

The persistent Qt preview has a **Visibility** dock with an individual checkbox
for each body, auxiliary shape and oriented box. Hiding an item also hides its
associated in-scene annotations. Construction-only inputs are initially hidden
when a final body uses them; they remain available in the dock. Plain PyVista
windows provide per-item checkboxes instead. Screenshot mode does not add these
interactive controls.

Refreshing the same configuration in the persistent window preserves camera and
visibility choices by stable shape/region name. New items receive defaults;
loading another configuration starts fresh choices. Visibility does not edit the
configuration, regenerate particles or affect computation. In particle mode,
body checkboxes control their particles without resurrecting hidden geometry.
Live particle updates preserve those choices as actors are replaced.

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

## CLI usage

### Basic preview (direct command)

```bash
sphinxsim preview path/to/config.json
```

This opens an interactive PyVista window showing the geometry.  The original
JSON file is passed directly to the C++ `SPHSimulation` — it is the single
source of truth, no intermediate copy is written.

### Preview with generated particles

```bash
sphinxsim preview path/to/config.json --with-particles
```

Also runs particle generation (`generateParticles()`) and overlays the latest
generated particle cloud for each particle-generation body.  This is opt-in
because particle generation can be expensive.

When particles are shown:

- Regular body shapes are hidden to keep the view clear.
- Oriented boxes, constraints, observers, gravity, and all annotations remain visible.
- One particle cloud is rendered per body, using the highest step VTP file
  (`BodyName_<step>.vtp` or `BodyName_ite_<step>.vtp`).
- A small label shows the body name and step number for each particle cloud.

This is useful for verifying particle distribution and spacing before running
the full simulation.

### Off-screen rendering

```bash
sphinxsim preview path/to/config.json --off-screen
```

Renders to an off-screen buffer instead of opening a window.  Intended for
automated testing or headless environments.

### Screenshot output

```bash
sphinxsim preview path/to/config.json --screenshot preview.png
# or equivalently:
sphinxsim preview path/to/config.json -s preview.png
```

Saves a screenshot of the preview to the specified file instead of opening an
interactive window.  This automatically enables off-screen rendering, so
`--off-screen` is implied and does not need to be passed separately.

Supported formats depend on your PyVista/VTK build, but typically include PNG,
JPEG, and TIFF.

```bash
sphinxsim preview path/to/config.json -s preview.png
📸 Screenshot saved to: preview.png
```

This is useful for:
- Generating preview images for reports or documentation.
- Batch-generating previews in CI pipelines.
- Headless environments where no display is available.

### Interactive shell

`preview` is available as a first-class shell command:

In shell mode, `preview` keeps a persistent window and returns control to the
shell prompt. Running `preview` again updates the existing window and rebuilds
geometry from the current config.

Notes:
- `preview --screenshot ...` is one-shot and does not use the persistent window.
- Persistent interactive mode relies on `pyvistaqt` plus a Qt backend (for
   example `PySide6` or `PyQt5`).
- In the Qt-backed persistent window, the full-height dark configuration editor on the right
  presents JSON fields as a searchable property tree: setting names on the
  left and editable value boxes on the right. It uses type-appropriate controls
  for booleans, numbers, and common enumerations. A change is saved only when
  you press `Ctrl+S`; it validates and atomically saves the currently loaded
  JSON file before rebuilding the preview. Running `preview` asks for
  confirmation before discarding unapplied editor changes. Loading a different
  configuration and running `preview` rebinds the editor to that file.
  If the persistent Preview window is closed, running `preview` again creates a
  fresh window and reattaches the editor.

```
sphinxsim> load config.json
✅ Loaded config from config.json

sphinxsim> preview
🖼  Building configuration preview for: .../config.json
   Building C++ geometry; bounds cache fallback will be used if VTP meshes are unavailable.
✅ Preview used C++ geometry (VTP meshes).

sphinxsim> preview --screenshot preview.png
🖼  Building configuration preview for: .../config.json
   Building C++ geometry; bounds cache fallback will be used if VTP meshes are unavailable.
✅ Preview used C++ geometry (VTP meshes).
📸 Screenshot saved to: preview.png

sphinxsim> preview --with-particles
🖼  Building configuration preview for: .../config.json
   Building C++ geometry; bounds cache fallback will be used if VTP meshes are unavailable.
   Particle generation overlay is enabled (--with-particles).
✅ Preview used C++ geometry (VTP meshes).

sphinxsim> continue-to-run --refresh-interval 10
✅ Simulation built
✅ Simulation initialized
🚀 Running simulation...
ℹ️ Preview checks for new snapshots every 10 seconds and plays each batch at up to 25 FPS.
✅ Simulation completed successfully!
```

For the full preview-and-animate workflow, load a JSON config and run:

```text
sphinxsim> run --with-animation
```

This performs `preview --with-particles` followed by `continue-to-run` on the
same generated simulation. Plain `run` remains unchanged. Once the animated
run or a manual `continue-to-run` completes, enter `replay` to play its
recorded particle snapshots again at up to 25 FPS:

```text
sphinxsim> replay
▶️ Replaying 100 particle frames at up to 25 FPS.
```

If needed, replay opens the regular configuration preview, preserving the
correct 2D/3D camera (including the orthographic XY view for 2D). Wait until
`continue-to-run` has finished before starting replay.

`preview` requires a config to be loaded first (via `load` or `generate`).

After `preview --with-particles`, the shell retains the generated-particle
`SPHSimulation` instance and its temporary runtime config for one immediate
`continue-to-run`. This continues the same instance through
`buildSimulation()`, `initializeSimulation()`, and `run()`, without generating
particles again. Any other shell command discards the retained instance and its
temporary config; use `run` when a fresh simulation from the saved config is
intended.

`continue-to-run` accepts an optional wall-clock refresh interval:

```text
sphinxsim> continue-to-run --refresh-interval 2.5
```

The default interval is `10` seconds and the value must be greater than zero.
At each interval, the preview collects all available body-state VTP snapshots
and plays them in sequence at up to 25 FPS. It then waits for another interval
before collecting the next batch, allowing slower simulations to produce
more output between playback batches. A snapshot is loaded only after its file
size and modification time remain stable across checks, avoiding reads while
the solver is still writing it. This uses `pyvistaqt` plus `PySide6` or
`PyQt5`; without a Qt-backed persistent preview, the simulation still
continues but the window cannot refresh its particles live.

## Python API

```python
from pathlib import Path
from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.visualization.preview import ConfigVisualizer
import json

config_path = Path("my_config.json")
config = SimulationConfig(**json.loads(config_path.read_text()))

viz = ConfigVisualizer(config, project_root=Path("."), config_path=config_path)
viz.preview()                     # opens interactive window
viz.preview(title="My setup")     # custom window title
viz.preview(screenshot_path="preview.png")  # save screenshot, no window
```

### `ConfigVisualizer` parameters

| Parameter | Type | Description |
|---|---|---|
| `config` | `SimulationConfig` | Validated Pydantic config object |
| `project_root` | `Path` | Root of the SPHinXsim project (locates `.build-temp/`) |
| `config_path` | `Path \| None` | Path to the original JSON file — passed directly to C++. Required for geometry rendering. |
| `off_screen` | `bool` | Render off-screen when `True` (default `False`) |

### `preview()` parameters

| Parameter | Type | Default | Description |
|---|---|---|---|
| `title` | `str` | `"SPHinXsim - Configuration Preview"` | Window title |
| `with_particles` | `bool` | `False` | Run particle generation and overlay latest particles per body. In shell persistent mode, enabling this always redraws the scene. |
| `screenshot_path` | `str \| Path \| None` | `None` | When set, saves a screenshot to this path instead of opening a window. Implies off-screen rendering. |

After rendering, the CLI reports which tier was used:
- `✅ Preview used C++ geometry (VTP meshes).`
- `ℹ️ Preview used C++ bounds fallback (no VTP meshes produced).`

### Inspecting which tier was used

```python
viz.preview()
print(viz.used_cpp_geometry)   # True if VTP meshes were rendered
print(viz.used_cpp_bounds)     # True if live C++ bounds were used
```

## Two-tier rendering strategy

### VTP geometry (preferred)

The visualizer always:

1. Passes your original JSON file directly to `SPHSimulation` (no copy written).
2. Calls `SPHSimulation.buildGeometries()` from the C++ extension.
3. The C++ builders write `Shape<Name>.vtp` files to `.build-temp/preview_geometry/output/`.
4. PyVista reads and renders those polygon meshes.

This gives **accurate geometry** — including rotations, boolean-composition results,
and imported triangle meshes.

### Bounds fallback

When VTP files are not produced, the visualizer queries `getShapeBounds()` from
the geometry builder and renders axis-aligned bounding boxes from the cached
shape bounds.

Both paths require the C++ extension.  If it is not installed, an `ImportError`
is raised with an install hint.

## Shape types and VTP availability

Not all shape types produce VTP files in the C++ builders.  Here is the
complete mapping:

| Shape type | VTP written by C++? |
|---|---|
| `bounding_box` | ✅ Yes |
| `box` (with transform/rotation) | ✅ Yes |
| `expanded_box` | ✅ Yes |
| `multipolygon` (2D) | ✅ Yes |
| `triangle_mesh` (3D) | ✅ Yes |
| `complex_shape` | ❌ No (boolean composition of named sub-shapes) |

`complex_shape` geometries are skipped in the VTP pass; their constituent
sub-shapes are rendered individually via Tier 2 bounds.

## Annotations module

The `sphinxsim.visualization.annotations` module provides standalone label
generators that can be used outside of PyVista:

```python
from sphinxsim.visualization.annotations import body_label, oriented_box_label, gravity_label

# Human-readable body summary
label = body_label("WaterBody", config)
# → "Fluid: WaterBody\nρ=1000.0\nc=10.0"

# Oriented box with BC annotation
ob = config.geometries.oriented_boxes[0]
label = oriented_box_label(ob, config)
# → "Inlet [in_outlet]\nBC → WaterBody: emitter v=1.5"

# Gravity vector
g = gravity_label(config)
# → "g = (0.0, -9.81)"  or None if not set
```

## Future work

The visualization module is intentionally minimal for this phase.  Planned extensions include:

- **SDF / level-set geometry**: rendering signed-distance-function shapes once those are added to the geometry builder.
- **Initial condition colouring**: colour-mapping particle regions by their initial temperature, velocity, or density.
- **BC arrow glyphs**: directional arrows for inflow/outflow boundaries.
- **Embedded notebook support**: inline rendering for Jupyter environments.

## See also

- [CLI Usage](cli-usage.md) for the full command reference
- [Installation](installation.md) for build requirements including VTK/PyVista
