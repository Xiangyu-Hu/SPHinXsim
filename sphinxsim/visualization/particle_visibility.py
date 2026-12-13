"""Per-scene particle visibility and interactive legend controls."""

from __future__ import annotations

import logging
from typing import Any, Callable

import numpy as np

from sphinxsim.visualization.particle_time import PARTICLE_OVERLAY_CENTER_Y
from sphinxsim.visualization.preview import _PARTICLE_DEFAULT_OPACITY

logger = logging.getLogger(__name__)

_SPHERE_SPLAT_SHADER = (
    "//VTK::Color::Impl\n"
    "float dist = dot(offsetVCVSOutput.xy,offsetVCVSOutput.xy);\n"
    "if (dist > 1.0) {\n"
    "  discard;\n"
    "} else {\n"
    "  float scale = (1.0 - dist);\n"
    "  ambientColor *= scale;\n"
    "  diffuseColor *= scale;\n"
    "}\n"
)
_DEFAULT_PALETTE = "Blue to red"
_DEFAULT_VECTOR_SCALE_FACTOR = 3.0
_MIN_VECTOR_SCALE_FACTOR = 0.25
_MAX_VECTOR_SCALE_FACTOR = 20.0
_DEFAULT_VECTOR_STRIDE = 1
_MIN_VECTOR_STRIDE = 1
_MAX_VECTOR_STRIDE = 1000
_DEFAULT_VECTOR_COLOUR_MODE = "magnitude"
_VECTOR_COLOUR_MODES = ("magnitude", "solid")
_DEFAULT_VECTOR_SOLID_COLOUR = (1.0, 1.0, 1.0)
_VECTOR_SOLID_COLOUR_PRESETS: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("White", (1.0, 1.0, 1.0)),
    ("Yellow", (0.95, 0.85, 0.20)),
    ("Cyan", (0.25, 0.85, 0.95)),
    ("Orange", (0.95, 0.55, 0.15)),
    ("Black", (0.05, 0.05, 0.05)),
)
_BODY_COLOUR_PRESETS: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("Blue", (0.20, 0.53, 0.85)),
    ("Orange", (0.90, 0.42, 0.20)),
    ("Green", (0.20, 0.68, 0.45)),
    ("Purple", (0.62, 0.38, 0.78)),
    ("Gold", (0.88, 0.72, 0.18)),
    ("Teal", (0.18, 0.67, 0.73)),
    ("Grey", (0.48, 0.48, 0.48)),
    ("Amber", (0.78, 0.42, 0.05)),
    ("Red", (0.85, 0.20, 0.20)),
)
_DEFAULT_SCALAR_BAR_FONT_SIZE = 12
_MIN_SCALAR_BAR_FONT_SIZE = 6
_MAX_SCALAR_BAR_FONT_SIZE = 36
_SCALAR_BAR_FONT_PRESETS: tuple[tuple[str, int], ...] = (
    ("Small (10)", 10),
    ("Medium (12)", 12),
    ("Large (16)", 16),
    ("Extra Large (20)", 20),
)
_DEFAULT_VIEWPORT_ASPECT = 1400.0 / 800.0
_HORIZONTAL_BASE_WIDTH = 0.19
_HORIZONTAL_BASE_HEIGHT = 0.10
_HORIZONTAL_BAR_RATIO = 0.375
_VERTICAL_BAR_RATIO = 0.305
_VERTICAL_SHORT_AXIS_HEIGHT_RATIO = 0.120
_VERTICAL_LONG_AXIS_WIDTH_RATIO = 1.042
_VERTICAL_EDGE_MARGIN = 0.03
_VERTICAL_ENTER_MARGIN = 0.10
_VERTICAL_EXIT_MARGIN = 0.14
_VIEWPORT_CLAMP_MARGIN = 0.015
VariableKey = tuple[str, bool]
_PARTICLE_PALETTES = {
    _DEFAULT_PALETTE: (
        (0.23, 0.30, 0.75), (0.87, 0.87, 0.87), (0.71, 0.02, 0.15),
    ),
    "Viridis": (
        (0.267, 0.005, 0.329), (0.230, 0.322, 0.546), (0.128, 0.567, 0.551),
        (0.369, 0.789, 0.383), (0.993, 0.906, 0.144),
    ),
    "Grayscale": ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)),
}


def _particle_spacing(mesh: Any, config: Any) -> float:
    geometries = getattr(config, "geometries", None) if config is not None else None
    global_resolution = (
        getattr(geometries, "global_resolution", None) if geometries is not None else None
    )
    spacing = (
        getattr(global_resolution, "particle_spacing", None)
        if global_resolution is not None
        else None
    )
    if spacing is not None:
        return float(spacing)

    bounds = mesh.bounds
    extents = [abs(float(bounds[i + 1]) - float(bounds[i])) for i in (0, 2, 4)]
    largest = max(extents)
    active = [extent for extent in extents if extent > largest * 1e-8]
    count = mesh.n_points
    if not active or count <= 0 or not np.all(np.isfinite(active)):
        raise ValueError("Cannot estimate particle spacing from this point cloud.")
    return float(np.prod(active) / count) ** (1.0 / len(active))


def _sphere_splat_radius(mesh: Any, config: Any, body: str | None = None) -> float:
    spacing = _particle_spacing(mesh, config)
    geometries = getattr(config, "geometries", None) if config is not None else None
    global_resolution = (
        getattr(geometries, "global_resolution", None) if geometries is not None else None
    )
    configured_spacing = (
        getattr(global_resolution, "particle_spacing", None)
        if global_resolution is not None
        else None
    )
    if configured_spacing is not None and body is not None:
        generation = getattr(config, "particle_generation", None)
        for body_config in getattr(generation, "bodies", ()):
            if getattr(body_config, "name", None) != body:
                continue
            solid_body = getattr(body_config, "solid_body", None)
            refinement_to_global = (
                float(solid_body.get("refinement_to_global", 1.0))
                if isinstance(solid_body, dict)
                else 1.0
            )
            if not np.isfinite(refinement_to_global) or refinement_to_global <= 0.0:
                raise ValueError(
                    f"Invalid refinement_to_global for particle body {body!r}."
                )
            spacing /= refinement_to_global
            break
    return spacing * 0.5


def _scaling_reference(mesh: Any, field: str, body: str) -> float | None:
    reference_data = getattr(mesh, "field_data", {}).get("ScalingReference_" + field)
    if reference_data is None:
        return None
    ref_values = np.asarray(reference_data).ravel()
    if (
        ref_values.size == 1
        and np.issubdtype(ref_values.dtype, np.number)
        and np.isfinite(ref_values[0])
        and ref_values[0] > 0
    ):
        return float(ref_values[0])
    logger.warning(
        "Invalid scaling reference for particle field %r on %s; using default [0, 1] range",
        field,
        body,
    )
    return None


def _build_colour_transfer_function(
    palette: str, low: float, high: float, *, vector: bool
) -> Any:
    from vtkmodules.vtkRenderingCore import vtkColorTransferFunction

    colour_map = vtkColorTransferFunction()
    colour_map.SetColorSpaceToRGB()
    colours = _PARTICLE_PALETTES[palette]
    if palette == _DEFAULT_PALETTE and vector:
        colours = (colours[0], colours[-1])
    for index, colour in enumerate(colours):
        position = low + (high - low) * index / (len(colours) - 1)
        colour_map.AddRGBPoint(position, *colour)
    colour_map.SetNanColor(0.5, 0.5, 0.5)
    return colour_map


