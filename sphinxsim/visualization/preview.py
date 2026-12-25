"""Pre-run simulation configuration visualizer.

Renders an interactive 3-D (or 2-D) preview of the simulation setup —
geometries, boundary conditions and body annotations — from a validated
:class:`~sphinxsim.config.schemas.SimulationConfig`.

Two rendering modes are supported, tried in order:

VTP mode (preferred)
    The C++ ``buildGeometries()`` stage is invoked and the resulting
    ``Shape<Name>.vtp`` polygon meshes are loaded and displayed by PyVista.
    The lightweight C++ ``GeometryBuilder`` is used for this stage.

C++ bounds cache
    When VTP files are not produced, accurate bounding boxes are queried
    directly from the geometry builder via ``getShapeBounds()`` and reused
    for preview rendering.

The C++ extension (``_sphinxsys_core_2d`` or ``_sphinxsys_core_3d``) must
be installed.  If it is not found an :class:`ImportError` is raised with
a clear install hint.
"""

from __future__ import annotations

import colorsys
import itertools
import json
import math
import sys
import tempfile
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sphinxsim.bindings.loader import load_sphinxsys_core_nd
from sphinxsim.config.schemas import parse_angle_expression


# Gravity arrow length is always one fifth of the displayed model height.
# Oriented-box directional arrows scale with each box's characteristic size and
# cap at 75% of the gravity arrow length so they remain smaller than gravity.
GRAVITY_ARROW_LENGTH_RATIO = 1.0 / 5.0
ORIENTED_BOX_ARROW_SIZE_FACTOR = 0.8
ORIENTED_BOX_ARROW_MAX_GRAVITY_RATIO = 0.75
PREVIEW_MAIN_VIEWPORT_WIDTH = 0.76
PREVIEW_MAIN_BACKGROUND = (0.09, 0.10, 0.12)
PREVIEW_SIDEBAR_BACKGROUND = (0.12, 0.14, 0.17)
PREVIEW_TEXT_COLOUR = (0.90, 0.92, 0.95)
PREVIEW_AXIS_COLOUR = (0.55, 0.59, 0.64)
PREVIEW_GRAVITY_TEXT_COLOUR = (0.30, 0.82, 0.85)


