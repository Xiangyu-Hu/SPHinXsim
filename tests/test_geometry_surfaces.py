"""Native surface export and its real runtime/preview consumers; no GPU required."""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

CASE = Path(__file__).parents[1] / "examples/surface_visualization/hollow-box.json"


def configuration(dimension=3):
    config = json.loads(CASE.read_text())
    if dimension == 2:
        for shape in config["geometries"]["shapes"]:
            for key in ("lower_bound", "upper_bound"):
                if key in shape:
                    shape[key] = shape[key][:2]
        config["geometries"]["oriented_boxes"] = []
        config["gravity"] = [0., -9.81]
    return config


def build(config, root, dimension):
    pytest.importorskip("vtkmodules")
    root.mkdir(parents=True, exist_ok=True)
    path = root / "config.json"
    path.write_text(json.dumps(config))
    # Native dimensions register the same class names: use separate processes,
    # just like the CLI and runtime jobs, rather than importing both in pytest.
    result = subprocess.run([sys.executable, "-c", """
import json, sys
from pathlib import Path
from sphinxsim.bindings.loader import load_sphinxsys_core_nd
try:
    native = load_sphinxsys_core_nd(int(sys.argv[1]))
except ImportError as exc:
    print(exc, file=sys.stderr)
    sys.exit(77)
root = Path(sys.argv[2])
builder = native.GeometryBuilder(str(root / "config.json"))
builder.resetInOutputRoot(str(root))
builder.buildGeometries()
(root / "bounds.json").write_text(json.dumps(builder.getShapeBounds()))
""", str(dimension), str(root)], capture_output=True, text=True, timeout=60)
    if result.returncode == 77 and os.environ.get("SPHINXSIM_REQUIRE_NATIVE_TESTS") != "1":
        pytest.skip("Native binding unavailable; native CI requires this test")
    assert result.returncode == 0, result.stdout + result.stderr
    output = root / "output"
    return output, json.loads((output / "geometry-surfaces.json").read_text()), json.loads((root / "bounds.json").read_text())



def mesh(path):
    from sphinxsim.runtime.export_vtp import read_polydata
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkFiltersCore import vtkTriangleFilter
    triangles = vtkTriangleFilter()
    triangles.SetInputData(read_polydata(path))
    triangles.Update()
    data = triangles.GetOutput()
    points = vtk_to_numpy(data.GetPoints().GetData())
    faces = vtk_to_numpy(data.GetPolys().GetData()).reshape(-1, 4)[:, 1:]
    return points, faces


def test_twisting_column_geometry_builds_with_scaling_hints(tmp_path):
    case = Path(__file__).parent / "test_simulation/test_3d_simulation/cases/twisting_column/config.json"
    config = json.loads(case.read_text())
    output, _, bounds = build(config, tmp_path / "column", 3)
    assert (output / "ShapeColumn.vtp").is_file()
    assert "Column" in bounds


@pytest.mark.parametrize("stale_hint", [False, True], ids=["valid-hint", "stale-hint"])
def test_twisting_column_preview_builds_geometry(tmp_path, stale_hint):
    pytest.importorskip("vtkmodules")
    case = Path(__file__).parent / "test_simulation/test_3d_simulation/cases/twisting_column/config.json"
    result = subprocess.run([sys.executable, "-c", """
import sys
from pathlib import Path
from sphinxsim.bindings.loader import load_sphinxsys_core_nd
try:
    load_sphinxsys_core_nd(3)
except ImportError as exc:
    print(exc, file=sys.stderr)
    sys.exit(77)
from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.visualization.preview import ConfigVisualizer
case, root = map(Path, sys.argv[1:3])
config = SimulationConfig.model_validate_json(case.read_text())
if sys.argv[3] == "stale":
    config.characteristic_dimensions[0].hint = "geometries.shapes[name=Column].half_size"
viz = ConfigVisualizer(config, root, config_path=root / "config.json", output_root=root)
if sys.argv[3] == "stale":
    try:
        viz._try_build_geometries(3)
    except RuntimeError as exc:
        assert "Missing key: half_size" in str(exc), str(exc)
        assert "binding may be out of date" not in str(exc)
    else:
        raise AssertionError("stale scaling hint was accepted")
else:
    output = viz._try_build_geometries(3)
    assert output is not None and (output / "ShapeColumn.vtp").is_file()
""", str(case.resolve()), str(tmp_path), "stale" if stale_hint else "valid"],
        capture_output=True, text=True, timeout=60)
    if result.returncode == 77 and os.environ.get("SPHINXSIM_REQUIRE_NATIVE_TESTS") != "1":
        pytest.skip("Native binding unavailable; native CI requires this test")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("dimension", [2, 3])
