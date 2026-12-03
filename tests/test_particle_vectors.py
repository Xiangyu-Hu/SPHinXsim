"""Unit tests for particle vector arrow glyph scaling and controller state."""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from sphinxsim.visualization.particle_visibility import (
    ParticleVisibility,
    _compute_vector_glyph_data,
    _particle_spacing,
)


def _install_fake_vtk(monkeypatch: pytest.MonkeyPatch) -> dict[str, list]:
    """Install lightweight vtkmodules stubs so _apply_vector_arrows runs headless."""
    created: dict[str, list] = {
        "mappers": [],
        "actors": [],
        "bars": [],
        "cmaps": [],
        "glyphs": [],
    }

    class _FakeVTKArray:
        def __init__(self, data: np.ndarray) -> None:
            self.data = np.asarray(data)
            self.name = ""

        def SetName(self, name: str) -> None:
            self.name = name

    class _FakePointData:
        def __init__(self) -> None:
            self.vectors = None
            self.scalars = None

        def SetVectors(self, arr: _FakeVTKArray) -> None:
            self.vectors = arr

        def SetScalars(self, arr: _FakeVTKArray) -> None:
            self.scalars = arr

    class _FakePoints:
        def __init__(self) -> None:
            self.data = None

        def SetData(self, arr: _FakeVTKArray) -> None:
            self.data = arr

    class _FakePolyData:
        def __init__(self) -> None:
            self.points = None
            self.point_data = _FakePointData()
            self.copied_from = None

        def SetPoints(self, pts: _FakePoints) -> None:
            self.points = pts

        def GetPointData(self) -> _FakePointData:
            return self.point_data

        def ShallowCopy(self, other: object) -> None:
            self.copied_from = other

    class _FakeArrowSource:
        def SetTipResolution(self, _val: int) -> None:
            pass

        def SetShaftResolution(self, _val: int) -> None:
            pass

        def SetTipLength(self, _val: float) -> None:
            pass

        def SetTipRadius(self, _val: float) -> None:
            pass

        def SetShaftRadius(self, _val: float) -> None:
            pass

        def GetOutputPort(self) -> str:
            return "arrow-port"

    class _FakeGlyph3D:
        def __init__(self) -> None:
            self.input_data = None
            self.output = _FakePolyData()
            created["glyphs"].append(self)

        def SetSourceConnection(self, _port: object) -> None:
            pass

        def SetInputData(self, data: _FakePolyData) -> None:
            self.input_data = data

        def SetVectorModeToUseVector(self) -> None:
            pass

        def SetScaleModeToScaleByVector(self) -> None:
            pass

        def SetScaleFactor(self, _factor: float) -> None:
            pass

        def OrientOn(self) -> None:
            pass

        def ClampingOff(self) -> None:
            pass

        def SetColorModeToColorByScalar(self) -> None:
            pass

        def Update(self) -> None:
            self.output.points = self.input_data.points
            self.output.point_data = self.input_data.point_data

        def GetOutput(self) -> _FakePolyData:
            return self.output

    class _FakeColorTransferFunction:
        def __init__(self) -> None:
            self.points: list[tuple[float, float, float, float]] = []
            created["cmaps"].append(self)

        def SetColorSpaceToRGB(self) -> None:
            pass

        def AddRGBPoint(self, pos: float, r: float, g: float, b: float) -> None:
            self.points.append((pos, r, g, b))

        def DeepCopy(self, other: "_FakeColorTransferFunction") -> None:
            self.points = list(other.points)

        def SetNanColor(self, _r: float, _g: float, _b: float) -> None:
            pass

    class _FakeMapper:
        def __init__(self) -> None:
            self.input_data = None
            self.scalar_visibility = False
            self.scalar_range = (0.0, 1.0)
            self.lookup_table = None
            self.color_array = None
            created["mappers"].append(self)

        def SetInputData(self, data: object) -> None:
            self.input_data = data

        def Modified(self) -> None:
            pass

        def SetScalarModeToUsePointFieldData(self) -> None:
            pass

        def SelectColorArray(self, name: str) -> None:
            self.color_array = name

        def SetColorModeToMapScalars(self) -> None:
            pass

        def SetLookupTable(self, lut: object) -> None:
            self.lookup_table = lut

        def SetScalarRange(self, low: float, high: float) -> None:
            self.scalar_range = (low, high)

        def GetScalarRange(self) -> tuple[float, float]:
            return self.scalar_range

        def ScalarVisibilityOn(self) -> None:
            self.scalar_visibility = True

        def ScalarVisibilityOff(self) -> None:
            self.scalar_visibility = False

    class _FakeProperty:
        def __init__(self) -> None:
            self.color = (1.0, 1.0, 1.0)
            self.opacity = 1.0

        def SetColor(self, r: float, g: float, b: float) -> None:
            self.color = (r, g, b)

        def SetOpacity(self, opacity: float) -> None:
            self.opacity = opacity

    class _FakeActor:
        def __init__(self) -> None:
            self.mapper = None
            self.visibility = True
            self.prop = _FakeProperty()
            created["actors"].append(self)

        def SetMapper(self, mapper: _FakeMapper) -> None:
            self.mapper = mapper

        def GetMapper(self) -> _FakeMapper:
            return self.mapper

        def SetVisibility(self, visible: bool) -> None:
            self.visibility = bool(visible)

        def GetVisibility(self) -> bool:
            return self.visibility

        def GetProperty(self) -> _FakeProperty:
            return self.prop

    class _FakeTextProp:
        def SetFontSize(self, _size: int) -> None:
            pass

        def SetItalic(self, _flag: bool) -> None:
            pass

        def SetOpacity(self, _val: float) -> None:
            pass

        def GetFontSize(self) -> int:
            return 12

    class _FakeScalarBar:
        def __init__(self) -> None:
            self.title = ""
            self.lookup_table = None
            self.visible = True
            self.title_prop = _FakeTextProp()
            self.label_prop = _FakeTextProp()
            created["bars"].append(self)

        def SetLookupTable(self, lut: object) -> None:
            self.lookup_table = lut

        def GetLookupTable(self) -> object:
            return self.lookup_table

        def SetTitle(self, title: str) -> None:
            self.title = title

        def GetTitle(self) -> str:
            return self.title

        def SetNumberOfLabels(self, _n: int) -> None:
            pass

        def SetVisibility(self, visible: bool) -> None:
            self.visible = bool(visible)

        def GetVisibility(self) -> bool:
            return self.visible

        def UnconstrainedFontSizeOn(self) -> None:
            pass

        def GetTitleTextProperty(self) -> _FakeTextProp:
            return self.title_prop

        def GetLabelTextProperty(self) -> _FakeTextProp:
            return self.label_prop

        def SetOrientationToHorizontal(self) -> None:
            pass

        def SetOrientationToVertical(self) -> None:
            pass

        def SetBarRatio(self, _ratio: float) -> None:
            pass

        def SetTextPositionToSucceedScalarBar(self) -> None:
            pass

        def SetTextPositionToPrecedeScalarBar(self) -> None:
            pass

        def SetPosition(self, _x: float, _y: float) -> None:
            pass

        def SetWidth(self, _w: float) -> None:
            pass

        def SetHeight(self, _h: float) -> None:
            pass

    class _FakeRenderer:
        pass

    class _FakeTextActor:
        pass

    vtkmodules = ModuleType("vtkmodules")
    util = ModuleType("vtkmodules.util")
    numpy_support = ModuleType("vtkmodules.util.numpy_support")
    numpy_support.numpy_to_vtk = lambda arr, deep=True: _FakeVTKArray(arr)
    common_core = ModuleType("vtkmodules.vtkCommonCore")
    common_core.vtkPoints = _FakePoints
    common_dm = ModuleType("vtkmodules.vtkCommonDataModel")
    common_dm.vtkPolyData = _FakePolyData
    filters_core = ModuleType("vtkmodules.vtkFiltersCore")
    filters_core.vtkGlyph3D = _FakeGlyph3D
    filters_sources = ModuleType("vtkmodules.vtkFiltersSources")
    filters_sources.vtkArrowSource = _FakeArrowSource
    rendering_ann = ModuleType("vtkmodules.vtkRenderingAnnotation")
    rendering_ann.vtkScalarBarActor = _FakeScalarBar
    rendering_core = ModuleType("vtkmodules.vtkRenderingCore")
    rendering_core.vtkActor = _FakeActor
    rendering_core.vtkColorTransferFunction = _FakeColorTransferFunction
    rendering_core.vtkPolyDataMapper = _FakeMapper
    rendering_core.vtkRenderer = _FakeRenderer
    rendering_core.vtkTextActor = _FakeTextActor

    for name, mod in (
        ("vtkmodules", vtkmodules),
        ("vtkmodules.util", util),
        ("vtkmodules.util.numpy_support", numpy_support),
        ("vtkmodules.vtkCommonCore", common_core),
        ("vtkmodules.vtkCommonDataModel", common_dm),
        ("vtkmodules.vtkFiltersCore", filters_core),
        ("vtkmodules.vtkFiltersSources", filters_sources),
        ("vtkmodules.vtkRenderingAnnotation", rendering_ann),
        ("vtkmodules.vtkRenderingCore", rendering_core),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    return created


def test_particle_spacing_uses_config_or_estimates_from_bounds():
    mesh = SimpleNamespace(bounds=(0.0, 2.0, 0.0, 1.0, 0.0, 0.0), n_points=8)
    cfg = SimpleNamespace(
        geometries=SimpleNamespace(global_resolution=SimpleNamespace(particle_spacing=0.125))
    )
    assert _particle_spacing(mesh, cfg) == pytest.approx(0.125)

    cfg_auto = SimpleNamespace(
        geometries=SimpleNamespace(global_resolution=SimpleNamespace(particle_spacing=None))
    )
    # Area 2.0 * 1.0 over 8 points -> spacing sqrt(0.25) = 0.5
    assert _particle_spacing(mesh, cfg_auto) == pytest.approx(0.5)

    empty_mesh = SimpleNamespace(bounds=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0), n_points=0)
    with pytest.raises(ValueError, match="Cannot estimate particle spacing"):
        _particle_spacing(empty_mesh, None)