def _compute_vector_glyph_data(
    points: np.ndarray,
    raw_vectors: np.ndarray,
    *,
    spacing: float,
    scale_factor: float = _DEFAULT_VECTOR_SCALE_FACTOR,
    reference_max: float | None = None,
    stride: int = _DEFAULT_VECTOR_STRIDE,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Sample, scale, and clamp vector glyphs to ``scale_factor * spacing``."""
    pts = np.asarray(points, dtype=float)
    vecs = np.asarray(raw_vectors, dtype=float)
    if pts.size == 0 or vecs.size == 0 or len(pts) != len(vecs):
        empty = np.zeros((0, 3), dtype=float)
        return empty, empty, np.zeros((0,), dtype=float), 1.0
    if pts.ndim != 2 or pts.shape[1] not in (2, 3):
        raise ValueError("Particle points must be a 2D array with 2 or 3 columns.")
    if vecs.ndim != 2 or vecs.shape[1] not in (2, 3):
        raise ValueError("Vector field must be a 2D array with 2 or 3 columns.")

    step = max(1, int(stride))
    if step > 1:
        pts = pts[::step]
        vecs = vecs[::step]

    if pts.shape[1] == 2:
        pts = np.column_stack([pts, np.zeros(len(pts), dtype=float)])
    if vecs.shape[1] == 2:
        vecs = np.column_stack([vecs, np.zeros(len(vecs), dtype=float)])

    magnitudes = np.linalg.norm(vecs, axis=1)
    valid = (
        np.all(np.isfinite(pts), axis=1)
        & np.all(np.isfinite(vecs), axis=1)
        & (magnitudes > 0.0)
    )
    if not np.any(valid):
        empty = np.zeros((0, 3), dtype=float)
        return empty, empty, np.zeros((0,), dtype=float), 1.0

    valid_pts = pts[valid]
    valid_vecs = vecs[valid]
    valid_mags = magnitudes[valid]

    if reference_max is not None and np.isfinite(reference_max) and reference_max > 0.0:
        vmax = float(reference_max)
    else:
        vmax = float(np.max(valid_mags))

    max_length = float(scale_factor) * float(spacing)
    fractions = np.clip(valid_mags / vmax, 0.0, 1.0)
    arrow_lengths = fractions * max_length
    scaled_vectors = (valid_vecs / valid_mags[:, None]) * arrow_lengths[:, None]
    return valid_pts, scaled_vectors, valid_mags, vmax


class ParticleVisibility:
    """Keep particle visibility independent of frequently replaced VTK actors."""

    def __init__(self, plotter: Any) -> None:
        self.plotter = plotter
        self.scene_key: Any = None
        self.config: Any = None
        self.hidden: set[str] = set()
        self.shape_visibility: dict[str, bool] = {}
        self.body_geometry_visibility: dict[str, bool] = {}
        self.body_geometry_clipping: dict[str, bool] = {}
        self.body_geometry_available: set[str] = set()
        self.body_geometry_visibility_callback: (
            Callable[[str, bool], None] | None
        ) = None
        self.body_geometry_clipping_callback: (
            Callable[
                [
                    str,
                    bool,
                    tuple[float, float, float],
                    tuple[float, float, float],
                    bool,
                ],
                None,
            ]
            | None
        ) = None
        self.bodies: set[str] = set()
        self.actors: dict[str, Any] = {}
        self.legend: Any = None
        self.meshes: dict[str, Any] = {}
        self.colouring: dict[str, str] = {}
        self.palettes: dict[tuple[str, bool], str] = {}
        self.rescale_ranges: dict[tuple[str, bool], tuple[float, float]] = {}
        self.rescale_modes: dict[tuple[str, bool], str] = {}
        self.sphere_splats: set[str] = set()
        self.opaque_bodies: set[str] = set()
        self.clipped_bodies: set[str] = set()
        self.clip_origins: dict[str, tuple[float, float, float]] = {}
        self.clip_normals: dict[str, tuple[float, float, float]] = {}
        self.inverted_clip_bodies: set[str] = set()
        self._point_mappers: dict[str, tuple[Any, Any]] = {}
        self._particle_meshes: dict[str, Any] = {}
        self.thresholds: dict[str, tuple[str, float, float]] = {}
        self._threshold_warnings: set[tuple[str, str]] = set()
        self.scalar_bars: dict[str, Any] = {}
        self.scalar_bar_keys: dict[str, VariableKey] = {}
        self.scalar_bar_titles: dict[VariableKey, Any] = {}
        self._scalar_bar_title_bounds: dict[VariableKey, tuple[float, float, float, float]] = {}
        self.scalar_bar_font_sizes: dict[VariableKey, int] = {}
        self.scalar_bar_positions: dict[VariableKey, tuple[float, float]] = {}
        self.scalar_bar_orientations: dict[VariableKey, str] = {}
        self._colour_warnings: set[tuple[str, str]] = set()
        self.vector_fields: dict[str, str] = {}
        self.vector_actors: dict[str, Any] = {}
        self.vector_scalar_bars: dict[str, Any] = {}
        self.vector_scalar_bar_keys: dict[str, VariableKey] = {}
        self.vector_max_scale_factors: dict[str, float] = {}
        self.vector_strides: dict[str, int] = {}
        self.vector_colour_modes: dict[str, str] = {}
        self.vector_solid_colours: dict[str, tuple[float, float, float]] = {}
        self.body_colours: dict[str, tuple[float, float, float]] = {}
        self._vector_warnings: set[tuple[str, str]] = set()

    def set_scene(self, key: Any, config: Any, legend: Any = None) -> None:
        self.shape_visibility = {}
        self.body_geometry_available = set()
        self._clear_scalar_bars()
        self._clear_vector_actors()
        if key != self.scene_key:
            for body, actor in self.actors.items():
                entry = self._point_mappers.get(body)
                if entry is not None:
                    point_mapper = entry[1]
                    mesh = self._particle_meshes.get(body)
                    if mesh is not None:
                        point_mapper.SetInputData(mesh)
                    actor.SetMapper(point_mapper)
            self.hidden.clear()
            self.colouring.clear()
            self.palettes.clear()
            self.rescale_ranges.clear()
            self.rescale_modes.clear()
            self.scalar_bar_font_sizes.clear()
            self.scalar_bar_positions.clear()
            self.scalar_bar_orientations.clear()
            self.sphere_splats.clear()
            self.opaque_bodies.clear()
            self.clipped_bodies.clear()
            self.clip_origins.clear()
            self.clip_normals.clear()
            self.inverted_clip_bodies.clear()
            self.thresholds.clear()
            self._threshold_warnings.clear()
            self._point_mappers.clear()
            self._particle_meshes.clear()
            self._colour_warnings.clear()
            self.vector_fields.clear()
            self.vector_max_scale_factors.clear()
            self.vector_strides.clear()
            self.vector_colour_modes.clear()
            self.vector_solid_colours.clear()
            self.body_colours.clear()
            self._vector_warnings.clear()
            self.scene_key = key
        self.config = config
        self.bodies.clear()
        self.actors.clear()
        self.meshes.clear()
        self.legend = legend

    def add_actor(self, body: str, actor: Any, mesh: Any = None, *, initialized: bool = False) -> None:
        is_new_body = body not in self.bodies
        previous = self._point_mappers.get(body)
        is_new_actor = previous is None or previous[0] is not actor
        if is_new_actor:
            point_mapper = actor.GetMapper()
            self._point_mappers[body] = (actor, point_mapper)
        else:
            point_mapper = previous[1]
        source_mesh = mesh if mesh is not None else point_mapper.GetInput()
        source_mesh = self._wrap_particle_mesh(source_mesh)
        if source_mesh is None:
            self._particle_meshes.pop(body, None)
        else:
            self._particle_meshes[body] = source_mesh
        self.actors[body] = actor
        if initialized and mesh is not None:
            self.meshes[body] = mesh
        else:
            self.meshes.pop(body, None)
        actor.GetProperty().SetOpacity(
            1.0 if body in self.opaque_bodies else _PARTICLE_DEFAULT_OPACITY
        )
        if is_new_actor:
            actor.SetVisibility(self._particles_visible(body))
        self._refresh_particle_mesh(body)
        if body in self.sphere_splats:
            try:
                self._set_actor_representation(body, actor, True)
            except ValueError as exc:
                logger.warning("Cannot render sphere splats for %s: %s; showing points", body, exc)
        if body in self.colouring:
            self._apply_colouring(body)
        elif body in self.body_colours:
            actor.GetMapper().ScalarVisibilityOff()
            actor.GetProperty().SetColor(*self.effective_body_colour(body))
        if body in self.vector_fields:
            self._apply_vector_arrows(body)
        if is_new_body:
            self.bodies.add(body)
            self._update_legend()
            variable_keys = {
                (field, self.colourable_fields(selected_body)[field])
                for selected_body, field in self.colouring.items()
                if field in self.colourable_fields(selected_body)
            }
            variable_keys.update(
                (field, True) for field in self.vector_fields.values()
            )
            for field, is_vector in variable_keys:
                self._apply_variable_style(field, is_vector)

    @staticmethod
    def _wrap_particle_mesh(mesh: Any) -> Any:
        if mesh is None or (
            hasattr(mesh, "points") and hasattr(mesh, "point_data")
        ):
            return mesh
        if not hasattr(mesh, "GetNumberOfPoints"):
            return mesh
        from pyvista import wrap

        return wrap(mesh)

    def _set_actor_representation(self, body: str, actor: Any, splats: bool) -> None:
        point_mapper = self._point_mappers[body][1]
        if not splats:
            actor.SetMapper(point_mapper)
            return

        mesh = self._particle_meshes.get(body)
        if mesh is None:
            raise ValueError("The particle mesh is unavailable.")
        radius = _sphere_splat_radius(mesh, self.config, body)
        from pyvista import PointGaussianMapper

        mapper = PointGaussianMapper(emissive=False, scale_factor=radius)
        mapper.dataset = point_mapper.GetInput()
        mapper.SetSplatShaderCode(_SPHERE_SPLAT_SHADER)
        mapper.ScalarVisibilityOff()
        actor.SetMapper(mapper)

    def set_sphere_splats(self, body: str, enabled: bool) -> None:
        actor = self.actors[body]
        self._set_actor_representation(body, actor, enabled)
        if enabled:
            self.sphere_splats.add(body)
        else:
            self.sphere_splats.discard(body)
        if body in self.colouring:
            self._apply_colouring(body)
        self.plotter.render()

    def clip_plane_settings(
        self, body: str
    ) -> tuple[tuple[float, float, float], tuple[float, float, float], bool]:
        origin = self.clip_origins.get(body)
        if origin is None:
            mesh = self._particle_meshes.get(body)
            if mesh is None:
                mapper = self.actors[body].GetMapper()
                mesh = self._wrap_particle_mesh(mapper.GetInput())
            bounds = getattr(mesh, "bounds", None)
            if bounds is None and mesh is not None and hasattr(mesh, "GetBounds"):
                bounds = mesh.GetBounds()
            try:
                bounds = np.asarray(bounds, dtype=float)
                if bounds.shape != (6,) or not np.all(np.isfinite(bounds)):
                    raise ValueError
                origin = tuple(
                    (float(bounds[index]) + float(bounds[index + 1])) * 0.5
                    for index in (0, 2, 4)
                )
            except (TypeError, ValueError):
                origin = (0.0, 0.0, 0.0)
        normal = self.clip_normals.get(body, (1.0, 0.0, 0.0))
        return origin, normal, body in self.inverted_clip_bodies

    def set_clip_plane(
        self,
        body: str,
        origin: tuple[float, float, float],
        normal: tuple[float, float, float],
        *,
        inverted: bool = False,
    ) -> None:
        if body not in self.bodies:
            raise ValueError(f"Particle body {body!r} is unavailable")
        try:
            origin_values = np.asarray(origin, dtype=float)
            normal_values = np.asarray(normal, dtype=float)
        except (TypeError, ValueError) as exc:
            raise ValueError("Clip plane origin and normal must be numeric 3D vectors") from exc
        if (
            origin_values.shape != (3,)
            or normal_values.shape != (3,)
            or not np.all(np.isfinite(origin_values))
            or not np.all(np.isfinite(normal_values))
        ):
            raise ValueError("Clip plane origin and normal must be finite 3D vectors")
        normal_length = float(np.linalg.norm(normal_values))
        if not np.isfinite(normal_length) or normal_length == 0:
            raise ValueError("Clip plane normal must have finite, non-zero length")

        self.clip_origins[body] = tuple(float(value) for value in origin_values)
        self.clip_normals[body] = tuple(float(value / normal_length) for value in normal_values)
        if inverted:
            self.inverted_clip_bodies.add(body)
        else:
            self.inverted_clip_bodies.discard(body)
        if self.body_geometry_clipping.get(body, False):
            callback = self.body_geometry_clipping_callback
            if callback is not None:
                callback(body, True, self.clip_origins[body], self.clip_normals[body], inverted)
        self._refresh_particle_mesh(body)
        if body in self.vector_fields:
            self._apply_vector_arrows(body)
        self.plotter.render()

    def set_clipping(self, body: str, enabled: bool) -> None:
        if body not in self.bodies:
            raise ValueError(f"Particle body {body!r} is unavailable")
        if enabled:
            if body not in self.clip_origins:
                origin, normal, _ = self.clip_plane_settings(body)
                self.clip_origins[body] = origin
                self.clip_normals[body] = normal
            self.clipped_bodies.add(body)
        else:
            self.clipped_bodies.discard(body)
        self._refresh_particle_mesh(body)
        if body in self.vector_fields:
            self._apply_vector_arrows(body)
        self.plotter.render()

    def set_body_geometry_clipping(self, body: str, enabled: bool) -> None:
        if body not in self.body_geometry_available:
            return
        if enabled and body not in self.clip_origins:
            origin, normal, _ = self.clip_plane_settings(body)
            self.clip_origins[body] = origin
            self.clip_normals[body] = normal
        self.body_geometry_clipping[body] = bool(enabled)
        callback = self.body_geometry_clipping_callback
        if callback is not None:
            origin, normal, inverted = self.clip_plane_settings(body)
            callback(body, bool(enabled), origin, normal, inverted)
        self.plotter.render()

    def _filtered_particle_mesh(self, body: str) -> Any:
        mesh = self._particle_meshes.get(body)
        threshold = self.thresholds.get(body)
        if mesh is None or (body not in self.clipped_bodies and threshold is None):
            return mesh
        points = np.asarray(mesh.points, dtype=float)
        keep = np.ones(len(points), dtype=bool)
        if body in self.clipped_bodies:
            origin, normal, inverted = self.clip_plane_settings(body)
            signed_distance = (points - np.asarray(origin)) @ np.asarray(normal)
            keep &= signed_distance >= 0 if inverted else signed_distance <= 0
        if threshold is not None:
            field, low, high = threshold
            source_values = mesh.point_data.get(field)
            if source_values is None:
                self._warn_missing_threshold_field(body, field)
            else:
                values = np.asarray(source_values)
                if (
                    values.ndim == 1
                    and len(values) == len(points)
                    and np.issubdtype(values.dtype, np.number)
                    and not np.issubdtype(values.dtype, np.complexfloating)
                ):
                    values = values.astype(float)
                    keep &= np.isfinite(values) & (values >= low) & (values <= high)
                    self._threshold_warnings.discard((body, field))
                else:
                    self._warn_missing_threshold_field(body, field)
        import pyvista as pv

        filtered = pv.PolyData(points[keep])
        for name, values in mesh.point_data.items():
            filtered.point_data[name] = np.asarray(values)[keep]
        for name, values in mesh.field_data.items():
            filtered.field_data[name] = np.asarray(values)
        return filtered

    def thresholdable_fields(self, body: str) -> dict[str, tuple[float, float]]:
        """Return finite min/max values for numeric scalar particle arrays."""
        mesh = self._particle_meshes.get(body)
        if mesh is None:
            return {}
        fields: dict[str, tuple[float, float]] = {}
        for name, values in mesh.point_data.items():
            if name.startswith(("_sphinxsim_colour_", "_sphinxsim_vector_")):
                continue
            array = np.asarray(values)
            if (
                array.ndim != 1
                or not np.issubdtype(array.dtype, np.number)
                or np.issubdtype(array.dtype, np.complexfloating)
            ):
                continue
            finite = array[np.isfinite(array)]
            if finite.size:
                fields[name] = (float(np.min(finite)), float(np.max(finite)))
        return dict(sorted(fields.items()))

    def _warn_missing_threshold_field(self, body: str, field: str) -> None:
        warning = (body, field)
        if warning not in self._threshold_warnings:
            logger.warning(
                "Particle threshold field %r is unavailable for %s; showing available particles",
                field,
                body,
            )
            self._threshold_warnings.add(warning)

    def set_threshold(
        self, body: str, field: str, minimum: float, maximum: float
    ) -> None:
        fields = self.thresholdable_fields(body)
        if body not in self.bodies or field not in fields:
            raise ValueError(f"Scalar particle field {field!r} is unavailable for {body!r}")
        try:
            low, high = float(minimum), float(maximum)
        except (TypeError, ValueError) as exc:
            raise ValueError("Particle threshold bounds must be numeric") from exc
        if not np.isfinite(low) or not np.isfinite(high):
            raise ValueError("Particle threshold bounds must be finite")
        if low > high:
            raise ValueError("Particle threshold minimum must not exceed its maximum")
        self.thresholds[body] = (field, low, high)
        self._refresh_particle_mesh(body)
        if body in self.vector_fields:
            self._apply_vector_arrows(body)
        self.plotter.render()

    def clear_threshold(self, body: str) -> None:
        self.thresholds.pop(body, None)
        self._refresh_particle_mesh(body)
        if body in self.vector_fields:
            self._apply_vector_arrows(body)
        self.plotter.render()

    def _refresh_particle_mesh(self, body: str) -> None:
        entry = self._point_mappers.get(body)
        if entry is None:
            return
        mesh = self._filtered_particle_mesh(body)
        if mesh is None:
            return
        point_mapper = entry[1]
        point_mapper.SetInputData(mesh)
        point_mapper.Modified()
        actor = self.actors.get(body)
        if actor is not None and body in self.sphere_splats:
            mapper = actor.GetMapper()
            mapper.dataset = mesh
            mapper.Modified()

    def set_opaque(self, body: str, opaque: bool) -> None:
        actor = self.actors[body]
        actor.GetProperty().SetOpacity(1.0 if opaque else _PARTICLE_DEFAULT_OPACITY)
        if opaque:
            self.opaque_bodies.add(body)
        else:
            self.opaque_bodies.discard(body)
        self.plotter.render()

    def colourable_fields(self, body: str) -> dict[str, bool]:
        """Return point-data names and whether each is a vector magnitude."""
        mesh = self.meshes.get(body)
        if mesh is None:
            return {}
        fields = {}
        for name in mesh.point_data:
            if name.startswith(("_sphinxsim_colour_", "_sphinxsim_vector_")):
                continue
            values = np.asarray(mesh.point_data[name])
            if not np.issubdtype(values.dtype, np.number):
                continue
            if values.ndim == 1:
                fields[name] = False
            elif values.ndim == 2 and values.shape[1] in (2, 3):
                fields[name] = True
        return dict(sorted(fields.items()))

    def vector_fields_for(self, body: str) -> list[str]:
        """Return available 2D/3D vector field names for *body*."""
        return [
            name for name, is_vector in self.colourable_fields(body).items() if is_vector
        ]

    def set_colour(self, body: str, field: str | None) -> None:
        if field is not None and field not in self.colourable_fields(body):
            raise ValueError(f"Particle field {field!r} is unavailable for {body!r}")
        if field is None:
            self.colouring.pop(body, None)
        else:
            self.colouring[body] = field
        self._apply_colouring(body)
        if body in self.vector_fields:
            self._apply_vector_arrows(body)
        self.plotter.render()

    def effective_body_colour(self, body: str) -> tuple[float, float, float]:
        if body in self.body_colours:
            return self.body_colours[body]
        from sphinxsim.visualization.preview import _body_colour

        if self.config is not None:
            return _body_colour(body, self.config)
        return (0.48, 0.48, 0.48)

    def set_body_colour(
        self, body: str, colour: tuple[float, float, float] | None
    ) -> None:
        if body not in self.actors:
            raise ValueError(f"Particle body {body!r} is unavailable")
        if colour is None:
            self.body_colours.pop(body, None)
        else:
            if len(colour) != 3 or not all(0.0 <= component <= 1.0 for component in colour):
                raise ValueError("Body color must contain three RGB components from 0 to 1")
            self.body_colours[body] = tuple(float(component) for component in colour)
        self.colouring.pop(body, None)
        actor = self.actors[body]
        actor.GetMapper().ScalarVisibilityOff()
        actor.GetProperty().SetColor(*self.effective_body_colour(body))
        self._update_legend_colours()
        self.plotter.render()

    def reset_body_colour(self, body: str) -> None:
        self.set_body_colour(body, None)

    def set_palette(self, body: str, palette: str) -> None:
        if palette not in _PARTICLE_PALETTES:
            raise ValueError(f"Unknown particle color palette: {palette!r}")
        if body not in self.actors:
            raise ValueError(f"Particle body {body!r} is unavailable")
        field = self.colouring.get(body)
        if field is None or field not in self.colourable_fields(body):
            raise ValueError(f"Particle color field is unavailable for {body!r}")
        is_vector = self.colourable_fields(body)[field]
        self.palettes[(field, is_vector)] = palette
        self._apply_variable_style(field, is_vector)
        self.plotter.render()

    def _compute_current_range(
        self, body: str, field: str, *, is_vector: bool
    ) -> tuple[float, float]:
        values_by_body = []
        for candidate in self.meshes:
            if self.colourable_fields(candidate).get(field) is not is_vector:
                continue
            values = np.asarray(self.meshes[candidate].point_data[field]).astype(float)
            if is_vector:
                values = np.linalg.norm(values, axis=1)
            values_by_body.append(values)
        finite = np.concatenate(values_by_body) if values_by_body else np.asarray([])
        finite = finite[np.isfinite(finite)]
        if not finite.size:
            raise ValueError(f"Particle field {field!r} has no finite data for {body!r}")
        low, high = float(finite.min()), float(finite.max())
        if low == high:
            padding = max(abs(low) * 0.01, 1e-12)
            low, high = low - padding, high + padding
        return low, high

    def rescale_to_current_range(self, body: str) -> None:
        field = self.colouring.get(body)
        if field is None or body not in self.scalar_bars:
            raise ValueError(f"Particle color range is unavailable for {body!r}")
        fields = self.colourable_fields(body)
        if field not in fields:
            raise ValueError(f"Particle field {field!r} is unavailable for {body!r}")
        is_vector = fields[field]
        low, high = self._compute_current_range(body, field, is_vector=is_vector)
        self._set_rescale_range(body, field, is_vector, low, high, "current")

    def set_prescribed_range(self, body: str, low: float, high: float) -> None:
        field = self.colouring.get(body)
        if field is None or body not in self.scalar_bars:
            raise ValueError(f"Particle color range is unavailable for {body!r}")
        is_vector = self.colourable_fields(body).get(field)
        if is_vector is None:
            raise ValueError(f"Particle field {field!r} is unavailable for {body!r}")
        self._set_rescale_range(body, field, is_vector, low, high, "prescribed")

    def _set_rescale_range(
        self, body: str, field: str, is_vector: bool, low: float, high: float, mode: str
    ) -> None:
        low, high = float(low), float(high)
        if not np.isfinite(low) or not np.isfinite(high) or low >= high:
            raise ValueError("The minimum color range must be finite and less than the maximum.")
        key = (field, is_vector)
        self.rescale_ranges[key] = (low, high)
        self.rescale_modes[key] = mode
        self._apply_variable_style(field, is_vector)
        self.plotter.render()

    def _apply_variable_style(self, field: str, is_vector: bool) -> None:
        for body in self.actors:
            if (
                self.colouring.get(body) == field
                and self.colourable_fields(body).get(field) is is_vector
            ):
                self._apply_colouring(body)
        if is_vector:
            for body, selected_field in self.vector_fields.items():
                if selected_field == field:
                    self._apply_vector_arrows(body)

    def _variable_scaling_reference(self, field: str, is_vector: bool) -> float | None:
        references = [
            reference
            for body in self.meshes
            if self.colourable_fields(body).get(field) is is_vector
            if (reference := _scaling_reference(self.meshes[body], field, body)) is not None
        ]
        if not references:
            return None
        return max(references)

    def _default_colour_range(self, field: str, is_vector: bool) -> tuple[float, float]:
        reference = self._variable_scaling_reference(field, is_vector)
        if reference is None:
            return 0.0, 1.0
        return (0.0 if is_vector else -reference), reference

    def set_vector_field(self, body: str, field: str | None) -> None:
        if field is not None and field not in self.vector_fields_for(body):
            raise ValueError(f"Vector field {field!r} is unavailable for {body!r}")
        if field is None:
            self.vector_fields.pop(body, None)
        else:
            self.vector_fields[body] = field
        self._apply_vector_arrows(body)
        self.plotter.render()

    def set_vector_options(
        self,
        body: str,
        *,
        max_scale_factor: float | None = None,
        stride: int | None = None,
        colour_mode: str | None = None,
        solid_colour: tuple[float, float, float] | None = None,
    ) -> None:
        if body not in self.actors and body not in self.meshes:
            raise ValueError(f"Particle body {body!r} is unavailable")
        if max_scale_factor is not None:
            factor = float(max_scale_factor)
            if (
                not np.isfinite(factor)
                or factor < _MIN_VECTOR_SCALE_FACTOR
                or factor > _MAX_VECTOR_SCALE_FACTOR
            ):
                raise ValueError(
                    f"Vector scale factor must be between {_MIN_VECTOR_SCALE_FACTOR} and {_MAX_VECTOR_SCALE_FACTOR}."
                )
            self.vector_max_scale_factors[body] = factor
        if stride is not None:
            step = int(stride)
            if step < _MIN_VECTOR_STRIDE or step > _MAX_VECTOR_STRIDE:
                raise ValueError(
                    f"Vector stride must be between {_MIN_VECTOR_STRIDE} and {_MAX_VECTOR_STRIDE}."
                )
            self.vector_strides[body] = step
        if colour_mode is not None:
            if colour_mode not in _VECTOR_COLOUR_MODES:
                raise ValueError(f"Unknown vector color mode: {colour_mode!r}")
            self.vector_colour_modes[body] = colour_mode
        if solid_colour is not None:
            rgb = tuple(float(c) for c in solid_colour)
            if len(rgb) != 3 or any(not np.isfinite(c) or c < 0.0 or c > 1.0 for c in rgb):
                raise ValueError("Vector solid color must be an RGB tuple with values in [0, 1].")
            self.vector_solid_colours[body] = rgb
        if body in self.vector_fields:
            self._apply_vector_arrows(body)
        self.plotter.render()

    def set_vector_palette(self, body: str, palette: str) -> None:
        if palette not in _PARTICLE_PALETTES:
            raise ValueError(f"Unknown particle color palette: {palette!r}")
        if body not in self.actors and body not in self.vector_actors:
            raise ValueError(f"Particle body {body!r} is unavailable")
        field = self.vector_fields.get(body)
        if field is None:
            raise ValueError(f"Vector color field is unavailable for {body!r}")
        self.palettes[(field, True)] = palette
        self._apply_variable_style(field, True)
        self.plotter.render()

    def rescale_vector_to_current_range(self, body: str) -> None:
        field = self.vector_fields.get(body)
        if field is None or (field, True) not in self._all_scalar_bars():
            raise ValueError(f"Vector color range is unavailable for {body!r}")
        if field not in self.vector_fields_for(body):
            raise ValueError(f"Vector field {field!r} is unavailable for {body!r}")
        self.set_variable_current_range(field, True)

    def set_vector_prescribed_range(self, body: str, low: float, high: float) -> None:
        field = self.vector_fields.get(body)
        if field is None or (field, True) not in self._all_scalar_bars():
            raise ValueError(f"Vector color range is unavailable for {body!r}")
        self.set_variable_prescribed_range(field, True, low, high)

    def set_variable_palette(self, field: str, is_vector: bool, palette: str) -> None:
        if palette not in _PARTICLE_PALETTES:
            raise ValueError(f"Unknown particle color palette: {palette!r}")
        key = (field, is_vector)
        if key not in self._all_scalar_bars():
            raise ValueError(f"Particle color legend for {field!r} is unavailable")
        self.palettes[key] = palette
        self._apply_variable_style(field, is_vector)
        self.plotter.render()

    def set_variable_current_range(self, field: str, is_vector: bool) -> None:
        key = (field, is_vector)
        if key not in self._all_scalar_bars():
            raise ValueError(f"Particle color range for {field!r} is unavailable")
        body = next(
            (
                candidate
                for candidate in self.meshes
                if self.colourable_fields(candidate).get(field) is is_vector
            ),
            None,
        )
        if body is None:
            raise ValueError(f"Particle field {field!r} is unavailable")
        low, high = self._compute_current_range(body, field, is_vector=is_vector)
        self._set_rescale_range(body, field, is_vector, low, high, "current")

    def set_variable_prescribed_range(
        self, field: str, is_vector: bool, low: float, high: float
    ) -> None:
        key = (field, is_vector)
        if key not in self._all_scalar_bars():
            raise ValueError(f"Particle color range for {field!r} is unavailable")
        body = next(
            (
                candidate
                for candidate in self.meshes
                if self.colourable_fields(candidate).get(field) is is_vector
            ),
            None,
        )
        if body is None:
            raise ValueError(f"Particle field {field!r} is unavailable")
        self._set_rescale_range(body, field, is_vector, low, high, "prescribed")

    def set_scalar_bar_font_size(self, body: str | VariableKey, font_size: int) -> None:
        key = self._resolve_bar_key(body)
        if key is None or key not in self._all_scalar_bars():
            raise ValueError(f"Particle color legend is unavailable for {body!r}")
        size = int(font_size)
        if size < _MIN_SCALAR_BAR_FONT_SIZE or size > _MAX_SCALAR_BAR_FONT_SIZE:
            raise ValueError(
                f"Font size must be between {_MIN_SCALAR_BAR_FONT_SIZE} and {_MAX_SCALAR_BAR_FONT_SIZE}."
            )
        self.scalar_bar_font_sizes[key] = size
        self._layout_scalar_bars()
        self.plotter.render()

    def _renderer_aspect_ratio(self) -> float:
        try:
            rw_w, rw_h = self.plotter.render_window.GetSize()
            vx0, vy0, vx1, vy1 = self.plotter.renderers[0].GetViewport()
            vp_w = float(rw_w) * float(vx1 - vx0)
            vp_h = float(rw_h) * float(vy1 - vy0)
            if np.isfinite(vp_w) and np.isfinite(vp_h) and vp_w > 1.0 and vp_h > 1.0:
                return float(np.clip(vp_w / vp_h, 0.5, 4.0))
        except Exception:
            pass
        return _DEFAULT_VIEWPORT_ASPECT

    def scalar_bar_dimensions(
        self,
        body: str | VariableKey,
        orientation: str | None = None,
        *,
        unmoved_count: int = 1,
    ) -> tuple[float, float]:
        key = self._resolve_bar_key(body) or body
        font_size = self.scalar_bar_font_sizes.get(key, _DEFAULT_SCALAR_BAR_FONT_SIZE)
        scale = float(font_size) / float(_DEFAULT_SCALAR_BAR_FONT_SIZE)
        orient = orientation or self.scalar_bar_orientations.get(key, "horizontal")
        if orient == "vertical":
            aspect = self._renderer_aspect_ratio()
            base_width = float(np.clip(_VERTICAL_SHORT_AXIS_HEIGHT_RATIO / aspect, 0.04, 0.12))
            base_height = float(
                np.clip(
                    _HORIZONTAL_BASE_WIDTH * _VERTICAL_LONG_AXIS_WIDTH_RATIO * aspect,
                    0.24,
                    0.42,
                )
            )
            width = min(0.28, base_width * scale)
            height = min(0.75, base_height * scale)
            return width, height
        width = min(0.55, _HORIZONTAL_BASE_WIDTH * scale)
        base_height = min(_HORIZONTAL_BASE_HEIGHT, 0.8 / max(1, unmoved_count))
        height = min(0.28, base_height * scale)
        return width, height

    def _vertical_top_margin(self, body: str | VariableKey) -> float:
        key = self._resolve_bar_key(body) or body
        font_size = self.scalar_bar_font_sizes.get(key, _DEFAULT_SCALAR_BAR_FONT_SIZE)
        try:
            _, rw_h = self.plotter.render_window.GetSize()
            _, vy0, _, vy1 = self.plotter.renderers[0].GetViewport()
            vp_h = float(rw_h) * float(vy1 - vy0)
            if np.isfinite(vp_h) and vp_h > 1.0:
                return float(_VIEWPORT_CLAMP_MARGIN + (font_size + 6.0) / vp_h)
        except Exception:
            pass
        return _VIEWPORT_CLAMP_MARGIN + 0.025

    def _resolve_bar_key(self, value: str | VariableKey) -> VariableKey | None:
        if (
            isinstance(value, tuple)
            and len(value) == 2
            and isinstance(value[0], str)
            and isinstance(value[1], bool)
        ):
            return value
        if isinstance(value, str):
            return self.scalar_bar_keys.get(value) or self.vector_scalar_bar_keys.get(value)
        return None

    def _all_scalar_bars(self) -> dict[VariableKey, Any]:
        bars: dict[VariableKey, Any] = {}
        for body, bar in self.scalar_bars.items():
            key = self.scalar_bar_keys.get(body)
            if key is not None:
                bars[key] = bar
        for body, bar in self.vector_scalar_bars.items():
            key = self.vector_scalar_bar_keys.get(body)
            if key is not None:
                bars[key] = bar
        return bars

    def _is_scalar_bar_visible(self, key: VariableKey) -> bool:
        field, is_vector = key
        for body, selected_field in self.colouring.items():
            actor = self.actors.get(body)
            if (
                selected_field == field
                and self.colourable_fields(body).get(field) is is_vector
                and body not in self.hidden
                and actor is not None
                and bool(actor.GetVisibility())
            ):
                return True
        if is_vector:
            for body, selected_field in self.vector_fields.items():
                actor = self.vector_actors.get(body)
                if (
                    selected_field == field
                    and self.vector_colour_modes.get(body, _DEFAULT_VECTOR_COLOUR_MODE)
                    == "magnitude"
                    and actor is not None
                    and bool(actor.GetVisibility())
                ):
                    return True
        return False

    def _remove_vector_actor(self, body: str) -> None:
        actor = self.vector_actors.pop(body, None)
        if actor is not None:
            self.plotter.renderers[0].RemoveActor(actor)

    def _clear_vector_actors(self) -> None:
        for body in list(self.vector_actors):
            self._remove_vector_actor(body)

    def move_scalar_bar(
        self,
        body: str | VariableKey,
        cursor_vx: float,
        cursor_vy: float,
        *,
        grab_offset: tuple[float, float] = (0.5, 0.5),
    ) -> str:
        key = self._resolve_bar_key(body)
        if key is None or key not in self._all_scalar_bars():
            raise ValueError(f"Particle color legend is unavailable for {body!r}")
        vx = float(np.clip(cursor_vx, 0.0, 1.0))
        vy = float(np.clip(cursor_vy, 0.0, 1.0))
        prev_orient = self.scalar_bar_orientations.get(key, "horizontal")

        if prev_orient == "horizontal":
            near_side_edge = (
                vx <= _VERTICAL_ENTER_MARGIN or vx >= 1.0 - _VERTICAL_ENTER_MARGIN
            )
            new_orient = "vertical" if near_side_edge else "horizontal"
        else:
            stay_vertical = (
                vx <= _VERTICAL_EXIT_MARGIN or vx >= 1.0 - _VERTICAL_EXIT_MARGIN
            )
            new_orient = "vertical" if stay_vertical else "horizontal"

        width, height = self.scalar_bar_dimensions(key, new_orient)
        if new_orient != prev_orient:
            u, v = 0.5, 0.5
        else:
            u = float(np.clip(grab_offset[0], 0.0, 1.0))
            v = float(np.clip(grab_offset[1], 0.0, 1.0))

        top_margin = (
            self._vertical_top_margin(key)
            if new_orient == "vertical"
            else _VIEWPORT_CLAMP_MARGIN
        )
        max_y = max(_VIEWPORT_CLAMP_MARGIN, 1.0 - height - top_margin)
        pos_y = float(np.clip(vy - v * height, _VIEWPORT_CLAMP_MARGIN, max_y))
        if new_orient == "vertical":
            if vx < 0.5:
                pos_x = _VERTICAL_EDGE_MARGIN
            else:
                pos_x = max(_VIEWPORT_CLAMP_MARGIN, 1.0 - _VERTICAL_EDGE_MARGIN - width)
        else:
            max_x = max(_VIEWPORT_CLAMP_MARGIN, 1.0 - width - _VIEWPORT_CLAMP_MARGIN)
            pos_x = float(np.clip(vx - u * width, _VIEWPORT_CLAMP_MARGIN, max_x))

        self.scalar_bar_orientations[key] = new_orient
        self.scalar_bar_positions[key] = (pos_x, pos_y)
        self._layout_scalar_bars()
        self.plotter.render()
        return new_orient

    def _remove_scalar_bar(
        self, body: str, *, is_vector: bool = False, relayout: bool = True
    ) -> None:
        target = self.vector_scalar_bars if is_vector else self.scalar_bars
        key_map = self.vector_scalar_bar_keys if is_vector else self.scalar_bar_keys
        bar = target.pop(body, None)
        key = key_map.pop(body, None)
        if bar is not None and key is not None and not is_vector:
            if key not in self.scalar_bar_keys.values():
                for vector_body, field in self.vector_fields.items():
                    if (
                        (field, True) == key
                        and self.vector_colour_modes.get(
                            vector_body, _DEFAULT_VECTOR_COLOUR_MODE
                        )
                        == "magnitude"
                    ):
                        self.vector_scalar_bars[vector_body] = bar
                        self.vector_scalar_bar_keys[vector_body] = key
                        break
        if bar is not None and not any(
            bar is other for other in (*self.scalar_bars.values(), *self.vector_scalar_bars.values())
        ):
            self.plotter.renderers[0].RemoveActor(bar)
        key_still_used = key is not None and (
            key in self.scalar_bar_keys.values() or key in self.vector_scalar_bar_keys.values()
        )
        if key is not None and not key_still_used:
            title_actor = self.scalar_bar_titles.pop(key, None)
            if title_actor is not None:
                self.plotter.renderers[0].RemoveActor(title_actor)
            self._scalar_bar_title_bounds.pop(key, None)
        if relayout:
            self._layout_scalar_bars()

    def _clear_scalar_bars(self) -> None:
        if not self.scalar_bars and not self.vector_scalar_bars and not self.scalar_bar_titles:
            self.scalar_bar_keys.clear()
            self.vector_scalar_bar_keys.clear()
            self._layout_scalar_bars()
            return
        renderer = self.plotter.renderers[0]
        bars = {id(bar): bar for bar in self._all_scalar_bars().values()}
        for bar in bars.values():
            renderer.RemoveActor(bar)
        titles = {id(actor): actor for actor in self.scalar_bar_titles.values()}
        for actor in titles.values():
            renderer.RemoveActor(actor)
        self.scalar_bars.clear()
        self.scalar_bar_keys.clear()
        self.vector_scalar_bars.clear()
        self.vector_scalar_bar_keys.clear()
        self.scalar_bar_titles.clear()
        self._scalar_bar_title_bounds.clear()
        self._layout_scalar_bars()

    def _ensure_scalar_bar(
        self,
        body: str,
        field: str,
        is_vector: bool,
        colour_map: Any,
        title: str,
        *,
        is_vector_bar: bool = False,
    ) -> Any:
        from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
        from vtkmodules.vtkRenderingCore import vtkRenderer, vtkTextActor

        key = (field, is_vector)
        target = self.vector_scalar_bars if is_vector_bar else self.scalar_bars
        key_map = self.vector_scalar_bar_keys if is_vector_bar else self.scalar_bar_keys
        renderer = self.plotter.renderers[0]
        if key_map.get(body) != key and body in target:
            self._remove_scalar_bar(body, is_vector=is_vector_bar, relayout=False)
        bar = self._all_scalar_bars().get(key)
        if bar is None:
            bar = vtkScalarBarActor()
            renderer.AddActor(bar)
        target[body] = bar
        key_map[body] = key
        if key not in self.scalar_bar_titles and isinstance(renderer, vtkRenderer):
            title_actor = vtkTextActor()
            self.scalar_bar_titles[key] = title_actor
            renderer.AddActor(title_actor)
        bar.SetLookupTable(colour_map)
        bar.SetTitle(title)
        bar.SetNumberOfLabels(3)
        return bar

    def _reuse_variable_colour_map(
        self, key: VariableKey, colour_map: Any
    ) -> Any:
        bar = self._all_scalar_bars().get(key)
        if bar is None:
            return colour_map
        shared_map = bar.GetLookupTable()
        shared_map.DeepCopy(colour_map)
        return shared_map

    def _update_scalar_bar_title(
        self,
        body: VariableKey,
        bar: Any,
        *,
        orientation: str,
        pos_x: float,
        pos_y: float,
        width: float,
        height: float,
    ) -> None:
        title_actor = self.scalar_bar_titles.get(body)
        if title_actor is None:
            self._scalar_bar_title_bounds.pop(body, None)
            return
        title_text = bar.GetTitle() or ""
        title_actor.SetInput(title_text)
        visible = bool(bar.GetVisibility()) and bool(title_text)
        title_actor.SetVisibility(visible)
        if not visible:
            self._scalar_bar_title_bounds.pop(body, None)
            return

        tp = title_actor.GetTextProperty()
        tp.ShallowCopy(bar.GetTitleTextProperty())
        tp.SetOpacity(1.0)
        tp.SetJustificationToLeft()
        tp.SetVerticalJustificationToBottom()
        title_actor.GetPositionCoordinate().SetCoordinateSystemToDisplay()

        renderer = self.plotter.renderers[0]
        rw_w, rw_h = self.plotter.render_window.GetSize()
        vx0, vy0, vx1, vy1 = renderer.GetViewport()
        rx0 = float(vx0) * float(rw_w)
        ry0 = float(vy0) * float(rw_h)
        rw = max(1.0, float(vx1 - vx0) * float(rw_w))
        rh = max(1.0, float(vy1 - vy0) * float(rw_h))

        size = [0.0, 0.0]
        title_actor.GetSize(renderer, size)
        title_w = max(0.0, float(size[0]))
        title_h = max(float(tp.GetFontSize()), float(size[1]))

        bar_left_px = rx0 + pos_x * rw
        bar_right_px = rx0 + (pos_x + width) * rw
        bar_bot_px = ry0 + pos_y * rh
        bar_top_px = ry0 + (pos_y + height) * rh

        font_size = tp.GetFontSize()
        label_font_size = bar.GetLabelTextProperty().GetFontSize()

        if orientation == "vertical":
            if pos_x + width * 0.5 < 0.5:
                desired_x = bar_left_px
            else:
                desired_x = bar_right_px - title_w
            desired_y = bar_top_px - round(0.15 * font_size)
        else:
            desired_x = 0.5 * (bar_left_px + bar_right_px) - 0.5 * title_w
            if (
                pos_x + width >= 1.0 - _VERTICAL_EDGE_MARGIN - 0.01
                and desired_x + title_w > bar_right_px
            ):
                desired_x = bar_right_px - title_w
            elif pos_x <= _VERTICAL_EDGE_MARGIN + 0.01 and desired_x < bar_left_px:
                desired_x = bar_left_px
            desired_y = (
                bar_bot_px
                + (bar_top_px - bar_bot_px) * _HORIZONTAL_BAR_RATIO
                + label_font_size
                + max(4, round(0.35 * font_size))
            )

        pad_x = max(6.0, _VIEWPORT_CLAMP_MARGIN * rw)
        min_x = rx0 + pad_x
        max_x = max(min_x, rx0 + rw - pad_x - title_w)
        title_x_px = float(np.clip(desired_x, min_x, max_x))

        min_y = ry0 + 4.0
        max_y = max(min_y, ry0 + rh - title_h - 4.0)
        title_y_px = float(np.clip(desired_y, min_y, max_y))

        title_actor.SetPosition(title_x_px, title_y_px)
        self._scalar_bar_title_bounds[body] = (
            title_x_px,
            title_y_px,
            title_x_px + title_w,
            title_y_px + title_h,
        )

    def _apply_scalar_bar_style(
        self,
        body: VariableKey,
        bar: Any,
        *,
        orientation: str,
        pos_x: float,
        pos_y: float,
        width: float,
        height: float,
    ) -> None:
        font_size = self.scalar_bar_font_sizes.get(body, _DEFAULT_SCALAR_BAR_FONT_SIZE)
        label_font_size = max(_MIN_SCALAR_BAR_FONT_SIZE, round(font_size * 0.85))
        bar.UnconstrainedFontSizeOn()
        title_prop = bar.GetTitleTextProperty()
        title_prop.SetFontSize(font_size)
        title_prop.SetItalic(False)
        if body in self.scalar_bar_titles:
            title_prop.SetOpacity(0.0)
        label_prop = bar.GetLabelTextProperty()
        label_prop.SetFontSize(label_font_size)
        label_prop.SetItalic(False)

        if orientation == "vertical":
            bar.SetOrientationToVertical()
            bar.SetBarRatio(_VERTICAL_BAR_RATIO)
            if pos_x + width * 0.5 > 0.5:
                bar.SetTextPositionToPrecedeScalarBar()
            else:
                bar.SetTextPositionToSucceedScalarBar()
        else:
            bar.SetOrientationToHorizontal()
            bar.SetBarRatio(_HORIZONTAL_BAR_RATIO)
            bar.SetTextPositionToSucceedScalarBar()

        bar.SetPosition(pos_x, pos_y)
        bar.SetWidth(width)
        bar.SetHeight(height)
        self._update_scalar_bar_title(
            body,
            bar,
            orientation=orientation,
            pos_x=pos_x,
            pos_y=pos_y,
            width=width,
            height=height,
        )

    def _layout_scalar_bars(self) -> None:
        all_bars = self._all_scalar_bars()
        visible = [
            (body, bar)
            for body, bar in sorted(all_bars.items())
            if self._is_scalar_bar_visible(body)
        ]
        for body, bar in all_bars.items():
            is_visible = self._is_scalar_bar_visible(body)
            bar.SetVisibility(is_visible)
            title_actor = self.scalar_bar_titles.get(body)
            if title_actor is not None:
                title_actor.SetVisibility(is_visible)
            if not is_visible:
                self._scalar_bar_title_bounds.pop(body, None)

        unmoved = [
            (body, bar)
            for body, bar in visible
            if body not in self.scalar_bar_positions
        ]
        unmoved_count = len(unmoved)
        for index, (body, bar) in enumerate(unmoved):
            width, height = self.scalar_bar_dimensions(
                body, "horizontal", unmoved_count=unmoved_count
            )
            pos_x = max(_VIEWPORT_CLAMP_MARGIN, 0.97 - width)
            pos_y = PARTICLE_OVERLAY_CENTER_Y - height / 2 + index * 0.85 / unmoved_count
            if self.scalar_bar_font_sizes.get(body, _DEFAULT_SCALAR_BAR_FONT_SIZE) != _DEFAULT_SCALAR_BAR_FONT_SIZE:
                max_y = max(_VIEWPORT_CLAMP_MARGIN, 1.0 - height - _VIEWPORT_CLAMP_MARGIN)
                pos_y = float(np.clip(pos_y, _VIEWPORT_CLAMP_MARGIN, max_y))
            self._apply_scalar_bar_style(
                body,
                bar,
                orientation="horizontal",
                pos_x=pos_x,
                pos_y=pos_y,
                width=width,
                height=height,
            )

        for body, bar in visible:
            if body not in self.scalar_bar_positions:
                continue
            orient = self.scalar_bar_orientations.get(body, "horizontal")
            width, height = self.scalar_bar_dimensions(body, orient)
            raw_x, raw_y = self.scalar_bar_positions[body]
            top_margin = (
                self._vertical_top_margin(body)
                if orient == "vertical"
                else _VIEWPORT_CLAMP_MARGIN
            )
            max_y = max(_VIEWPORT_CLAMP_MARGIN, 1.0 - height - top_margin)
            pos_y = float(np.clip(raw_y, _VIEWPORT_CLAMP_MARGIN, max_y))
            if orient == "vertical":
                if raw_x + width * 0.5 < 0.5:
                    pos_x = _VERTICAL_EDGE_MARGIN
                else:
                    pos_x = max(_VIEWPORT_CLAMP_MARGIN, 1.0 - _VERTICAL_EDGE_MARGIN - width)
            else:
                max_x = max(_VIEWPORT_CLAMP_MARGIN, 1.0 - width - _VIEWPORT_CLAMP_MARGIN)
                pos_x = float(np.clip(raw_x, _VIEWPORT_CLAMP_MARGIN, max_x))
            self.scalar_bar_positions[body] = (pos_x, pos_y)
            self._apply_scalar_bar_style(
                body,
                bar,
                orientation=orient,
                pos_x=pos_x,
                pos_y=pos_y,
                width=width,
                height=height,
            )

    def _apply_colouring(self, body: str) -> None:
        actor = self.actors.get(body)
        if actor is None:
            self._remove_scalar_bar(body)
            return
        mapper = actor.GetMapper()
        field = self.colouring.get(body)
        if field is None:
            self._remove_scalar_bar(body)
            mapper.ScalarVisibilityOff()
            actor.GetProperty().SetColor(*self.effective_body_colour(body))
            return
        fields = self.colourable_fields(body)
        if field not in fields:
            self._remove_scalar_bar(body)
            mapper.ScalarVisibilityOff()
            actor.GetProperty().SetColor(*self.effective_body_colour(body))
            warning = (body, field)
            if warning not in self._colour_warnings:
                logger.warning("Particle field %r is unavailable for %s; showing body colour until it returns", field, body)
                self._colour_warnings.add(warning)
            return
        self._colour_warnings.discard((body, field))
        mesh = self.meshes[body]
        vector = fields[field]
        values = np.asarray(mesh.point_data[field])
        values = np.linalg.norm(values.astype(float), axis=1) if vector else values.astype(float)
        finite = values[np.isfinite(values)]
        if not finite.size:
            self._remove_scalar_bar(body)
            mapper.ScalarVisibilityOff()
            actor.GetProperty().SetColor(*self.effective_body_colour(body))
            logger.warning("Particle field %r for %s has no finite values; showing body colour", field, body)
            return
        default_range = self._default_colour_range(field, vector)
        low, high = self.rescale_ranges.get((field, vector), default_range)

        palette = self.palettes.get((field, vector), _DEFAULT_PALETTE)
        colour_map = _build_colour_transfer_function(palette, low, high, vector=vector)
        colour_map = self._reuse_variable_colour_map((field, vector), colour_map)
        array_name = "_sphinxsim_colour_" + field
        if body in self.sphere_splats and mapper.IsA("vtkPointGaussianMapper"):
            from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy

            # VTK's Gaussian mapper requires direct RGB(A), not mapped scalars.
            rgba = colour_map.MapScalars(numpy_to_vtk(values, deep=True), 0, 0)
            array_name += "_rgba"
            mesh.point_data[array_name] = vtk_to_numpy(rgba)
            mapper.SetColorModeToDirectScalars()
        else:
            mesh.point_data[array_name] = values
            mapper.SetColorModeToMapScalars()
        self._refresh_particle_mesh(body)
        mapper.SetScalarModeToUsePointFieldData()
        mapper.SelectColorArray(array_name)
        mapper.SetLookupTable(colour_map)
        mapper.SetScalarRange(low, high)
        mapper.ScalarVisibilityOn()
        self._ensure_scalar_bar(
            body,
            field,
            vector,
            colour_map,
            field + (" magnitude" if vector else ""),
        )
        self._layout_scalar_bars()

    def _apply_vector_arrows(self, body: str) -> None:
        field = self.vector_fields.get(body)
        if field is None:
            self._remove_scalar_bar(body, is_vector=True)
            self._remove_vector_actor(body)
            return

        if body not in self.meshes or field not in self.vector_fields_for(body):
            self._remove_scalar_bar(body, is_vector=True)
            existing = self.vector_actors.get(body)
            if existing is not None:
                existing.SetVisibility(False)
            warning = (body, field)
            if warning not in self._vector_warnings:
                logger.warning(
                    "Vector field %r is unavailable for %s; hiding arrows until it returns",
                    field,
                    body,
                )
                self._vector_warnings.add(warning)
            self._layout_scalar_bars()
            return
        self._vector_warnings.discard((body, field))

        full_mesh = self.meshes[body]
        mesh = self._filtered_particle_mesh(body)
        if mesh is None:
            self._remove_scalar_bar(body, is_vector=True)
            existing = self.vector_actors.get(body)
            if existing is not None:
                existing.SetVisibility(False)
            self._layout_scalar_bars()
            return

        try:
            spacing = _particle_spacing(full_mesh, self.config)
        except ValueError as exc:
            logger.warning("Cannot render vector arrows for %s: %s", body, exc)
            self._remove_scalar_bar(body, is_vector=True)
            existing = self.vector_actors.get(body)
            if existing is not None:
                existing.SetVisibility(False)
            self._layout_scalar_bars()
            return

        prescribed = self.rescale_ranges.get((field, True))
        reference_max = (
            prescribed[1]
            if prescribed is not None and prescribed[1] > 0
            else self._variable_scaling_reference(field, True)
        )
        pts, scaled_vectors, magnitudes, _ = _compute_vector_glyph_data(
            mesh.points,
            mesh.point_data[field],
            spacing=spacing,
            scale_factor=self.vector_max_scale_factors.get(
                body, _DEFAULT_VECTOR_SCALE_FACTOR
            ),
            reference_max=reference_max,
            stride=self.vector_strides.get(body, _DEFAULT_VECTOR_STRIDE),
        )
        if len(pts) == 0:
            self._remove_scalar_bar(body, is_vector=True)
            existing = self.vector_actors.get(body)
            if existing is not None:
                existing.SetVisibility(False)
            self._layout_scalar_bars()
            return

        from vtkmodules.util.numpy_support import numpy_to_vtk
        from vtkmodules.vtkCommonCore import vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkPolyData
        from vtkmodules.vtkFiltersCore import vtkGlyph3D
        from vtkmodules.vtkFiltersSources import vtkArrowSource
        from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

        glyph_input = vtkPolyData()
        vtk_points = vtkPoints()
        vtk_points.SetData(numpy_to_vtk(np.ascontiguousarray(pts, dtype=np.float64), deep=True))
        glyph_input.SetPoints(vtk_points)

        vec_vtk = numpy_to_vtk(
            np.ascontiguousarray(scaled_vectors, dtype=np.float64), deep=True
        )
        vec_vtk.SetName("_sphinxsim_vector_scaled")
        glyph_input.GetPointData().SetVectors(vec_vtk)

        mag_vtk = numpy_to_vtk(
            np.ascontiguousarray(magnitudes, dtype=np.float64), deep=True
        )
        mag_vtk.SetName("_sphinxsim_vector_magnitude")
        glyph_input.GetPointData().SetScalars(mag_vtk)

        arrow_source = vtkArrowSource()
        arrow_source.SetTipResolution(8)
        arrow_source.SetShaftResolution(8)
        arrow_source.SetTipLength(0.35)
        arrow_source.SetTipRadius(0.10)
        arrow_source.SetShaftRadius(0.03)

        glyph = vtkGlyph3D()
        glyph.SetSourceConnection(arrow_source.GetOutputPort())
        glyph.SetInputData(glyph_input)
        glyph.SetVectorModeToUseVector()
        glyph.SetScaleModeToScaleByVector()
        glyph.SetScaleFactor(1.0)
        glyph.OrientOn()
        glyph.ClampingOff()
        glyph.SetColorModeToColorByScalar()
        glyph.Update()

        glyph_poly = vtkPolyData()
        glyph_poly.ShallowCopy(glyph.GetOutput())

        renderer = self.plotter.renderers[0]
        actor = self.vector_actors.get(body)
        if actor is None:
            mapper = vtkPolyDataMapper()
            actor = vtkActor()
            actor.SetMapper(mapper)
            self.vector_actors[body] = actor
            renderer.AddActor(actor)
        else:
            mapper = actor.GetMapper()

        mapper.SetInputData(glyph_poly)
        mapper.Modified()
        actor.SetVisibility(self.shape_visibility.get(f"shape:{body}", True))
        actor.GetProperty().SetOpacity(1.0)

        colour_mode = self.vector_colour_modes.get(body, _DEFAULT_VECTOR_COLOUR_MODE)
        if colour_mode == "solid":
            self._remove_scalar_bar(body, is_vector=True, relayout=False)
            mapper.ScalarVisibilityOff()
            solid = self.vector_solid_colours.get(body, _DEFAULT_VECTOR_SOLID_COLOUR)
            actor.GetProperty().SetColor(*solid)
        else:
            variable_key = (field, True)
            shares_particle_bar = variable_key in self.scalar_bar_keys.values()
            if shares_particle_bar:
                default_range = self._default_colour_range(field, True)
                palette = self.palettes.get((field, True), _DEFAULT_PALETTE)
                self._remove_scalar_bar(body, is_vector=True, relayout=False)
            else:
                default_range = self._default_colour_range(field, True)
                palette = self.palettes.get((field, True), _DEFAULT_PALETTE)
            low, high = self.rescale_ranges.get((field, True), default_range)
            colour_map = _build_colour_transfer_function(
                palette, low, high, vector=True
            )
            colour_map = self._reuse_variable_colour_map((field, True), colour_map)
            mapper.SetScalarModeToUsePointFieldData()
            mapper.SelectColorArray("_sphinxsim_vector_magnitude")
            mapper.SetColorModeToMapScalars()
            mapper.SetLookupTable(colour_map)
            mapper.SetScalarRange(low, high)
            mapper.ScalarVisibilityOn()
            if not shares_particle_bar:
                self._ensure_scalar_bar(
                    body,
                    field,
                    True,
                    colour_map,
                    field + " magnitude",
                    is_vector_bar=True,
                )
        self._layout_scalar_bars()

    def set_visible(self, body: str, visible: bool) -> None:
        if visible:
            self.hidden.discard(body)
        else:
            self.hidden.add(body)
        self.refresh_body_visibility(body)

    def _particles_visible(self, body: str) -> bool:
        return self.shape_visibility.get(f"shape:{body}", True) and body not in self.hidden

    def refresh_body_visibility(self, body: str) -> None:
        actor = self.actors.get(body)
        if actor is not None:
            actor.SetVisibility(self._particles_visible(body))
        if body in self.vector_fields:
            self._apply_vector_arrows(body)
        else:
            self._layout_scalar_bars()
        self._update_legend_colours()
        self.plotter.render()

    def set_body_geometry_visible(self, body: str, visible: bool) -> None:
        key = f"surface:{body}"
        if key not in self.body_geometry_visibility:
            return
        self.body_geometry_visibility[key] = bool(visible)
        callback = self.body_geometry_visibility_callback
        if callback is not None:
            callback(body, bool(visible))
        self.plotter.render()

    def _update_legend(self) -> None:
        from sphinxsim.visualization.preview import _draw_legend, _legend_entries_for_config

        entries = _legend_entries_for_config(self.config, self.bodies)
        self.plotter.subplot(0, 0)
        self.legend = _draw_legend(self.plotter, entries)
        self._update_legend_colours()

    def _update_legend_colours(self) -> None:
        from sphinxsim.visualization.preview import _ordered_body_names

        if self.legend is not None:
            for index, body in enumerate(
                _ordered_body_names(self.config, self.bodies)
            ):
                colour = self.effective_body_colour(body)
                scale = 1.0 if self._particles_visible(body) else 0.75
                self.legend.SetEntryColor(index, *(component * scale for component in colour))

    def body_at(self, x: float, y: float) -> str | None:
        """Find a legend row from VTK display coordinates (origin at bottom left)."""
        if self.legend is None or not self.bodies:
            return None
        renderer = self.plotter.renderers[0]
        left, bottom = self.legend.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        right, top = self.legend.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        padding = self.legend.GetPadding()
        left += padding
        right -= padding
        bottom += padding
        top -= padding
        if not (left <= x <= right and bottom <= y <= top) or top <= bottom:
            return None
        from sphinxsim.visualization.preview import _ordered_body_names

        names = _ordered_body_names(self.config, self.bodies)
        index = min(int((top - y) * len(names) / (top - bottom)), len(names) - 1)
        return names[index]

    def scalar_bar_at(self, x: float, y: float) -> VariableKey | None:
        renderer = self.plotter.renderers[0]
        for key, bar in self._all_scalar_bars().items():
            if not bar.GetVisibility():
                continue
            left, bottom = bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
            right, top = bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
            if left <= x <= right and bottom <= y <= top:
                return key
            t_bounds = self._scalar_bar_title_bounds.get(key)
            if t_bounds is not None:
                t_left, t_bottom, t_right, t_top = t_bounds
                if t_left <= x <= t_right and t_bottom <= y <= t_top:
                    return key
        return None


def widget_display_coords(
    widget: Any, render_window: Any, pos: Any
) -> tuple[float, float] | None:
    if render_window is None or not widget.width() or not widget.height():
        return None
    width, height = render_window.GetSize()
    x = float(pos.x()) * width / widget.width()
    y = (widget.height() - float(pos.y())) * height / widget.height()
    return x, y


def install_particle_menu(widget: Any, controller: ParticleVisibility) -> Any:
    """Install a Qt event filter without stealing VTK's right-drag gesture."""
    from qtpy import QtCore, QtGui, QtWidgets

    if not isinstance(widget, QtWidgets.QWidget):
        return None

    class ParticleMenuFilter(QtCore.QObject):
        def __init__(self) -> None:
            super().__init__(widget)
            self.pressed = None
            self.dragging_bar: dict[str, Any] | None = None
            self._resize_pending = False
            self.menu = None

        @staticmethod
        def _format_probe_value(value: Any, *, integer: bool = False) -> str:
            array = np.asarray(value)
            if array.ndim == 0:
                if integer and np.issubdtype(array.dtype, np.integer):
                    return str(int(array))
                scalar = float(array)
                if integer and np.isfinite(scalar) and scalar.is_integer():
                    return str(int(scalar))
                return f"{scalar:.8g}"
            return "(" + ", ".join(
                f"{float(component):.8g}" for component in array
            ) + ")"

        @staticmethod
        def _actor_identity(actor: Any) -> str:
            return actor.GetAddressAsString("")

        def _pick_particle_values_at(
            self, x: float, y: float, global_position: Any
        ) -> bool:
            visible_actors = {
                self._actor_identity(actor): body
                for body, actor in controller.actors.items()
                if actor.GetVisibility()
            }
            if not visible_actors:
                return False
            from vtkmodules.vtkRenderingCore import vtkPointPicker

            picker = vtkPointPicker()
            picker.SetTolerance(0.01)
            picker.PickFromListOn()
            for body, actor in controller.actors.items():
                if body in controller.bodies and actor.GetVisibility():
                    picker.AddPickList(actor)
            if not picker.Pick(x, y, 0, controller.plotter.renderers[0]):
                return False
            body = visible_actors.get(self._actor_identity(picker.GetActor()))
            point_id = int(picker.GetPointId())
            mapper_entry = controller._point_mappers.get(body) if body is not None else None
            if point_id < 0 or mapper_entry is None:
                return False
            mesh = controller._wrap_particle_mesh(mapper_entry[1].GetInput())
            if mesh is None or point_id >= len(mesh.points):
                return False

            point_data = mesh.point_data
            if self.menu is not None:
                self.menu.close()
                self.menu.deleteLater()
            self.menu = QtWidgets.QMenu(widget.window())
            self.menu.setObjectName("sphinxsim-particle-probe-menu")
            body_action = self.menu.addAction(f"Particle: {body}")
            body_action.setEnabled(False)
            self.menu.addSeparator()
            original_ids = point_data.get("OriginalID")
            if original_ids is not None and len(original_ids) == len(mesh.points):
                original_action = self.menu.addAction(
                    "OriginalID: "
                    + self._format_probe_value(original_ids[point_id], integer=True)
                )
                original_action.setEnabled(False)
            position_action = self.menu.addAction(
                "Position: " + self._format_probe_value(mesh.points[point_id])
            )
            position_action.setEnabled(False)
            for field, raw_values in sorted(point_data.items()):
                if field.startswith(("_sphinxsim_colour_", "_sphinxsim_vector_")):
                    continue
                values = np.asarray(raw_values)
                if (
                    len(values) != len(mesh.points)
                    or not np.issubdtype(values.dtype, np.number)
                    or np.issubdtype(values.dtype, np.complexfloating)
                    or values.ndim not in (1, 2)
                    or (values.ndim == 2 and values.shape[1] not in (2, 3))
                ):
                    continue
                value_action = self.menu.addAction(
                    f"{field}: {self._format_probe_value(values[point_id], integer=field == 'OriginalID')}"
                )
                value_action.setEnabled(False)
            self.menu.popup(global_position)
            return True

        def _display_coords(self, pos: Any) -> tuple[float, float] | None:
            return widget_display_coords(widget, controller.plotter.render_window, pos)

        def _renderer_norm_coords(self, pos: Any) -> tuple[float, float] | None:
            coords = self._display_coords(pos)
            if coords is None:
                return None
            x, y = coords
            width, height = controller.plotter.render_window.GetSize()
            renderer = controller.plotter.renderers[0]
            vp_xmin, vp_ymin, vp_xmax, vp_ymax = renderer.GetViewport()
            rx0, ry0 = vp_xmin * width, vp_ymin * height
            rw = max(1.0, (vp_xmax - vp_xmin) * width)
            rh = max(1.0, (vp_ymax - vp_ymin) * height)
            return (x - rx0) / rw, (y - ry0) / rh

        def _target_at(self, pos: Any) -> tuple[str, str | VariableKey] | None:
            coords = self._display_coords(pos)
            if coords is None:
                return None
            x, y = coords
            body = controller.scalar_bar_at(x, y)
            if body is not None:
                return ("palette", body)
            body = controller.body_at(x, y)
            return ("particle", body) if body is not None else None

        def eventFilter(self, watched: Any, event: Any) -> bool:
            event_type = event.type()
            if event_type == QtCore.QEvent.Type.MouseButtonPress:
                if event.button() == QtCore.Qt.MouseButton.LeftButton:
                    coords = self._display_coords(event.pos())
                    bar_body = controller.scalar_bar_at(*coords) if coords is not None else None
                    if bar_body is not None:
                        norm = self._renderer_norm_coords(event.pos())
                        bar = controller._all_scalar_bars()[bar_body]
                        bx, by = bar.GetPosition()
                        bw, bh = bar.GetWidth(), bar.GetHeight()
                        if norm is not None:
                            grab = (
                                float(np.clip((norm[0] - bx) / max(bw, 1e-6), 0.0, 1.0)),
                                float(np.clip((norm[1] - by) / max(bh, 1e-6), 0.0, 1.0)),
                            )
                        else:
                            grab = (0.5, 0.5)
                        self.dragging_bar = {
                            "body": bar_body,
                            "start_pos": event.pos(),
                            "grab": grab,
                            "orient": controller.scalar_bar_orientations.get(bar_body, "horizontal"),
                            "active": False,
                        }
                        return True
                elif event.button() == QtCore.Qt.MouseButton.RightButton:
                    self.pressed = (event.pos(), self._target_at(event.pos()))
            elif event_type == QtCore.QEvent.Type.MouseMove:
                if self.dragging_bar is not None:
                    body = self.dragging_bar["body"]
                    all_bars = controller._all_scalar_bars()
                    if body not in all_bars:
                        self.dragging_bar = None
                        return True
                    if not self.dragging_bar["active"]:
                        if (
                            (event.pos() - self.dragging_bar["start_pos"]).manhattanLength()
                            > QtWidgets.QApplication.startDragDistance()
                        ):
                            self.dragging_bar["active"] = True
                    if self.dragging_bar["active"]:
                        norm = self._renderer_norm_coords(event.pos())
                        if norm is not None:
                            prev_orient = self.dragging_bar["orient"]
                            new_orient = controller.move_scalar_bar(
                                body,
                                norm[0],
                                norm[1],
                                grab_offset=self.dragging_bar["grab"],
                            )
                            if new_orient != prev_orient:
                                bar = controller._all_scalar_bars()[body]
                                bx, by = bar.GetPosition()
                                bw, bh = bar.GetWidth(), bar.GetHeight()
                                self.dragging_bar["grab"] = (
                                    float(np.clip((norm[0] - bx) / max(bw, 1e-6), 0.0, 1.0)),
                                    float(np.clip((norm[1] - by) / max(bh, 1e-6), 0.0, 1.0)),
                                )
                                self.dragging_bar["orient"] = new_orient
                    return True
            elif event_type == QtCore.QEvent.Type.MouseButtonRelease:
                if event.button() == QtCore.Qt.MouseButton.LeftButton and self.dragging_bar is not None:
                    self.dragging_bar = None
                    return True
                if event.button() == QtCore.Qt.MouseButton.RightButton and self.pressed:
                    position, target = self.pressed
                    self.pressed = None
                    clicked = (
                        target == self._target_at(event.pos())
                        and (event.pos() - position).manhattanLength()
                        <= QtWidgets.QApplication.startDragDistance()
                    )
                    if clicked and target is None:
                        annotation_target_at = getattr(
                            widget, "_sphinxsim_annotation_context_target_at", None
                        )
                        if (
                            callable(annotation_target_at)
                            and annotation_target_at(event.pos()) is not None
                        ):
                            return False
                        coords = self._display_coords(event.pos())
                        global_pos = widget.mapToGlobal(event.pos())
                        if coords is not None:
                            QtCore.QTimer.singleShot(
                                0,
                                lambda: self._pick_particle_values_at(
                                    *coords, global_pos
                                ),
                            )
                    elif clicked and target is not None:
                        global_pos = widget.mapToGlobal(event.pos())
                        scene_key = controller.scene_key
                        kind, body = target
                        show_menu = self._show_palette_menu if kind == "palette" else self._show_menu
                        QtCore.QTimer.singleShot(
                            0, lambda: show_menu(body, global_pos, scene_key)
                        )
            elif event_type == QtCore.QEvent.Type.Resize:
                if controller._all_scalar_bars() and not self._resize_pending:
                    self._resize_pending = True
                    scene_key = controller.scene_key

                    def relayout_after_resize() -> None:
                        self._resize_pending = False
                        if scene_key == controller.scene_key and controller._all_scalar_bars():
                            controller._layout_scalar_bars()
                            controller.plotter.render()

                    QtCore.QTimer.singleShot(0, relayout_after_resize)
            return False

        def _show_palette_menu(
            self, bar_key: str | VariableKey, position: Any, scene_key: Any
        ) -> None:
            resolved_key = controller._resolve_bar_key(bar_key)
            if resolved_key is None and isinstance(bar_key, str):
                field = controller.colouring.get(bar_key)
                if field is not None:
                    is_vector = controller.colourable_fields(bar_key).get(field)
                    if is_vector is not None:
                        resolved_key = (field, is_vector)
                if resolved_key is None:
                    field = controller.vector_fields.get(bar_key)
                    if field is not None:
                        resolved_key = (field, True)
            if resolved_key is None:
                return
            bar_key = resolved_key
            field, is_vector = bar_key
            if scene_key != controller.scene_key or bar_key not in controller._all_scalar_bars():
                return

            def bar_still_active() -> bool:
                return (
                    scene_key == controller.scene_key
                    and bar_key in controller._all_scalar_bars()
                )

            if self.menu is not None:
                self.menu.close()
                self.menu.deleteLater()
            self.menu = QtWidgets.QMenu(widget.window())
            self.menu.setObjectName("sphinxsim-particle-colour-bar-menu")
            presets = self.menu.addMenu("Color preset")
            presets.setObjectName("sphinxsim-particle-colour-presets")
            group = QtGui.QActionGroup(presets)
            group.setExclusive(True)
            active_palette = controller.palettes.get(bar_key, _DEFAULT_PALETTE)
            for name in _PARTICLE_PALETTES:
                action = presets.addAction(name)
                action.setCheckable(True)
                action.setChecked(active_palette == name)
                group.addAction(action)

                def choose_palette(_checked: bool, selected: str = name) -> None:
                    if bar_still_active():
                        controller.set_variable_palette(field, is_vector, selected)

                action.triggered.connect(choose_palette)
            key = bar_key
            rescale = self.menu.addMenu("Rescale")
            rescale.setObjectName("sphinxsim-particle-rescale")
            range_group = QtGui.QActionGroup(rescale)
            range_group.setExclusive(True)
            mode = controller.rescale_modes.get(key) if key is not None else None
            current = rescale.addAction("Current range")
            current.setObjectName("sphinxsim-particle-current-range")
            current.setCheckable(True)
            current.setChecked(mode == "current")
            range_group.addAction(current)

            def choose_current_range() -> None:
                if bar_still_active():
                    controller.set_variable_current_range(field, is_vector)

            current.triggered.connect(choose_current_range)
            prescribed = rescale.addAction("Prescribed range...")
            prescribed.setObjectName("sphinxsim-particle-prescribed-range")
            prescribed.setCheckable(True)
            prescribed.setChecked(mode == "prescribed")
            range_group.addAction(prescribed)

            def choose_prescribed_range() -> None:
                if not bar_still_active():
                    return
                low, high = controller._all_scalar_bars()[bar_key].GetLookupTable().GetRange()
                dialog = QtWidgets.QDialog(widget)
                dialog.setWindowTitle("Prescribed color range")
                layout = QtWidgets.QFormLayout(dialog)
                minimum = QtWidgets.QDoubleSpinBox(dialog)
                minimum.setObjectName("sphinxsim-particle-range-minimum")
                minimum.setRange(-1e100, 1e100)
                minimum.setDecimals(12)
                minimum.setValue(low)
                maximum = QtWidgets.QDoubleSpinBox(dialog)
                maximum.setObjectName("sphinxsim-particle-range-maximum")
                maximum.setRange(-1e100, 1e100)
                maximum.setDecimals(12)
                maximum.setValue(high)
                layout.addRow("Minimum", minimum)
                layout.addRow("Maximum", maximum)
                buttons = QtWidgets.QDialogButtonBox(
                    QtWidgets.QDialogButtonBox.StandardButton.Ok
                    | QtWidgets.QDialogButtonBox.StandardButton.Cancel,
                    parent=dialog,
                )
                buttons.accepted.connect(dialog.accept)
                buttons.rejected.connect(dialog.reject)
                layout.addRow(buttons)
                if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                    current.setChecked(controller.rescale_modes.get(key) == "current")
                    prescribed.setChecked(controller.rescale_modes.get(key) == "prescribed")
                    return
                try:
                    controller.set_variable_prescribed_range(
                        field, is_vector, minimum.value(), maximum.value()
                    )
                except ValueError as exc:
                    QtWidgets.QMessageBox.warning(widget, "Prescribed color range", str(exc))
                    current.setChecked(controller.rescale_modes.get(key) == "current")
                    prescribed.setChecked(controller.rescale_modes.get(key) == "prescribed")

            prescribed.triggered.connect(choose_prescribed_range)

            font_menu = self.menu.addMenu("Font size")
            font_menu.setObjectName("sphinxsim-particle-font-size")
            font_group = QtGui.QActionGroup(font_menu)
            font_group.setExclusive(True)
            current_font_size = controller.scalar_bar_font_sizes.get(
                bar_key, _DEFAULT_SCALAR_BAR_FONT_SIZE
            )
            preset_sizes = {size for _, size in _SCALAR_BAR_FONT_PRESETS}
            for label, size in _SCALAR_BAR_FONT_PRESETS:
                font_action = font_menu.addAction(label)
                font_action.setObjectName(f"sphinxsim-particle-font-size-{size}")
                font_action.setCheckable(True)
                font_action.setChecked(current_font_size == size)
                font_group.addAction(font_action)

                def choose_font_size(_checked: bool, selected_size: int = size) -> None:
                    if bar_still_active():
                        controller.set_scalar_bar_font_size(bar_key, selected_size)

                font_action.triggered.connect(choose_font_size)

            custom_text = (
                f"Custom ({current_font_size})..."
                if current_font_size not in preset_sizes
                else "Custom..."
            )
            custom_font = font_menu.addAction(custom_text)
            custom_font.setObjectName("sphinxsim-particle-font-size-custom")
            custom_font.setCheckable(True)
            custom_font.setChecked(current_font_size not in preset_sizes)
            font_group.addAction(custom_font)

            def choose_custom_font_size() -> None:
                if not bar_still_active():
                    return
                dialog = QtWidgets.QDialog(widget)
                dialog.setWindowTitle("Color legend font size")
                layout = QtWidgets.QFormLayout(dialog)
                spin = QtWidgets.QSpinBox(dialog)
                spin.setObjectName("sphinxsim-particle-font-size-spinbox")
                spin.setRange(_MIN_SCALAR_BAR_FONT_SIZE, _MAX_SCALAR_BAR_FONT_SIZE)
                spin.setValue(
                    controller.scalar_bar_font_sizes.get(
                        bar_key, _DEFAULT_SCALAR_BAR_FONT_SIZE
                    )
                )
                layout.addRow("Font size", spin)
                buttons = QtWidgets.QDialogButtonBox(
                    QtWidgets.QDialogButtonBox.StandardButton.Ok
                    | QtWidgets.QDialogButtonBox.StandardButton.Cancel,
                    parent=dialog,
                )
                buttons.accepted.connect(dialog.accept)
                buttons.rejected.connect(dialog.reject)
                layout.addRow(buttons)
                from sphinxsim.json_editor.editor import _set_windows_dark_title_bar

                _set_windows_dark_title_bar(dialog)
                if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
                    controller.set_scalar_bar_font_size(bar_key, spin.value())

            custom_font.triggered.connect(choose_custom_font_size)
            self.menu.popup(position)

        def _show_menu(self, body: str, position: Any, scene_key: Any) -> None:
            if scene_key != controller.scene_key or body not in controller.bodies:
                return
            if self.menu is not None:
                self.menu.close()
                self.menu.deleteLater()
            self.menu = QtWidgets.QMenu(widget.window())
            self.menu.setObjectName("sphinxsim-particle-context-menu")

            body_colours = self.menu.addMenu("Body color")
            body_colours.setObjectName("sphinxsim-particle-body-colour")
            reset_colour = body_colours.addAction("Reset to default")
            reset_colour.setObjectName("sphinxsim-particle-body-colour-reset")

            def reset_body_colour(_checked: bool = False) -> None:
                if scene_key == controller.scene_key and body in controller.bodies:
                    controller.reset_body_colour(body)

            reset_colour.triggered.connect(reset_body_colour)
            body_colours.addSeparator()

            preset_group = QtGui.QActionGroup(body_colours)
            preset_group.setExclusive(True)
            current_colour = controller.effective_body_colour(body)
            for label, rgb in _BODY_COLOUR_PRESETS:
                preset = body_colours.addAction(label)
                preset.setObjectName(f"sphinxsim-particle-body-colour-{label.lower()}")
                preset.setCheckable(True)
                preset.setChecked(current_colour == rgb)
                preset_group.addAction(preset)

                def choose_body_colour(_checked: bool, selected: tuple[float, float, float] = rgb) -> None:
                    if scene_key == controller.scene_key and body in controller.bodies:
                        controller.set_body_colour(body, selected)

                preset.triggered.connect(choose_body_colour)

            custom_colour = body_colours.addAction("Custom color...")
            custom_colour.setObjectName("sphinxsim-particle-body-colour-custom")

            def choose_custom_colour(_checked: bool = False) -> None:
                if scene_key != controller.scene_key or body not in controller.bodies:
                    return
                initial = QtGui.QColor.fromRgbF(*controller.effective_body_colour(body))
                selected = QtWidgets.QColorDialog.getColor(initial, widget, f"Body color: {body}")
                if selected.isValid():
                    controller.set_body_colour(
                        body,
                        (selected.redF(), selected.greenF(), selected.blueF()),
                    )

            custom_colour.triggered.connect(choose_custom_colour)

            action = self.menu.addAction("Show particles")
            action.setObjectName("sphinxsim-particle-visibility")
            action.setCheckable(True)
            action.setChecked(body not in controller.hidden)

            def toggle(visible: bool) -> None:
                if scene_key == controller.scene_key and body in controller.bodies:
                    controller.set_visible(body, visible)

            action.toggled.connect(toggle)
            geometry_key = f"surface:{body}"
            if (
                geometry_key in controller.body_geometry_visibility
                and controller.body_geometry_visibility_callback is not None
            ):
                geometry_action = self.menu.addAction("Show body geometry")
                geometry_action.setObjectName("sphinxsim-particle-body-geometry")
                geometry_action.setCheckable(True)
                geometry_action.setChecked(
                    controller.body_geometry_visibility[geometry_key]
                )
                geometry_action.toggled.connect(
                    lambda visible: controller.set_body_geometry_visible(body, visible)
                    if scene_key == controller.scene_key and body in controller.bodies
                    else None
                )
            clipping = self.menu.addMenu("Clipping")
            clipping.setObjectName("sphinxsim-body-clipping")
            clip_action = clipping.addAction("Enable particle clipping")
            clip_action.setObjectName("sphinxsim-particle-clip-enabled")
            clip_action.setCheckable(True)
            clip_action.setChecked(body in controller.clipped_bodies)

            def toggle_clipping(enabled: bool) -> None:
                if scene_key == controller.scene_key and body in controller.bodies:
                    controller.set_clipping(body, enabled)

            clip_action.toggled.connect(toggle_clipping)
            if (
                body in controller.body_geometry_available
                and controller.body_geometry_clipping_callback is not None
            ):
                geometry_clip_action = clipping.addAction(
                    "Enable body geometry clipping"
                )
                geometry_clip_action.setObjectName(
                    "sphinxsim-particle-geometry-clip-enabled"
                )
                geometry_clip_action.setCheckable(True)
                geometry_clip_action.setChecked(
                    controller.body_geometry_clipping.get(body, False)
                )
                geometry_clip_action.toggled.connect(
                    lambda enabled: controller.set_body_geometry_clipping(body, enabled)
                    if scene_key == controller.scene_key and body in controller.bodies
                    else None
                )
            configure_action = clipping.addAction("Configure clip plane...")
            configure_action.setObjectName("sphinxsim-particle-clip-configure")

            def configure_clip_plane() -> None:
                if scene_key != controller.scene_key or body not in controller.bodies:
                    return
                origin, normal, inverted = controller.clip_plane_settings(body)
                dialog = QtWidgets.QDialog(widget)
                dialog.setObjectName("sphinxsim-particle-clip-plane-dialog")
                dialog.setWindowTitle(f"Clip body: {body}")
                dialog.setStyleSheet("""
                    QDialog#sphinxsim-particle-clip-plane-dialog {
                        background: #202329;
                        color: #e6e8ec;
                    }
                    QLabel, QCheckBox {
                        color: #e6e8ec;
                    }
                    QDoubleSpinBox {
                        min-height: 22px;
                        padding: 2px 6px;
                        border: 1px solid #4b515c;
                        border-radius: 3px;
                        background: #181a1f;
                        color: #e6e8ec;
                    }
                    QDoubleSpinBox:focus {
                        border-color: #5794cf;
                    }
                    QCheckBox {
                        spacing: 8px;
                    }
                    QCheckBox::indicator {
                        width: 14px;
                        height: 14px;
                        border: 1px solid #4b515c;
                        background: #181a1f;
                    }
                    QCheckBox::indicator:checked {
                        background: #315f8c;
                        border-color: #5794cf;
                    }
                    QPushButton {
                        min-width: 56px;
                        padding: 5px 10px;
                        border: 1px solid #4a505b;
                        border-radius: 3px;
                        background: #24272d;
                        color: #e6e8ec;
                    }
                    QPushButton:hover {
                        background: #30343c;
                        border-color: #75a9d0;
                    }
                    QPushButton:pressed {
                        background: #315f8c;
                        border-color: #80bde8;
                    }
                """)
                layout = QtWidgets.QFormLayout(dialog)
                fields: dict[str, QtWidgets.QDoubleSpinBox] = {}
                for vector_name, vector, limit in (
                    ("origin", origin, 1e12),
                    ("normal", normal, 1e6),
                ):
                    for axis, value in zip("xyz", vector):
                        field = QtWidgets.QDoubleSpinBox(dialog)
                        field.setObjectName(f"sphinxsim-clip-{vector_name}-{axis}")
                        field.setDecimals(6)
                        field.setRange(-limit, limit)
                        field.setSingleStep(0.1)
                        field.setValue(value)
                        fields[f"{vector_name}_{axis}"] = field
                        layout.addRow(f"{vector_name.title()} {axis.upper()}", field)
                preset_widget = QtWidgets.QWidget(dialog)
                preset_layout = QtWidgets.QHBoxLayout(preset_widget)
                preset_layout.setContentsMargins(0, 0, 0, 0)
                for selected_axis in "xyz":
                    preset = QtWidgets.QPushButton(f"+{selected_axis.upper()}", preset_widget)
                    preset.setObjectName(
                        f"sphinxsim-clip-normal-preset-{selected_axis}"
                    )

                    def select_normal(
                        _checked: bool = False, axis: str = selected_axis
                    ) -> None:
                        for component in "xyz":
                            fields[f"normal_{component}"].setValue(
                                1.0 if component == axis else 0.0
                            )

                    preset.clicked.connect(select_normal)
                    preset_layout.addWidget(preset)
                layout.addRow("Normal preset", preset_widget)
                invert = QtWidgets.QCheckBox("Keep the opposite side", dialog)
                invert.setObjectName("sphinxsim-particle-clip-invert")
                invert.setChecked(inverted)
                layout.addRow(invert)
                buttons = QtWidgets.QDialogButtonBox(
                    QtWidgets.QDialogButtonBox.StandardButton.Ok
                    | QtWidgets.QDialogButtonBox.StandardButton.Cancel,
                    parent=dialog,
                )
                buttons.accepted.connect(dialog.accept)
                buttons.rejected.connect(dialog.reject)
                layout.addRow(buttons)
                from sphinxsim.json_editor.editor import _set_windows_dark_title_bar

                _set_windows_dark_title_bar(dialog)
                if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                    return
                try:
                    controller.set_clip_plane(
                        body,
                        tuple(fields[f"origin_{axis}"].value() for axis in "xyz"),
                        tuple(fields[f"normal_{axis}"].value() for axis in "xyz"),
                        inverted=invert.isChecked(),
                    )
                except ValueError as exc:
                    QtWidgets.QMessageBox.warning(widget, "Particle clipping", str(exc))

            configure_action.triggered.connect(configure_clip_plane)
            threshold_fields = controller.thresholdable_fields(body)
            threshold_action = self.menu.addAction("Threshold view...")
            threshold_action.setObjectName("sphinxsim-particle-threshold")
            threshold_action.setEnabled(bool(threshold_fields))

            def configure_threshold() -> None:
                if scene_key != controller.scene_key or body not in controller.bodies:
                    return
                fields = controller.thresholdable_fields(body)
                if not fields:
                    return
                current = controller.thresholds.get(body)
                dialog = QtWidgets.QDialog(widget)
                dialog.setObjectName("sphinxsim-particle-threshold-dialog")
                dialog.setWindowTitle(f"Threshold particles: {body}")
                layout = QtWidgets.QFormLayout(dialog)
                field_choice = QtWidgets.QComboBox(dialog)
                field_choice.setObjectName("sphinxsim-particle-threshold-field")
                for name in fields:
                    field_choice.addItem(name)
                if current is not None and current[0] in fields:
                    field_choice.setCurrentText(current[0])

                minimum = QtWidgets.QDoubleSpinBox(dialog)
                minimum.setObjectName("sphinxsim-particle-threshold-minimum")
                minimum.setDecimals(12)
                minimum.setRange(-1e100, 1e100)
                maximum = QtWidgets.QDoubleSpinBox(dialog)
                maximum.setObjectName("sphinxsim-particle-threshold-maximum")
                maximum.setDecimals(12)
                maximum.setRange(-1e100, 1e100)

                def set_bounds(field: str) -> None:
                    low, high = fields[field]
                    if current is not None and current[0] == field:
                        low, high = current[1], current[2]
                    minimum.setValue(low)
                    maximum.setValue(high)

                field_choice.currentTextChanged.connect(set_bounds)
                set_bounds(field_choice.currentText())
                layout.addRow("Scalar field", field_choice)
                layout.addRow("Minimum (inclusive)", minimum)
                layout.addRow("Maximum (inclusive)", maximum)
                buttons = QtWidgets.QDialogButtonBox(
                    QtWidgets.QDialogButtonBox.StandardButton.Ok
                    | QtWidgets.QDialogButtonBox.StandardButton.Cancel,
                    parent=dialog,
                )
                buttons.accepted.connect(dialog.accept)
                buttons.rejected.connect(dialog.reject)
                layout.addRow(buttons)
                from sphinxsim.json_editor.editor import _set_windows_dark_title_bar

                _set_windows_dark_title_bar(dialog)
                if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                    return
                if scene_key != controller.scene_key or body not in controller.bodies:
                    return
                try:
                    controller.set_threshold(
                        body,
                        field_choice.currentText(),
                        minimum.value(),
                        maximum.value(),
                    )
                except ValueError as exc:
                    QtWidgets.QMessageBox.warning(widget, "Particle threshold", str(exc))

            threshold_action.triggered.connect(configure_threshold)
            if body in controller.thresholds:
                clear_threshold = self.menu.addAction("Clear threshold")
                clear_threshold.setObjectName("sphinxsim-particle-threshold-clear")
                clear_threshold.triggered.connect(
                    lambda: controller.clear_threshold(body)
                    if scene_key == controller.scene_key and body in controller.bodies
                    else None
                )
            representation = self.menu.addMenu("Representation")
            representation.setObjectName("sphinxsim-particle-representation")
            representation_group = QtGui.QActionGroup(representation)
            representation_group.setExclusive(True)
            for label, splats in (("Points", False), ("Sphere splats", True)):
                choice = representation.addAction(label)
                choice.setCheckable(True)
                choice.setChecked((body in controller.sphere_splats) == splats)
                representation_group.addAction(choice)

                def choose_representation(_checked: bool, enabled: bool = splats) -> None:
                    if scene_key == controller.scene_key and body in controller.bodies:
                        try:
                            controller.set_sphere_splats(body, enabled)
                        except ValueError as exc:
                            QtWidgets.QMessageBox.warning(widget, "Particle representation", str(exc))

                choice.triggered.connect(choose_representation)
            transparency = self.menu.addMenu("Transparency")
            transparency.setObjectName("sphinxsim-particle-transparency")
            transparency_group = QtGui.QActionGroup(transparency)
            transparency_group.setExclusive(True)
            for label, opaque in (("Opaque (0%)", True), ("5% transparent", False)):
                choice = transparency.addAction(label)
                choice.setCheckable(True)
                choice.setChecked((body in controller.opaque_bodies) == opaque)
                transparency_group.addAction(choice)

                def choose_opacity(_checked: bool, selected: bool = opaque) -> None:
                    if scene_key == controller.scene_key and body in controller.bodies:
                        controller.set_opaque(body, selected)

                choice.triggered.connect(choose_opacity)
            fields = controller.colourable_fields(body)
            if body in controller.meshes:
                submenu = self.menu.addMenu("Color by")
                submenu.setObjectName("sphinxsim-particle-colouring")
                group = QtGui.QActionGroup(submenu)
                group.setExclusive(True)
                body_action = submenu.addAction("Body color")
                body_action.setCheckable(True)
                body_action.setChecked(body not in controller.colouring)
                group.addAction(body_action)

                def choose(field: str | None) -> None:
                    if scene_key == controller.scene_key and body in controller.bodies:
                        if field is not None and field not in controller.colourable_fields(body):
                            logger.warning("Particle field %r is no longer available for %s", field, body)
                            return
                        controller.set_colour(body, field)

                body_action.triggered.connect(lambda _checked: choose(None))
                selected = controller.colouring.get(body)
                if selected is not None and selected not in fields:
                    missing_action = submenu.addAction(f"{selected} (unavailable)")
                    missing_action.setCheckable(True)
                    missing_action.setChecked(True)
                    missing_action.setEnabled(False)
                    group.addAction(missing_action)
                for name, vector in fields.items():
                    field_action = submenu.addAction(name + (" magnitude" if vector else ""))
                    field_action.setCheckable(True)
                    field_action.setChecked(controller.colouring.get(body) == name)
                    group.addAction(field_action)
                    field_action.triggered.connect(
                        lambda _checked, field=name: choose(field)
                    )

                vector_fields = [name for name, vector in fields.items() if vector]
                selected_vector = controller.vector_fields.get(body)
                if vector_fields or selected_vector is not None:
                    vectors_menu = self.menu.addMenu("Vector arrows")
                    vectors_menu.setObjectName("sphinxsim-particle-vectors")
                    vec_group = QtGui.QActionGroup(vectors_menu)
                    vec_group.setExclusive(True)
                    off_action = vectors_menu.addAction("Off")
                    off_action.setObjectName("sphinxsim-particle-vectors-off")
                    off_action.setCheckable(True)
                    off_action.setChecked(selected_vector is None)
                    vec_group.addAction(off_action)

                    def choose_vector_field(field: str | None) -> None:
                        if scene_key == controller.scene_key and body in controller.bodies:
                            if field is not None and field not in controller.vector_fields_for(body):
                                logger.warning(
                                    "Vector field %r is no longer available for %s",
                                    field,
                                    body,
                                )
                                return
                            controller.set_vector_field(body, field)

                    off_action.triggered.connect(lambda _checked: choose_vector_field(None))
                    if selected_vector is not None and selected_vector not in vector_fields:
                        missing_vec = vectors_menu.addAction(
                            f"{selected_vector} (unavailable)"
                        )
                        missing_vec.setCheckable(True)
                        missing_vec.setChecked(True)
                        missing_vec.setEnabled(False)
                        vec_group.addAction(missing_vec)
                    for name in vector_fields:
                        vec_action = vectors_menu.addAction(name)
                        vec_action.setCheckable(True)
                        vec_action.setChecked(selected_vector == name)
                        vec_group.addAction(vec_action)
                        vec_action.triggered.connect(
                            lambda _checked, field=name: choose_vector_field(field)
                        )

                    vectors_menu.addSeparator()
                    arrow_color_menu = vectors_menu.addMenu("Arrow color")
                    arrow_color_menu.setObjectName("sphinxsim-particle-vector-color")
                    color_group = QtGui.QActionGroup(arrow_color_menu)
                    color_group.setExclusive(True)
                    current_mode = controller.vector_colour_modes.get(
                        body, _DEFAULT_VECTOR_COLOUR_MODE
                    )
                    mag_color_action = arrow_color_menu.addAction("By magnitude")
                    mag_color_action.setObjectName("sphinxsim-particle-vector-color-magnitude")
                    mag_color_action.setCheckable(True)
                    mag_color_action.setChecked(current_mode == "magnitude")
                    color_group.addAction(mag_color_action)
                    mag_color_action.triggered.connect(
                        lambda _checked: (
                            controller.set_vector_options(body, colour_mode="magnitude")
                            if scene_key == controller.scene_key and body in controller.bodies
                            else None
                        )
                    )

                    solid_color_action = arrow_color_menu.addAction("Solid color")
                    solid_color_action.setObjectName("sphinxsim-particle-vector-color-solid")
                    solid_color_action.setCheckable(True)
                    solid_color_action.setChecked(current_mode == "solid")
                    color_group.addAction(solid_color_action)
                    solid_color_action.triggered.connect(
                        lambda _checked: (
                            controller.set_vector_options(body, colour_mode="solid")
                            if scene_key == controller.scene_key and body in controller.bodies
                            else None
                        )
                    )

                    arrow_color_menu.addSeparator()
                    solid_preset_group = QtGui.QActionGroup(arrow_color_menu)
                    solid_preset_group.setExclusive(True)
                    current_solid = controller.vector_solid_colours.get(
                        body, _DEFAULT_VECTOR_SOLID_COLOUR
                    )
                    for label, rgb in _VECTOR_SOLID_COLOUR_PRESETS:
                        preset_action = arrow_color_menu.addAction(label)
                        preset_action.setObjectName(
                            f"sphinxsim-particle-vector-solid-{label.lower()}"
                        )
                        preset_action.setCheckable(True)
                        preset_action.setChecked(
                            current_mode == "solid" and current_solid == rgb
                        )
                        solid_preset_group.addAction(preset_action)
                        preset_action.triggered.connect(
                            lambda _checked, colour=rgb: (
                                controller.set_vector_options(
                                    body, colour_mode="solid", solid_colour=colour
                                )
                                if scene_key == controller.scene_key
                                and body in controller.bodies
                                else None
                            )
                        )

                    settings_action = vectors_menu.addAction("Arrow settings...")
                    settings_action.setObjectName("sphinxsim-particle-vector-settings")

                    def configure_vector_arrows() -> None:
                        if scene_key != controller.scene_key or body not in controller.bodies:
                            return
                        dialog = QtWidgets.QDialog(widget)
                        dialog.setObjectName("sphinxsim-particle-vector-settings-dialog")
                        dialog.setWindowTitle(f"Vector arrows: {body}")
                        layout = QtWidgets.QFormLayout(dialog)

                        scale_spin = QtWidgets.QDoubleSpinBox(dialog)
                        scale_spin.setObjectName("sphinxsim-vector-scale-factor")
                        scale_spin.setDecimals(2)
                        scale_spin.setRange(_MIN_VECTOR_SCALE_FACTOR, _MAX_VECTOR_SCALE_FACTOR)
                        scale_spin.setSingleStep(0.5)
                        scale_spin.setValue(
                            controller.vector_max_scale_factors.get(
                                body, _DEFAULT_VECTOR_SCALE_FACTOR
                            )
                        )
                        layout.addRow("Max length (× particle spacing)", scale_spin)

                        stride_spin = QtWidgets.QSpinBox(dialog)
                        stride_spin.setObjectName("sphinxsim-vector-stride")
                        stride_spin.setRange(_MIN_VECTOR_STRIDE, _MAX_VECTOR_STRIDE)
                        stride_spin.setValue(
                            controller.vector_strides.get(body, _DEFAULT_VECTOR_STRIDE)
                        )
                        layout.addRow("Particle stride (1 = all)", stride_spin)

                        mode_combo = QtWidgets.QComboBox(dialog)
                        mode_combo.setObjectName("sphinxsim-vector-colour-mode")
                        mode_combo.addItem("By magnitude", "magnitude")
                        mode_combo.addItem("Solid color", "solid")
                        active_mode = controller.vector_colour_modes.get(
                            body, _DEFAULT_VECTOR_COLOUR_MODE
                        )
                        mode_combo.setCurrentIndex(0 if active_mode == "magnitude" else 1)
                        layout.addRow("Arrow color", mode_combo)

                        solid_combo = QtWidgets.QComboBox(dialog)
                        solid_combo.setObjectName("sphinxsim-vector-solid-colour")
                        active_solid = controller.vector_solid_colours.get(
                            body, _DEFAULT_VECTOR_SOLID_COLOUR
                        )
                        selected_idx = 0
                        for idx, (label, rgb) in enumerate(_VECTOR_SOLID_COLOUR_PRESETS):
                            solid_combo.addItem(label, rgb)
                            if rgb == active_solid:
                                selected_idx = idx
                        solid_combo.setCurrentIndex(selected_idx)
                        solid_combo.setEnabled(active_mode == "solid")
                        mode_combo.currentIndexChanged.connect(
                            lambda _idx: solid_combo.setEnabled(
                                mode_combo.currentData() == "solid"
                            )
                        )
                        layout.addRow("Solid color", solid_combo)

                        buttons = QtWidgets.QDialogButtonBox(
                            QtWidgets.QDialogButtonBox.StandardButton.Ok
                            | QtWidgets.QDialogButtonBox.StandardButton.Cancel,
                            parent=dialog,
                        )
                        buttons.accepted.connect(dialog.accept)
                        buttons.rejected.connect(dialog.reject)
                        layout.addRow(buttons)
                        from sphinxsim.json_editor.editor import _set_windows_dark_title_bar

                        _set_windows_dark_title_bar(dialog)
                        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                            return
                        try:
                            controller.set_vector_options(
                                body,
                                max_scale_factor=scale_spin.value(),
                                stride=stride_spin.value(),
                                colour_mode=mode_combo.currentData(),
                                solid_colour=solid_combo.currentData(),
                            )
                        except ValueError as exc:
                            QtWidgets.QMessageBox.warning(widget, "Vector arrows", str(exc))

                    settings_action.triggered.connect(configure_vector_arrows)
            self.menu.popup(position)

    event_filter = ParticleMenuFilter()
    widget.installEventFilter(event_filter)
    return event_filter
