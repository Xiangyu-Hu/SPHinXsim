"""Pydantic schemas for the builder-centric SPHSimulation JSON configuration."""

from __future__ import annotations

from enum import Enum
import math
import re
import warnings
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PhysicalCorrectionWarning(UserWarning):
    """A physically unambiguous input correction applied during validation."""


_ANGLE_PI_PATTERN = re.compile(
    r"^(?P<sign>[+-]?)(?P<coefficient>(?:\d+(?:\.\d*)?|\.\d+)\s*\*?\s*)?"
    r"(?:pi|π)(?:\s*/\s*(?P<divisor>\d+(?:\.\d*)?|\.\d+))?$",
    re.IGNORECASE,
)


def parse_angle_expression(value: Any) -> Any:
    if not isinstance(value, str):
        return value

    text = re.sub(r"\s+", "", value).lower().replace("π", "pi")
    match = _ANGLE_PI_PATTERN.fullmatch(text)
    if match:
        coefficient = match.group("coefficient")
        coefficient = coefficient.rstrip("*") if coefficient is not None else ""
        factor = float(coefficient) if coefficient else 1.0
        divisor_text = match.group("divisor")
        divisor = float(divisor_text) if divisor_text is not None else 1.0
        if divisor == 0.0:
            raise ValueError("angle expression divisor must not be zero")
        sign = -1.0 if match.group("sign") == "-" else 1.0
        parsed = sign * factor * math.pi / divisor
        if math.isfinite(parsed):
            return parsed

    try:
        parsed = float(text)
    except (TypeError, ValueError):
        raise ValueError("angle must be a finite number or pi expression")
    if not math.isfinite(parsed):
        raise ValueError("angle must be finite")
    return parsed


class SimulationType(str, Enum):
    FLUID_DYNAMICS = "fluid_dynamics"
    CONTINUUM_DYNAMICS = "continuum_dynamics"


class LogLevel(str, Enum):
    TRACE = "trace"
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"
    OFF = "off"


class CharacteristicDimensionName(str, Enum):
    LENGTH = "Length"
    MASS = "Mass"
    TIME = "Time"
    TEMPERATURE = "Temperature"
    ELECTRIC_CURRENT = "ElectricCurrent"
    AMOUNT_OF_SUBSTANCE = "AmountOfSubstance"
    LUMINOUS_INTENSITY = "LuminousIntensity"
    DENSITY = "Density"
    PRESSURE = "Pressure"
    STRESS = "Stress"
    VISCOSITY = "Viscosity"
    VELOCITY = "Velocity"
    SPEED = "Speed"
    ANGULAR_VELOCITY = "AngularVelocity"
    GRAVITY = "Gravity"
    ACCELERATION = "Acceleration"
    DIMENSIONLESS = "Dimensionless"
    NORMAL_DIRECTION = "NormalDirection"


class GeometricOperationType(str, Enum):
    UNION = "union"
    INTERSECTION = "intersection"
    SUBTRACTION = "subtraction"


class BodyShapeType(str, Enum):
    DEFAULT = "default"
    BOX = "box"
    BOUNDING_BOX = "bounding_box"
    EXPANDED_BOX = "expanded_box"
    EXTRUDE_SHAPE = "extrude_shape"    
    COMPLEX_SHAPE = "complex_shape"
    MULTIPOLYGON = "multipolygon"
    CYLINDER = "cylinder"
    TRIANGLE_MESH = "triangle_mesh"


class MultiPolygonPrimitiveType(str, Enum):
    BOX = "box"
    BOUNDING_BOX = "bounding_box"
    CONTAINER_BOX = "container_box"
    CIRCLE = "circle"
    TRIANGLE = "triangle"
    CLOCKWISE_POINTS = "clockwise_points"
    DATA_FILE = "data_file"


class OrientedBoxType(str, Enum):
    BOUNDARY = "boundary"
    REGION = "region"


class MaterialType(str, Enum):
    WEAKLY_COMPRESSIBLE_FLUID = "weakly_compressible_fluid"
    WEAKLY_COMPRESSIBLE_MIXTURE = "weakly_compressible_mixture"
    WEAKLY_COMPRESSIBLE_MULTI_SPECIES = "weakly_compressible_multi_species"
    WEAKLY_COMPRESSIBLE_MULTI_PHASE = "weakly_compressible_multi_phase"
    RIGID_BODY = "rigid_body"
    SAINT_VENANT_KIRCHHOFF_SOLID = "saint_venant_kirchhoff_solid"
    NEOHOOKEAN_SOLID = "neohookean_solid"
    J2_PLASTICITY = "j2_plasticity"
    PLASTIC_CONTINUUM = "plastic_continuum"
    GENERAL_CONTINUUM = "general_continuum"
    COMPOSITE_SOLID = "composite_solid"


class FluidBoundaryConditionType(str, Enum):
    EMITTER = "emitter"
    BI_DIRECTIONAL = "bi_directional"
    FREE_STREAM = "free_stream"
    DISPOSER = "disposer"
    WALL_BOUNDING = "wall_bounding"


class BodyConstraintType(str, Enum):
    FIXED = "fixed"
    SIMBODY = "simbody"


class ExtraConstraintType(str, Enum):
    KINEMATIC_CONTROLLED = "kinematic_controlled"


class CharacteristicDimensionConfig(BaseModel):
    value: float
    name: CharacteristicDimensionName
    hint: str = Field(..., min_length=1)


class DomainConfig(BaseModel):
    lower_bound: List[float] = Field(..., min_length=2, max_length=3)
    upper_bound: List[float] = Field(..., min_length=2, max_length=3)

    @model_validator(mode="after")
    def _valid_bounds(self) -> "DomainConfig":
        if len(self.lower_bound) != len(self.upper_bound):
            raise ValueError("system_domain lower_bound and upper_bound dimensionality must match")
        for lo, hi in zip(self.lower_bound, self.upper_bound):
            if hi <= lo:
                raise ValueError("system_domain upper_bound must be greater than lower_bound")
        return self


class GlobalResolutionConfig(BaseModel):
    particle_spacing: Optional[float] = Field(default=None, gt=0)
    characteristic_length_particles: Optional[int] = Field(default=None, gt=0)
    first_shape_size_particles: Optional[int] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _requires_one_mode(self) -> "GlobalResolutionConfig":
        if self.particle_spacing is None and self.characteristic_length_particles is None and self.first_shape_size_particles is None:
            raise ValueError("global_resolution requires particle_spacing or characteristic_length_particles or first_shape_size_particles")
        return self


class TransformConfig(BaseModel):
    translation: List[float] = Field(..., min_length=2, max_length=3)
    rotation_angle: float | str
    rotation_axis: Optional[List[float]] = Field(default=None, min_length=3, max_length=3)

    @field_validator("rotation_angle", mode="before")
    @classmethod
    def _validate_rotation_angle(cls, value: Any) -> Any:
        parse_angle_expression(value)
        return value

    @model_validator(mode="after")
    def _validate_rotation_axis_requirements(self) -> "TransformConfig":
        # 3D transforms require a rotation axis in C++ jsonToTransform().
        if len(self.translation) == 3 and self.rotation_axis is None:
            raise ValueError("3D transform requires rotation_axis")
        return self


class PrimitiveConfig(BaseModel):
    name: str = Field(..., min_length=1)
    type: Literal["box", "bounding_box", "circle", "cylinder"]
    half_size: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    transform: Optional[TransformConfig] = None
    lower_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    upper_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    center: Optional[List[float]] = Field(default=None, min_length=2, max_length=2)
    radius: Optional[float] = Field(default=None, gt=0)
    half_height: Optional[float] = Field(default=None, gt=0)
    resolution: Optional[int] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _validate_primitive(self) -> "PrimitiveConfig":
        if self.type == "box":
            if self.half_size is None or self.transform is None:
                raise ValueError("box primitive requires half_size and transform")
        elif self.type == "bounding_box":
            if self.lower_bound is None or self.upper_bound is None:
                raise ValueError("bounding_box primitive requires lower_bound and upper_bound")
            if len(self.lower_bound) != len(self.upper_bound):
                raise ValueError("bounding_box primitive dimensionality must match")
        elif self.type == "circle":
            if self.center is None or self.radius is None or self.resolution is None:
                raise ValueError("circle primitive requires center, radius and resolution")
        elif self.radius is None or self.half_height is None or self.transform is None:
            raise ValueError("cylinder primitive requires radius, half_height and transform")
        return self


class BoundingBoxReferenceConfig(BaseModel):
    primitive: Optional[str] = Field(default=None, min_length=1)
    lower_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    upper_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)

    @model_validator(mode="after")
    def _validate_bounding_box(self) -> "BoundingBoxReferenceConfig":
        if self.primitive:
            if self.lower_bound is not None or self.upper_bound is not None:
                raise ValueError("bounding_box requires either primitive or inline bounds")
        elif self.lower_bound is None or self.upper_bound is None:
            raise ValueError("bounding_box requires primitive or lower_bound and upper_bound")
        elif len(self.lower_bound) != len(self.upper_bound):
            raise ValueError("bounding_box dimensionality must match")
        return self