def test_compute_vector_glyph_data_scales_and_bounds_by_resolution():
    points = np.array(
        [
            [0.0, 0.0],
            [0.1, 0.0],
            [0.2, 0.0],
            [0.3, 0.0],
            [0.4, 0.0],
        ]
    )
    vectors = np.array(
        [
            [0.0, 0.0],      # zero -> dropped
            [2.0, 0.0],      # 0.5 * ref -> 0.5 * 3 * 0.1 = 0.15
            [0.0, 4.0],      # 1.0 * ref -> 1.0 * 3 * 0.1 = 0.30
            [6.0, 8.0],      # mag=10 > ref=4 -> clamped at 0.30
            [np.nan, 1.0],   # non-finite -> dropped
        ]
    )
    pts, scaled, mags, vmax = _compute_vector_glyph_data(
        points,
        vectors,
        spacing=0.1,
        scale_factor=3.0,
        reference_max=4.0,
    )
    assert vmax == pytest.approx(4.0)
    assert pts.shape == (3, 3)
    assert np.all(pts[:, 2] == 0.0)
    assert mags == pytest.approx([2.0, 4.0, 10.0])
    lengths = np.linalg.norm(scaled, axis=1)
    assert lengths == pytest.approx([0.15, 0.30, 0.30])
    assert scaled[1] == pytest.approx([0.0, 0.30, 0.0])
    assert scaled[2] == pytest.approx([0.18, 0.24, 0.0])