def _remove_temporary_file(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        warnings.warn(
            f"Could not remove temporary preview config {path}: {exc}",
            RuntimeWarning,
            stacklevel=2,
        )


if TYPE_CHECKING:
    from sphinxsim.config.schemas import (
        BodyConstraintConfig,
        OrientedBoxConfig,
        ShapeConfig,
        SimulationConfig,
    )


# ---------------------------------------------------------------------------
# Colour palette
# ---------------------------------------------------------------------------

# Colours assigned per body category so users instantly see what is what.
_FLUID_COLOUR = (0.20, 0.53, 0.85)       # blue
_FLUID_COLOURS = (
    _FLUID_COLOUR,
    (0.90, 0.42, 0.20),  # orange
    (0.20, 0.68, 0.45),  # green
    (0.62, 0.38, 0.78),  # purple
    (0.88, 0.72, 0.18),  # gold
    (0.18, 0.67, 0.73),  # teal
)
_SOLID_COLOUR = (0.48, 0.48, 0.48)       # grey
_CONTINUUM_COLOUR = (0.78, 0.42, 0.05)   # amber
_UNKNOWN_COLOUR = (0.60, 0.80, 0.40)     # green (shapes not in any body list)
_INLET_OUTLET_COLOUR = (0.85, 0.20, 0.20)  # red
_REGION_COLOUR = (0.85, 0.70, 0.10)        # yellow
_OBSERVER_COLOUR = (0.93, 0.13, 0.93)      # magenta — observer positions
_CONSTRAINT_COLOUR = (0.93, 0.55, 0.13)     # orange — body constraint regions
_GRAVITY_COLOUR = (0.00, 0.48, 0.50)        # dark cyan — gravity direction arrow
_PARTICLE_POINT_SIZE = 5
_PARTICLE_DEFAULT_OPACITY = 0.95


def format_body_overlap_diagnostics(
    diagnostics: list[dict[str, Any]],
) -> str:
    """Return a concise status-bar message for body AABB overlaps."""
    messages = []
    for item in diagnostics:
        severity = str(item["severity"]).upper()
        overlap = f'{float(item["overlap"]):g}'
        if item.get("spacing") is None:
            comparison = "particle spacing unavailable"
        else:
            comparison = f'particle spacing {float(item["spacing"]):g}'
        messages.append(
            f'{severity}: {item["body_a"]} / {item["body_b"]} overlap '
            f'{overlap} length units ({comparison})'
        )
    return " | ".join(messages)


def print_body_overlap_diagnostics(diagnostics: list[dict[str, Any]]) -> None:
    """Write overlap warnings/errors to stderr without failing preview."""
    for item in diagnostics:
        icon = "❌" if item["severity"] == "error" else "⚠️"
        print(f"{icon} {format_body_overlap_diagnostics([item])}", file=sys.stderr)


def _axis_display_options(bounds: Any) -> dict[str, Any]:
    """Return axis labels and tick ranges in a readable SI length unit."""
    options: dict[str, Any] = {"fmt": "%.2g"}
    try:
        values = tuple(float(value) for value in bounds)
    except (TypeError, ValueError):
        return options
    if len(values) != 6 or not all(math.isfinite(value) for value in values):
        return options

    magnitude = max(abs(value) for value in values)
    scale = 1.0
    exponent = 0
    while magnitude and magnitude * scale < 0.1 and exponent > -9:
        scale *= 1000.0
        exponent -= 3
    while magnitude * scale >= 1000.0 and exponent < 6:
        scale /= 1000.0
        exponent += 3

    unit = {-9: "nm", -6: "um", -3: "mm", 0: "m", 3: "km", 6: "Mm"}[exponent]
    options.update(
        xtitle=f"X ({unit})",
        ytitle=f"Y ({unit})",
        ztitle=f"Z ({unit})",
        axes_ranges=tuple(value * scale for value in values),
    )
    return options


def _particle_label(body_name: str) -> str:
    return body_name


def _ordered_body_names(
    config: "SimulationConfig", body_names: set[str]
) -> list[str]:
    configured_bodies = [
        *config.fluid_bodies,
        *config.solid_bodies,
        *config.continuum_bodies,
    ]
    ordered_names = [
        body.name for body in configured_bodies if body.name in body_names
    ]
    known_names = {body.name for body in configured_bodies}
    ordered_names.extend(sorted(body_names - known_names))
    return ordered_names


def _oriented_box_direction(
    ob: "OrientedBoxConfig", config: "SimulationConfig"
) -> tuple[float, float, float] | None:
    """Return the unit 3-D reference direction (+x after transform or normal) of *ob*."""
    if ob.type.value == "boundary" or ob.normal is not None:
        if ob.normal is None:
            return None
        vec = [float(v) for v in ob.normal]
        mag = math.hypot(*vec)
        if not math.isfinite(mag) or mag <= 0.0:
            return None
        nx, ny = vec[0] / mag, vec[1] / mag
        nz = vec[2] / mag if len(vec) >= 3 else 0.0
        return (nx, ny, nz)

    transform = ob.transform
    if transform is None and ob.primitive is not None:
        prim = next(
            (p for p in config.geometries.primitives if p.name == ob.primitive),
            None,
        )
        if prim is not None:
            transform = prim.transform
    if transform is None:
        return None

    theta = float(parse_angle_expression(transform.rotation_angle))
    if not math.isfinite(theta):
        return None
    if len(transform.translation) == 2:
        return (math.cos(theta), math.sin(theta), 0.0)

    if transform.rotation_axis is None:
        return (1.0, 0.0, 0.0)
    ax, ay, az = (float(c) for c in transform.rotation_axis[:3])
    axis_norm = math.hypot(ax, ay, az)
    if not math.isfinite(axis_norm) or axis_norm <= 0.0:
        return (1.0, 0.0, 0.0)
    ux, uy, uz = ax / axis_norm, ay / axis_norm, az / axis_norm
    c = math.cos(theta)
    s = math.sin(theta)
    one_minus_c = 1.0 - c
    dx = c + one_minus_c * ux * ux
    dy = one_minus_c * ux * uy + s * uz
    dz = one_minus_c * ux * uz - s * uy
    d_norm = math.hypot(dx, dy, dz)
    if d_norm <= 0.0:
        return (1.0, 0.0, 0.0)
    return (dx / d_norm, dy / d_norm, dz / d_norm)


def _oriented_box_characteristic_size(
    ob: "OrientedBoxConfig", config: "SimulationConfig", mesh: Any = None
) -> float:
    """Return a characteristic span for *ob* to scale its directional arrow."""
    if ob.type.value == "boundary":
        if ob.radius is not None and math.isfinite(ob.radius) and ob.radius > 0.0:
            return 2.0 * float(ob.radius)
        if ob.surface_half_size is not None:
            spans = [
                2.0 * float(h)
                for h in ob.surface_half_size
                if math.isfinite(h) and float(h) > 0.0
            ]
            if spans:
                return min(spans)
    else:
        half_size = ob.half_size
        if half_size is None and ob.primitive is not None:
            prim = next(
                (p for p in config.geometries.primitives if p.name == ob.primitive),
                None,
            )
            if prim is not None:
                half_size = prim.half_size
        if half_size is not None:
            spans = [
                2.0 * float(h)
                for h in half_size
                if math.isfinite(h) and float(h) > 0.0
            ]
            if spans:
                return float(math.prod(spans) ** (1.0 / len(spans)))

    if mesh is not None:
        try:
            bx = [float(v) for v in mesh.bounds]
            if len(bx) == 6:
                extents = [
                    abs(bx[1] - bx[0]),
                    abs(bx[3] - bx[2]),
                    abs(bx[5] - bx[4]),
                ]
                active = [e for e in extents if math.isfinite(e) and e > 0.0]
                if active:
                    return float(math.prod(active) ** (1.0 / len(active)))
        except Exception:
            pass
    return 0.0


def proxy_observer_names(config: "SimulationConfig") -> set[str]:
    """Return names of configured Proxy observers (triangle-mesh outputs)."""
    return {
        observer.name
        for observer in getattr(config, "observers", ())
        if getattr(observer, "type", None) == "Proxy"
    }


def _body_colour(body_name: str, config: "SimulationConfig") -> tuple[float, float, float]:
    for index, b in enumerate(config.fluid_bodies):
        if b.name == body_name:
            if index < len(_FLUID_COLOURS):
                return _FLUID_COLOURS[index]
            hue = (index * 0.618033988749895) % 1.0
            return colorsys.hsv_to_rgb(hue, 0.68, 0.92)
    for b in config.solid_bodies:
        if b.name == body_name:
            return _SOLID_COLOUR
    for b in config.continuum_bodies:
        if b.name == body_name:
            return _CONTINUUM_COLOUR
    if body_name in proxy_observer_names(config):
        return _OBSERVER_COLOUR
    return _UNKNOWN_COLOUR


def _legend_entries_for_config(
    config: "SimulationConfig",
    particle_body_names: set[str] | None = None,
) -> list[tuple[str, tuple[float, float, float]]]:
    """Return name-and-colour legend entries in configured body order."""
    entries: list[tuple[str, tuple[float, float, float]]] = []
    seen: set[tuple[str, tuple[float, float, float]]] = set()
    particle_names = particle_body_names or set()
    configured_names = {
        body.name
        for body in (
            *config.fluid_bodies,
            *config.solid_bodies,
            *config.continuum_bodies,
        )
    }
    ordered_names = _ordered_body_names(
        config, particle_names if particle_names else configured_names
    )

    for body_name in ordered_names:
        label = _particle_label(body_name) if particle_names else body_name
        key = (label, _body_colour(body_name, config))
        if key not in seen:
            entries.append(key)
            seen.add(key)

    return entries


def _draw_legend(
    plotter: Any,
    entries: list[tuple[str, tuple[float, float, float]]],
    *,
    theme: str | None = None,
) -> Any:
    from sphinxsim.ui.theme import get_theme

    tokens = get_theme(theme)
    remove_legend = getattr(plotter, "remove_legend", None)
    if callable(remove_legend):
        try:
            remove_legend()
        except Exception:
            pass
    legend = plotter.add_legend(
        [(label, [int(c * 255) for c in colour], "rectangle") for label, colour in entries],
        size=(0.28, 0.10),
        bcolor=tokens.viewport_sidebar_bg,
        border=False,
        loc="upper left",
        background_opacity=0.88,
    )
    if legend is not None:
        try:
            legend.SetBackgroundColor(*tokens.viewport_sidebar_bg)
        except Exception:
            pass
        try:
            text_property = legend.GetEntryTextProperty()
            text_property.SetFontSize(5)
            text_property.SetBold(False)
            text_property.SetColor(tokens.viewport_text_color)
        except AttributeError:
            pass
    return legend


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def _bounds_to_box(lower: list[float], upper: list[float]) -> Any:
    """Create a PyVista box mesh from lower/upper bounds."""
    import pyvista as pv  # type: ignore[import]

    if len(lower) == 2:
        # 2-D: extrude a thin slab so the box is still visible in 3-D view
        return pv.Box(
            bounds=(lower[0], upper[0], lower[1], upper[1], -0.01, 0.01)
        )
    return pv.Box(bounds=(lower[0], upper[0], lower[1], upper[1], lower[2], upper[2]))


# ---------------------------------------------------------------------------
# Main class
# ---------------------------------------------------------------------------

class ConfigVisualizer:
    """Visualize a simulation configuration before running the solver.

    Parameters
    ----------
    config:
        Validated :class:`~sphinxsim.config.schemas.SimulationConfig`.
    project_root:
        Root of the SPHinXsim project (used to locate temporary build files).
    config_path:
        Path to the original JSON config file.  Passed directly to
        :class:`SPHSimulation` — the file is the single source of truth.
        Required for C++ geometry building; if omitted no shapes are rendered.
    off_screen:
        When *True*, render to an off-screen buffer instead of opening a
        window.  Useful for testing.
    """

    def __init__(
        self,
        config: "SimulationConfig",
        project_root: Path,
        *,
        config_path: Path | None = None,
        off_screen: bool = False,
        output_root: Path | None = None,
        keep_existing_output: bool = False,
        visibility: dict[str, bool] | None = None,
    ) -> None:
        self.config = config
        self.project_root = Path(project_root)
        self.config_path = Path(config_path) if config_path is not None else None
        self.off_screen = off_screen
        self.visibility = visibility if visibility is not None else {}
        self._visibility_items: dict[str, str] = {}
        self._visibility_actors: list[tuple[Any, tuple[str, ...]]] = []
        self._visibility_filter: Any | None = None
        self._annotation_visibility: dict[int, bool] = {}
        self._surface_representations: dict[str, Any] = {}
        self.particle_visibility = None
        self._particle_actors: dict[str, Any] = {}
        self.output_root = Path(output_root) if output_root is not None else None
        self.keep_existing_output = keep_existing_output

        self._vtp_dir: Path | None = None
        self._shape_bounds_cache: dict[str, Any] | None = None
        self._scene_bounds: tuple[float, ...] | None = None
        self._axes_actor: Any | None = None
        self._grid_actor: Any | None = None
        self.body_overlap_diagnostics: list[dict[str, Any]] = []
        self._missing_shape_geometry: list[str] = []
        self._annotation_label_actors: list[dict[str, Any]] = []
        self._preview_pick_paths: dict[str, str] = {}
        self._body_shape_actors: dict[str, Any] = {}
        self._body_shape_meshes: dict[str, Any] = {}
        self._body_geometry_clippers: dict[str, Any] = {}
        self._body_geometry_planes: dict[str, Any] = {}
        self.legend_actor: Any = None
        self._particle_simulation: Any | None = None
        self._particle_runtime_config_path: Path | None = None

    def _spatial_dim(self) -> int:
        """Return the spatial dimension (2 or 3) inferred from the config.

        Checks multiple vector fields in order of reliability so the correct
        binding module is selected even when ``system_domain`` is absent.
        """
        geo = self.config.geometries

        # Most reliable: system_domain explicitly declares the bounding box.
        if geo.system_domain is not None:
            return len(geo.system_domain.lower_bound)

        # Top-level gravity vector.
        if self.config.gravity is not None:
            return len(self.config.gravity)

        # Simbody planar constraints are an explicit 2-D signal.
        for body in (*self.config.continuum_bodies, *self.config.solid_bodies):
            for constraint in body.constraints:
                if constraint.type.value == "simbody":
                    if (constraint.mobilized_body or "").lower() == "planar":
                        return 2
                    if constraint.velocity is not None:
                        return len(constraint.velocity)

        # Walk shapes: bounding_box / box / expanded_box carry explicit vectors.
        for shape in geo.shapes:
            for vec in (shape.lower_bound, shape.upper_bound, shape.half_size):
                if vec is not None:
                    return len(vec)
            if shape.transform is not None:
                return len(shape.transform.translation)

        # Referenced shapes can carry all dimension evidence in primitives.
        for primitive in geo.primitives:
            for vec in (primitive.lower_bound, primitive.upper_bound, primitive.half_size, primitive.center):
                if vec is not None:
                    return len(vec)
            if primitive.transform is not None:
                return len(primitive.transform.translation)

        # Walk oriented boxes: center / normal / half_size.
        for ob in geo.oriented_boxes:
            for vec in (ob.center, ob.normal, ob.half_size):
                if vec is not None:
                    return len(vec)
            if ob.transform is not None:
                return len(ob.transform.translation)

        return 3  # safe default — 3-D module handles most cases

    @property
    def used_cpp_geometry(self) -> bool:
        """Whether the most recent preview used C++-generated VTP geometry."""
        return self._vtp_dir is not None

    @property
    def used_cpp_bounds(self) -> bool:
        """Whether the most recent preview cached C++ shape bounds."""
        return self._shape_bounds_cache is not None

    @property
    def annotation_label_actors(self) -> list[dict[str, Any]]:
        """Label actors created by the latest preview population pass."""
        return list(self._annotation_label_actors)

    def _show_grid(self, plotter: Any, color: Any) -> None:
        """Display scene axes with SI-scaled coordinate labels."""
        self._grid_actor = plotter.show_grid(
            font_size=10,
            color=color,
            bold=False,
            use_3d_text=False,
            **_axis_display_options(self._scene_bounds),
        )
        self._apply_axes_grid_visibility()

    def _add_axes(self, plotter: Any) -> None:
        """Add the orientation axes and apply the current display visibility."""
        self._axes_actor = plotter.add_axes()
        self._apply_axes_grid_visibility()

    def _apply_axes_grid_visibility(self) -> None:
        visible = self.visibility.get("axes:grid", True)
        for actor in (self._axes_actor, self._grid_actor):
            set_visibility = getattr(actor, "SetVisibility", None)
            if callable(set_visibility):
                set_visibility(visible)

    def _set_axes_grid_visibility(self, visible: bool) -> None:
        self.visibility["axes:grid"] = bool(visible)
        self._apply_axes_grid_visibility()

    def _particle_spacing(self, shape_bounds: dict[str, tuple[float, ...]]) -> float | None:
        resolution = self.config.geometries.global_resolution
        if resolution is None:
            return None
        spacing = resolution.particle_spacing
        if spacing is not None:
            return float(spacing)

        count = resolution.characteristic_length_particles
        characteristic_length = next(
            (
                float(dimension.value)
                for dimension in (self.config.characteristic_dimensions or [])
                if dimension.name.value == "Length"
            ),
            None,
        )
        if count is not None and characteristic_length is not None:
            return characteristic_length / count

        count = resolution.first_shape_size_particles
        shapes = self.config.geometries.shapes
        if count is not None and shapes:
            first_bounds = shape_bounds.get(shapes[0].name)
            if first_bounds is not None:
                dimension_count = self._spatial_dim()
                extents = [
                    first_bounds[index * 2 + 1] - first_bounds[index * 2]
                    for index in range(dimension_count)
                ]
                if extents and all(math.isfinite(value) and value > 0 for value in extents):
                    return max(extents) / count
        return None

    def _find_body_overlaps(
        self, shape_bounds: dict[str, tuple[float, ...]]
    ) -> list[dict[str, Any]]:
        body_names = [
            body.name
            for body in (
                *self.config.fluid_bodies,
                *self.config.solid_bodies,
                *self.config.continuum_bodies,
            )
        ]
        bounds_by_body: dict[str, tuple[float, ...]] = {}
        for name in body_names:
            raw_bounds = shape_bounds.get(name)
            if raw_bounds is None:
                continue
            try:
                values = tuple(float(value) for value in raw_bounds)
            except (TypeError, ValueError):
                continue
            if len(values) == 6 and all(math.isfinite(value) for value in values):
                bounds_by_body[name] = values
        if self._shape_bounds_cache is not None:
            for name in body_names:
                if name in bounds_by_body or name not in self._shape_bounds_cache:
                    continue
                try:
                    lower, upper = self._shape_bounds_cache[name]
                    values = tuple(
                        value
                        for axis in range(3)
                        for value in (
                            float(lower[axis]) if axis < len(lower) else 0.0,
                            float(upper[axis]) if axis < len(upper) else 0.0,
                        )
                    )
                except (IndexError, TypeError, ValueError):
                    continue
                if all(math.isfinite(value) for value in values):
                    bounds_by_body[name] = values

        spacing = self._particle_spacing(shape_bounds)
        dimension_count = self._spatial_dim()
        diagnostics: list[dict[str, Any]] = []
        for (body_a, bounds_a), (body_b, bounds_b) in itertools.combinations(
            bounds_by_body.items(), 2
        ):
            a_contains_b = all(
                bounds_a[axis * 2] <= bounds_b[axis * 2]
                and bounds_a[axis * 2 + 1] >= bounds_b[axis * 2 + 1]
                for axis in range(dimension_count)
            )
            b_contains_a = all(
                bounds_b[axis * 2] <= bounds_a[axis * 2]
                and bounds_b[axis * 2 + 1] >= bounds_a[axis * 2 + 1]
                for axis in range(dimension_count)
            )
            if a_contains_b or b_contains_a:
                continue
            extents = [
                min(bounds_a[axis * 2 + 1], bounds_b[axis * 2 + 1])
                - max(bounds_a[axis * 2], bounds_b[axis * 2])
                for axis in range(dimension_count)
            ]
            if not extents or any(extent <= 0.0 for extent in extents):
                continue
            overlap = max(extents)
            diagnostics.append(
                {
                    "body_a": body_a,
                    "body_b": body_b,
                    "overlap": overlap,
                    "spacing": spacing,
                    "severity": "error"
                    if spacing is not None and overlap > spacing
                    else "warning",
                }
            )
        return diagnostics

    def _register_visibility(self, actor: Any, *keys: str) -> None:
        if actor is not None and keys:
            self._visibility_actors.append((actor, keys))
            self._apply_actor_visibility(actor, keys)

    @property
    def preview_pick_paths(self) -> dict[str, str]:
        """Return rendered shape and oriented-box actor addresses and config paths."""
        return dict(self._preview_pick_paths)

    def _register_preview_pick_target(
        self, actor: Any, config_path: tuple[str | int, ...]
    ) -> None:
        get_address = getattr(actor, "GetAddressAsString", None)
        if callable(get_address):
            self._preview_pick_paths[get_address("")] = ".".join(
                str(part) for part in config_path
            )

    def _apply_actor_visibility(self, actor: Any, keys: tuple[str, ...]) -> None:
        actor.SetVisibility(
            self._annotation_visibility.get(id(actor), True)
            and all(self.visibility.get(key, True) for key in keys)
        )

    def set_annotation_visibility(self, actor: Any, visible: bool) -> None:
        keys = next((keys for item, keys in self._visibility_actors if item is actor), ())
        if keys:
            self._annotation_visibility[id(actor)] = bool(visible)
        else:
            actor.SetVisibility(bool(visible))
            return
        self._apply_actor_visibility(actor, keys)

    def replace_visibility_actor(self, previous: Any, actor: Any, *keys: str) -> None:
        self._visibility_actors = [(item, group) for item, group in self._visibility_actors if item is not previous]
        annotation_visible = self._annotation_visibility.pop(id(previous), None)
        if actor is not None and annotation_visible is not None:
            self._annotation_visibility[id(actor)] = annotation_visible
        self._register_visibility(actor, *keys)

    def register_particle_actor(self, body_name: str, actor: Any) -> None:
        self.replace_visibility_actor(self._particle_actors.get(body_name), actor, f"shape:{body_name}")
        self._particle_actors[body_name] = actor

    def set_body_geometry_clipping(
        self,
        body_name: str,
        enabled: bool,
        origin: tuple[float, float, float],
        normal: tuple[float, float, float],
        inverted: bool,
    ) -> None:
        actor = self._body_shape_actors.get(body_name)
        mesh = self._body_shape_meshes.get(body_name)
        if actor is None or mesh is None:
            return

        mapper = actor.GetMapper()
        if not enabled:
            mapper.SetInputData(mesh)
            mapper.Modified()
            self._body_geometry_clippers.pop(body_name, None)
            self._body_geometry_planes.pop(body_name, None)
            return

        from vtkmodules.vtkCommonDataModel import vtkPlane
        from vtkmodules.vtkFiltersCore import vtkClipPolyData

        plane = self._body_geometry_planes.get(body_name)
        clipper = self._body_geometry_clippers.get(body_name)
        if plane is None or clipper is None:
            plane = vtkPlane()
            clipper = vtkClipPolyData()
            clipper.SetInputData(mesh)
            clipper.SetClipFunction(plane)
            self._body_geometry_planes[body_name] = plane
            self._body_geometry_clippers[body_name] = clipper

        plane.SetOrigin(*origin)
        plane.SetNormal(*normal)
        clipper.SetInsideOut(not inverted)
        clipper.Update()
        mapper.SetInputConnection(clipper.GetOutputPort())
        mapper.Modified()

    def set_visibility(self, key: str, visible: bool) -> None:
        """Change display only; the configuration and particle state are untouched."""
        self.visibility[key] = bool(visible)
        if key == "axes:grid":
            self._apply_axes_grid_visibility()
            return
        for actor, keys in self._visibility_actors:
            if key not in keys:
                continue
            self._apply_actor_visibility(actor, keys)
        if self.particle_visibility is not None and key.startswith("shape:"):
            self.particle_visibility.refresh_body_visibility(key.removeprefix("shape:"))

    def install_visibility_controls(self, plotter: Any) -> None:
        """Install per-item visibility toggles in a view context menu."""
        try:
            from qtpy import QtCore, QtWidgets
        except ImportError:
            QtCore = QtWidgets = None
        if QtWidgets is not None and isinstance(plotter, QtWidgets.QWidget):
            widget = plotter

            class VisibilityMenuFilter(QtCore.QObject):
                def __init__(filter_self) -> None:
                    super().__init__(widget)
                    filter_self.pressed = None
                    filter_self.menu = None

                def _view_is_empty(filter_self, position: Any) -> bool:
                    from sphinxsim.visualization.particle_visibility import widget_display_coords

                    coords = widget_display_coords(
                        widget, getattr(plotter, "render_window", None), position
                    )
                    renderers = getattr(plotter, "renderers", None)
                    if coords is None or renderers is None or len(renderers) == 0:
                        return False
                    particle_visibility = self.particle_visibility
                    if particle_visibility is not None:
                        x, y = coords
                        if (
                            particle_visibility.body_at(x, y) is not None
                            or particle_visibility.scalar_bar_at(x, y) is not None
                        ):
                            return False
                    annotation_target_at = getattr(
                        widget, "_sphinxsim_annotation_context_target_at", None
                    )
                    if (
                        callable(annotation_target_at)
                        and annotation_target_at(position) is not None
                    ):
                        return False
                    from vtkmodules.vtkRenderingCore import vtkPropPicker

                    picker = vtkPropPicker()
                    picked = picker.Pick(*coords, 0, renderers[0])
                    return not picked or picker.GetViewProp() is None

                def _show_menu(filter_self, global_position: Any) -> None:
                    if filter_self.menu is not None:
                        filter_self.menu.close()
                        filter_self.menu.deleteLater()
                    menu = QtWidgets.QMenu(widget.window())
                    menu.setObjectName("sphinxsim-visibility-context-menu")
                    for key, label in self._visibility_items.items():
                        action = menu.addAction(label)
                        action.setObjectName("sphinxsim-visibility-" + key)
                        action.setCheckable(True)
                        action.setChecked(self.visibility.get(key, True))
                        representation = (
                            self._surface_representations.get(
                                key.removeprefix("surface:").removeprefix("shape:"), {}
                            )
                            if key.startswith(("shape:", "surface:"))
                            else {}
                        )
                        if representation.get("message"):
                            action.setToolTip(representation["message"])

                        def changed(visible: bool, item_key: str = key) -> None:
                            if item_key == "axes:grid":
                                self._set_axes_grid_visibility(visible)
                            else:
                                self.set_visibility(item_key, visible)
                            plotter.render()

                        action.toggled.connect(changed)
                    if not self._visibility_items:
                        menu.deleteLater()
                        return
                    filter_self.menu = menu
                    menu.popup(global_position)

                def eventFilter(filter_self, watched: Any, event: Any) -> bool:
                    event_type = event.type()
                    if event_type == QtCore.QEvent.Type.MouseButtonPress:
                        if event.button() == QtCore.Qt.MouseButton.RightButton:
                            is_empty = filter_self._view_is_empty(event.pos())
                            filter_self.pressed = (event.pos(), is_empty) if is_empty else None
                    elif (
                        event_type == QtCore.QEvent.Type.MouseButtonRelease
                        and event.button() == QtCore.Qt.MouseButton.RightButton
                        and filter_self.pressed is not None
                    ):
                        position, was_empty = filter_self.pressed
                        filter_self.pressed = None
                        clicked = (
                            was_empty
                            and filter_self._view_is_empty(event.pos())
                            and (event.pos() - position).manhattanLength()
                            <= QtWidgets.QApplication.startDragDistance()
                        )
                        if clicked:
                            global_position = widget.mapToGlobal(event.pos())
                            QtCore.QTimer.singleShot(
                                0,
                                lambda: filter_self._show_menu(global_position),
                            )
                    return False

            previous_filter = getattr(widget, "_sphinxsim_visibility_filter", None)
            if previous_filter is not None:
                widget.removeEventFilter(previous_filter)
                previous_menu = getattr(previous_filter, "menu", None)
                if previous_menu is not None:
                    previous_menu.close()
                    previous_menu.deleteLater()
                previous_filter.deleteLater()
            self._visibility_filter = VisibilityMenuFilter()
            widget._sphinxsim_visibility_filter = self._visibility_filter
            widget.installEventFilter(self._visibility_filter)
            return
        for index, (key, label) in enumerate(self._visibility_items.items()):
            def changed(value, key=key):
                self.set_visibility(key, value)
                plotter.render()
            y = 12 + index * 28
            plotter.add_checkbox_button_widget(changed, value=self.visibility[key], position=(12, y), size=20)
            plotter.add_text(label, position=(40, y + 2), font_size=9, color=PREVIEW_TEXT_COLOUR)

    def take_particle_simulation(self) -> tuple[Any, Path] | None:
        """Transfer a generated-particle simulation and its runtime config."""
        simulation = self._particle_simulation
        runtime_config_path = self._particle_runtime_config_path
        self._particle_simulation = None
        self._particle_runtime_config_path = None
        if simulation is None or runtime_config_path is None:
            _remove_temporary_file(runtime_config_path)
            return None
        return simulation, runtime_config_path

    def _discard_particle_simulation(self) -> None:
        simulation = self._particle_simulation
        self._particle_simulation = None
        if getattr(simulation, "_is_subprocess_simulation", False) is True:
            simulation.close()
        runtime_config_path = self._particle_runtime_config_path
        self._particle_runtime_config_path = None
        _remove_temporary_file(runtime_config_path)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def preview(
        self,
        *,
        title: str = "SPHinXsim - Simulation Workspace",
        screenshot_path: str | Path | None = None,
        with_particles: bool = False,
    ) -> None:
        """Render the configuration preview.

        Parameters
        ----------
        title:
            Window title.
        screenshot_path:
            When provided, save a screenshot of the render to this file path
            instead of opening an interactive window.  Forces off-screen
            rendering so the screenshot can be produced headlessly.
        with_particles:
            When *True*, also run ``generateParticles()`` and overlay generated
            particle clouds (latest step per body). This is optional because
            particle generation can be expensive.
        """
        try:
            import pyvista as pv  # type: ignore[import]
        except ImportError:
            raise ImportError(
                "PyVista is required for visualization.\n"
                "Install it with:  pip install sphinxsim[visualization]"
            ) from None

        ndim = self._spatial_dim()
        # Every preview run rebuilds the current geometry, then falls back to
        # the cached bounds if VTP meshes are unavailable.
        self._shape_bounds_cache = None
        vtp_dir: Path | None = None
        latest_particle_vtps: dict[str, Path] = {}
        vtp_dir = self._try_build_geometries(ndim, with_particles=with_particles)
        if with_particles:
            latest_particle_vtps = self._discover_latest_particle_vtps(vtp_dir)
        self._vtp_dir = vtp_dir
        if self.config_path is not None:
            self._ensure_shape_geometry_available(
                vtp_dir,
                allow_missing_geometry=bool(latest_particle_vtps),
            )

        # Screenshot mode implies off-screen rendering.
        off_screen = self.off_screen or screenshot_path is not None
        plotter = pv.Plotter(
            title=title,
            off_screen=off_screen,
            shape=(1, 2),
            border=False,
            window_size=(1400, 800),
        )
        self._configure_layout(plotter)
        self._draw_preview_sidebar(plotter)
        self._populate_plotter(plotter, vtp_dir, latest_particle_vtps)
        if self.config_path is not None:
            self._ensure_shapes_rendered()
        print_body_overlap_diagnostics(self.body_overlap_diagnostics)
        self._configure_layout(plotter)
        self._configure_default_view(plotter, ndim)
        from sphinxsim.ui.theme import get_theme

        tokens = get_theme()
        self._add_axes(plotter)
        self._show_grid(plotter, tokens.viewport_axis_color)

        # Some PyVista legend actors temporarily make their active renderer
        # current. Re-apply the split viewport and backgrounds immediately
        # before capture/show so the main canvas cannot inherit a black default.
        self._configure_layout(plotter)

        if screenshot_path is not None:
            plotter.screenshot(str(screenshot_path))
        else:
            self.install_visibility_controls(plotter)
            plotter.show()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def populate_existing_run(
        self, plotter: Any, output_dir: Path, *, include_sidebar: bool = True
    ) -> None:
        """Draw an existing run without invoking C++."""
        root = Path(output_dir)
        vtp_dir = root / "output" if (root / "output").is_dir() else root
        self._vtp_dir = vtp_dir
        plotter.clear()
        self._configure_layout(plotter)
        if include_sidebar:
            self._draw_preview_sidebar(plotter)
        self._populate_plotter(plotter, vtp_dir, {})
        self._configure_layout(plotter)
        self._configure_default_view(plotter, self._spatial_dim())
        from sphinxsim.ui.theme import get_theme

        tokens = get_theme()
        self._add_axes(plotter)
        self._show_grid(plotter, tokens.viewport_axis_color)
        self._configure_layout(plotter)

    def _configure_layout(self, plotter: Any) -> bool:
        """Configure the existing two-renderer preview layout, if available."""
        from sphinxsim.ui.theme import get_theme

        tokens = get_theme()
        renderers = getattr(plotter, "renderers", None)
        if renderers is None:
            return False
        try:
            if len(renderers) < 2:
                renderers[0].SetBackground(tokens.viewport_main_bg)
                renderers[0].SetViewport(0.0, 0.0, 1.0, 1.0)
                plotter.subplot(0, 0)
                return False
            try:
                plotter.set_background(tokens.viewport_main_bg)
            except AttributeError:
                pass
            renderers[0].SetBackground(tokens.viewport_main_bg)
            renderers[1].SetBackground(tokens.viewport_sidebar_bg)
            renderers[0].SetViewport(0.0, 0.0, PREVIEW_MAIN_VIEWPORT_WIDTH, 1.0)
            renderers[1].SetViewport(PREVIEW_MAIN_VIEWPORT_WIDTH, 0.0, 1.0, 1.0)
            plotter.subplot(0, 0)
            return True
        except (AttributeError, IndexError, TypeError):
            return False

    @staticmethod
    def _select_subplot(plotter: Any, index: int) -> None:
        try:
            plotter.subplot(0, index)
        except (AttributeError, IndexError, TypeError):
            pass

    def _draw_preview_sidebar(self, plotter: Any) -> None:
        """Render structured model/material information in the right panel."""
        import textwrap

        from sphinxsim.visualization.annotations import (
            collect_preview_body_information,
            observer_details,
            particle_resolution_label,
        )

        renderers = getattr(plotter, "renderers", None)
        if renderers is None:
            return
        try:
            if len(renderers) < 2:
                return
        except TypeError:
            return

        from sphinxsim.ui.theme import get_theme

        tokens = get_theme()
        self._select_subplot(plotter, 1)
        try:
            renderers[1].SetBackground(tokens.viewport_sidebar_bg)
        except (AttributeError, IndexError, TypeError):
            pass

        # The sidebar is rendered as a viewport-relative text actor.  Keep a
        # conservative character width so long names/values wrap before they
        # reach the viewport edge instead of being clipped.
        sidebar_text_width = 39
        lines: list[str] = []

        def append_wrapped(text: Any, *, indent: str = "") -> None:
            wrapped = textwrap.wrap(
                str(text),
                width=max(sidebar_text_width - len(indent), 8),
                initial_indent=indent,
                subsequent_indent=indent,
                break_long_words=True,
                break_on_hyphens=False,
            )
            lines.extend(wrapped or [indent])

        def append_field(label: Any, value: Any) -> None:
            prefix = f"  {str(label):<18}"
            value_lines = textwrap.wrap(
                str(value),
                width=max(sidebar_text_width - len(prefix), 8),
                break_long_words=True,
                break_on_hyphens=False,
            ) or ["—"]
            lines.append(prefix + value_lines[0])
            lines.extend(f"{' ' * len(prefix)}{part}" for part in value_lines[1:])

        resolution = particle_resolution_label(self.config)
        if resolution is not None:
            append_field(resolution[0], resolution[1])
            lines.append("")
        body_information = collect_preview_body_information(self.config)
        for info in body_information:
            rows = info.get("rows", [])
            append_wrapped(info["name"])
            append_field("Type", info["body_type"])
            append_field("Material model", info["material_model"])
            for label, value in rows:
                append_field(label, value)
            lines.append("")

        if self.config.solid_bodies:
            lines.extend(["Solid", ""])
            for body in self.config.solid_bodies:
                append_wrapped(f"{body.name}  (Solid)", indent="  ")
            lines.append("")

        if not body_information and not self.config.solid_bodies:
            lines.append("No continuum material information")

        if self.config.observers:
            lines.extend(["OBSERVERS", ""])
            for index, observer in enumerate(self.config.observers, start=1):
                lines.append(f"Observer {index}")
                for label, value in observer_details(observer):
                    append_field(label, value)
                lines.append("")

        # Keep the title visually distinct from the data block.  A text-only
        # frame works in both the Qt and off-screen renderers and does not
        # depend on pixel coordinates, so it remains stable when resized.
        title = "MODEL INFORMATION"
        plotter.add_text(
            title,
            position="upper_left",
            font_size=13,
            color=tokens.viewport_text_color,
            font="arial",
            shadow=False,
            name="preview-sidebar-title",
        )
        plotter.add_text(
            "\n\n".join(["", "------------------", "\n".join(lines)]),
            position="upper_left",
            font_size=12,
            color=tokens.viewport_text_color,
            font="courier",
            shadow=False,
            name="preview-sidebar-content",
        )
        self._select_subplot(plotter, 0)

    def _configure_default_view(self, plotter: Any, ndim: int) -> None:
        """Set a sensible initial camera and interaction style."""
        if ndim != 2:
            # A shared canvas can previously have displayed a 2-D case. Restore
            # perspective, rotation and framing when switching back to 3-D.
            try:
                plotter.enable_trackball_style()
                plotter.disable_parallel_projection()
                plotter.view_isometric()
            except AttributeError:
                pass
            return

        # Keep 2-D previews in an orthographic XY view to avoid 3-D feel.
        try:
            plotter.enable_2d_style()
        except Exception:
            pass
        try:
            plotter.enable_parallel_projection()
        except Exception:
            pass
        try:
            plotter.view_xy(negative=False)
        except Exception:
            pass

    def _try_build_geometries(self, ndim: int, with_particles: bool = False) -> Path | None:
        """Run buildGeometries() and return the VTP output directory, or None.

        Writes a temporary runtime JSON derived from ``self.config`` where
        relative input file paths are resolved from ``self.config_path``.
        Geometry generation uses the lightweight ``GeometryBuilder`` class.
        If VTPs are not produced, the builder-provided ``getShapeBounds()``
        cache is reused for preview rendering.
        """
        self._discard_particle_simulation()
        if self.config_path is None:
            self._shape_bounds_cache = None
            return None

        try:
            sph = load_sphinxsys_core_nd(ndim)
        except ImportError as exc:
            raise ImportError(str(exc)) from None

        vtp_output_dir = self.output_root or self.project_root / ".build-temp" / "test_simulation"
        vtp_output_dir.mkdir(parents=True, exist_ok=True)
        output_subdir = vtp_output_dir / "output"
        for stale_dir in (vtp_output_dir, output_subdir):
            if not stale_dir.is_dir():
                continue
            # In shared output mode, only clean preview geometry meshes.
            for stale_vtp in stale_dir.glob("Shape*.vtp"):
                try:
                    stale_vtp.unlink()
                except OSError:
                    pass

        runtime_config_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".json",
                prefix="sphinxsim_preview_",
                delete=False,
                dir=str(self.config_path.parent),
            ) as tmp:
                runtime_config_path = Path(tmp.name)
                json.dump(self.config.model_dump(exclude_none=True), tmp, indent=2)

            from sphinxsim.visualization.native_worker import (
                SubprocessSPHSimulation,
                is_native_binding_module,
                run_geometry_builder_isolated,
            )

            use_isolated_worker = is_native_binding_module(sph)

            if not with_particles:
                if use_isolated_worker:
                    raw_bounds = run_geometry_builder_isolated(
                        ndim,
                        runtime_config_path,
                        vtp_output_dir,
                        self.project_root,
                    )
                    self._shape_bounds_cache = (
                        self._filter_non_geometry_bounds(raw_bounds)
                        if raw_bounds is not None
                        else None
                    )
                else:
                    builder = sph.GeometryBuilder(
                        str(runtime_config_path), str(vtp_output_dir)
                    )
                    builder.buildGeometries()

                    try:
                        self._shape_bounds_cache = self._filter_non_geometry_bounds(
                            builder.getShapeBounds()
                        )
                    except Exception:
                        self._shape_bounds_cache = None

            # Optionally generate particles so preview can overlay the latest
            # body particle clouds if particle_generation is enabled.
            if with_particles and self.config.particle_generation.bodies:
                if use_isolated_worker:
                    sim_proxy = SubprocessSPHSimulation(
                        ndim,
                        runtime_config_path,
                        vtp_output_dir,
                        self.project_root,
                        keep_existing=self.keep_existing_output,
                    )
                    raw_bounds = sim_proxy.build_and_generate_particles()
                    self._shape_bounds_cache = (
                        self._filter_non_geometry_bounds(raw_bounds)
                        if raw_bounds is not None
                        else None
                    )
                    self._particle_simulation = sim_proxy
                    self._particle_runtime_config_path = runtime_config_path
                else:
                    sim = sph.SPHSimulation(
                        str(runtime_config_path),
                        str(vtp_output_dir),
                        self.keep_existing_output,
                    )
                    sim.buildGeometries()
                    sim.generateParticles()

                    try:
                        self._shape_bounds_cache = self._filter_non_geometry_bounds(
                            sim.getShapeBounds()
                        )
                    except Exception:
                        self._shape_bounds_cache = None
                    self._particle_simulation = sim
                    self._particle_runtime_config_path = runtime_config_path
        except Exception as exc:
            self._shape_bounds_cache = None
            if getattr(self._particle_simulation, "_is_subprocess_simulation", False) is True:
                self._particle_simulation.close()
            self._particle_simulation = None
            self._particle_runtime_config_path = None
            raise RuntimeError(
                "C++ geometry generation failed. The installed SPHinXsim Python "
                "binding may be out of date; rebuild or update the binding "
                f"library and try again. Details: {exc}"
            ) from exc
        finally:
            if (
                runtime_config_path is not None
                and runtime_config_path != self._particle_runtime_config_path
            ):
                _remove_temporary_file(runtime_config_path)

        # VTPs land in <vtp_output_dir>/output/
        if output_subdir.is_dir() and any(output_subdir.glob("Shape*.vtp")):
            return output_subdir
        if any(vtp_output_dir.glob("Shape*.vtp")):
            return vtp_output_dir

        return None

    def _filter_non_geometry_bounds(self, bounds: dict[str, Any]) -> dict[str, Any]:
        """Drop native bounds for shape types that intentionally have no geometry."""
        non_geometric_shapes = {
            shape.name
            for shape in self.config.geometries.shapes
            if shape.type.value == "default"
        }
        return {
            name: shape_bounds
            for name, shape_bounds in bounds.items()
            if name not in non_geometric_shapes
        }

    def _particle_generation_body_names(self) -> set[str]:
        """Return body names that are expected to have generated particle VTPs."""
        return {body.name for body in self.config.particle_generation.bodies}

    def _discover_latest_particle_vtps(
        self, vtp_dir: Path | None, *, generation_only: bool = False
    ) -> dict[str, Path]:
        """Resolve the latest particle VTP file per body.

        Particle files are expected as ``<BodyName>_<step>.vtp`` and some
        generators use ``<BodyName>_ite_<step>.vtp``. This method returns one
        file per configured particle-generation body with the highest sequence
        number. When ``generation_only`` is set, exclude solver snapshots.
        """
        from sphinxsim.results import ResultCatalog
        if vtp_dir is None:
            return {}
        frames = ResultCatalog().latest(
            vtp_dir, self._particle_generation_body_names(),
            include_generation=True, generation_only=generation_only,
        )
        return {body: frame.path for body, frame in frames.items()}

    def _populate_plotter(
        self,
        plotter: Any,
        vtp_dir: Path | None,
        latest_particle_vtps: dict[str, Path] | None = None,
    ) -> None:
        """Add all shapes and annotations to *plotter*."""
        import pyvista as pv  # type: ignore[import]

        from sphinxsim.visualization.annotations import (
            body_constraint_label,
            gravity_label,
            observer_short_label,
            oriented_box_label,
        )

        config = self.config
        self._scene_bounds = None
        self.body_overlap_diagnostics = []
        self._select_subplot(plotter, 0)
        self._annotation_label_actors = []
        self._preview_pick_paths = {}
        self._visibility_actors = []
        self._annotation_visibility = {}
        self._particle_actors = {}
        self._surface_representations = {}
        if vtp_dir is not None:
            metadata = vtp_dir / "geometry-surfaces.json"
            if metadata.exists():
                self._surface_representations = json.loads(metadata.read_text())
        self._missing_shape_geometry = []
        has_particle_output = bool(latest_particle_vtps)
        self._body_shape_actors = {}
        self._body_shape_meshes = {}
        self._body_geometry_clippers = {}
        self._body_geometry_planes = {}

        def _add_annotation_label(
            points: list[tuple[float, float, float]] | list[Any],
            labels: list[str],
            *,
            font_size: int,
            text_color: Any,
            config_path: tuple[str | int, ...] | None = None,
            background_color: Any = None,
            background_opacity: float | None = None,
            object_bounds: Any = None,
            visibility_keys: tuple[str, ...] = (),
            movable: bool = True,
            theme_role: str = "body",
        ) -> None:
            def _deconflict_anchor(anchor: tuple[float, float, float]) -> tuple[float, float, float]:
                if not occupied_points:
                    return anchor

                if scene_bounds is not None and len(scene_bounds) == 6:
                    ex = max(scene_bounds[1] - scene_bounds[0], 1e-3)
                    ey = max(scene_bounds[3] - scene_bounds[2], 1e-3)
                    ez = max(scene_bounds[5] - scene_bounds[4], 1e-3)
                    max_extent = max(ex, ey, ez)
                else:
                    max_extent = 1.0

                min_clearance = max(0.035 * max_extent, 1e-3)
                min_clearance_sq = min_clearance * min_clearance

                def _distance_sq(p: tuple[float, float, float], q: tuple[float, float, float]) -> float:
                    dx = p[0] - q[0]
                    dy = p[1] - q[1]
                    dz = p[2] - q[2]
                    return dx * dx + dy * dy + dz * dz

                current_min_sq = min(_distance_sq(anchor, q) for q in occupied_points)
                if current_min_sq >= min_clearance_sq:
                    return anchor

                step = max(0.03 * max_extent, 5e-4)
                offsets = [
                    (0.0, 0.0, 0.0),
                    (step, 0.0, 0.0),
                    (-step, 0.0, 0.0),
                    (0.0, step, 0.0),
                    (0.0, -step, 0.0),
                    (step, step, 0.0),
                    (-step, step, 0.0),
                    (step, -step, 0.0),
                    (-step, -step, 0.0),
                    (2.0 * step, 0.0, 0.0),
                    (0.0, 2.0 * step, 0.0),
                ]

                best_point = anchor
                best_score = current_min_sq
                for ox, oy, oz in offsets:
                    candidate = (anchor[0] + ox, anchor[1] + oy, anchor[2] + oz)

                    if scene_bounds is not None and len(scene_bounds) == 6:
                        margin_x = 0.01 * max(scene_bounds[1] - scene_bounds[0], 1.0)
                        margin_y = 0.01 * max(scene_bounds[3] - scene_bounds[2], 1.0)
                        margin_z = 0.01 * max(scene_bounds[5] - scene_bounds[4], 1.0)
                        candidate = (
                            min(max(candidate[0], scene_bounds[0] + margin_x), scene_bounds[1] - margin_x),
                            min(max(candidate[1], scene_bounds[2] + margin_y), scene_bounds[3] - margin_y),
                            min(max(candidate[2], scene_bounds[4] + margin_z), scene_bounds[5] - margin_z),
                        )

                    candidate_min_sq = min(_distance_sq(candidate, q) for q in occupied_points)
                    if candidate_min_sq > best_score:
                        best_score = candidate_min_sq
                        best_point = candidate

                return best_point

            normalized_points: list[tuple[float, float, float]] = []
            for point in points:
                try:
                    values = [float(v) for v in point]
                except Exception:
                    continue
                if len(values) == 2:
                    normalized_points.append((values[0], values[1], 0.0))
                elif len(values) >= 3:
                    normalized_points.append((values[0], values[1], values[2]))

            if not normalized_points:
                return

            normalized_points = [_deconflict_anchor(p) for p in normalized_points]
            occupied_points.extend(normalized_points)

            text_values = [str(label) for label in labels]
            try:
                normalized_bounds = tuple(float(value) for value in object_bounds)
                if len(normalized_bounds) != 6 or not all(
                    math.isfinite(value) for value in normalized_bounds
                ):
                    normalized_bounds = None
            except (TypeError, ValueError):
                normalized_bounds = None
            from sphinxsim.ui.theme import get_theme

            label_bg = (
                background_color
                if background_color is not None
                else get_theme().viewport_label_bg
            )
            label_options = {
                "shape": "rounded_rect",
                "fill_shape": background_opacity is None or background_opacity > 0.0,
                "shape_color": label_bg,
                "shape_opacity": background_opacity if background_opacity is not None else 1.0,
                "background_color": label_bg,
                "background_opacity": background_opacity,
            }
            actor = plotter.add_point_labels(
                normalized_points, text_values,
                show_points=False, point_size=0, font_size=font_size, text_color=text_color,
                always_visible=True, **label_options,
            )
            self._register_visibility(actor, *visibility_keys)
            if actor is not None:
                self._annotation_label_actors.append(
                    {
                        "actor": actor,
                        "font_size": int(font_size),
                        "points": normalized_points,
                        "labels": text_values,
                        "text_color": text_color,
                        "visibility_keys": visibility_keys,
                        "label_options": label_options,
                        "theme_role": theme_role,
                        "config_path": (
                            ".".join(str(part) for part in config_path)
                            if config_path is not None
                            else None
                        ),
                        "object_bounds": normalized_bounds,
                        "movable": movable,
                    }
                )

        # Build a name → colour map for body shapes
        body_names: set[str] = set()
        body_names.update(b.name for b in config.fluid_bodies)
        body_names.update(b.name for b in config.solid_bodies)
        body_names.update(b.name for b in config.continuum_bodies)

        # All shapes remain recoverable in the controls, including construction inputs.
        referenced = set()
        for shape in config.geometries.shapes:
            referenced.update(shape.sub_shapes or [])
            if shape.original:
                referenced.add(shape.original)
        self._visibility_items = {}
        valid_visibility_keys = {"axes:grid"}
        self._visibility_items["axes:grid"] = "Axes and grid"
        self.visibility.setdefault("axes:grid", True)
        for shape in config.geometries.shapes:
            particle_key = f"shape:{shape.name}"
            key = f"surface:{shape.name}" if has_particle_output else particle_key
            valid_visibility_keys.add(key)
            if has_particle_output and shape.name in body_names:
                valid_visibility_keys.add(particle_key)
                self.visibility.setdefault(particle_key, True)
            label = ("Body: " if shape.name in body_names else "Shape: ") + shape.name
            if has_particle_output:
                label = ("Body geometry: " if shape.name in body_names else "Shape: ") + shape.name
            representation = self._surface_representations.get(shape.name, {})
            if representation.get("representation") == "unsupported":
                label += " (surface unavailable)"
            elif representation.get("empty"):
                label += " (empty geometry)"
            elif representation.get("representation") == "reference":
                label += " (reference surface)"
            self._visibility_items[key] = label
            self.visibility.setdefault(
                key,
                False
                if has_particle_output
                else shape.name in body_names or shape.name not in referenced,
            )
        for ob in config.geometries.oriented_boxes:
            key = f"box:{ob.name}"
            valid_visibility_keys.add(key)
            self._visibility_items[key] = "Region: " + ob.name
            self.visibility.setdefault(key, True)
        for key in list(self.visibility):
            if key not in valid_visibility_keys:
                del self.visibility[key]

        rendered_shapes: set[str] = set()
        shape_bounds: dict[str, tuple[float, ...]] = {}

        # Build a name → shape lookup for later use (constraint labels, etc.)
        shape_lookup: dict[str, "ShapeConfig"] = {
            shape.name: shape for shape in config.geometries.shapes
        }

        occupied_points: list[tuple[float, float, float]] = []
        scene_bounds: list[float] | None = None

        def _update_scene_bounds(mesh: Any) -> None:
            nonlocal scene_bounds
            try:
                bx = [float(v) for v in mesh.bounds]
            except Exception:
                return
            if len(bx) != 6:
                return
            if scene_bounds is None:
                scene_bounds = bx[:]
                return
            scene_bounds[0] = min(scene_bounds[0], bx[0])
            scene_bounds[1] = max(scene_bounds[1], bx[1])
            scene_bounds[2] = min(scene_bounds[2], bx[2])
            scene_bounds[3] = max(scene_bounds[3], bx[3])
            scene_bounds[4] = min(scene_bounds[4], bx[4])
            scene_bounds[5] = max(scene_bounds[5], bx[5])

        # --- Render each shape ---
        for shape_index, shape in enumerate(config.geometries.shapes):
            if shape.type.value == "default":
                continue
            mesh = self._load_shape_mesh(shape, vtp_dir, config)
            if mesh is None:
                continue

            is_body = shape.name in body_names
            colour = _body_colour(shape.name, config)
            opacity = 0.6 if is_body else 0.35
            style = "surface" if is_body else "wireframe"

            actor = plotter.add_mesh(
                mesh,
                name=f"preview-shape-{shape.name}",
                color=colour,
                opacity=opacity,
                style=style,
                label=shape.name,
            )
            shape_visibility_key = (
                f"surface:{shape.name}"
                if has_particle_output
                else f"shape:{shape.name}"
            )
            self._register_visibility(actor, shape_visibility_key)
            if is_body:
                self._body_shape_actors[shape.name] = actor
                self._body_shape_meshes[shape.name] = mesh
            self._register_preview_pick_target(
                actor, ("geometries", "shapes", shape_index)
            )
            representation = self._surface_representations.get(shape.name, {})
            if representation.get("representation") == "reference":
                label = f"{shape.name}: construction reference\nOffset not applied; inspect particles"
                if "thickness" in representation:
                    thickness = representation["thickness"]
                    direction = "Outward" if thickness > 0 else "Inward" if thickness < 0 else "Zero"
                    label = (f"{shape.name}: original reference surface\n"
                             f"{direction} offset {abs(thickness):g} [length units]\n"
                             "Applied during particle generation")
                from sphinxsim.ui.theme import viewport_label_colors

                body_text_color, body_bg_color = viewport_label_colors(None, "body")
                _add_annotation_label([mesh.center], [label], font_size=9,
                                      text_color=body_text_color,
                                      background_color=body_bg_color,
                                      config_path=("geometries", "shapes", shape_index),
                                      visibility_keys=(shape_visibility_key,),
                                      theme_role="body")
            _update_scene_bounds(mesh)
            try:
                shape_bounds[shape.name] = tuple(float(value) for value in mesh.bounds)
            except (TypeError, ValueError):
                pass

            occupied_points.append(
                (
                    float(mesh.center[0]),
                    float(mesh.center[1]),
                    float(mesh.center[2]) if len(mesh.center) > 2 else 0.0,
                )
            )
            rendered_shapes.add(shape.name)

        if not has_particle_output:
            self._missing_shape_geometry = [
                shape.name
                for shape in config.geometries.shapes
                if shape.type.value not in {"default", "extrude_shape", "complex_shape"}
                and shape.name not in rendered_shapes
            ]

        # --- Overlay latest generated particles (one VTP per body) ---
        particle_vtps = latest_particle_vtps or {}
        for body_name in sorted(particle_vtps):
            vtp_path = particle_vtps[body_name]
            try:
                particle_mesh = pv.read(str(vtp_path))
            except Exception:
                continue

            actor = plotter.add_mesh(
                particle_mesh,
                name=f"particle-preview-{body_name}",
                color=_body_colour(body_name, config),
                opacity=_PARTICLE_DEFAULT_OPACITY,
                style="points",
                point_size=_PARTICLE_POINT_SIZE,
                label=_particle_label(body_name),
            )
            self.register_particle_actor(body_name, actor)
            _update_scene_bounds(particle_mesh)
            occupied_points.append(
                (
                    float(particle_mesh.center[0]),
                    float(particle_mesh.center[1]),
                    float(particle_mesh.center[2]) if len(particle_mesh.center) > 2 else 0.0,
                )
            )

        # --- Render oriented boxes (in/outlets and constraint regions) ---
        rendered_oriented_boxes: list[tuple[int, "OrientedBoxConfig", Any, tuple[float, float, float]]] = []
        for box_index, ob in enumerate(config.geometries.oriented_boxes):
            mesh = self._load_oriented_box_mesh(ob, vtp_dir)
            if mesh is None:
                self._missing_shape_geometry.append(ob.name)
                continue

            colour = _INLET_OUTLET_COLOUR if ob.type.value == "boundary" else _REGION_COLOUR
            actor = plotter.add_mesh(
                mesh,
                color=colour,
                opacity=0.50,
                style="wireframe",
                line_width=2,
                label=ob.name,
            )
            self._register_visibility(actor, f"box:{ob.name}")
            self._register_preview_pick_target(
                actor, ("geometries", "oriented_boxes", box_index)
            )
            _update_scene_bounds(mesh)
            rendered_oriented_boxes.append((box_index, ob, mesh, colour))
            label_text = oriented_box_label(ob, config)
            from sphinxsim.ui.theme import viewport_label_colors

            box_text_color, box_bg_color = viewport_label_colors(None, "box")
            _add_annotation_label(
                [mesh.center],
                [label_text],
                font_size=7,
                text_color=box_text_color,
                background_color=box_bg_color,
                visibility_keys=(f"box:{ob.name}",),
                config_path=("geometries", "oriented_boxes", box_index),
                object_bounds=mesh.bounds,
                theme_role="box",
            )
            occupied_points.append(
                (
                    float(mesh.center[0]),
                    float(mesh.center[1]),
                    float(mesh.center[2]) if len(mesh.center) > 2 else 0.0,
                )
            )

        # --- Body constraints ---
        # For constraints with a *region* (oriented box reference) we overlay
        # the referenced box mesh with the constraint colour.  For constraints
        # without a region the label is placed at the centroid of the
        # constrained body's shape mesh (if available).
        oriented_box_lookup = {
            ob.name: ob for ob in config.geometries.oriented_boxes
        }
        oriented_box_indices = {
            ob.name: index
            for index, ob in enumerate(config.geometries.oriented_boxes)
        }
        constraint_entries = [
            (constraint, body.name, (group_name, body_index, "constraints", constraint_index))
            for group_name, bodies in (
                ("continuum_bodies", config.continuum_bodies),
                ("solid_bodies", config.solid_bodies),
            )
            for body_index, body in enumerate(bodies)
            for constraint_index, constraint in enumerate(body.constraints)
        ]
        constraint_entries.extend(
            (constraint, constraint.body_name, ("extra_constraints", constraint_index))
            for constraint_index, constraint in enumerate(config.extra_constraints)
        )
        for constraint, body_name, config_path in constraint_entries:
            label_text = body_constraint_label(constraint, body_name)
            region = getattr(constraint, "region", None)

            if region is not None and region in oriented_box_lookup:
                ob = oriented_box_lookup[region]
                mesh = self._load_oriented_box_mesh(ob, vtp_dir)
                if mesh is not None:
                    actor = plotter.add_mesh(
                        mesh,
                        color=_CONSTRAINT_COLOUR,
                        opacity=0.30,
                        style="wireframe",
                        line_width=3,
                        label=f"Constraint: {body_name}",
                    )
                    self._register_visibility(actor, f"box:{ob.name}", f"shape:{body_name}")
                    self._register_preview_pick_target(
                        actor,
                        (
                            "geometries",
                            "oriented_boxes",
                            oriented_box_indices[ob.name],
                        ),
                    )
                    from sphinxsim.ui.theme import viewport_label_colors

                    c_text_color, c_bg_color = viewport_label_colors(None, "constraint")
                    _add_annotation_label(
                        [mesh.center],
                        [label_text],
                        font_size=7,
                        text_color=c_text_color,
                        background_color=c_bg_color,
                        visibility_keys=(f"box:{ob.name}", f"shape:{body_name}"),
                        config_path=config_path,
                        object_bounds=mesh.bounds,
                        theme_role="constraint",
                    )
            else:
                # No region — try to label at the body shape centroid.
                shape = shape_lookup.get(body_name)
                if shape is not None:
                    mesh = self._load_shape_mesh(shape, vtp_dir, config)
                    if mesh is not None:
                        from sphinxsim.ui.theme import viewport_label_colors

                        c_text_color, c_bg_color = viewport_label_colors(None, "constraint")
                        _add_annotation_label(
                            [mesh.center],
                            [label_text],
                            font_size=7,
                            text_color=c_text_color,
                            background_color=c_bg_color,
                            visibility_keys=(f"shape:{body_name}",),
                            config_path=config_path,
                            object_bounds=mesh.bounds,
                            theme_role="constraint",
                        )

        # --- Domain bounding box ---
        self._domain_actor = None
        if config.geometries.system_domain is not None:
            from sphinxsim.ui.theme import get_theme

            domain = config.geometries.system_domain
            domain_mesh = _bounds_to_box(domain.lower_bound, domain.upper_bound)
            actor = plotter.add_mesh(
                domain_mesh,
                color=get_theme().viewport_domain_color,
                opacity=0.10,
                style="wireframe",
                line_width=1,
            )
            self._domain_actor = actor
            _update_scene_bounds(domain_mesh)

        final_scene_bounds = tuple(scene_bounds) if scene_bounds is not None else None
        self._scene_bounds = final_scene_bounds
        self.body_overlap_diagnostics = self._find_body_overlaps(shape_bounds)

        # --- Oriented-box directional arrow glyphs ---
        if rendered_oriented_boxes:
            self._add_oriented_box_arrows(
                plotter,
                config,
                pv,
                rendered_oriented_boxes,
                scene_bounds=final_scene_bounds,
            )

        # --- Gravity annotation ---
        self._add_gravity_arrow(
            plotter,
            config,
            pv,
            occupied_points,
            scene_bounds=final_scene_bounds,
        )

        # --- Observer positions ---
        for observer_index, observer in enumerate(config.observers, start=1):
            if not observer.positions:
                continue

            points: list[tuple[float, float, float]] = []
            for position in observer.positions:
                if len(position) == 2:
                    points.append((float(position[0]), float(position[1]), 0.0))
                elif len(position) == 3:
                    points.append((float(position[0]), float(position[1]), float(position[2])))

            if not points:
                continue

            observer_bounds = shape_bounds.get(observer.observed_body)
            if observer_bounds is None:
                body_shape = shape_lookup.get(observer.observed_body)
                if body_shape is not None and body_shape.type.value == "complex_shape":
                    component_bounds = [
                        shape_bounds[sub_shape_name]
                        for sub_shape_name in body_shape.sub_shapes
                        if sub_shape_name in shape_bounds
                    ]
                    if component_bounds:
                        observer_bounds = (
                            min(bounds[0] for bounds in component_bounds),
                            max(bounds[1] for bounds in component_bounds),
                            min(bounds[2] for bounds in component_bounds),
                            max(bounds[3] for bounds in component_bounds),
                            min(bounds[4] for bounds in component_bounds),
                            max(bounds[5] for bounds in component_bounds),
                        )
            if observer_bounds is None:
                observer_bounds = final_scene_bounds

            observer_points = pv.PolyData(points)
            actor = plotter.add_mesh(
                observer_points,
                color=_OBSERVER_COLOUR,
                point_size=10,
                render_points_as_spheres=True,
                label=f"Observer: {observer.name}",
            )
            self._register_preview_pick_target(actor, ("observers", observer_index - 1))
            from sphinxsim.ui.theme import viewport_label_colors

            obs_text_color, obs_bg_color = viewport_label_colors(None, "observer")
            _add_annotation_label(
                [points[0]],
                [observer_short_label(observer_index)],
                font_size=9,
                text_color=obs_text_color,
                background_color=obs_bg_color,
                background_opacity=0.96,
                config_path=("observers", observer_index - 1),
                object_bounds=observer_bounds,
                movable=False,
                theme_role="observer",
            )

        diagnostics = [f"{name}: {entry.get('message', 'Surface unavailable')}"
                       for name, entry in self._surface_representations.items()
                       if entry.get("representation") == "unsupported" and name in body_names]
        if diagnostics:
            plotter.add_text("Surface preview unavailable:\n" + "\n".join(diagnostics),
                             position="upper_left", font_size=9, color="orange")

        # --- Legend ---
        from sphinxsim.ui.theme import get_theme

        legend_entries = _legend_entries_for_config(config, set(particle_vtps))
        self._legend_entries = legend_entries
        self.legend_actor = _draw_legend(plotter, legend_entries)
        try:
            plotter.set_background(get_theme().viewport_main_bg)
        except AttributeError:
            pass

    def _scene_bounds_and_vertical_extent(
        self,
        ndim: int,
        scene_bounds: tuple[float, ...] | None = None,
    ) -> tuple[list[float], list[float], list[float], float]:
        """Return ``(lower, upper, extent, vertical_extent)`` for arrow scaling."""
        domain = self.config.geometries.system_domain
        if domain is not None:
            lower = list(domain.lower_bound)
            upper = list(domain.upper_bound)
        elif scene_bounds is not None and len(scene_bounds) == 6:
            lower = [float(scene_bounds[0]), float(scene_bounds[2])]
            upper = [float(scene_bounds[1]), float(scene_bounds[3])]
            if ndim == 3:
                lower.append(float(scene_bounds[4]))
                upper.append(float(scene_bounds[5]))
        else:
            lower, upper = self._scene_extent(ndim)

        extent = [abs(upper[i] - lower[i]) for i in range(ndim)]
        max_extent = max(extent) if extent else 1.0
        if max_extent <= 0:
            max_extent = 1.0
        vertical_extent = extent[1] if len(extent) > 1 else max_extent
        if vertical_extent <= 0:
            vertical_extent = max_extent
        return lower, upper, extent, vertical_extent

    def _add_oriented_box_arrows(
        self,
        plotter: Any,
        config: "SimulationConfig",
        pv: Any,
        rendered_oriented_boxes: list[
            tuple[int, "OrientedBoxConfig", Any, tuple[float, float, float]]
        ],
        scene_bounds: tuple[float, ...] | None = None,
    ) -> None:
        """Render a directional arrow glyph for each oriented box."""
        ndim = self._spatial_dim()
        _, _, _, vertical_extent = self._scene_bounds_and_vertical_extent(
            ndim, scene_bounds
        )
        gravity_arrow_length = GRAVITY_ARROW_LENGTH_RATIO * vertical_extent
        max_arrow_length = ORIENTED_BOX_ARROW_MAX_GRAVITY_RATIO * gravity_arrow_length
        if max_arrow_length <= 0.0:
            return

        for box_index, ob, mesh, colour in rendered_oriented_boxes:
            direction = _oriented_box_direction(ob, config)
            if direction is None:
                continue
            box_size = _oriented_box_characteristic_size(ob, config, mesh)
            arrow_length = (
                min(ORIENTED_BOX_ARROW_SIZE_FACTOR * box_size, max_arrow_length)
                if box_size > 0.0
                else max_arrow_length
            )
            if arrow_length <= 0.0:
                continue
            start = (
                float(mesh.center[0]),
                float(mesh.center[1]),
                float(mesh.center[2]) if len(mesh.center) > 2 else 0.0,
            )
            arrow = pv.Arrow(start=start, direction=direction, scale=arrow_length)
            actor = plotter.add_mesh(
                arrow,
                name=f"preview-oriented-box-arrow-{ob.name}",
                color=colour,
                opacity=0.85,
            )
            self._register_visibility(actor, f"box:{ob.name}")
            self._register_preview_pick_target(
                actor, ("geometries", "oriented_boxes", box_index)
            )

    def _add_gravity_arrow(
        self,
        plotter: Any,
        config: "SimulationConfig",
        pv: Any,
        occupied_points: list[tuple[float, float, float]] | None = None,
        scene_bounds: tuple[float, ...] | None = None,
    ) -> None:
        """Render gravity as a directional arrow with a text label.

        In 2-D, the arrow is anchored near the lower-left of the scene so it is
        easier to spot and appears close to the on-screen axes widget. In 3-D,
        it originates near the upper-left/front of the domain bounding box. Its
        length is scaled to a fraction of the domain size so it remains visible
        regardless of scene scale. When gravity is unset, nothing is rendered.
        """
        from sphinxsim.visualization.annotations import gravity_label

        g_label = gravity_label(config)
        if g_label is None:
            return

        g = config.gravity
        ndim = len(g)

        lower, upper, extent, vertical_extent = self._scene_bounds_and_vertical_extent(
            ndim, scene_bounds
        )
        arrow_length = GRAVITY_ARROW_LENGTH_RATIO * vertical_extent

        # Gravity direction (unit vector).  PyVista's Arrow always requires a
        # 3-D direction vector, so pad 2-D gravity with a zero z-component.
        magnitude = sum(c * c for c in g) ** 0.5
        if magnitude == 0:
            return
        direction = tuple(c / magnitude for c in g)
        if ndim == 2:
            direction = direction + (0.0,)

        # Arrow start point:
        # - 2-D: choose from corner candidates and prefer visually empty space.
        # - 3-D: keep upper-left/front to avoid clutter in perspective view.
        if ndim == 2:
            candidates = [
                (lower[0] + 0.10 * extent[0], lower[1] + 0.18 * extent[1], 0.0),
                (lower[0] + 0.10 * extent[0], upper[1] - 0.18 * extent[1], 0.0),
                (upper[0] - 0.10 * extent[0], lower[1] + 0.18 * extent[1], 0.0),
                (upper[0] - 0.10 * extent[0], upper[1] - 0.18 * extent[1], 0.0),
            ]

            points = occupied_points or []

            def _score(candidate: tuple[float, float, float]) -> float:
                # Prefer larger distance from rendered geometry centers.
                if points:
                    nearest = min(
                        (candidate[0] - p[0]) ** 2 + (candidate[1] - p[1]) ** 2
                        for p in points
                    )
                else:
                    nearest = 0.0

                # Prefer starts whose arrow end remains within scene bounds.
                end_x = candidate[0] + direction[0] * arrow_length
                end_y = candidate[1] + direction[1] * arrow_length
                margin_x = 0.03 * extent[0]
                margin_y = 0.03 * extent[1]
                inside = (
                    lower[0] + margin_x <= end_x <= upper[0] - margin_x
                    and lower[1] + margin_y <= end_y <= upper[1] - margin_y
                )
                return nearest + (1e6 if inside else 0.0)

            start = max(candidates, key=_score)
        else:
            start = (lower[0] + 0.05 * extent[0], upper[1] - 0.05 * extent[1], upper[2] - 0.05 * extent[2])

        arrow = pv.Arrow(start=start, direction=direction, scale=arrow_length)
        actor = plotter.add_mesh(
            arrow,
            color=_GRAVITY_COLOUR,
            line_width=4,
            label="Gravity",
        )
        self._register_preview_pick_target(actor, ("gravity",))
        # Place the gravity text label just above the arrow start.
        label_offset = 0.04 * vertical_extent
        if ndim == 2:
            label_pos = (start[0], start[1] + label_offset, 0.0)
        else:
            label_pos = (start[0], start[1] + label_offset, start[2])

        try:
            gravity_bounds = tuple(float(value) for value in arrow.bounds)
        except (AttributeError, TypeError, ValueError):
            gravity_bounds = None

        from sphinxsim.ui.theme import viewport_label_colors

        gravity_text_color, gravity_bg_color = viewport_label_colors(None, "gravity")
        label_options = {
            "shape": "rounded_rect",
            "fill_shape": True,
            "shape_color": gravity_bg_color,
            "shape_opacity": 0.96,
            "background_color": gravity_bg_color,
            "background_opacity": 0.96,
        }
        try:
            actor = plotter.add_point_labels(
                [label_pos],
                [g_label],
                point_size=0,
                font_size=10,
                text_color=gravity_text_color,
                always_visible=True,
                **label_options,
            )
            if actor is not None:
                self._annotation_label_actors.append(
                    {
                        "actor": actor,
                        "font_size": 10,
                        "points": [label_pos],
                        "labels": [g_label],
                        "text_color": gravity_text_color,
                        "label_options": label_options,
                        "theme_role": "gravity",
                        "config_path": "gravity",
                        "object_bounds": gravity_bounds,
                    }
                )
        except Exception:
            # Fall back to corner text if point labels are unavailable.
            plotter.add_text(g_label, position="lower_left", font_size=9, color="cyan")

    def _scene_extent(self, ndim: int) -> tuple[list[float], list[float]]:
        """Return coarse lower/upper bounds for the scene.

        Used when ``system_domain`` is absent so the gravity arrow can still be
        scaled to the scene.  Falls back to a unit box if no bounds are preview
        available.
        """
        lower = [0.0] * ndim
        upper = [1.0] * ndim

        if self._shape_bounds_cache is not None:
            non_geometric_shapes = {
                shape.name
                for shape in self.config.geometries.shapes
                if shape.type.value == "default"
            }
            for name, bounds in self._shape_bounds_cache.items():
                if name in non_geometric_shapes:
                    continue
                lo, hi = list(bounds[0]), list(bounds[1])
                for i in range(min(ndim, len(lo))):
                    lower[i] = min(lower[i], lo[i])
                    upper[i] = max(upper[i], hi[i])

        # Pad slightly so the arrow sits just inside the scene.
        for i in range(ndim):
            pad = 0.05 * max(upper[i] - lower[i], 1.0)
            lower[i] -= pad
            upper[i] += pad

        return lower, upper

    def _ensure_shapes_rendered(self) -> None:
        """Fail if a configured shape could not be populated from native geometry."""
        if not self._missing_shape_geometry:
            return
        names = ", ".join(self._missing_shape_geometry)
        raise RuntimeError(
            f"Preview could not render configured geometry: {names}. "
            "Required VTP meshes or C++ bounds were unavailable. Rebuild or update "
            "the SPHinXsim Python binding library (not only the C++ "
            "libraries) and try again."
        )

    def _ensure_shape_geometry_available(
        self,
        vtp_dir: Path | None,
        *,
        allow_missing_geometry: bool = False,
    ) -> None:
        """Fail before opening a window when no native source exists for a shape."""
        if allow_missing_geometry:
            return
        self._missing_shape_geometry = [
            shape.name
            for shape in self.config.geometries.shapes
            if shape.type.value not in {"default", "extrude_shape", "complex_shape"}
            and not (
                vtp_dir is not None
                and (vtp_dir / f"Shape{shape.name}.vtp").is_file()
            )
            and not (
                self._shape_bounds_cache is not None
                and shape.name in self._shape_bounds_cache
            )
        ]
        self._missing_shape_geometry.extend(
            ob.name
            for ob in self.config.geometries.oriented_boxes
            if vtp_dir is None
            or not (vtp_dir / f"Shape{ob.name}.vtp").is_file()
        )
        self._ensure_shapes_rendered()

    def _load_shape_mesh(
        self,
        shape: "ShapeConfig",
        vtp_dir: Path | None,
        config: "SimulationConfig",
    ) -> Any | None:
        """Load the mesh for *shape* — VTP first, C++ bounds second."""
        representation = self._surface_representations.get(shape.name, {})
        if representation.get("representation") == "unsupported" or representation.get("empty"):
            return None
        if shape.type.value == "default":
            return None

        if vtp_dir is not None:
            vtp_path = vtp_dir / f"Shape{shape.name}.vtp"
            if vtp_path.exists():
                try:
                    import pyvista as pv  # type: ignore[import]
                    return pv.read(str(vtp_path))
                except Exception:
                    pass

        if shape.type.value in ("extrude_shape", "complex_shape"):
            return None  # Bounds cannot substitute for a derived surface.
        if self._shape_bounds_cache is not None and shape.name in self._shape_bounds_cache:
            lower, upper = self._shape_bounds_cache[shape.name]
            return _bounds_to_box(list(lower), list(upper))

        return None

    def _load_oriented_box_mesh(
        self, ob: "OrientedBoxConfig", vtp_dir: Path | None
    ) -> Any | None:
        """Load the oriented-box VTP written by addOrientedBox()."""
        if vtp_dir is None:
            return None
        vtp_path = vtp_dir / f"Shape{ob.name}.vtp"
        if not vtp_path.exists():
            return None
        try:
            import pyvista as pv  # type: ignore[import]
            return pv.read(str(vtp_path))
        except Exception:
            return None