class MultiPolygonEntryConfig(BaseModel):
    operation: GeometricOperationType
    type: MultiPolygonPrimitiveType
    primitive: Optional[str] = None
    half_size: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    transform: Optional[TransformConfig] = None
    center: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    radius: Optional[float] = Field(default=None, gt=0)
    resolution: Optional[int] = Field(default=None, gt=0)
    points: Optional[List[List[float]]] = None
    lower_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    upper_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    inner_box: Optional[BoundingBoxReferenceConfig] = None
    thickness: Optional[float] = Field(default=None, gt=0)
    file_name: Optional[str] = None

    @model_validator(mode="after")
    def _validate_shape_payload(self) -> "MultiPolygonEntryConfig":
        if self.type == MultiPolygonPrimitiveType.BOX:
            if not self.primitive and (self.half_size is None or self.transform is None):
                raise ValueError("multipolygon box requires primitive or half_size and transform")
        elif self.type == MultiPolygonPrimitiveType.BOUNDING_BOX:
            if self.primitive:
                if self.lower_bound is not None or self.upper_bound is not None:
                    raise ValueError("multipolygon bounding_box requires either primitive or inline bounds")
            elif self.lower_bound is None or self.upper_bound is None:
                raise ValueError("multipolygon bounding_box requires primitive or lower_bound and upper_bound")
            elif len(self.lower_bound) != len(self.upper_bound):
                raise ValueError("multipolygon bounding_box dimensionality must match")
        elif self.type == MultiPolygonPrimitiveType.CONTAINER_BOX:
            if self.inner_box is None or self.thickness is None:
                raise ValueError("multipolygon container_box requires inner_box and thickness")
        elif self.type == MultiPolygonPrimitiveType.CIRCLE:
            if self.primitive:
                if self.center is not None or self.radius is not None or self.resolution is not None:
                    raise ValueError("multipolygon circle requires either primitive or inline circle fields")
            elif self.center is None or self.radius is None or self.resolution is None:
                raise ValueError("multipolygon circle requires primitive or center, radius and resolution")
        elif self.type == MultiPolygonPrimitiveType.TRIANGLE:
            if self.half_size is None or self.transform is None:
                raise ValueError("multipolygon triangle requires half_size and transform")
        elif self.type == MultiPolygonPrimitiveType.CLOCKWISE_POINTS:
            if not self.points:
                raise ValueError("multipolygon clockwise_points requires points")
            if self.points[0] != self.points[-1]:
                raise ValueError("multipolygon clockwise_points must repeat the first point as the last point")
        elif self.type == MultiPolygonPrimitiveType.DATA_FILE:
            if not self.file_name:
                raise ValueError("multipolygon data_file requires file_name")
        return self


class ShapeConfig(BaseModel):
    name: str = Field(..., min_length=1)
    type: BodyShapeType
    primitive: Optional[str] = None

    lower_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    upper_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)

    half_size: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    transform: Optional[TransformConfig] = None

    original: Optional[str] = None
    expansion: Optional[float] = Field(default=None, gt=0, description="expanded_box only: enlarge a box by this length on each side; not a general surface-normal offset")
    thickness: float | Literal["boundary"] | None = Field(default=None, description="extrude_shape only: signed surface-normal offset (positive outward, negative inward), or boundary for four particle spacings; preview displays the original reference surface")

    sub_shapes: Optional[List[str]] = None
    operations: Optional[List[GeometricOperationType]] = None

    polygons: Optional[List[MultiPolygonEntryConfig]] = None

    radius: Optional[float] = Field(default=None, gt=0)
    half_height: Optional[float] = Field(default=None, gt=0)

    file_name: Optional[str] = None
    scale: Optional[float] = Field(default=None, gt=0)

    @field_validator("thickness", mode="before")
    @classmethod
    def _validate_thickness(cls, value):
        if value is None or value == "boundary":
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("thickness must be a finite number or boundary")
        return value

    @model_validator(mode="after")
    def _validate_type_fields(self) -> "ShapeConfig":
        if self.type == BodyShapeType.DEFAULT:
            geometry_fields = (
                self.primitive,
                self.lower_bound,
                self.upper_bound,
                self.half_size,
                self.transform,
                self.original,
                self.expansion,
                self.thickness,
                self.sub_shapes,
                self.operations,
                self.polygons,
                self.radius,
                self.half_height,
                self.file_name,
                self.scale,
            )
            if any(value is not None and value != [] for value in geometry_fields):
                raise ValueError("default shape must not define geometry fields")
            return self

        if self.type == BodyShapeType.BOX:
            if not self.primitive and (self.half_size is None or self.transform is None):
                raise ValueError("box shape requires primitive or half_size and transform")
            return self

        if self.type == BodyShapeType.BOUNDING_BOX:
            if self.primitive is not None:
                if self.lower_bound is not None or self.upper_bound is not None:
                    raise ValueError("bounding_box shape requires either primitive or inline bounds")
            elif self.lower_bound is None or self.upper_bound is None:
                raise ValueError("bounding_box shape requires lower_bound and upper_bound")
            elif len(self.lower_bound) != len(self.upper_bound):
                raise ValueError("bounding_box dimensionality must match")
            return self

        if self.type == BodyShapeType.EXPANDED_BOX:
            if not self.original or self.expansion is None:
                raise ValueError("expanded_box shape requires original and expansion")
            return self
        
        if self.type == BodyShapeType.EXTRUDE_SHAPE:
            if not self.original or self.thickness is None:
                raise ValueError("extrude_shape requires original and thickness")
            return self

        if self.type == BodyShapeType.COMPLEX_SHAPE:
            if not self.sub_shapes or not self.operations:
                raise ValueError("complex_shape requires sub_shapes and operations")
            if len(self.sub_shapes) != len(self.operations):
                raise ValueError("complex_shape sub_shapes and operations must have same length")
            if any(op == GeometricOperationType.INTERSECTION for op in self.operations):
                raise ValueError("complex_shape operations only support union and subtraction")
            return self

        if self.type == BodyShapeType.MULTIPOLYGON:
            if not self.polygons:
                raise ValueError("multipolygon shape requires non-empty polygons")
            return self

        if self.type == BodyShapeType.CYLINDER:
            if not self.primitive and (
                self.radius is None or self.half_height is None or self.transform is None
            ):
                raise ValueError("cylinder shape requires primitive or radius, half_height and transform")
            return self

        if self.type == BodyShapeType.TRIANGLE_MESH:
            if not self.file_name:
                raise ValueError("triangle_mesh shape requires file_name")
            return self

        return self


class OrientedBoxConfig(BaseModel):
    name: str = Field(..., min_length=1)
    type: OrientedBoxType
    primitive: Optional[str] = None

    center: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    normal: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    radius: Optional[float] = Field(default=None, gt=0)
    surface_half_size: Optional[List[float]] = Field(default=None, min_length=2, max_length=2)

    half_size: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    transform: Optional[TransformConfig] = None

    @model_validator(mode="after")
    def _validate_oriented_box(self) -> "OrientedBoxConfig":
        if self.type == OrientedBoxType.BOUNDARY:
            if self.center is None or self.normal is None or (self.radius is None and self.surface_half_size is None):
                raise ValueError("boundary oriented_box requires center, normal and (radius or surface_half_size(3D))")
        elif self.type == OrientedBoxType.REGION:
            if not self.primitive and (self.half_size is None or self.transform is None):
                raise ValueError("region oriented_box requires primitive or half_size and transform")
        return self