def test_compute_vector_glyph_data_fallback_max_and_stride():
    points = np.array([[float(i), 0.0, 0.0] for i in range(6)])
    vectors = np.array([[float(i + 1), 0.0, 0.0] for i in range(6)])
    pts, scaled, mags, vmax = _compute_vector_glyph_data(
        points,
        vectors,
        spacing=0.2,
        scale_factor=2.5,
        reference_max=None,
        stride=2,
    )
    assert len(pts) == 3
    assert pts[:, 0] == pytest.approx([0.0, 2.0, 4.0])
    assert mags == pytest.approx([1.0, 3.0, 5.0])
    assert vmax == pytest.approx(5.0)
    assert np.linalg.norm(scaled, axis=1) == pytest.approx([0.1, 0.3, 0.5])

    empty_pts, empty_vecs, empty_mags, default_vmax = _compute_vector_glyph_data(
        points[:2],
        np.zeros((2, 3)),
        spacing=0.2,
    )
    assert len(empty_pts) == 0
    assert len(empty_vecs) == 0
    assert len(empty_mags) == 0
    assert default_vmax == pytest.approx(1.0)


def test_particle_visibility_vector_arrows_state_and_coloring(monkeypatch: pytest.MonkeyPatch):
    created = _install_fake_vtk(monkeypatch)
    plotter = MagicMock()
    controller = ParticleVisibility(plotter)
    cfg = SimpleNamespace(
        geometries=SimpleNamespace(global_resolution=SimpleNamespace(particle_spacing=0.1))
    )
    controller.set_scene("run", cfg)

    mesh = SimpleNamespace(
        points=np.array([[0.0, 0.0, 0.0], [0.2, 0.0, 0.0]]),
        point_data={
            "Pressure": np.array([-1.0, 1.0]),
            "Velocity": np.array([[1.0, 0.0, 0.0], [0.0, 4.0, 0.0]]),
            "_sphinxsim_colour_Pressure": np.array([-1.0, 1.0]),
        },
        field_data={"ScalingReference_Velocity": np.array([2.0])},
        bounds=(0.0, 0.2, 0.0, 0.0, 0.0, 0.0),
        n_points=2,
    )
    particle_actor = MagicMock()
    controller.actors["WaterBody"] = particle_actor
    controller.bodies.add("WaterBody")
    controller.meshes["WaterBody"] = mesh
    controller._particle_meshes["WaterBody"] = mesh

    assert controller.vector_fields_for("WaterBody") == ["Velocity"]

    with pytest.raises(ValueError, match="Vector field 'Pressure' is unavailable"):
        controller.set_vector_field("WaterBody", "Pressure")
    with pytest.raises(ValueError, match="Vector scale factor"):
        controller.set_vector_options("WaterBody", max_scale_factor=0.0)
    with pytest.raises(ValueError, match="Vector stride"):
        controller.set_vector_options("WaterBody", stride=0)
    with pytest.raises(ValueError, match="Unknown vector color mode"):
        controller.set_vector_options("WaterBody", colour_mode="rainbow")

    # Enable vector arrows with default magnitude coloring
    controller.set_vector_field("WaterBody", "Velocity")
    vec_actor = controller.vector_actors["WaterBody"]
    assert vec_actor.GetVisibility() is True
    assert vec_actor.GetMapper().scalar_visibility is True
    assert vec_actor.GetMapper().color_array == "_sphinxsim_vector_magnitude"
    assert vec_actor.GetMapper().scalar_range == pytest.approx((0.0, 2.0))
    assert "WaterBody" in controller.vector_scalar_bars
    assert controller.vector_scalar_bars["WaterBody"].GetTitle() == "Velocity magnitude"

    # Verify arrow lengths scaled with ref=2.0 and clamped at 3.0 * 0.1 = 0.3
    scaled_arr = created["glyphs"][-1].input_data.point_data.vectors.data
    assert np.linalg.norm(scaled_arr, axis=1) == pytest.approx([0.15, 0.30])

    # Switch to solid white arrows -> hides/removes vector scalar bar, sets actor color
    controller.set_vector_options(
        "WaterBody",
        max_scale_factor=4.0,
        colour_mode="solid",
        solid_colour=(0.95, 0.85, 0.20),
    )
    assert vec_actor.GetMapper().scalar_visibility is False
    assert vec_actor.GetProperty().color == pytest.approx((0.95, 0.85, 0.20))
    assert "WaterBody" not in controller.vector_scalar_bars
    scaled_arr = created["glyphs"][-1].input_data.point_data.vectors.data
    assert np.linalg.norm(scaled_arr, axis=1) == pytest.approx([0.20, 0.40])

    # Switch back to magnitude coloring; when Color by matches Velocity and particles are visible,
    # vector arrows share the particle scalar bar instead of creating a duplicate.
    controller.set_vector_options("WaterBody", colour_mode="magnitude")
    assert "WaterBody" in controller.vector_scalar_bars
    vector_bar = controller.vector_scalar_bars["WaterBody"]
    controller.set_colour("WaterBody", "Velocity")
    assert "WaterBody" in controller.scalar_bars
    assert controller.scalar_bars["WaterBody"] is vector_bar
    assert "WaterBody" not in controller.vector_scalar_bars

    # Hiding particles keeps vector arrows and their shared variable legend visible.
    controller.set_visible("WaterBody", False)
    assert vec_actor.GetVisibility() is True
    assert controller.scalar_bars["WaterBody"].GetVisibility() is True
    assert "WaterBody" not in controller.vector_scalar_bars

    # New scene clears vector actors, bars, and settings.
    controller.set_scene("next-run", cfg)
    assert not controller.vector_fields
    assert not controller.vector_actors
    assert not controller.vector_scalar_bars