def test_native_hollow_surface_preserves_holes_orientation_and_runtime_export(tmp_path, dimension):
    from sphinxsim.runtime.export_vtp import Exporter
    config = configuration(dimension)
    output, representations, bounds = build(config, tmp_path / "native", dimension)
    assert representations["Wall"]["representation"] == "actual"
    points, faces = mesh(output / "ShapeWall.vtp")
    triangles = points[faces]
    if dimension == 2:
        area = np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1).sum() / 2
        assert area == pytest.approx(7)
        assert not (np.abs(triangles.mean(axis=1)[:, :2]) < 1.5).all(axis=1).any()
    else:
        signed = np.einsum("ij,ij->i", triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2])) / 6
        assert signed.sum() == pytest.approx(37)
        inner = (np.abs(triangles) <= 1.5).all(axis=(1, 2))
        assert signed[inner].sum() == pytest.approx(-27)
        assert signed[~inner].sum() == pytest.approx(64)
    exporter = Exporter(output, tmp_path / "published", config, dimension)
    exporter.export_geometry(bounds)
    wall = next(g for g in exporter.geometry if g["id"] == "Wall")
    assert wall["representation"] == "actual"
    assert wall["indices"]["bytes"] == faces.size * 4


@pytest.mark.parametrize("dimension", [2, 3])
def test_ordered_disjoint_and_contained_operations_remove_redundant_surfaces(tmp_path, dimension):
    config = configuration(dimension)
    shapes = config["geometries"]["shapes"]
    shapes += [
        {"name": "Far", "type": "bounding_box", "lower_bound": [5.] * dimension, "upper_bound": [6.] * dimension},
        {"name": "Union", "type": "complex_shape", "sub_shapes": ["Outer", "Inner", "Far"], "operations": ["union"] * 3},
        {"name": "NoOp", "type": "complex_shape", "sub_shapes": ["Outer", "Far"], "operations": ["union", "subtraction"]},
        {"name": "Empty", "type": "complex_shape", "sub_shapes": ["Inner", "Outer"], "operations": ["union", "subtraction"]},
    ]
    output, representations, _ = build(config, tmp_path, dimension)
    for name, expected in [("Union", 17 if dimension == 2 else 65), ("NoOp", 16 if dimension == 2 else 64)]:
        points, faces = mesh(output / f"Shape{name}.vtp")
        t = points[faces]
        measure = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() / 2 if dimension == 2 else np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6
        assert measure == pytest.approx(expected)
    assert representations["Empty"] == {"representation": "actual", "empty": True}
    assert not (output / "ShapeEmpty.vtp").exists()
    points, _ = mesh(output / "ShapeNoOp.vtp")
    assert np.max(points) == pytest.approx(2)  # Discarded operands cannot enlarge the exported mesh.


@pytest.mark.parametrize("dimension", [2, 3])
@pytest.mark.parametrize("upper", [2., 3.], ids=["touching", "intersecting"])
def test_partial_intersection_diagnoses_failure_and_does_not_reuse_previous_surface(tmp_path, dimension, upper):
    config = configuration(dimension)
    build(config, tmp_path, dimension)
    config["geometries"]["shapes"][1]["upper_bound"] = [upper] * dimension
    output, representations, _ = build(config, tmp_path, dimension)
    assert representations["Wall"]["representation"] == "unsupported"
    assert "Intersecting" in representations["Wall"]["message"]
    assert not (output / "ShapeWall.vtp").exists()
    from sphinxsim.visualization.preview import ConfigVisualizer
    from sphinxsim.config.schemas import SimulationConfig
    visualizer = ConfigVisualizer(SimulationConfig(**config), tmp_path)
    visualizer._surface_representations = representations
    visualizer._shape_bounds_cache = {"Wall": ([-2.] * dimension, [2.] * dimension)}
    assert visualizer._load_shape_mesh(visualizer.config.geometries.shapes[2], output, visualizer.config) is None