class GeometriesConfig(BaseModel):
    system_domain: Optional[DomainConfig] = None
    global_resolution: GlobalResolutionConfig
    primitives: List[PrimitiveConfig] = Field(default_factory=list)
    shapes: List[ShapeConfig] = Field(..., min_length=1)
    oriented_boxes: List[OrientedBoxConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_shape_references(self) -> "GeometriesConfig":
        """Ensure shape definitions are unique and only reference earlier shapes."""
        defined_shape_names: set[str] = set()
        defined_primitive_names: set[str] = set()
        primitive_types: dict[str, str] = {}

        for primitive in self.primitives:
            if primitive.name in defined_primitive_names:
                raise ValueError(
                    f"geometries.primitives contains duplicate primitive name '{primitive.name}'"
                )
            defined_primitive_names.add(primitive.name)
            primitive_types[primitive.name] = primitive.type

        for shape in self.shapes:
            if shape.name in defined_shape_names:
                raise ValueError(
                    f"geometries.shapes contains duplicate shape name '{shape.name}'"
                )

            if shape.primitive is not None and shape.primitive not in defined_primitive_names:
                raise ValueError(
                    f"shape '{shape.name}' references unknown primitive '{shape.primitive}'"
                )
            if shape.primitive is not None and primitive_types[shape.primitive] != shape.type.value:
                raise ValueError(
                    f"shape '{shape.name}' primitive '{shape.primitive}' must be a {shape.type.value} primitive"
                )

            if shape.type == BodyShapeType.EXPANDED_BOX:
                if shape.original not in defined_shape_names:
                    raise ValueError(
                        f"expanded_box shape '{shape.name}' must reference a previously defined shape in original"
                    )

            if shape.type == BodyShapeType.EXTRUDE_SHAPE:
                if shape.original not in defined_shape_names:
                        raise ValueError(
                            f"extrude_shape '{shape.name}' must reference a previously defined shape in original"
                        )

            if shape.type == BodyShapeType.COMPLEX_SHAPE:
                for sub_shape in shape.sub_shapes or []:
                    if sub_shape not in defined_shape_names:
                        raise ValueError(
                            f"complex_shape '{shape.name}' has sub_shape '{sub_shape}' that is not previously defined"
                        )

            if shape.type == BodyShapeType.MULTIPOLYGON:
                for polygon in shape.polygons or []:
                    if polygon.primitive is not None and polygon.primitive not in defined_primitive_names:
                        raise ValueError(
                            f"multipolygon shape '{shape.name}' references unknown primitive '{polygon.primitive}'"
                        )
                    if polygon.primitive is not None and primitive_types[polygon.primitive] != polygon.type.value:
                        raise ValueError(
                            f"multipolygon shape '{shape.name}' primitive '{polygon.primitive}' "
                            f"must be a {polygon.type.value} primitive"
                        )
                    if (
                        polygon.inner_box is not None
                        and polygon.inner_box.primitive is not None
                    ):
                        inner_primitive = polygon.inner_box.primitive
                        if inner_primitive not in defined_primitive_names:
                            raise ValueError(
                                f"multipolygon shape '{shape.name}' references unknown primitive "
                                f"'{inner_primitive}'"
                            )
                        if primitive_types[inner_primitive] != "bounding_box":
                            raise ValueError(
                                f"multipolygon shape '{shape.name}' inner_box primitive "
                                f"'{inner_primitive}' must be a bounding_box primitive"
                            )

            defined_shape_names.add(shape.name)

        for oriented_box in self.oriented_boxes:
            if oriented_box.primitive is not None and oriented_box.primitive not in defined_primitive_names:
                raise ValueError(
                    f"oriented_box '{oriented_box.name}' references unknown primitive '{oriented_box.primitive}'"
                )

        return self


class RelaxationBodyConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    level_set: Optional[dict] = None
    dependent_bodies: List[str] = Field(default_factory=list)
    randomization: float = Field(
        default=0.25,
        allow_inf_nan=False,
        description="Initial random displacement factor relative to the body's minimum particle spacing.",
    )

    @model_validator(mode="after")
    def _warn_unknown_fields(self) -> "RelaxationBodyConfig":
        extra = getattr(self, "__pydantic_extra__", None)
        if extra:
            warnings.warn(
                "particle_generation.relaxation contains unknown keys that are preserved: "
                + ", ".join(sorted(extra.keys())),
                UserWarning,
                stacklevel=2,
            )
        return self


class ParticleGenerationBodyConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str = Field(..., min_length=1)
    blockers: List[str] = Field(default_factory=list)
    box_shape_inserts: List[str] = Field(default_factory=list)
    cylinder_shape_inserts: List[str] = Field(default_factory=list)
    solid_body: Optional[dict] = None
    relaxation: Optional[RelaxationBodyConfig] = None
    adaptation_ratios: Optional[List[float]] = Field(default=None, min_length=2, max_length=2)

    @model_validator(mode="after")
    def _warn_unknown_fields(self) -> "ParticleGenerationBodyConfig":
        extra = getattr(self, "__pydantic_extra__", None)
        if extra:
            warnings.warn(
                "particle_generation.bodies contains unknown keys that are preserved: "
                + ", ".join(sorted(extra.keys())),
                UserWarning,
                stacklevel=2,
            )
        return self


class RelaxationParametersConfig(BaseModel):
    total_iterations: int = Field(default=1000, gt=0)


class RelaxationConstraintConfig(BaseModel):
    body_name: str = Field(..., min_length=1)
    oriented_box: str = Field(..., min_length=1)
    type: str = Field(..., min_length=1)


class ParticleGenerationConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    bodies: List[ParticleGenerationBodyConfig] = Field(..., min_length=1)
    relaxation_constraints: List[RelaxationConstraintConfig] = Field(default_factory=list)
    relaxation_parameters: RelaxationParametersConfig = Field(default_factory=RelaxationParametersConfig)

    @model_validator(mode="after")
    def _warn_unknown_fields(self) -> "ParticleGenerationConfig":
        extra = getattr(self, "__pydantic_extra__", None)
        if extra:
            warnings.warn(
                "particle_generation contains unknown keys that are preserved: "
                + ", ".join(sorted(extra.keys())),
                UserWarning,
                stacklevel=2,
            )
        return self


class VariableConfig(BaseModel):
    real_type: Optional[str] = None
    vector_type: Optional[str] = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "VariableConfig":
        if (self.real_type is None) == (self.vector_type is None):
            raise ValueError("observer variable requires exactly one of real_type or vector_type")
        return self


class ObserverConfig(BaseModel):
    name: str = Field(..., min_length=1)
    observed_body: str = Field(..., min_length=1)
    type: Literal["Eulerian", "Lagrangian", "Proxy"] = "Eulerian"
    variable: VariableConfig
    positions: List[List[float]] = Field(default_factory=list)


class StateRecordingVariableConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    int_type: Optional[List[str]] = None
    real_type: Optional[List[str]] = None
    vector_type: Optional[List[str]] = None

    @model_validator(mode="after")
    def _at_least_one(self) -> "StateRecordingVariableConfig":
        if self.int_type is None and self.real_type is None and self.vector_type is None:
            raise ValueError(
                "extra_state_recording variables require at least one of int_type, real_type, vector_type"
            )
        return self


class ExtraStateRecordingConfig(BaseModel):
    name: str = Field(..., min_length=1)
    variables: List[StateRecordingVariableConfig] = Field(..., min_length=1)


class EnergyRecordingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)
    quantity: Literal["TotalMechanicalEnergy"] = "TotalMechanicalEnergy"
    gravity: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)


class ReducedQuantityRecordingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)
    target: Literal["body", "particle_region", "cell_region"] = "body"
    oriented_box: Optional[str] = Field(default=None, min_length=1)
    quantity: Literal[
        "TotalKineticEnergy",
        "TotalMechanicalEnergy",
        "AverageReal",
        "AverageVecd",
        "UpperFrontInAxisDirection",
    ]
    variable: Optional[str] = Field(default=None, min_length=1)
    gravity: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    axis: Optional[int] = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _quantity_arguments(self) -> "ReducedQuantityRecordingConfig":
        requires_variable = self.quantity in {
            "AverageReal",
            "AverageVecd",
        }
        requires_region = self.target in {"particle_region", "cell_region"}
        if requires_region and self.oriented_box is None:
            raise ValueError(f"{self.target} reduced quantity target requires oriented_box")
        if not requires_region and self.oriented_box is not None:
            raise ValueError("oriented_box is only supported for particle_region or cell_region targets")
        if self.quantity in {"TotalKineticEnergy", "TotalMechanicalEnergy"} and requires_region:
            raise ValueError("energy reduced quantities currently require target='body'")
        if requires_variable and self.variable is None:
            raise ValueError(f"{self.quantity} reduced quantity requires variable")
        if not requires_variable and self.variable is not None:
            raise ValueError(f"{self.quantity} reduced quantity does not accept variable")
        if self.gravity is not None and self.quantity != "TotalMechanicalEnergy":
            raise ValueError("gravity is only supported for TotalMechanicalEnergy")
        if self.axis is not None and self.quantity != "UpperFrontInAxisDirection":
            raise ValueError("axis is only supported for UpperFrontInAxisDirection")
        return self


class ViscosityConfig(BaseModel):
    Reynolds_number: float = Field(..., gt=0)


class MixtureSpeciesConfig(BaseModel):
    name: str = Field(..., min_length=1)
    density: float = Field(..., gt=0)


class ThermalBoundaryType(str, Enum):
    DIRICHLET = "Dirichlet"
    NEUMANN = "Neumann"
    ROBIN = "Robin"


class ThermalContactConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body_name: str
    thermal_boundary: ThermalBoundaryType
    thermal_flux: Optional[float] = None
    thermal_conductivity: Optional[float] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _validate_thermal_contact(self) -> "ThermalContactConfig":
        if self.thermal_boundary == ThermalBoundaryType.NEUMANN and self.thermal_flux is None:
            raise ValueError("Neumann boundary requires thermal_flux")
        if self.thermal_boundary == ThermalBoundaryType.ROBIN and self.thermal_conductivity is None:
            raise ValueError("Robin boundary requires thermal_conductivity")
        if self.thermal_boundary != ThermalBoundaryType.NEUMANN and self.thermal_flux is not None:
            raise ValueError("thermal_flux is only supported for Neumann boundaries")
        if self.thermal_boundary != ThermalBoundaryType.ROBIN and self.thermal_conductivity is not None:
            raise ValueError("thermal_conductivity is only supported for Robin boundaries")
        return self


