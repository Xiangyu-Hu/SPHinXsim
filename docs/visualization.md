# Visualization & Blender Cycles Rendering

SPHinXsim provides two complementary visualization layers:

1. **Interactive Qt/PyVista Preview & Inspector**: Pre-run geometry, boundary-condition annotations, particle generation/relaxation, live solver VTP streaming (`--watch`, `continue-to-run`), docked JSON property editing, and particle styling.
2. **High-Quality Blender Cycles & Scene Bundles**: Isolated, path-traced scientific rendering (`--renderer cycles`) and portable `scene.json` + `.bin` bundle export (`--save-bundle`) that work across workstations and headless compute nodes.

---

## Requirements

* **Interactive preview & VTK screenshots**: Install the `visualization` extra (`pyvista`, `pyvistaqt`, `matplotlib`, `vtk`):
  ```bash
  python -m pip install -e ".[visualization]"
  ```
  (`PySide6` and `qtpy` are installed with base `sphinxsim`.)
* **Headless results without Qt**: Install the `results` extra (`vtk`, `manifold3d`).
* **Compiled C++ bindings (`_sphinxsys_core_2d` / `_sphinxsys_core_3d`)**: Required for `buildGeometries()` and `generateParticles()`.
* **Blender Cycles rendering (`--renderer cycles`)**: Install [Blender](https://www.blender.org/) 3.6 LTS or 4.x+ and ensure `blender` is on `PATH` (or set `SPHINXSIM_BLENDER_EXECUTABLE=/path/to/blender`, or pass `--blender PATH`). GPU backends (`OPTIX`, `CUDA`, `HIP`, `ONEAPI`, `METAL`) and OpenImageDenoise (`OIDN`) are probed automatically with CPU fallback.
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

In the Qt-backed shell Preview and desktop session:

* Hovering an annotation enlarges it.
* Clicking an annotation reveals and selects the matching entry in the docked property tree (expanding ancestors and clearing the filter if needed). *(These annotation-to-tree links are not currently connected in the Workbench.)*
* Right-clicking an annotation opens **Show annotation** to toggle its visibility. Drag a label to reposition it within the projected bounds of its annotated object. Visibility and position are retained when the same preview is rebuilt.

### Two-Tier Geometry Strategy

1. **VTP geometry (preferred)**: Passes the configuration to `SPHSimulation.buildGeometries()`, which writes `Shape<Name>.vtp` files under `.build-temp/preview_geometry/output/` for exact meshes (rotations, multipolygons, STL/OBJ meshes).
2. **Bounds fallback**: For shapes that do not emit VTP meshes (notably boolean `complex_shape` compositions), the visualizer queries `getShapeBounds()` from C++ and renders axis-aligned bounds for constituent sub-shapes.

| Shape Type | VTP Written by C++? |
| --- | --- |
| `bounding_box` | Yes |
| `box` (with transform/rotation) | Yes |
| `expanded_box` | Yes |
| `multipolygon` (2D) | Yes |
| `triangle_mesh` (3D) | Yes |
| `complex_shape` | No (sub-shapes rendered via bounds) |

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
```

* `run --with-animation` runs `preview --with-particles`, `initialize-simulation`, and `continue-to-run` in one command.
* `replay --relaxation` replays `_ite_` particle-relaxation frames while preserving the retained simulation instance before `initialize-simulation`.
* `continue-to-run` always renders each body's latest complete VTP file (skipping intermediate backlog frames and retrying incomplete writes on the next 75 ms tick).

---

## JSON Editor Menus

Both the Qt-backed shell Preview (**Simulation Properties** dock) and [AI Workbench](workbench.md) provide a searchable **Setting / Value** property tree.

In the shell Preview dock, two action menus sit above the tree:

* **Simulation ▾**: **Generate particles**, **Initialize simulation**, **Continue to run**, **Replay animation**.
* **Render ▾**: **Render with Cycles…**, **Render fluid surface with Cycles…**, **Export Cycles scene bundle…** (capturing the live camera, hidden bodies, clip planes, active `Color by` field, palette, and rescale range).

### Right-Click Context Menu

Right-click any tree row for typed actions (unavailable items are dimmed):

| Action | Behavior |
| --- | --- |
| **Copy value** | Copy a field or object as JSON. |
| **Paste value** | Paste a compatible JSON value (or plain string for text fields); vector lengths are checked. |
| **Add property** / **Remove property** | Add an optional schema field or remove a non-required property. |
| **Add** / **Add as** | Append a list item (selecting variant type when polymorphic). |
| **Duplicate** / **Remove** / **Move up** / **Move down** | Manage list entries. |
| **Show annotation** / **Show visualization** | Toggle the bound preview annotation or mesh (available in shell Preview and desktop session). |

### Tree Header Menu, Undo & Saving

Click **Setting ▾** in the column header for **Expand**, **Collapse**, **Revert** (`Ctrl+Z`), and **Reload**.

* **Shell Preview**: Press `Ctrl+S` to validate, save (preserving JSON layout, numeric spelling, and LF/CRLF endings), and rebuild the scene.
* **Workbench**: Use **Validate**, **Preview draft** (visualizes valid unsaved edits), or **Save + Preview** (`Ctrl+S`).

---

## Particle Legend Context Menu

In the Qt-backed shell Preview or Workbench canvas, right-click (without dragging) a body's **Particles** legend entry:

* **Show particles**: Toggle visibility of that body's particle cloud without altering simulation outputs. A shared color legend remains visible while any matching visible body uses that variable.
* **Representation → Points / Sphere splats**: Render shaded circular splats with radius `0.5 * body_particle_spacing`. For solid bodies, particle spacing accounts for `particle_generation.bodies[].solid_body.refinement_to_global`; if global spacing is unspecified, radius is estimated from bounds/count.
* **Transparency → Opaque (0%) / 5% transparent**: Default is 5% transparent.
* **Clip particles → Enable clipping / Configure clip plane...**: Configure an independent per-body clip plane (origin, normal via **+X** / **+Y** / **+Z**, keep-opposite toggle). Clipping operates on particle centers; sphere splats remain whole.
* **Color by**: Choose **Body color** or any numeric scalar/vector point-data array (vectors color by magnitude) present in the solver VTP frames.
  * Right-click a visible color bar to pick **Color preset** (**Blue to red**, **Viridis**, **Grayscale**) or **Rescale** (**Current range** or **Prescribed range**).
  * Bodies using the same field name and scalar/vector type share one color legend, titled only with the variable name (and vector magnitude where applicable), plus the same preset and range. **Current range** uses finite values pooled across those bodies.
* **Vector arrows**: Overlay 3D directional arrow glyphs for any 2D/3D vector field (e.g. `Velocity`), scaled linearly with magnitude up to the scaling reference (or per-frame max) and bounded by a configurable multiple of the particle spacing (`3×` by default).
  * Choose **Arrow color → By magnitude** (sharing the variable's legend when available) or **Solid color**, and adjust max length multiplier or particle stride via **Arrow settings...**.
  * Arrows follow per-body **Clip particles** and remain visible even when **Show particles** is unchecked.

### Particle Scaling Metadata

Particle VTP files written by SPHinXsim store `Float64` field-data values named `ScalingReference_<variable>` (plus `ScalingReference_Position`). By default, scalar attributes use `[-reference, reference]` and vector magnitudes use `[0, reference]`, where the largest available reference for the same field and type is shared across bodies. Fields without a scaling reference default to `[0, 1]`. Particle values inside VTP files remain in physical units.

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

# Render all solver snapshots as an animation frame sequence
sphinxsim results case.json --output-dir runs/run_01 \
  --renderer cycles --frame all --screenshot renders/sequence

# Export a portable scene bundle on a headless cluster (no Blender required)
sphinxsim results case.json --output-dir runs/run_01 \
  --save-bundle ./cycles_bundle --color-by Pressure
```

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