@pytest.mark.parametrize("dimension", [2, 3])
def test_nested_composite_keeps_refilled_island_and_removes_contained_material(tmp_path, dimension):
    config = configuration(dimension)
    config["geometries"]["shapes"] += [
        {"name": "Island", "type": "bounding_box", "lower_bound": [-1.] * dimension, "upper_bound": [1.] * dimension},
        {"name": "Refilled", "type": "complex_shape", "sub_shapes": ["Wall", "Island"], "operations": ["union", "union"]},
        {"name": "Cutter", "type": "bounding_box", "lower_bound": [-1.25] * dimension, "upper_bound": [1.25] * dimension},
        {"name": "HollowAgain", "type": "complex_shape", "sub_shapes": ["Refilled", "Cutter"], "operations": ["union", "subtraction"]},
    ]
    output, representations, _ = build(config, tmp_path, dimension)
    for name, expected in [("Refilled", 11 if dimension == 2 else 45), ("HollowAgain", 7 if dimension == 2 else 37)]:
        assert representations[name]["representation"] == "actual"
        points, faces = mesh(output / f"Shape{name}.vtp")
        t = points[faces]
        measure = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() / 2 if dimension == 2 else np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6
        assert measure == pytest.approx(expected)


@pytest.mark.parametrize("thickness", [1, 1., -.25, 0, "boundary"])
def test_offset_reference_propagates_without_certifying_wall_geometry(tmp_path, thickness):
    from sphinxsim.config.schemas import SimulationConfig
    from sphinxsim.runtime.export_vtp import Exporter
    config = configuration()
    config["geometries"]["shapes"] += [
        {"name": "Offset", "type": "extrude_shape", "original": "Outer", "thickness": thickness},
        {"name": "ReferenceWall", "type": "complex_shape", "sub_shapes": ["Offset", "Outer"], "operations": ["union", "subtraction"]},
    ]
    config["solid_bodies"][0]["name"] = "ReferenceWall"
    SimulationConfig(**config)
    output, representations, bounds = build(config, tmp_path / "native", 3)
    expected = .4 if thickness == "boundary" else thickness
    assert representations["Offset"]["thickness"] == pytest.approx(expected)
    assert bounds["Offset"][1][0] == pytest.approx(2 + expected)
    assert representations["ReferenceWall"]["representation"] == "reference"
    original_points, _ = mesh(output / "ShapeOuter.vtp")
    reference_points, _ = mesh(output / "ShapeOffset.vtp")
    np.testing.assert_allclose(reference_points, original_points)
    exporter = Exporter(output, tmp_path / "published", config, 3)
    exporter.export_geometry(bounds)
    exporter.quality._solids()
    assert not exporter.quality.locators
    assert any("reference" in reason for reason in exporter.quality.unavailable)


@pytest.mark.parametrize("thickness", [True, "0.2", "other", float("inf"), float("nan")])
def test_invalid_thickness_is_rejected_at_configuration_admission(thickness):
    from sphinxsim.config.schemas import ShapeConfig
    with pytest.raises(ValueError, match="thickness"):
        ShapeConfig(name="Offset", type="extrude_shape", original="Outer", thickness=thickness)


def test_compiled_offset_units_keep_reference_semantics_and_reject_time_units(tmp_path):
    from sphinxsim.runtime.physics import compile_config
    config = configuration()
    config["geometries"]["shapes"].append({"name": "Offset", "type": "extrude_shape",
        "original": "Outer", "thickness": {"value": 10, "unit": "cm"}})
    spec = {"version": 1, "configuration": config}
    compiled, _ = compile_config(spec)
    assert compiled["geometries"]["shapes"][-1]["thickness"] == pytest.approx(.1)
    _, representations, bounds = build(compiled, tmp_path, 3)
    assert representations["Offset"]["representation"] == "reference"
    assert representations["Offset"]["thickness"] == pytest.approx(.1)
    assert bounds["Offset"][1][0] == pytest.approx(2.1)
    config["geometries"]["shapes"][-1]["thickness"]["unit"] = "s"
    with pytest.raises(ValueError, match="incompatible unit"):
        compile_config(spec)