class ThermalPropertiesConfig(BaseModel):
    thermal_conductivity: float = Field(..., gt=0)
    volumetric_heat_capacity: float = Field(..., gt=0)
    contact_body: List[ThermalContactConfig] = Field(default_factory=list)


class MultiSpeciesPhaseMaterialConfig(BaseModel):
    name: str = Field(..., min_length=1)
    species: List[MixtureSpeciesConfig] = Field(..., min_length=1)


class MaterialIdRegionEntryConfig(BaseModel):
    shape: str = Field(..., min_length=1)
    id: int


class MaterialIdRegionsConfig(BaseModel):
    regions: List[MaterialIdRegionEntryConfig] = Field(..., min_length=1)
    default_id: int


class ActiveStrainConfig(BaseModel):
    center: List[float] = Field(..., min_length=2, max_length=3)
    region_span: float = Field(..., gt=0)
    core_thickness: float = Field(..., ge=0)
    amplitude: float
    frequency: float = Field(..., gt=0)
    wavelength_factor: float = Field(..., gt=0)
    start_time: float = Field(..., gt=0)

class DuctileDamageConfig(BaseModel):
    enabled: bool = False

    threshold_equivalent_plastic_strain: Optional[float] = Field(
        default=None, ge=0.0
    )

    critical_equivalent_plastic_strain: Optional[float] = Field(
        default=None, gt=0.0
    )

    critical_damage: Optional[float] = Field(
        default=None, gt=0.0
    )

    @model_validator(mode="after")
    def _validate_ductile_damage(self) -> "DuctileDamageConfig":
        if not self.enabled:
            return self

        if (
            self.threshold_equivalent_plastic_strain is None
            or self.critical_equivalent_plastic_strain is None
            or self.critical_damage is None
        ):
            raise ValueError(
                "enabled ductile_damage requires "
                "threshold_equivalent_plastic_strain, "
                "critical_equivalent_plastic_strain and critical_damage"
            )

        if (
            self.critical_equivalent_plastic_strain
            <= self.threshold_equivalent_plastic_strain
        ):
            raise ValueError(
                "critical_equivalent_plastic_strain must be greater than "
                "threshold_equivalent_plastic_strain"
            )

        return self

class MaterialConfig(BaseModel):
    type: MaterialType

    density: Optional[float] = Field(default=None, gt=0)
    species: List[MixtureSpeciesConfig] = Field(default_factory=list)
    pure_phases: List[MixtureSpeciesConfig] = Field(default_factory=list)
    multi_species_phases: List[MultiSpeciesPhaseMaterialConfig] = Field(default_factory=list)
    sound_speed: Optional[float] = Field(default=None, gt=0)
    viscosity: Optional[float | ViscosityConfig] = None
    thermal_properties: Optional[ThermalPropertiesConfig] = None

    youngs_modulus: Optional[float] = Field(default=None, gt=0)
    poisson_ratio: Optional[float] = None
    yield_stress: Optional[float] = Field(default=None, gt=0)
    hardening_modulus: Optional[float] = Field(default=None, gt=0)
    ductile_damage: Optional[DuctileDamageConfig] = None
    friction_angle: Optional[float | str] = Field(default=None)
    cohesion: Optional[float] = Field(default=None, ge=0)
    dilatancy_angle: Optional[float | str] = Field(default=None)
    youngs_modulus_active: Optional[float] = Field(default=None, gt=0)
    youngs_modulus_1: Optional[float] = Field(default=None, gt=0)
    youngs_modulus_2: Optional[float] = Field(default=None, gt=0)
    material_id_regions: Optional[MaterialIdRegionsConfig] = None
    active_strain: Optional[ActiveStrainConfig] = None

    @field_validator("friction_angle", "dilatancy_angle", mode="before")
    @classmethod
    def _validate_angle_expression(cls, value: object) -> object:
        parse_angle_expression(value)
        return value

    @model_validator(mode="after")
    def _validate_material_by_type(self) -> "MaterialConfig":
        if self.type == MaterialType.WEAKLY_COMPRESSIBLE_FLUID:
            if self.density is None:
                raise ValueError("weakly_compressible_fluid requires density")
            if self.sound_speed is not None:
                raise ValueError(
                    "weakly_compressible_fluid does not support sound_speed; "
                    "use solver_parameters.fluid_dynamics.max_velocity_factor"
                )
        elif self.type == MaterialType.WEAKLY_COMPRESSIBLE_MIXTURE:
            raise ValueError(
                "weakly_compressible_mixture is not supported by the current C++ parser; "
                "use weakly_compressible_multi_species"
            )
        elif self.type in (
            MaterialType.WEAKLY_COMPRESSIBLE_MULTI_SPECIES,
        ):
            if not self.species:
                raise ValueError(f"{self.type.value} requires species")
            if self.sound_speed is not None:
                raise ValueError(
                    f"{self.type.value} does not support sound_speed; "
                    "use solver_parameters.fluid_dynamics.max_velocity_factor"
                )
        elif self.type == MaterialType.WEAKLY_COMPRESSIBLE_MULTI_PHASE:
            if not self.pure_phases:
                raise ValueError("weakly_compressible_multi_phase requires pure_phases")
            if self.sound_speed is not None:
                raise ValueError(
                    "weakly_compressible_multi_phase does not support sound_speed; "
                    "use solver_parameters.fluid_dynamics.max_velocity_factor"
                )
        elif self.type == MaterialType.RIGID_BODY:
            if self.sound_speed is not None:
                raise ValueError("rigid_body does not support sound_speed")
        elif self.type == MaterialType.J2_PLASTICITY:
            required = (
                self.density,
                self.sound_speed,
                self.youngs_modulus,
                self.poisson_ratio,
                self.yield_stress,
                self.hardening_modulus,
            )
            if any(v is None for v in required):
                raise ValueError(
                    "j2_plasticity requires density, sound_speed, youngs_modulus, "
                    "poisson_ratio, yield_stress and hardening_modulus"
                )
        elif self.type == MaterialType.PLASTIC_CONTINUUM:
            required = (
                self.density,
                self.youngs_modulus,
                self.poisson_ratio,
                self.friction_angle,
            )
            if any(v is None for v in required):
                raise ValueError(
                    "plastic_continuum requires density, youngs_modulus, poisson_ratio "
                    "and friction_angle"
                )
            assert self.poisson_ratio is not None
            assert self.friction_angle is not None
            friction_angle = float(parse_angle_expression(self.friction_angle))
            if not 0.0 <= self.poisson_ratio < 0.5:
                raise ValueError("plastic_continuum requires 0 <= poisson_ratio < 0.5")
            if not 0.0 <= friction_angle < math.pi / 2:
                raise ValueError(
                    "plastic_continuum requires friction_angle in radians with "
                    "0 <= friction_angle < pi/2"
                )
            if self.dilatancy_angle is not None:
                dilatancy_angle = float(parse_angle_expression(self.dilatancy_angle))
                if not 0.0 <= dilatancy_angle < math.pi / 2:
                    raise ValueError(
                        "plastic_continuum requires dilatancy_angle in radians with "
                        "0 <= dilatancy_angle < pi/2"
                    )
                if dilatancy_angle > friction_angle:
                    raise ValueError(
                        "plastic_continuum requires dilatancy_angle <= friction_angle"
                    )
        elif self.type == MaterialType.GENERAL_CONTINUUM:
            required = (self.density, self.sound_speed, self.youngs_modulus, self.poisson_ratio)
            if any(v is None for v in required):
                raise ValueError(
                    "general_continuum requires density, sound_speed, youngs_modulus and poisson_ratio"
                )
        elif self.type in (
            MaterialType.SAINT_VENANT_KIRCHHOFF_SOLID,
            MaterialType.NEOHOOKEAN_SOLID,
        ):
            required = (self.density, self.youngs_modulus, self.poisson_ratio)
            if any(v is None for v in required):
                raise ValueError(
                    f"{self.type.value} requires density, youngs_modulus and poisson_ratio"
                )
        elif self.type == MaterialType.COMPOSITE_SOLID:
            required = (
                self.density,
                self.poisson_ratio,
                self.youngs_modulus_active,
                self.youngs_modulus_1,
                self.youngs_modulus_2,
            )
            if any(v is None for v in required):
                raise ValueError(
                    "composite_solid requires density, poisson_ratio, youngs_modulus_active, "
                    "youngs_modulus_1 and youngs_modulus_2"
                )
            assert self.poisson_ratio is not None
            if not 0.0 <= self.poisson_ratio < 0.5:
                raise ValueError("composite_solid requires 0 <= poisson_ratio < 0.5")
        return self


