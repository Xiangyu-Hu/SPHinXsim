"""Annotation helpers for simulation preview visualization.

Builds human-readable label strings for shapes, bodies, boundary conditions,
and initial conditions from a SimulationConfig.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from sphinxsim.config.schemas import parse_angle_expression

if TYPE_CHECKING:
    from sphinxsim.config.schemas import (
        BodyConstraintConfig,
        ExtraConstraintConfig,
        FluidBoundaryConditionConfig,
        ObserverConfig,
        OrientedBoxConfig,
        SimulationConfig,
    )


def body_label(body_name: str, config: "SimulationConfig") -> str:
    """Return a short label string for a body shape."""
    for body in config.fluid_bodies:
        if body.name == body_name:
            mat = body.material
            parts = [f"Fluid: {body_name}", f"ρ={mat.density}"]
            if mat.sound_speed is not None:
                parts.append(f"c={mat.sound_speed}")
            if mat.viscosity is not None:
                visc = mat.viscosity
                if isinstance(visc, (int, float)):
                    parts.append(f"μ={visc}")
            if mat.thermal_properties is not None:
                tp = mat.thermal_properties
                for contact in tp.contact_body:
                    parts.append(
                        f"Thermal: {contact.body_name} ({contact.thermal_boundary.value})"
                    )
            return "\n".join(parts)

    for body in config.solid_bodies:
        if body.name == body_name:
            return f"Solid: {body_name}\n(rigid)"

    for body in config.continuum_bodies:
        if body.name == body_name:
            mat = body.material
            parts = [f"Continuum: {body_name}", f"material={mat.type.value}"]
            if mat.density is not None:
                parts.append(f"ρ={mat.density}")
            return "\n".join(parts)

    return body_name


def short_body_label(body_name: str, config: "SimulationConfig") -> str:
    """Return the compact in-scene label used beside a body."""
    for body in (*config.fluid_bodies, *config.solid_bodies, *config.continuum_bodies):
        if body.name == body_name:
            return body_name
    return body_name


def _material_value(material: object, *names: str) -> object | None:
    """Read a material field from the validated model, with safe aliases."""
    for name in names:
        if isinstance(material, Mapping):
            value = material.get(name)
        else:
            value = getattr(material, name, None)
        if value is not None:
            return value
    return None


def _material_type_value(material: object) -> str:
    value = _material_value(material, "type", "material_type", "model")
    return str(getattr(value, "value", value or "—"))


def _material_model_label(material: object) -> str:
    labels = {
        "plastic_continuum": "Drucker–Prager",
        "general_continuum": "General continuum",
        "j2_plasticity": "J2 plasticity",
        "rigid_body": "Rigid body",
        "weakly_compressible_fluid": "Weakly compressible fluid",
        "weakly_compressible_mixture": "Compressible mixture",
        "weakly_compressible_multi_species": "Multi-species fluid",
        "weakly_compressible_multi_phase": "Multi-phase fluid",
    }
    raw = _material_type_value(material)
    return labels.get(raw, raw.replace("_", " ").title())


def _format_density(value: object | None) -> str:
    if value is None:
        return "—"
    return f"{float(value):g} kg/m³"


def _format_friction_angle(value: object | None) -> str:
    if value is None:
        return "—"
    # MaterialConfig stores angles in radians; conversion is display-only.
    return f"{math.degrees(float(value)):.1f}°"


def _format_cohesion(value: object | None) -> str:
    if value is None:
        return "—"
    cohesion = float(value)
    if cohesion >= 1000.0:
        return f"{cohesion / 1000.0:g} kPa"
    return f"{cohesion:g} Pa"


def _format_value(value: object | None, unit: str = "") -> str:
    if value is None:
        return "—"
    return f"{float(value):g}{unit}"


def _plastic_sound_speed(material: object) -> float | None:
    """Return an explicit PlasticContinuum sound speed or its runtime default."""
    explicit = _material_value(material, "sound_speed")
    if explicit is not None:
        return float(explicit)
    values = [
        _material_value(material, "density"),
        _material_value(material, "youngs_modulus"),
        _material_value(material, "poisson_ratio"),
    ]
    if any(value is None for value in values):
        return None
    density, youngs_modulus, poisson_ratio = (float(value) for value in values)
    denominator = density * 3.0 * (1.0 - 2.0 * poisson_ratio)
    if density <= 0.0 or youngs_modulus <= 0.0 or denominator <= 0.0:
        return None
    return math.sqrt(youngs_modulus / denominator)


def _material_rows(material: object) -> list[tuple[str, str]]:
    """Return only the fields that belong to this material family."""
    material_type = _material_type_value(material)
    rows = [("Density", _format_density(_material_value(material, "density", "mass_density", "rho")))]

    if material_type == "plastic_continuum":
        rows.extend(
            [
                ("Sound speed", _format_value(_plastic_sound_speed(material), " m/s")),
                ("Young's modulus", _format_value(_material_value(material, "youngs_modulus"), " Pa")),
                ("Poisson ratio", _format_value(_material_value(material, "poisson_ratio"))),
                (
                    "Friction angle",
                    _format_friction_angle(_material_value(material, "friction_angle", "frictionAngle")),
                ),
                (
                    "Dilatancy angle",
                    _format_friction_angle(_material_value(material, "dilatancy_angle", "dilatancyAngle")),
                ),
                ("Cohesion", _format_cohesion(_material_value(material, "cohesion", "cohesive_strength"))),
            ]
        )
    elif material_type == "j2_plasticity":
        rows.extend(
            [
                ("Sound speed", _format_value(_material_value(material, "sound_speed"), " m/s")),
                ("Young's modulus", _format_value(_material_value(material, "youngs_modulus"), " Pa")),
                ("Poisson ratio", _format_value(_material_value(material, "poisson_ratio"))),
                ("Yield stress", _format_value(_material_value(material, "yield_stress"), " Pa")),
                (
                    "Hardening modulus",
                    _format_value(_material_value(material, "hardening_modulus"), " Pa"),
                ),
            ]
        )
    elif material_type == "general_continuum":
        rows.extend(
            [
                ("Sound speed", _format_value(_material_value(material, "sound_speed"), " m/s")),
                ("Young's modulus", _format_value(_material_value(material, "youngs_modulus"), " Pa")),
                ("Poisson ratio", _format_value(_material_value(material, "poisson_ratio"))),
            ]
        )

    return rows


def collect_preview_body_information(config: "SimulationConfig") -> list[dict[str, object]]:
    """Collect display-ready material information without changing config data."""
    information: list[dict[str, object]] = []
    bodies = [
        *[(body, "Fluid body") for body in getattr(config, "fluid_bodies", [])],
        *[(body, "Continuum body") for body in getattr(config, "continuum_bodies", [])],
    ]
    for body, body_type in bodies:
        material = body.material
        rows = _material_rows(material)
        information.append(
            {
                "name": body.name,
                "body_type": body_type,
                "material_model": _material_model_label(material),
                "material_type": _material_type_value(material),
                "rows": rows,
                # Retain these keys for callers that used the first sidebar API.
                "density": rows[0][1],
                "friction_angle": _format_friction_angle(
                    _material_value(material, "friction_angle", "frictionAngle")
                ),
                "cohesion": _format_cohesion(_material_value(material, "cohesion", "cohesive_strength")),
            }
        )
    return information


def particle_resolution_label(config: "SimulationConfig") -> tuple[str, str] | None:
    """Return the configured particle resolution as display text."""
    resolution = config.geometries.global_resolution
    spacing = _material_value(resolution, "particle_spacing")
    if spacing is not None:
        return ("Particle spacing", f"{float(spacing):g} m")
    count = _material_value(resolution, "characteristic_length_particles")
    if count is not None:
        return ("Characteristic particles", f"{int(count)}")
    return None


def observer_short_label(index: int) -> str:
    """Return the compact in-scene observer label."""
    return f"Observer {index}"


def observer_details(observer: "ObserverConfig") -> list[tuple[str, str]]:
    """Return observer details for the sidebar."""
    variable = observer.variable
    variable_name = variable.real_type if variable.real_type is not None else variable.vector_type
    if isinstance(variable_name, list):
        variable_text = ", ".join(str(value) for value in variable_name)
    else:
        variable_text = str(variable_name)
    positions = "; ".join(
        "(" + ", ".join(f"{float(value):g}" for value in position) + ")"
        for position in observer.positions
    )
    return [("Name", observer.name), ("Body", observer.observed_body), ("Variable", variable_text), ("Position", positions)]


def oriented_box_label(ob: "OrientedBoxConfig", config: "SimulationConfig") -> str:
    """Return an annotation label for an oriented box, including its BCs."""
    parts = [f"{ob.name} [{ob.type.value}]"]

    # Fluid boundary conditions
    for bc in config.fluid_boundary_conditions:
        if bc.oriented_box == ob.name:
            bc_parts = [f"BC → {bc.body_name}: {bc.type.value}"]
            if bc.inflow_speed is not None:
                bc_parts.append(f"v={bc.inflow_speed}")
            if bc.pressure is not None:
                bc_parts.append(f"p={bc.pressure}")
            parts.append(" ".join(bc_parts))

    # Particle-relaxation constraints reference oriented boxes directly.
    for constraint in config.particle_generation.relaxation_constraints:
        if constraint.oriented_box == ob.name:
            parts.append(
                f"Relaxation constraint → {constraint.body_name}: {constraint.type}"
            )

    return "\n".join(parts)


def gravity_label(config: "SimulationConfig") -> str | None:
    """Return a gravity annotation string, or None if gravity is not set."""
    if config.gravity is None:
        return None
    g = config.gravity
    if len(g) == 2:
        return f"g = ({g[0]:.2f}, {g[1]:.2f}) m/s²"
    return f"g = ({g[0]:.2f}, {g[1]:.2f}, {g[2]:.2f}) m/s²"


def observer_label(observer: "ObserverConfig") -> str:
    """Return an annotation label for an observer definition."""
    variable = observer.variable
    variable_name = variable.real_type if variable.real_type is not None else variable.vector_type
    return (
        f"Observer: {observer.name}\n"
        f"body={observer.observed_body}\n"
        f"var={variable_name}"
    )


def body_constraint_label(
    constraint: "BodyConstraintConfig | ExtraConstraintConfig", body_name: str | None = None
) -> str:
    """Return an annotation label for a body constraint definition."""
    if body_name is None:
        body_name = getattr(constraint, "body_name", "body")
    parts = [f"Constraint → {body_name}", f"type={constraint.type.value}"]

    region = getattr(constraint, "region", None)
    if region is not None:
        parts.append(f"region={region}")

    if constraint.type.value == "simbody":
        if constraint.mobilized_body is not None:
            parts.append(f"mob={constraint.mobilized_body}")
        if constraint.velocity is not None:
            v = constraint.velocity
            if len(v) == 2:
                parts.append(f"v=({v[0]}, {v[1]})")
            else:
                parts.append(f"v=({v[0]}, {v[1]}, {v[2]})")
        if constraint.angular_velocity is not None:
            parts.append(f"ω={constraint.angular_velocity}")
    elif constraint.type.value == "kinematic_controlled":
        if constraint.velocity is not None:
            v = constraint.velocity
            parts.append(
                f"v=({v[0]}, {v[1]})" if len(v) == 2 else f"v=({v[0]}, {v[1]}, {v[2]})"
            )
        if constraint.lower_offset_bound is not None and constraint.upper_offset_bound is not None:
            parts.append(
                f"offset=[{constraint.lower_offset_bound[0]}, {constraint.upper_offset_bound[0]}]"
            )

    return "\n".join(parts)


def parse_annotation_settings_target(
    config_path: str | None,
) -> tuple[str, int | None] | None:
    """Return ``(kind, index)`` for gravity, oriented_box, or observer config paths."""
    if not isinstance(config_path, str):
        return None
    if config_path == "gravity":
        return ("gravity", None)
    if config_path.startswith("geometries.oriented_boxes."):
        suffix = config_path.removeprefix("geometries.oriented_boxes.")
        if suffix.isdigit():
            return ("oriented_box", int(suffix))
    if config_path.startswith("observers."):
        suffix = config_path.removeprefix("observers.")
        if suffix.isdigit():
            return ("observer", int(suffix))
    return None


def _format_vector(values: Sequence[float], unit: str = "") -> str:
    return "(" + ", ".join(f"{float(value):g}" for value in values) + f"){unit}"


def _oriented_box_bc_summary(bc: "FluidBoundaryConditionConfig") -> str:
    parts = [f"{bc.body_name}: {bc.type.value}"]
    if bc.inflow_speed is not None:
        parts.append(f"inflow_speed={float(bc.inflow_speed):g} m/s")
    if bc.pressure is not None:
        parts.append(f"pressure={float(bc.pressure):g} Pa")
    if bc.target_speed is not None:
        parts.append(f"target_speed={float(bc.target_speed):g} m/s")
    if bc.velocity is not None:
        parts.append(f"max_speed={float(bc.velocity.max_speed):g} m/s")
    if bc.flow_rate is not None:
        parts.append(f"flow_rate={float(bc.flow_rate):g} m^3/s")
    if bc.temperature is not None:
        parts.append(f"T={float(bc.temperature):g}")
    return ", ".join(parts)


def annotation_settings_rows(
    config: "SimulationConfig | None",
    config_path: str | None,
) -> tuple[str, list[tuple[str, str]]] | None:
    """Return ``(title, rows)`` summarizing settings for gravity, oriented box, or observer."""
    if config is None:
        return None
    target = parse_annotation_settings_target(config_path)
    if target is None:
        return None

    kind, index = target
    if kind == "gravity":
        gravity = getattr(config, "gravity", None)
        if not gravity:
            return None
        magnitude = math.hypot(*(float(component) for component in gravity))
        gravity_bodies = [
            body.name
            for body in (
                *getattr(config, "fluid_bodies", ()),
                *getattr(config, "continuum_bodies", ()),
                *getattr(config, "solid_bodies", ()),
            )
            if getattr(body, "has_gravity", False)
        ]
        rows = [
            ("Vector", _format_vector(gravity, " m/s²")),
            ("Magnitude", f"{magnitude:g} m/s²"),
            ("Bodies", ", ".join(gravity_bodies) if gravity_bodies else "None"),
        ]
        return ("Gravity", rows)

    if kind == "oriented_box":
        geometries = getattr(config, "geometries", None)
        boxes = getattr(geometries, "oriented_boxes", ()) if geometries is not None else ()
        if index is None or not (0 <= index < len(boxes)):
            return None
        ob = boxes[index]
        rows = [("Type", ob.type.value)]
        prim = None
        if ob.primitive is not None:
            rows.append(("Primitive", ob.primitive))
            prim = next(
                (p for p in getattr(geometries, "primitives", ()) if p.name == ob.primitive),
                None,
            )
        if ob.center is not None:
            rows.append(("Center", _format_vector(ob.center, " m")))
        if ob.normal is not None:
            rows.append(("Normal", _format_vector(ob.normal)))
        if ob.radius is not None:
            rows.append(("Radius", f"{float(ob.radius):g} m"))
        if ob.surface_half_size is not None:
            rows.append(("Surface half size", _format_vector(ob.surface_half_size, " m")))
        half_size = ob.half_size if ob.half_size is not None else (prim.half_size if prim is not None else None)
        if half_size is not None:
            rows.append(("Half size", _format_vector(half_size, " m")))
        transform = ob.transform if ob.transform is not None else (prim.transform if prim is not None else None)
        if transform is not None:
            rows.append(("Translation", _format_vector(transform.translation, " m")))
            angle = float(parse_angle_expression(transform.rotation_angle))
            rows.append(("Rotation angle", f"{angle:g} rad ({math.degrees(angle):.1f}°)"))
            if transform.rotation_axis is not None:
                rows.append(("Rotation axis", _format_vector(transform.rotation_axis)))

        for bc in getattr(config, "fluid_boundary_conditions", ()):
            if ob.name in (bc.oriented_box, bc.buffer_box, bc.disposer_box):
                rows.append(("Fluid BC", _oriented_box_bc_summary(bc)))
        particle_gen = getattr(config, "particle_generation", None)
        for constraint in getattr(particle_gen, "relaxation_constraints", ()) if particle_gen is not None else ():
            if constraint.oriented_box == ob.name:
                rows.append(("Relaxation", f"{constraint.body_name}: {constraint.type}"))
        for body in (*getattr(config, "continuum_bodies", ()), *getattr(config, "solid_bodies", ())):
            for constraint in getattr(body, "constraints", ()):
                if constraint.region == ob.name:
                    rows.append(("Constraint", f"{body.name}: {constraint.type.value}"))
        for recording in getattr(config, "reduced_quantity_recording", ()):
            if recording.oriented_box == ob.name:
                rows.append(("Recording", f"{recording.name}: {recording.quantity} ({recording.body})"))
        return (f"Oriented box: {ob.name}", rows)

    if kind == "observer":
        observers = getattr(config, "observers", ())
        if index is None or not (0 <= index < len(observers)):
            return None
        observer = observers[index]
        variable = observer.variable
        if variable.real_type is not None:
            variable_text = f"{variable.real_type} (scalar)"
        else:
            variable_text = f"{variable.vector_type} (vector)"
        rows = [
            ("Body", observer.observed_body),
            ("Variable", variable_text),
        ]
        positions = list(observer.positions or ())
        if not positions:
            rows.append(("Positions", "None"))
        elif len(positions) == 1:
            rows.append(("Position", _format_vector(positions[0], " m")))
        else:
            for pos_index, position in enumerate(positions[:5], start=1):
                rows.append((f"Position {pos_index}", _format_vector(position, " m")))
            if len(positions) > 5:
                rows.append(("Positions", f"{len(positions)} total"))
        return (f"Observer: {observer.name}", rows)

    return None