@pytest.mark.parametrize("dimension", [2, 3])
def test_transformed_components_and_characteristic_scaling_keep_physical_coordinates(tmp_path, dimension):
    config = configuration(dimension)
    config["characteristic_dimensions"] = [{"name": "Length", "value": 2., "hint": "geometries.shapes[name=Outer].upper_bound"}, {"name": "Time", "value": 1., "hint": "externally_defined"}]
    shape = {"name": "Turned", "type": "box", "half_size": [1.] * dimension,
             "transform": {"translation": [8.] * dimension, "rotation_angle": .4}}
    if dimension == 3:
        shape["transform"]["rotation_axis"] = [0., 0., 1.]
    config["geometries"]["shapes"] += [shape,
        {"name": "Combined", "type": "complex_shape", "sub_shapes": ["Wall", "Turned"], "operations": ["union", "union"]}]
    output, representations, bounds = build(config, tmp_path, dimension)
    assert representations["Combined"]["representation"] == "actual"
    points, _ = mesh(output / "ShapeTurned.vtp")
    np.testing.assert_allclose(points.mean(axis=0)[:dimension], [8.] * dimension, atol=1e-5)
    assert points[:, 0].max() == pytest.approx(8 + np.cos(.4) + np.sin(.4), rel=1e-5)
    assert bounds["Turned"][1][0] == pytest.approx(points[:, 0].max(), rel=1e-5)
    points, _ = mesh(output / "ShapeCombined.vtp")
    assert points[:, 0].max() == pytest.approx(8 + np.cos(.4) + np.sin(.4), rel=1e-5)


def test_cylinder_cavity_reuses_native_tessellation_and_transform(tmp_path):
    config = configuration()
    config["geometries"]["shapes"][1] = {
        "name": "Inner", "type": "cylinder", "radius": 1., "half_height": 1.1,
        "transform": {"translation": [.2, .1, .3], "rotation_angle": .4, "rotation_axis": [0., 0., 1.]},
    }
    output, representations, _ = build(config, tmp_path, 3)
    assert representations["Wall"]["representation"] == "actual"
    volumes = {}
    for name in ("Inner", "Wall"):
        points, faces = mesh(output / f"Shape{name}.vtp")
        t = points[faces]
        volumes[name] = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6
        if name == "Inner":
            np.testing.assert_allclose(points.mean(axis=0), [.2, .1, .3], atol=1e-6)
    assert volumes["Inner"] > 6
    assert volumes["Wall"] == pytest.approx(64 - volumes["Inner"], abs=1e-5)


def test_closed_stl_composite_and_open_stl_diagnostic(tmp_path):
    vtk = pytest.importorskip("vtkmodules")
    from vtkmodules.vtkFiltersSources import vtkCubeSource
    from vtkmodules.vtkFiltersCore import vtkTriangleFilter
    from vtkmodules.vtkIOGeometry import vtkSTLWriter
    cube = vtkCubeSource()
    cube.SetBounds(-1., 1., -1., 1., -1., 1.)
    triangles = vtkTriangleFilter()
    triangles.SetInputConnection(cube.GetOutputPort())
    triangles.Update()
    stl = tmp_path / "inner.stl"
    writer = vtkSTLWriter()
    writer.SetInputConnection(triangles.GetOutputPort())
    writer.SetFileName(str(stl))
    assert writer.Write() == 1
    config = configuration()
    config["geometries"]["shapes"][1] = {"name": "Inner", "type": "triangle_mesh", "file_name": "../inner.stl"}
    output, representations, _ = build(config, tmp_path / "closed", 3)
    assert representations["Wall"]["representation"] == "actual"
    points, faces = mesh(output / "ShapeWall.vtp")
    t = points[faces]
    assert np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6 == pytest.approx(56)
    data = triangles.GetOutput()
    data.BuildCells()
    data.DeleteCell(0)
    data.RemoveDeletedCells()
    writer.SetInputData(data)
    assert writer.Write() == 1
    output, representations, _ = build(config, tmp_path / "open", 3)
    assert representations["Wall"]["representation"] == "unsupported"
    assert not (output / "ShapeWall.vtp").exists()