class FluidBodyConfig(BaseModel):
    name: str = Field(..., min_length=1)
    material: MaterialConfig
    has_gravity: bool = Field(default=True, strict=True)
    surface_type: Literal["free_surface", "confined", "open_boundary", "free_stream"] = "free_surface"
    particle_reserve_factor: Optional[float] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _material_type(self) -> "FluidBodyConfig":
        if self.material.type not in (
            MaterialType.WEAKLY_COMPRESSIBLE_FLUID,
            MaterialType.WEAKLY_COMPRESSIBLE_MULTI_SPECIES,
            MaterialType.WEAKLY_COMPRESSIBLE_MULTI_PHASE,
        ):
            raise ValueError(
                "fluid body material type must be weakly_compressible_fluid, "
                "weakly_compressible_multi_species or weakly_compressible_multi_phase"
            )
        return self


class SolidBodyConfig(BaseModel):
    name: str = Field(..., min_length=1)
    material: MaterialConfig
    has_gravity: bool = Field(default=False, strict=True)
    is_moving: bool = False
    adaptation_ratios: Optional[List[float]] = Field(default=None, min_length=2, max_length=2)
    constraints: List[BodyConstraintConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _material_type(self) -> "SolidBodyConfig":
        if self.material.type not in (
            MaterialType.RIGID_BODY,
            MaterialType.SAINT_VENANT_KIRCHHOFF_SOLID,
            MaterialType.NEOHOOKEAN_SOLID,
            MaterialType.COMPOSITE_SOLID,
        ):
            raise ValueError(
                "solid body material type must be rigid_body, saint_venant_kirchhoff_solid, "
                "neohookean_solid or composite_solid"
            )
        return self


class ContinuumBodyConfig(BaseModel):
    name: str = Field(..., min_length=1)
    material: MaterialConfig
    has_gravity: bool = Field(default=True, strict=True)
    constraints: List[BodyConstraintConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _material_type(self) -> "ContinuumBodyConfig":
        if self.material.type not in (
            MaterialType.J2_PLASTICITY,
            MaterialType.PLASTIC_CONTINUUM,
            MaterialType.GENERAL_CONTINUUM,
        ):
            raise ValueError(
                "continuum body material type must be j2_plasticity, plastic_continuum or general_continuum"
            )
        return self


class FluidBoundaryConditionScheduleConfig(BaseModel):
    switch_on_time: float = Field(..., ge=0)
    duration: Optional[float] = Field(default=None, gt=0)


class MultiSpeciesPhaseBoundaryConfig(BaseModel):
    phase_name: str = Field(..., min_length=1)
    mass_fractions: List[float] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate_mass_fractions(self) -> "MultiSpeciesPhaseBoundaryConfig":
        if any(fraction < 0.0 or fraction > 1.0 for fraction in self.mass_fractions):
            raise ValueError("multi_species_phases mass_fractions values must be in [0, 1]")
        if abs(sum(self.mass_fractions) - 1.0) > 1.0e-6:
            raise ValueError("multi_species_phases mass_fractions must sum to 1.0")
        return self


class VelocityStartupConfig(BaseModel):
    type: Literal["exponential"]
    time_constant: float = Field(gt=0, allow_inf_nan=False)


class ParabolicVelocityConfig(BaseModel):
    profile: Literal["parabolic"]
    max_speed: float = Field(allow_inf_nan=False)
    channel_height: float = Field(gt=0, allow_inf_nan=False)
    relaxation_rate: float = Field(default=1.0, ge=0, le=1, allow_inf_nan=False)
    startup: VelocityStartupConfig


class StartupAccelerationConfig(BaseModel):
    body_name: str = Field(min_length=1)
    target_velocity: List[float] = Field(min_length=2, max_length=3)
    duration: float = Field(gt=0, allow_inf_nan=False)


class FluidBoundaryConditionConfig(BaseModel):
    body_name: str = Field(..., min_length=1)
    oriented_box: Optional[str] = Field(default=None, min_length=1)
    type: FluidBoundaryConditionType
    inflow_speed: Optional[float] = Field(default=None, gt=0)
    temperature: Optional[float] = None
    pressure: Optional[float] = None
    velocity: Optional[ParabolicVelocityConfig] = None
    mass_fractions: Optional[List[float]] = None
    multi_species_phases: Optional[List[MultiSpeciesPhaseBoundaryConfig]] = None
    volume_fractions: Optional[List[float]] = None
    on_schedule: Optional[FluidBoundaryConditionScheduleConfig] = None
    buffer_box: Optional[str] = Field(default=None, min_length=1)
    disposer_box: Optional[str] = Field(default=None, min_length=1)
    target_speed: Optional[float] = Field(default=None, ge=0)
    t_ref: Optional[float] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _type_specific_requirements(self) -> "FluidBoundaryConditionConfig":
        if self.type != FluidBoundaryConditionType.WALL_BOUNDING and self.oriented_box is None:
            raise ValueError(f"{self.type.value} boundary condition requires oriented_box")
        if self.type == FluidBoundaryConditionType.FREE_STREAM and (
            self.buffer_box is None
            or self.disposer_box is None
            or self.target_speed is None
            or self.t_ref is None
        ):
            raise ValueError("free_stream boundary condition requires buffer_box, disposer_box, target_speed and t_ref")
        if self.type == FluidBoundaryConditionType.EMITTER and self.inflow_speed is None:
            raise ValueError("emitter boundary condition requires inflow_speed")
        if self.type == FluidBoundaryConditionType.BI_DIRECTIONAL:
            if (self.pressure is None) == (self.velocity is None):
                raise ValueError("bi_directional boundary condition requires exactly one of pressure or velocity")
        elif self.velocity is not None:
            raise ValueError("velocity is only supported for bi_directional boundary conditions")
        if self.mass_fractions is not None:
            if self.type != FluidBoundaryConditionType.BI_DIRECTIONAL:
                raise ValueError("mass_fractions are only supported for bi_directional boundary conditions")
            if not self.mass_fractions:
                raise ValueError("mass_fractions must be non-empty when provided")
            if any(fraction < 0.0 or fraction > 1.0 for fraction in self.mass_fractions):
                raise ValueError("mass_fractions values must be in [0, 1]")
            if abs(sum(self.mass_fractions) - 1.0) > 1.0e-6:
                raise ValueError("mass_fractions must sum to 1.0")
        if self.multi_species_phases is not None:
            if self.type != FluidBoundaryConditionType.EMITTER:
                raise ValueError("multi_species_phases are only supported for emitter boundary conditions")
            if not self.multi_species_phases:
                raise ValueError("multi_species_phases must be non-empty when provided")
        if self.volume_fractions is not None:
            if self.type != FluidBoundaryConditionType.EMITTER:
                raise ValueError("volume_fractions are only supported for emitter boundary conditions")
            if not self.volume_fractions:
                raise ValueError("volume_fractions must be non-empty when provided")
            if any(fraction < 0.0 or fraction > 1.0 for fraction in self.volume_fractions):
                raise ValueError("volume_fractions values must be in [0, 1]")
            if abs(sum(self.volume_fractions) - 1.0) > 1.0e-6:
                raise ValueError("volume_fractions must sum to 1.0")
        return self


class GasPressureLoadConfig(BaseModel):
    """Uniform gas pressure p(t) applied as a normal traction on the free surface of
    a fluid body wherever it faces the gas cavity connected to one of the ports.
    The cavity is found by flood fill through empty space, so surfaces facing other
    (vented) voids stay at zero pressure. 2D only."""

    model_config = ConfigDict(extra="forbid")

    body_name: str = Field(..., min_length=1)
    contact_bodies: List[str] = Field(default_factory=list)
    ports: List[List[float]] = Field(..., min_length=1)
    pressure_history: List[List[float]] = Field(..., min_length=1)
    cell_size_ratio: float = Field(default=0.5, gt=0)
    cover_radius_ratio: float = Field(default=0.9, gt=0)
    report_interval: int = Field(default=100, ge=0)

    @model_validator(mode="after")
    def _validate_gas_pressure_load(self) -> "GasPressureLoadConfig":
        for port in self.ports:
            if len(port) != 2:
                raise ValueError("gas_pressure_loads ports must be 2D points")
        times = []
        for row in self.pressure_history:
            if len(row) != 2:
                raise ValueError("gas_pressure_loads pressure_history rows must be [time, pressure]")
            times.append(row[0])
        if any(b < a for a, b in zip(times, times[1:])):
            raise ValueError("gas_pressure_loads pressure_history times must be non-decreasing")
        if self.cover_radius_ratio <= 0.5 * self.cell_size_ratio:
            raise ValueError("gas_pressure_loads cover_radius_ratio must exceed half of cell_size_ratio")
        return self


class TemperatureBoxConfig(BaseModel):
    """Axis-aligned box of prescribed initial temperature."""

    model_config = ConfigDict(extra="forbid")

    lower_bound: List[float] = Field(..., min_length=2, max_length=3)
    upper_bound: List[float] = Field(..., min_length=2, max_length=3)
    temperature: float

    @model_validator(mode="after")
    def _validate_box(self) -> "TemperatureBoxConfig":
        if len(self.lower_bound) != len(self.upper_bound):
            raise ValueError("temperature box bounds must have the same dimension")
        if any(lo > hi for lo, hi in zip(self.lower_bound, self.upper_bound)):
            raise ValueError("temperature box lower_bound must not exceed upper_bound")
        return self


class InitialTemperatureFieldConfig(BaseModel):
    """Prescribed initial temperature: a default value, overridden inside boxes
    (later boxes override earlier ones)."""

    model_config = ConfigDict(extra="forbid")

    default: float
    boxes: List[TemperatureBoxConfig] = Field(default_factory=list)


class TemperatureDependenceConfig(BaseModel):
    """Vogel-Fulcher-Tammann viscosity: log10(mu / mu_ref) = B/(T - T0) - B/(T_ref - T0).
    mu_ref is the body's reference viscosity, taken at reference_temperature."""

    model_config = ConfigDict(extra="forbid")

    law: Literal["vogel_fulcher_tammann"] = "vogel_fulcher_tammann"
    B: float = Field(..., gt=0)
    T0: float
    reference_temperature: float
    max_viscosity_ratio: float = Field(default=1.0e6, ge=1.0)
    initial_temperature: InitialTemperatureFieldConfig

    @model_validator(mode="after")
    def _validate_vft(self) -> "TemperatureDependenceConfig":
        if self.reference_temperature <= self.T0:
            raise ValueError("temperature_dependence reference_temperature must exceed T0")
        return self


class ImplicitViscosityConfig(BaseModel):
    """Implicit (backward Euler, unconditionally stable) viscous step for a very viscous
    fluid body, with optional temperature-dependent viscosity. Replaces the explicit
    material viscosity of that body (which must then be omitted)."""

    model_config = ConfigDict(extra="forbid")

    body_name: str = Field(..., min_length=1)
    Reynolds_number: Optional[float] = Field(default=None, gt=0)
    viscosity: Optional[float] = Field(default=None, gt=0)
    wall_bodies: List[str] = Field(default_factory=list)
    solver_tolerance: float = Field(default=1.0e-4, gt=0, lt=1)
    temperature_dependence: Optional[TemperatureDependenceConfig] = None

    @model_validator(mode="after")
    def _validate_reference(self) -> "ImplicitViscosityConfig":
        if (self.Reynolds_number is None) == (self.viscosity is None):
            raise ValueError("implicit_viscosities needs exactly one of Reynolds_number or viscosity")
        return self


class InitialConditionAssignmentConfig(BaseModel):
    region: Optional[str] = None
    variable: VariableConfig
    value: float | List[float]

    @model_validator(mode="after")
    def _validate_value_shape(self) -> "InitialConditionAssignmentConfig":
        # C++ parses scalar values for real_type and vectors for vector_type.
        if self.variable.real_type is not None and isinstance(self.value, list):
            raise ValueError("initial_conditions real_type assignment requires a scalar value")
        if self.variable.vector_type is not None and not isinstance(self.value, list):
            raise ValueError("initial_conditions vector_type assignment requires a vector value")
        return self


class InitialConditionConfig(BaseModel):
    body_name: str = Field(..., min_length=1)
    assignments: List[InitialConditionAssignmentConfig] = Field(..., min_length=1)


class RestartConfig(BaseModel):
    restore_step: int = Field(..., ge=0)
    save_interval: int = Field(default=1000, gt=0)
    summary_enabled: bool = False


class FluidDynamicsSolverConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acoustic_cfl: float = Field(default=0.6, gt=0)
    advection_cfl: float = Field(default=0.25, gt=0)
    max_velocity_factor: float = Field(default=1.0, gt=0)
    kernel_correction: Literal["linear", "none"] = "linear"
    particle_sort_frequency: Optional[int] = Field(default=None, gt=0)


class ContinuumDynamicsSolverConfig(BaseModel):
    acoustic_cfl: float = Field(default=0.4, gt=0)
    advection_cfl: float = Field(default=0.2, gt=0)
    # These controls apply to J2Plasticity. PlasticContinuum
    # removes them during cross-validation because it does not build the
    # corresponding correction, repulsion, shear, or hourglass dynamics.
    linear_correction_matrix_coeff: Optional[float] = 0.5
    contact_numerical_damping: Optional[float] = 0.5
    shear_stress_damping: Optional[float] = 0.0
    hourglass_factor: Optional[float] = 2.0
    plastic_riemann_dissipation_factor: Optional[float] = Field(default=None, gt=0)


class SolverParametersConfig(BaseModel):
    end_time: Optional[float] = Field(default=None, gt=0)
    output_interval: Optional[float] = Field(default=None, gt=0)
    screen_interval: Optional[int] = Field(default=None, gt=0)
    observation_interval: int = Field(default=200, gt=0)
    fluid_dynamics: Optional[FluidDynamicsSolverConfig] = None
    continuum_dynamics: Optional[ContinuumDynamicsSolverConfig] = None


class BodyConstraintConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: BodyConstraintType
    region: Optional[str] = None
    shape: Optional[str] = Field(default=None, min_length=1)
    mobilized_body: Optional[str] = None
    velocity: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    angular_velocity: Optional[float] = None

    @model_validator(mode="after")
    def _validate_constraint_type(self) -> "BodyConstraintConfig":
        if self.type == BodyConstraintType.FIXED:
            if self.shape is not None or self.mobilized_body is not None or self.velocity is not None or self.angular_velocity is not None:
                raise ValueError("fixed constraint only supports region")
            return self
        if self.region is not None:
            raise ValueError("simbody constraint does not support region")
        if self.mobilized_body is None or self.angular_velocity is None:
            raise ValueError("simbody constraint requires mobilized_body and angular_velocity")
        if self.mobilized_body == "planar" and self.velocity is None:
            raise ValueError("planar simbody constraint requires velocity")
        if self.mobilized_body == "pin" and self.velocity is not None:
            raise ValueError("pin simbody constraint does not support velocity")
        if self.mobilized_body not in ("pin", "planar"):
            raise ValueError("simbody constraint mobilized_body must be pin or planar")
        return self


class ExtraConstraintConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body_name: str = Field(..., min_length=1)
    type: ExtraConstraintType
    velocity: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    lower_offset_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    upper_offset_bound: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)

    @model_validator(mode="after")
    def _validate_constraint_type(self) -> "ExtraConstraintConfig":
        if (self.lower_offset_bound is None) != (self.upper_offset_bound is None):
            raise ValueError(
                "kinematic_controlled constraint requires both lower_offset_bound and upper_offset_bound when bounded"
            )
        if self.lower_offset_bound is not None and self.upper_offset_bound is not None:
            if len(self.lower_offset_bound) != len(self.upper_offset_bound):
                raise ValueError("kinematic_controlled offset bounds dimensionality must match")
            for lo, hi in zip(self.lower_offset_bound, self.upper_offset_bound):
                if hi < lo:
                    raise ValueError("kinematic_controlled upper_offset_bound must be >= lower_offset_bound")
        return self


class SimulationConfig(BaseModel):
    """Top-level JSON payload consumed by SPHSimulation methods:
    buildGeometries(), generateParticles(), buildSimulation()."""

    characteristic_dimensions: Optional[List[CharacteristicDimensionConfig]] = None
    simulation_type: SimulationType
    log_level: LogLevel = LogLevel.INFO
    geometries: GeometriesConfig
    particle_generation: ParticleGenerationConfig

    fluid_bodies: List[FluidBodyConfig] = Field(default_factory=list)
    continuum_bodies: List[ContinuumBodyConfig] = Field(default_factory=list)
    solid_bodies: List[SolidBodyConfig] = Field(default_factory=list)

    gravity: Optional[List[float]] = Field(default=None, min_length=2, max_length=3)
    startup_acceleration: Optional[StartupAccelerationConfig] = None
    observers: List[ObserverConfig] = Field(default_factory=list)
    fluid_boundary_conditions: List[FluidBoundaryConditionConfig] = Field(default_factory=list)
    gas_pressure_loads: List[GasPressureLoadConfig] = Field(default_factory=list)
    implicit_viscosities: List[ImplicitViscosityConfig] = Field(default_factory=list)
    extra_constraints: List[ExtraConstraintConfig] = Field(default_factory=list)
    initial_conditions: List[InitialConditionConfig] = Field(default_factory=list)
    extra_state_recording: List[ExtraStateRecordingConfig] = Field(default_factory=list)
    energy_recording: List[EnergyRecordingConfig] = Field(default_factory=list)
    reduced_quantity_recording: List[ReducedQuantityRecordingConfig] = Field(default_factory=list)

    solver_parameters: SolverParametersConfig
    restart: Optional[RestartConfig] = None

    def _infer_spatial_dim(self) -> int | None:
        """Infer spatial dimension from available vector-valued config fields."""
        if self.geometries.system_domain is not None:
            dim = len(self.geometries.system_domain.lower_bound)
            if self.startup_acceleration is not None and len(self.startup_acceleration.target_velocity) != dim:
                raise ValueError("startup_acceleration target_velocity dimensionality must match geometries.system_domain")

        dims: set[int] = set()
        if self.geometries.system_domain is not None:
            dims.add(len(self.geometries.system_domain.lower_bound))
        if self.startup_acceleration is not None:
            dims.add(len(self.startup_acceleration.target_velocity))
        if self.gravity is not None:
            dims.add(len(self.gravity))

        for shape in self.geometries.shapes:
            for vec in (shape.lower_bound, shape.upper_bound, shape.half_size):
                if vec is not None:
                    dims.add(len(vec))
            if shape.transform is not None:
                dims.add(len(shape.transform.translation))

        for primitive in self.geometries.primitives:
            for vec in (primitive.half_size, primitive.lower_bound, primitive.upper_bound, primitive.center):
                if vec is not None:
                    dims.add(len(vec))
            if primitive.transform is not None:
                dims.add(len(primitive.transform.translation))

        for oriented_box in self.geometries.oriented_boxes:
            for vec in (oriented_box.center, oriented_box.normal, oriented_box.half_size):
                if vec is not None:
                    dims.add(len(vec))
            if oriented_box.transform is not None:
                dims.add(len(oriented_box.transform.translation))

        for observer in self.observers:
            for position in observer.positions:
                dims.add(len(position))

        for body in (*self.continuum_bodies, *self.solid_bodies):
            for constraint in body.constraints:
                if constraint.velocity is not None:
                    dims.add(len(constraint.velocity))

        for constraint in self.extra_constraints:
            for vec in (
                constraint.velocity,
                constraint.lower_offset_bound,
                constraint.upper_offset_bound,
            ):
                if vec is not None:
                    dims.add(len(vec))

        for solid_body in self.solid_bodies:
            if solid_body.material.active_strain is not None:
                dims.add(len(solid_body.material.active_strain.center))

        if len(dims) > 1:
            raise ValueError("configuration vector dimensionality must be consistent")
        return next(iter(dims), None)

    @model_validator(mode="after")
    def _cross_validate(self) -> "SimulationConfig":
        def _find_non_finite(value: object, path: str) -> str | None:
            if isinstance(value, float):
                return path if not math.isfinite(value) else None
            if isinstance(value, dict):
                for key, child in value.items():
                    found = _find_non_finite(child, f"{path}.{key}")
                    if found is not None:
                        return found
            elif isinstance(value, (list, tuple)):
                for index, child in enumerate(value):
                    found = _find_non_finite(child, f"{path}[{index}]")
                    if found is not None:
                        return found
            return None

        non_finite_path = _find_non_finite(self.model_dump(mode="python"), "config")
        if non_finite_path is not None:
            raise ValueError(
                "all numeric configuration values must be finite; "
                f"found non-finite value at {non_finite_path}"
            )

        shape_names = {shape.name for shape in self.geometries.shapes}
        shape_types_by_name = {shape.name: shape.type for shape in self.geometries.shapes}
        oriented_box_names = {ab.name for ab in self.geometries.oriented_boxes}

        for section_name, bodies in (
            ("fluid_bodies", self.fluid_bodies),
            ("continuum_bodies", self.continuum_bodies),
            ("solid_bodies", self.solid_bodies),
        ):
            body_names = [body.name for body in bodies]
            if len(body_names) != len(set(body_names)):
                raise ValueError(f"{section_name} must use unique body names")

        particle_body_names = [body.name for body in self.particle_generation.bodies]
        if len(particle_body_names) != len(set(particle_body_names)):
            raise ValueError(
                "particle_generation.bodies must use unique body names"
            )

        # Scaling: if characteristic_dimensions provided, Length must be among them
        if self.characteristic_dimensions is not None:
            names = {cd.name for cd in self.characteristic_dimensions}
            if CharacteristicDimensionName.LENGTH not in names:
                raise ValueError("characteristic_dimensions must include a 'Length' entry")

        # Simulation type specific requirements
        if self.simulation_type == SimulationType.FLUID_DYNAMICS:
            if not self.fluid_bodies:
                raise ValueError("fluid_dynamics simulation requires fluid_bodies")
            if self.solver_parameters.fluid_dynamics is None:
                raise ValueError("fluid_dynamics simulation requires solver_parameters.fluid_dynamics")
        elif self.simulation_type == SimulationType.CONTINUUM_DYNAMICS:
            if not self.continuum_bodies:
                raise ValueError("continuum_dynamics simulation requires continuum_bodies")
            if len(self.continuum_bodies) > 1:
                raise ValueError("continuum_dynamics currently supports exactly one continuum body")
            if self.solver_parameters.continuum_dynamics is None:
                raise ValueError("continuum_dynamics simulation requires solver_parameters.continuum_dynamics")

        free_stream = any(
            bc.type == FluidBoundaryConditionType.FREE_STREAM
            for bc in self.fluid_boundary_conditions
        )
        if not self.solid_bodies and not free_stream:
            raise ValueError("simulation requires at least one solid body")

        # Bodies must reference existing geometry names
        for body in self.fluid_bodies:
            if body.name not in shape_names:
                raise ValueError(f"fluid body '{body.name}' must match a shape name in geometries.shapes")
        for body in self.continuum_bodies:
            if body.name not in shape_names:
                raise ValueError(f"continuum body '{body.name}' must match a shape name in geometries.shapes")
        for body in self.solid_bodies:
            if body.name not in shape_names:
                raise ValueError(f"solid body '{body.name}' must match a shape name in geometries.shapes")
            if body.material.material_id_regions is not None:
                for region in body.material.material_id_regions.regions:
                    if region.shape not in shape_names:
                        raise ValueError(
                            "material_id_regions region.shape must reference an existing shape"
                        )

        # Particle generation body names must exist as shapes
        for body in self.particle_generation.bodies:
            if body.name not in shape_names:
                raise ValueError(
                    f"particle_generation body '{body.name}' must match a shape name in geometries.shapes"
                )
            level_set = body.relaxation.level_set if body.relaxation is not None else None
            if level_set and level_set.get("shape") is not None and level_set["shape"] not in shape_names:
                raise ValueError(
                    f"particle_generation body '{body.name}' relaxation level_set shape "
                    f"'{level_set['shape']}' must match a shape name in geometries.shapes"
                )
            for blocker_name in body.blockers:
                if blocker_name not in oriented_box_names:
                    raise ValueError(
                        "particle_generation body blockers entries must reference existing "
                        "geometries.oriented_boxes names"
                    )
            for insert_name in body.box_shape_inserts:
                if insert_name not in shape_names:
                    raise ValueError(
                        "particle_generation body box_shape_inserts entries must reference existing "
                        "geometries.shapes names"
                    )
                if shape_types_by_name[insert_name] not in (
                    BodyShapeType.BOX,
                    BodyShapeType.BOUNDING_BOX,
                    BodyShapeType.EXPANDED_BOX,
                ):
                    raise ValueError(
                        "particle_generation body box_shape_inserts entries must reference "
                        "box-compatible shapes (box, bounding_box, expanded_box)"
                    )
            for insert_name in body.cylinder_shape_inserts:
                if insert_name not in shape_names:
                    raise ValueError(
                        "particle_generation body cylinder_shape_inserts entries must reference existing "
                        "geometries.shapes names"
                    )
                if shape_types_by_name[insert_name] != BodyShapeType.CYLINDER:
                    raise ValueError(
                        "particle_generation body cylinder_shape_inserts entries must reference "
                        "cylinder shapes"
                    )
        for c in self.particle_generation.relaxation_constraints:
            if c.body_name not in shape_names:
                raise ValueError(
                    f"relaxation constraint body '{c.body_name}' must match a shape name in geometries.shapes"
                )
            if c.oriented_box not in oriented_box_names:
                raise ValueError(
                    f"relaxation constraint oriented_box '{c.oriented_box}' must exist in geometries.oriented_boxes"
                )

        # Boundary condition references
        fluid_names = {body.name for body in self.fluid_bodies}
        fluid_body_map = {body.name: body for body in self.fluid_bodies}
        if self.startup_acceleration is not None:
            if self.simulation_type != SimulationType.FLUID_DYNAMICS:
                raise ValueError("startup_acceleration requires fluid_dynamics simulation")
            if self.gravity is not None:
                raise ValueError("gravity and startup_acceleration cannot be combined")
            if self.startup_acceleration.body_name not in fluid_names:
                raise ValueError("startup_acceleration body_name must reference an existing fluid body")
        all_body_names = fluid_names | {b.name for b in self.solid_bodies} | {b.name for b in self.continuum_bodies}
        for load in self.gas_pressure_loads:
            if self.simulation_type != SimulationType.FLUID_DYNAMICS:
                raise ValueError("gas_pressure_loads requires fluid_dynamics simulation")
            if load.body_name not in fluid_names:
                raise ValueError("gas_pressure_loads body_name must reference an existing fluid body")
            for name in load.contact_bodies:
                if name not in all_body_names:
                    raise ValueError(f"gas_pressure_loads contact body '{name}' does not exist")
        seen_implicit_bodies = set()
        for entry in self.implicit_viscosities:
            if self.simulation_type != SimulationType.FLUID_DYNAMICS:
                raise ValueError("implicit_viscosities requires fluid_dynamics simulation")
            if entry.body_name not in fluid_names:
                raise ValueError("implicit_viscosities body_name must reference an existing fluid body")
            if entry.body_name in seen_implicit_bodies:
                raise ValueError(f"implicit_viscosities lists body '{entry.body_name}' twice")
            seen_implicit_bodies.add(entry.body_name)
            if fluid_body_map[entry.body_name].material.viscosity is not None:
                raise ValueError(
                    f"fluid body '{entry.body_name}' has implicit_viscosities: remove its material viscosity"
                )
            for name in entry.wall_bodies:
                if name not in all_body_names:
                    raise ValueError(f"implicit_viscosities wall body '{name}' does not exist")
        for bc in self.fluid_boundary_conditions:
            if bc.body_name not in fluid_names:
                raise ValueError("fluid_boundary_conditions body_name must reference an existing fluid body")
            if bc.oriented_box is not None and bc.oriented_box not in oriented_box_names:
                raise ValueError("fluid_boundary_conditions oriented_box must exist in geometries.oriented_boxes")
            if bc.velocity is not None:
                if fluid_body_map[bc.body_name].material.type != MaterialType.WEAKLY_COMPRESSIBLE_FLUID:
                    raise ValueError("velocity boundary requires weakly_compressible_fluid material")
            if bc.mass_fractions is not None:
                fluid_body = fluid_body_map[bc.body_name]
                if fluid_body.material.type not in (
                    MaterialType.WEAKLY_COMPRESSIBLE_MULTI_SPECIES,
                ):
                    raise ValueError(
                        "mass_fractions require boundary-condition body material type "
                        "weakly_compressible_multi_species"
                    )
                species_count = len(fluid_body.material.species)
                if species_count != len(bc.mass_fractions):
                    raise ValueError(
                        "mass_fractions length must match number of material species"
                    )
            if bc.multi_species_phases is not None or bc.volume_fractions is not None:
                fluid_body = fluid_body_map[bc.body_name]
                if fluid_body.material.type != MaterialType.WEAKLY_COMPRESSIBLE_MULTI_PHASE:
                    raise ValueError(
                        "multi_species_phases/volume_fractions require boundary-condition body "
                        "material type weakly_compressible_multi_phase"
                    )
                phase_map = {
                    phase.name: phase for phase in fluid_body.material.multi_species_phases
                }
                if bc.multi_species_phases is not None:
                    for phase_cfg in bc.multi_species_phases:
                        if phase_cfg.phase_name not in phase_map:
                            raise ValueError(
                                "fluid_boundary_conditions multi_species_phases phase_name must reference "
                                "an existing material multi_species_phases name"
                            )
                        if len(phase_cfg.mass_fractions) != len(phase_map[phase_cfg.phase_name].species):
                            raise ValueError(
                                "multi_species_phases mass_fractions length must match number of species "
                                "for the referenced material phase"
                            )
                if bc.volume_fractions is not None:
                    expected_phase_count = (
                        len(fluid_body.material.pure_phases)
                        + len(fluid_body.material.multi_species_phases)
                    )
                    if expected_phase_count != len(bc.volume_fractions):
                        raise ValueError(
                            "volume_fractions length must match number of material pure_phases plus "
                            "multi_species_phases"
                        )

        # Observer references
        observed_names = (
            fluid_names
            | {body.name for body in self.continuum_bodies}
            | {body.name for body in self.solid_bodies}
        )
        for observer in self.observers:
            if observer.observed_body not in observed_names:
                raise ValueError("observer observed_body must reference an existing fluid/continuum/solid body")

        # Body-constraint references
        real_body_names = {body.name for body in self.continuum_bodies} | {body.name for body in self.solid_bodies}
        solid_body_by_name = {body.name: body for body in self.solid_bodies}
        recording_body_names = fluid_names | real_body_names
        quantity_recordings = [*self.energy_recording, *self.reduced_quantity_recording]
        recording_names = [recording.name for recording in quantity_recordings]
        if len(recording_names) != len(set(recording_names)):
            raise ValueError("energy_recording and reduced_quantity_recording names must be unique")
        for recording in quantity_recordings:
            if recording.body not in recording_body_names:
                raise ValueError(
                    f"recording body '{recording.body}' must reference an existing simulation body"
                )
            if (
                isinstance(recording, ReducedQuantityRecordingConfig)
                and recording.oriented_box is not None
                and recording.oriented_box not in oriented_box_names
            ):
                raise ValueError(
                    f"reduced quantity recording oriented_box '{recording.oriented_box}' "
                    "must reference an existing oriented box"
                )

        shape_names = {shape.name for shape in self.geometries.shapes}
        for body in (*self.continuum_bodies, *self.solid_bodies):
            for constraint in body.constraints:
                if constraint.region is not None and constraint.region not in oriented_box_names:
                    raise ValueError(
                        f"body '{body.name}' constraint region must reference an existing oriented box name"
                    )
                if constraint.shape is not None and constraint.shape not in shape_names:
                    raise ValueError(
                        f"body '{body.name}' constraint shape must reference an existing shape name"
                    )
                if constraint.type == BodyConstraintType.SIMBODY and body.name not in solid_body_by_name:
                    raise ValueError("simbody constraints are only supported on solid bodies")
                if (
                    body.name in solid_body_by_name
                    and solid_body_by_name[body.name].material.type == MaterialType.RIGID_BODY
                    and not solid_body_by_name[body.name].is_moving
                ):
                    raise ValueError(
                        f"constrained rigid solid body '{body.name}' requires is_moving=true"
                    )

        for constraint in self.extra_constraints:
            if constraint.body_name not in real_body_names:
                raise ValueError(
                    "extra_constraints body_name must reference an existing continuum/solid body"
                )
            if (
                constraint.body_name in solid_body_by_name
                and not solid_body_by_name[constraint.body_name].is_moving
            ):
                raise ValueError(
                    f"kinematic_controlled solid body '{constraint.body_name}' requires is_moving=true"
                )

        # Initial-condition references
        initial_condition_body_names = fluid_names | real_body_names
        for initial_condition in self.initial_conditions:
            if initial_condition.body_name not in initial_condition_body_names:
                raise ValueError("initial_conditions body_name must reference an existing body")
            for assignment in initial_condition.assignments:
                if assignment.region is not None and assignment.region not in oriented_box_names:
                    raise ValueError(
                        "initial_conditions assignment region must reference an existing oriented box name"
                    )

        # Dimensional consistency if system_domain is present
        if self.geometries.system_domain is not None:
            dim = len(self.geometries.system_domain.lower_bound)
            if self.gravity is not None and len(self.gravity) != dim:
                raise ValueError("gravity dimensionality must match geometries.system_domain")
            for recording in quantity_recordings:
                if recording.gravity is not None and len(recording.gravity) != dim:
                    raise ValueError("recording gravity dimensionality must match geometries.system_domain")
                if (
                    isinstance(recording, ReducedQuantityRecordingConfig)
                    and recording.axis is not None
                    and recording.axis >= dim
                ):
                    raise ValueError(
                        "reduced quantity recording axis must be within geometries.system_domain dimensionality"
                    )
            for observer in self.observers:
                for p in observer.positions:
                    if len(p) != dim:
                        raise ValueError("observer positions dimensionality must match geometries.system_domain")

        dim = self._infer_spatial_dim()
        if dim == 3:
            if any(shape.type == BodyShapeType.MULTIPOLYGON for shape in self.geometries.shapes):
                raise ValueError(
                    "multipolygon shapes are 2D-only; use bounding_box, box, "
                    "complex_shape, or triangle_mesh for 3D configurations"
                )
        elif dim == 2:
            if any(shape.type == BodyShapeType.TRIANGLE_MESH for shape in self.geometries.shapes):
                raise ValueError("triangle_mesh shapes are 3D-only; use 2D shapes for 2D configurations")
            if any(shape.type == BodyShapeType.CYLINDER for shape in self.geometries.shapes):
                raise ValueError("cylinder shapes are 3D-only; use 2D shapes for 2D configurations")
            if any(primitive.type == "cylinder" for primitive in self.geometries.primitives):
                raise ValueError("cylinder primitives are 3D-only; use 2D primitives for 2D configurations")

        all_plastic_continuum = bool(self.continuum_bodies) and all(
            body.material.type == MaterialType.PLASTIC_CONTINUUM
            for body in self.continuum_bodies
        )
        continuum_solver = self.solver_parameters.continuum_dynamics
        if all_plastic_continuum and continuum_solver is not None:
            continuum_solver.linear_correction_matrix_coeff = None
            continuum_solver.contact_numerical_damping = None
            continuum_solver.shear_stress_damping = None
            continuum_solver.hourglass_factor = None

        return self