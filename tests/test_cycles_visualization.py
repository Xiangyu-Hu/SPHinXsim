"""Offline CI tests for SPHinXsim Blender Cycles scene export, worker, overlay, CLI, GUI, and MCP."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

if sys.platform not in ("win32", "darwin") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtGui, QtWidgets

from sphinxsim.cli import main as cli_main
from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.operations import Operations
from sphinxsim.runtime.export_vtp import hash_file
from sphinxsim.visualization.blender_cycles_worker import build_and_render_scene
from sphinxsim.visualization.cycles_export import (
    CyclesSceneState,
    build_cycles_camera,
    export_cycles_scene_bundle,
    read_vtp_bundle_data,
    resolve_scalar_mapping,
)
from sphinxsim.visualization.cycles_overlay import composite_scientific_overlay
from sphinxsim.visualization.cycles_runner import (
    find_blender_executable,
    parse_resolution,
    render_preview_with_cycles,
    render_results_with_cycles,
)

requires_desktop = pytest.mark.skipif(
    os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1",
    reason="Real rendering requires a display; Linux CI runs this under Xvfb",
)


def _sample_2d_config_dict() -> dict[str, Any]:
    from sphinxsim.llm import get_llm

    return get_llm("mock").generate("2D water dam break").model_dump(mode="json", exclude_none=True)


def _write_ascii_particle_vtp(
    path: Path,
    *,
    time_value: float = 0.25,
    dim: int = 2,
    points_components: int = 3,
    vel_ref: float = 4.0,
    press_ref: float = 1500.0,
) -> None:
    if points_components == 2:
        pts_txt = "0.1 0.1  0.3 0.1  0.1 0.4  0.4 0.6"
    elif dim == 2:
        pts_txt = "0.1 0.1 0.0  0.3 0.1 0.0  0.1 0.4 0.0  0.4 0.6 0.0"
    else:
        pts_txt = "0.1 0.1 0.1  0.3 0.1 0.2  0.1 0.4 0.3  0.4 0.6 0.4"
    if dim == 2:
        vel_txt = "1.0 0.0  0.0 2.0  3.0 4.0  0.0 0.0"
    else:
        vel_txt = "1.0 0.0 0.0  0.0 2.0 0.0  0.0 3.0 4.0  0.0 0.0 0.0"
    press_txt = "-500.0 0.0 750.0 1200.0"
    xml = f"""<?xml version="1.0"?>
<VTKFile type="PolyData" version="1.0" byte_order="LittleEndian">
  <PolyData>
    <FieldData>
      <DataArray type="Float64" Name="TimeValue" NumberOfTuples="1" format="ascii">{time_value}</DataArray>
      <DataArray type="Float64" Name="ScalingReference_Velocity" NumberOfTuples="1" format="ascii">{vel_ref}</DataArray>
      <DataArray type="Float64" Name="ScalingReference_Pressure" NumberOfTuples="1" format="ascii">{press_ref}</DataArray>
    </FieldData>
    <Piece Name="WaterBody" NumberOfPoints="4" NumberOfVerts="0" NumberOfLines="0" NumberOfStrips="0" NumberOfPolys="0">
      <Points>
        <DataArray type="Float32" Name="Position" NumberOfComponents="{points_components}" format="ascii">{pts_txt}</DataArray>
      </Points>
      <PointData>
        <DataArray type="Float32" Name="Velocity" NumberOfComponents="{dim}" format="ascii">{vel_txt}</DataArray>
        <DataArray type="Float32" Name="Pressure" NumberOfComponents="1" format="ascii">{press_txt}</DataArray>
      </PointData>
    </Piece>
  </PolyData>
</VTKFile>
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xml, encoding="utf-8")


def _write_ascii_shape_vtp(path: Path) -> None:
    xml = """<?xml version="1.0"?>
<VTKFile type="PolyData" version="1.0" byte_order="LittleEndian">
  <PolyData>
    <Piece NumberOfPoints="5" NumberOfPolys="2">
      <Points>
        <DataArray type="Float32" Name="Points" NumberOfComponents="3" format="ascii">
          0 0 0  2 0 0  2 1 0  0 1 0  1 1.5 0
        </DataArray>
      </Points>
      <Polys>
        <DataArray type="Int32" Name="connectivity" format="ascii">0 1 2 3  3 2 4</DataArray>
        <DataArray type="Int32" Name="offsets" format="ascii">4 7</DataArray>
      </Polys>
    </Piece>
  </PolyData>
</VTKFile>
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xml, encoding="utf-8")


# ---------------------------------------------------------------------------
# Lightweight Fake bpy + mathutils Harness for Offline Worker Verification
# ---------------------------------------------------------------------------


class _FakeSocket:
    def __init__(self, name: str, default_value: Any = None) -> None:
        self.name = name
        self.default_value = default_value


class _FakeSocketMap:
    def __init__(self, names: tuple[str, ...]) -> None:
        self._items = [(_FakeSocket(n)) for n in names]
        self._by_name = {s.name: s for s in self._items}

    def __contains__(self, key: str) -> bool:
        return key in self._by_name

    def __getitem__(self, key: str | int) -> _FakeSocket:
        if isinstance(key, int):
            return self._items[key]
        if key not in self._by_name:
            sock = _FakeSocket(key)
            self._items.append(sock)
            self._by_name[key] = sock
        return self._by_name[key]

    def new(self, sock_type: str, name: str) -> _FakeSocket:
        sock = _FakeSocket(name)
        self._items.append(sock)
        self._by_name[name] = sock
        return sock


class _FakeRampElement:
    def __init__(self, position: float, color: tuple[float, float, float, float] = (0, 0, 0, 1)) -> None:
        self.position = position
        self.color = color


class _FakeRampElements(list):
    def new(self, position: float) -> _FakeRampElement:
        el = _FakeRampElement(position)
        self.append(el)
        return el


class _FakeNode:
    def __init__(self, node_type: str) -> None:
        self.bl_idname = node_type
        self.attribute_name = ""
        self.attribute_type = "GEOMETRY"
        self.clamp = False
        self.resolution_mode = "VOXEL_AMOUNT"
        self.inputs = _FakeSocketMap(
            (
                "Fac",
                "Surface",
                "Color",
                "Strength",
                "Base Color",
                "Roughness",
                "IOR",
                "Specular IOR Level",
                "Transmission Weight",
                "Coat Weight",
                "Value",
                "From Min",
                "From Max",
                "To Min",
                "To Max",
                "Geometry",
                "Mesh",
                "Points",
                "Volume",
                "Radius",
                "Voxel Size",
                "Density",
                "Threshold",
                "Adaptivity",
                "Shade Smooth",
                "Material",
            )
        )
        self.outputs = _FakeSocketMap(
            ("Fac", "Color", "Result", "Shader", "Background", "Is Camera Ray", "Geometry", "Points", "Volume", "Mesh")
        )
        self.color_ramp = SimpleNamespace(
            elements=_FakeRampElements([_FakeRampElement(0.0), _FakeRampElement(1.0)])
        )


class _FakeLinks(list):
    def new(self, src: _FakeSocket, dst: _FakeSocket) -> tuple[_FakeSocket, _FakeSocket]:
        pair = (src, dst)
        self.append(pair)
        return pair


class _FakeNodes(list):
    def new(self, node_type: str) -> _FakeNode:
        n = _FakeNode(node_type)
        self.append(n)
        return n


class _FakeNodeTree:
    def __init__(self, name: str = "Tree") -> None:
        self.name = name
        self.nodes = _FakeNodes()
        self.links = _FakeLinks()
        self.interface = SimpleNamespace(new_socket=lambda **_kw: None)


class _FakeCollection(list):
    def __init__(self, factory) -> None:
        super().__init__()
        self._factory = factory

    def new(self, *args, **kwargs):
        item = self._factory(*args, **kwargs)
        self.append(item)
        return item

    def remove(self, item, **_kwargs) -> None:
        if item in self:
            super().remove(item)


class _FakeAttrArray:
    def __init__(self) -> None:
        self.values: list[float] = []

    def foreach_set(self, _prop: str, seq: Any) -> None:
        self.values = [float(x) for x in seq]


class _FakeAttributes(dict):
    def new(self, name: str, type: str, domain: str) -> Any:
        attr = SimpleNamespace(name=name, type=type, domain=domain, data=_FakeAttrArray())
        self[name] = attr
        return attr


class _FakePoints:
    def __init__(self, allow_add: bool = True) -> None:
        self.count = 0
        self.co: list[float] = []
        self.radius: list[float] = []
        if allow_add:
            self.add = self._add  # type: ignore[attr-defined]

    def _add(self, n: int) -> None:
        self.count += int(n)

    def foreach_set(self, prop: str, seq: Any) -> None:
        vals = [float(x) for x in seq]
        if prop == "co":
            self.co = vals
        elif prop == "radius":
            self.radius = vals


def _make_fake_blender(
    *, allow_pointcloud_add: bool = True, version: tuple[int, int, int] = (4, 0, 2)
):
    def _new_mesh(name: str):
        verts = _FakePoints(allow_add=True)
        return SimpleNamespace(
            name=name,
            vertices=verts,
            polygons=[],
            materials=[],
            attributes=_FakeAttributes(),
            from_pydata=lambda v, _e, f: (setattr(verts, "co", [c for pt in v for c in pt]), None)[1],
            update=lambda: None,
        )

    def _new_pc(name: str):
        return SimpleNamespace(
            name=name,
            points=_FakePoints(allow_add=allow_pointcloud_add),
            materials=[],
            attributes=_FakeAttributes(),
        )

    def _new_mat(name: str):
        return SimpleNamespace(name=name, use_nodes=False, node_tree=_FakeNodeTree(name))

    def _new_obj(name: str, object_data: Any = None):
        mods = _FakeCollection(lambda name, type: SimpleNamespace(name=name, type=type, node_group=None, thickness=0.0))
        return SimpleNamespace(
            name=name,
            data=object_data,
            modifiers=mods,
            matrix_world=None,
            rotation_euler=(0.0, 0.0, 0.0),
            is_shadow_catcher=False,
        )

    scene = SimpleNamespace(
        render=SimpleNamespace(
            engine="BLENDER_EEVEE",
            resolution_x=800,
            resolution_y=600,
            resolution_percentage=100,
            film_transparent=False,
            filepath="",
            image_settings=SimpleNamespace(file_format="PNG", color_mode="RGBA"),
        ),
        cycles=SimpleNamespace(
            samples=16,
            use_adaptive_sampling=False,
            adaptive_threshold=0.05,
            use_denoising=False,
            denoiser="OPENIMAGEDENOISE",
            max_bounces=4,
            transmission_bounces=4,
            transparent_max_bounces=4,
            device="CPU",
        ),
        view_settings=SimpleNamespace(view_transform="Standard"),
        world=SimpleNamespace(use_nodes=False, node_tree=_FakeNodeTree("World")),
        collection=SimpleNamespace(objects=SimpleNamespace(link=lambda _o: None)),
        camera=None,
    )

    def _write_dummy_png(write_still: bool = False) -> None:
        if write_still and scene.render.filepath:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
            _ = app
            img = QtGui.QImage(
                scene.render.resolution_x,
                scene.render.resolution_y,
                QtGui.QImage.Format.Format_ARGB32,
            )
            img.fill(QtGui.QColor(24, 28, 34, 0 if scene.render.film_transparent else 255))
            out = Path(scene.render.filepath)
            out.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out), "PNG")

    def _save_blend(filepath: str) -> None:
        p = Path(filepath)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"BLENDER-v402-MOCK")

    bpy_mod = SimpleNamespace(
        app=SimpleNamespace(version=version),
        context=SimpleNamespace(
            scene=scene,
            preferences=SimpleNamespace(addons={}),
        ),
        data=SimpleNamespace(
            objects=_FakeCollection(_new_obj),
            meshes=_FakeCollection(_new_mesh),
            pointclouds=_FakeCollection(_new_pc),
            materials=_FakeCollection(_new_mat),
            lights=_FakeCollection(lambda name, type: SimpleNamespace(name=name, type=type, energy=1.0, color=(1, 1, 1), angle=0.1)),
            cameras=_FakeCollection(lambda name: SimpleNamespace(name=name, type="PERSP", sensor_fit="AUTO", ortho_scale=1.0, lens_unit="MILLIMETERS", angle=0.5, clip_start=0.1, clip_end=100.0)),
            worlds=_FakeCollection(lambda name: SimpleNamespace(name=name, use_nodes=False, node_tree=_FakeNodeTree(name))),
            node_groups=_FakeCollection(lambda name, type: _FakeNodeTree(name)),
        ),
        ops=SimpleNamespace(
            render=SimpleNamespace(render=_write_dummy_png),
            wm=SimpleNamespace(save_as_mainfile=_save_blend),
        ),
    )

    class _FakeVector:
        def __init__(self, vals):
            self.v = np.asarray(vals, dtype=float)

        @property
        def length(self) -> float:
            return float(np.linalg.norm(self.v))

        def normalize(self) -> None:
            n = self.length
            if n > 0:
                self.v = self.v / n

        def to_track_quat(self, *_args):
            return SimpleNamespace(to_euler=lambda: (0.1, 0.2, 0.3))

    mathutils_mod = SimpleNamespace(
        Vector=_FakeVector,
        Matrix=lambda rows: [list(r) for r in rows],
    )
    return bpy_mod, mathutils_mod


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_pure_python_vtp_reader_2d_3d_and_incomplete(tmp_path: Path) -> None:
    p_vtp = tmp_path / "WaterBody_0001.vtp"
    _write_ascii_particle_vtp(
        p_vtp,
        time_value=0.35,
        dim=2,
        points_components=2,
        vel_ref=3.5,
        press_ref=900.0,
    )
    for prefer_vtk in (False, True):
        data = read_vtp_bundle_data(p_vtp, prefer_vtk=prefer_vtk)
        assert data.points.shape == (4, 3)
        assert data.points.dtype == np.float32
        assert np.allclose(data.points[:, 2], 0.0)
        assert data.time_value == pytest.approx(0.35)
        assert data.point_data["Velocity"].shape == (4, 2)
        assert data.point_data["Pressure"].shape == (4,)
        assert float(data.field_data["ScalingReference_Velocity"].ravel()[0]) == pytest.approx(3.5)

    s_vtp = tmp_path / "ShapeWallBoundary.vtp"
    _write_ascii_shape_vtp(s_vtp)
    s_data = read_vtp_bundle_data(s_vtp, prefer_vtk=False)
    assert s_data.points.shape == (5, 3)
    # 1 quad (2 tris) + 1 triangle = 3 triangles
    assert s_data.triangles.shape == (3, 3)

    incomplete = tmp_path / "partial.vtp"
    incomplete.write_text("<VTKFile><PolyData>", encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete"):
        read_vtp_bundle_data(incomplete, prefer_vtk=False)


def test_cycles_camera_ortho_persp_and_live_vtk_roundtrip() -> None:
    cam_2d = build_cycles_camera(2, [0.0, 0.0, 0.0], [2.0, 1.0, 0.0], width=1600, height=900)
    assert cam_2d["type"] == "ORTHO"
    assert cam_2d["sensor_fit"] == "VERTICAL"
    assert cam_2d["ortho_scale"] > 1.0
    rot_2d = np.asarray(cam_2d["matrix_world"], dtype=float)[:3, :3]
    assert np.allclose(rot_2d.T @ rot_2d, np.eye(3), atol=1e-6)
    assert float(np.linalg.det(rot_2d)) == pytest.approx(1.0, abs=1e-6)

    live_state = {
        "position": ((3.0, 2.0, 4.0), (0.5, 0.2, 0.0), (0.0, 1.0, 0.0)),
        "parallel_projection": False,
        "parallel_scale": 1.25,
        "view_angle": 42.0,
    }
    cam_live = build_cycles_camera(3, [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], camera_state=live_state)
    assert cam_live["type"] == "PERSP"
    assert cam_live["fov_y_degrees"] == pytest.approx(42.0)
    assert cam_live["ortho_scale"] == pytest.approx(2.5)
    mat = np.asarray(cam_live["matrix_world"], dtype=float)
    # Local -Z column in Blender camera matrix must align with normalized (focal - pos)
    expected_fwd = np.array([0.5 - 3.0, 0.2 - 2.0, 0.0 - 4.0])
    expected_fwd /= np.linalg.norm(expected_fwd)
    blender_minus_z = -mat[:3, 2]
    assert np.allclose(blender_minus_z, expected_fwd, atol=1e-6)


def test_scalar_vector_mapping_and_clip_filtering_parity(tmp_path: Path) -> None:
    cfg = SimulationConfig.model_validate(_sample_2d_config_dict())
    out_dir = tmp_path / "sim_out" / "output"
    _write_ascii_shape_vtp(out_dir / "ShapeWallBoundary.vtp")
    _write_ascii_particle_vtp(out_dir / "WaterBody_0001.vtp", time_value=0.1, vel_ref=4.0, press_ref=1500.0)
    _write_ascii_particle_vtp(out_dir / "WaterBody_0002.vtp", time_value=0.2, vel_ref=4.0, press_ref=1500.0)

    vtp_data = read_vtp_bundle_data(out_dir / "WaterBody_0002.vtp", prefer_vtk=False)
    # Vector field with ScalingReference_Velocity=4.0 -> [0.0, 4.0] and 2-stop Blue-to-red
    vel_map = resolve_scalar_mapping("WaterBody", "Velocity", vtp_data.point_data, vtp_data.field_data)
    assert vel_map is not None
    assert vel_map["is_vector_magnitude"] is True
    assert (vel_map["vmin"], vel_map["vmax"]) == pytest.approx((0.0, 4.0))
    assert len(vel_map["stops"]) == 2
    assert vel_map["array"][2] == pytest.approx(5.0)  # hypot(3, 4)

    # Scalar field with ScalingReference_Pressure=1500.0 -> [-1500.0, 1500.0] and 3-stop diverging
    p_map = resolve_scalar_mapping("WaterBody", "Pressure", vtp_data.point_data, vtp_data.field_data)
    assert p_map is not None
    assert p_map["is_vector_magnitude"] is False
    assert (p_map["vmin"], p_map["vmax"]) == pytest.approx((-1500.0, 1500.0))
    assert len(p_map["stops"]) == 3

    # Unreferenced dimensionless scalar field (e.g. Damage=0 at t=0) defaults to [0.0, 1.0]
    dmg_map = resolve_scalar_mapping(
        "ProcessingPiece",
        "Damage",
        {"Damage": np.zeros(4, dtype=float)},
        {},
    )
    assert dmg_map is not None
    assert (dmg_map["vmin"], dmg_map["vmax"]) == pytest.approx((0.0, 1.0))

    # Clip plane keeping x <= 0.2 -> keeps 2 of the 4 particles (x=0.1, 0.1; drops x=0.3, 0.4)
    state = CyclesSceneState(
        clipped_bodies={"WaterBody"},
        clip_origins={"WaterBody": (0.2, 0.0, 0.0)},
        clip_normals={"WaterBody": (1.0, 0.0, 0.0)},
        palettes={("Velocity", True): "Viridis"},
        rescale_ranges={("Velocity", True): (0.5, 6.0)},
    )
    bundle_dir = tmp_path / "bundle"
    info = export_cycles_scene_bundle(
        cfg,
        bundle_dir,
        spatial_dim=2,
        data_dir=out_dir,
        frame="latest",
        color_by="Velocity",
        scene_state=state,
    )
    assert info["bodies_rendered"] == ["WaterBody"]
    assert info["coloured_bodies"] == ["WaterBody"]
    scene_json = json.loads(Path(info["scene_file"]).read_text(encoding="utf-8"))
    frame0 = scene_json["frames"][0]
    assert frame0["time"] == pytest.approx(0.2)
    p_entry = frame0["particles"][0]
    assert p_entry["count"] == 2
    assert p_entry["scalar"]["palette"] == "Viridis"
    assert (p_entry["scalar"]["vmin"], p_entry["scalar"]["vmax"]) == pytest.approx((0.5, 6.0))
    pos_bin = bundle_dir / p_entry["positions"]["file"]
    assert hash_file(pos_bin) == p_entry["positions"]["sha256"]


def test_blender_cycles_worker_mock_bpy_pointcloud_fluid_surface_and_sequence(tmp_path: Path) -> None:
    cfg = SimulationConfig.model_validate(_sample_2d_config_dict())
    out_dir = tmp_path / "sim_out" / "output"
    _write_ascii_shape_vtp(out_dir / "ShapeWallBoundary.vtp")
    _write_ascii_particle_vtp(out_dir / "WaterBody_0001.vtp", time_value=0.1)
    _write_ascii_particle_vtp(out_dir / "WaterBody_0002.vtp", time_value=0.2)

    bundle_dir = tmp_path / "seq_bundle"
    export_cycles_scene_bundle(
        cfg,
        bundle_dir,
        spatial_dim=2,
        data_dir=out_dir,
        frame="all",
        color_by="Velocity",
        samples=32,
        width=320,
        height=200,
    )

    # 1. Blender 4.x PointCloud path + multi-frame sequence + .blend export
    fake_bpy, fake_mathutils = _make_fake_blender(allow_pointcloud_add=True)
    seq_renders = tmp_path / "renders"
    blend_out = tmp_path / "project.blend"
    res = build_and_render_scene(
        bundle_dir / "scene.json",
        sequence_dir=seq_renders,
        save_blend=blend_out,
        bpy_module=fake_bpy,
        mathutils_module=fake_mathutils,
    )
    assert res["frames_processed"] == 2
    assert len(res["rendered_files"]) == 2
    assert (seq_renders / "frame_0000.png").is_file()
    assert (seq_renders / "frame_0001.png").is_file()
    assert blend_out.is_file()
    assert fake_bpy.context.scene.render.engine == "CYCLES"
    assert fake_bpy.context.scene.cycles.samples == 32
    assert len(fake_bpy.data.pointclouds) == 1
    assert "sphinx_scalar" in fake_bpy.data.pointclouds[0].attributes

    # 2. Fluid-surface Geometry Nodes + Blender 3.6 LTS MeshToPoints fallback
    fs_bundle = tmp_path / "fs_bundle"
    export_cycles_scene_bundle(
        cfg,
        fs_bundle,
        spatial_dim=2,
        data_dir=out_dir,
        frame="latest",
        fluid_surface=True,
        transparent_bg=True,
        width=320,
        height=200,
    )
    fake_bpy_36, fake_mathutils_36 = _make_fake_blender(allow_pointcloud_add=False)
    still_png = tmp_path / "fluid_surface.png"
    res_fs = build_and_render_scene(
        fs_bundle / "scene.json",
        output_image=still_png,
        bpy_module=fake_bpy_36,
        mathutils_module=fake_mathutils_36,
    )
    assert still_png.is_file()
    assert fake_bpy_36.context.scene.render.film_transparent is True
    gn_types = [
        node.bl_idname
        for ng in fake_bpy_36.data.node_groups
        for node in ng.nodes
    ]
    assert "GeometryNodeMeshToPoints" in gn_types
    assert "GeometryNodePointsToVolume" in gn_types
    assert "GeometryNodeVolumeToMesh" in gn_types
    assert res_fs["rendered_files"] == [str(still_png)]


def test_blender_5_auto_selects_detected_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    from sphinxsim.visualization.blender_cycles_worker import _configure_cycles_engine

    monkeypatch.delenv("SPHINXSIM_CYCLES_DEVICE", raising=False)
    fake_bpy, _ = _make_fake_blender(version=(5, 2, 5))
    device = SimpleNamespace(type="OPTIX", use=False)
    prefs = SimpleNamespace(
        compute_device_type="NONE",
        devices=[device],
        get_devices=lambda: None,
    )
    fake_bpy.context.preferences.addons["cycles"] = SimpleNamespace(preferences=prefs)

    assert _configure_cycles_engine(fake_bpy, fake_bpy.context.scene, {}) == "OPTIX"
    assert fake_bpy.context.scene.cycles.device == "GPU"
    assert device.use is True


def test_blender_cycles_render_falls_back_to_cpu_without_denoising() -> None:
    from sphinxsim.visualization.blender_cycles_worker import _render_still_with_fallback

    fake_bpy, _ = _make_fake_blender()
    scene = fake_bpy.context.scene
    scene.cycles.device = "GPU"
    scene.cycles.use_denoising = True
    calls = 0

    def flaky_render(*, write_still: bool) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("GPU shader compilation failed")
        assert write_still is True

    fake_bpy.ops.render.render = flaky_render

    assert _render_still_with_fallback(fake_bpy, scene, "CUDA") == "CPU"
    assert calls == 2
    assert scene.cycles.device == "CPU"
    assert scene.cycles.use_denoising is False


def test_scientific_qt_overlay_compositor_headless(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
    _ = app

    raw_png = tmp_path / "raw.png"
    base_img = QtGui.QImage(640, 360, QtGui.QImage.Format.Format_ARGB32)
    base_img.fill(QtGui.QColor(22, 25, 30, 255))
    assert base_img.save(str(raw_png), "PNG")
    before_bytes = raw_png.read_bytes()

    overlay_spec = {
        "time": 0.375,
        "is_relaxation": False,
        "legend": [{"label": "WaterBody Particles", "color": [0.20, 0.53, 0.85]}],
        "colorbars": [
            {
                "title": "WaterBody: Velocity magnitude",
                "vmin": 0.0,
                "vmax": 4.5,
                "palette": "Blue to red",
                "stops": [[0.0, [0.23, 0.30, 0.75]], [1.0, [0.71, 0.02, 0.15]]],
            }
        ],
    }
    out_png = composite_scientific_overlay(raw_png, overlay_spec, output_path=tmp_path / "composited.png")
    assert out_png.is_file()
    assert out_png.read_bytes() != before_bytes
    loaded = QtGui.QImage(str(out_png))
    assert (loaded.width(), loaded.height()) == (640, 360)


def test_cli_mcp_and_fake_blender_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    cfg_file = ws / "case.json"
    cfg_file.write_text(json.dumps(_sample_2d_config_dict(), indent=2), encoding="utf-8")
    out_dir = ws / "run_01" / "output"
    _write_ascii_shape_vtp(out_dir / "ShapeWallBoundary.vtp")
    _write_ascii_particle_vtp(out_dir / "WaterBody_0001.vtp", time_value=0.25)

    # 1. CLI --save-bundle works completely offline with no Blender installed
    bundle_out = ws / "exported_bundle"
    rc = cli_main(
        [
            "results",
            str(cfg_file),
            "--output-dir",
            str(ws / "run_01"),
            "--save-bundle",
            str(bundle_out),
            "--color-by",
            "Velocity",
        ]
    )
    assert rc == 0
    assert (bundle_out / "scene.json").is_file()
    out_text = capsys.readouterr().out
    assert "Cycles scene bundle saved to" in out_text

    # 2. Structured MCP Operations results_summary with save_bundle
    ops = Operations(ws)
    mcp_res = ops.call(
        "results_summary",
        {
            "config_file": "case.json",
            "output_dir": "run_01",
            "save_bundle": "mcp_bundle",
            "color_by": "Pressure",
            "samples": 48,
        },
    )
    assert mcp_res["rendered"]["renderer"] == "cycles"
    assert (ws / "mcp_bundle" / "scene.json").is_file()

    # 3. Actionable error when --renderer cycles --screenshot is requested with no Blender binary
    from unittest.mock import patch

    with patch("sphinxsim.visualization.cycles_runner.find_blender_executable", return_value=None):
        rc_missing = cli_main(
            [
                "results",
                str(cfg_file),
                "--output-dir",
                str(ws / "run_01"),
                "--renderer",
                "cycles",
                "--screenshot",
                str(ws / "missing.png"),
            ]
        )
    assert rc_missing == 1
    err_text = capsys.readouterr().err
    assert "SPHINXSIM_BLENDER_EXECUTABLE" in err_text
    assert "--save-bundle" in err_text

    # 4. End-to-end subprocess orchestration with a cross-platform mock Blender launcher
    fake_blender_py = tmp_path / "fake_blender_worker_entry.py"
    repo_root = Path(__file__).resolve().parents[1]
    fake_blender_py.write_text(
        f"""#!{sys.executable}
import sys
sys.path.insert(0, {str(repo_root)!r})
sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
from test_cycles_visualization import _make_fake_blender
from sphinxsim.visualization.blender_cycles_worker import _parse_worker_argv, build_and_render_scene
import json

args = _parse_worker_argv(sys.argv)
bpy_mod, mathutils_mod = _make_fake_blender(allow_pointcloud_add=True)
summary = build_and_render_scene(
    args.scene_json,
    output_image=args.output,
    sequence_dir=args.sequence_dir,
    save_blend=args.save_blend,
    no_render=args.no_render,
    bpy_module=bpy_mod,
    mathutils_module=mathutils_mod,
)
print("SPHINXSIM_CYCLES_RESULT:" + json.dumps(summary))
""",
        encoding="utf-8",
    )
    if os.name == "nt":
        fake_blender = tmp_path / "fake_blender.cmd"
        fake_blender.write_text(
            f'@echo off\r\n"{sys.executable}" "{fake_blender_py}" %*\r\n',
            encoding="utf-8",
        )
    else:
        fake_blender = fake_blender_py
        fake_blender.chmod(fake_blender.stat().st_mode | stat.S_IXUSR)

    rendered_png = ws / "cycles_final.png"
    saved_blend = ws / "cycles_final.blend"
    rc_ok = cli_main(
        [
            "results",
            str(cfg_file),
            "--output-dir",
            str(ws / "run_01"),
            "--renderer",
            "cycles",
            "--screenshot",
            str(rendered_png),
            "--save-blend",
            str(saved_blend),
            "--color-by",
            "Velocity",
            "--resolution",
            "400x240",
            "--blender",
            str(fake_blender),
        ]
    )
    assert rc_ok == 0
    assert rendered_png.is_file()
    assert saved_blend.is_file()
    final_img = QtGui.QImage(str(rendered_png))
    assert (final_img.width(), final_img.height()) == (400, 240)


def test_animation_sequences_have_no_default_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from sphinxsim.visualization import cycles_runner

    monkeypatch.setattr(cycles_runner, "find_blender_executable", lambda *_args: Path("/bin/true"))
    observed: dict[str, Any] = {}

    class FakeProcess:
        stdout = None
        stderr = None

        def poll(self):
            return 0

        def wait(self, timeout=None):
            observed["timeout"] = timeout
            return 0

    monkeypatch.setattr(cycles_runner.subprocess, "Popen", lambda *_args, **_kwargs: FakeProcess())
    result = cycles_runner.run_blender_cycles(
        "/tmp/scene.json",
        sequence_dir="/tmp/frames",
    )

    assert observed["timeout"] is None
    assert result["rendered_files"] == []


def test_scene_state_captures_particle_representation() -> None:
    from sphinxsim.visualization.cycles_export import CyclesSceneState

    state = CyclesSceneState.from_particle_visibility(
        SimpleNamespace(sphere_splats={"WaterBody"})
    )
    assert state.sphere_splats == {"WaterBody"}


def test_scene_state_captures_custom_body_colours() -> None:
    from sphinxsim.visualization.cycles_export import CyclesSceneState

    visibility = SimpleNamespace(body_colours={"WaterBody": (0.1, 0.2, 0.3)})
    state = CyclesSceneState.from_particle_visibility(visibility)
    assert state.body_colours == {"WaterBody": (0.1, 0.2, 0.3)}


def test_scene_state_captures_hidden_geometry_visibility() -> None:
    from sphinxsim.visualization.cycles_export import CyclesSceneState

    visibility = SimpleNamespace(
        hidden={"WaterBody"},
        shape_visibility={"shape:WallBoundary": False, "shape:WaterBody": True},
        body_geometry_visibility={"surface:XmasTree": False},
    )
    state = CyclesSceneState.from_particle_visibility(visibility)
    assert state.hidden_bodies == {"WaterBody", "WallBoundary"}
    assert state.hidden_scene_keys == {"shape:WallBoundary", "surface:XmasTree"}


def test_hidden_body_surface_does_not_hide_particles_in_cycles_bundle(tmp_path: Path) -> None:
    config = SimulationConfig.model_validate(_sample_2d_config_dict())
    particle = tmp_path / "WaterBody_0.vtp"
    _write_ascii_particle_vtp(particle, time_value=0.1)
    state = CyclesSceneState.from_particle_visibility(SimpleNamespace(
        hidden=set(),
        shape_visibility={"shape:WaterBody": True},
        body_geometry_visibility={"surface:WaterBody": False},
    ))
    result = export_cycles_scene_bundle(
        config, tmp_path / "bundle", spatial_dim=2,
        explicit_particle_vtps={"WaterBody": particle}, scene_state=state,
    )
    scene = json.loads(Path(result["scene_file"]).read_text())
    assert result["bodies_rendered"] == ["WaterBody"]
    assert [body["body"] for body in scene["frames"][0]["particles"]] == ["WaterBody"]
    assert "WaterBody" not in [mesh["id"] for mesh in scene["meshes"]]


def test_vtk_animation_checks_ffmpeg_before_rendering(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from sphinxsim.results import render_run_results

    monkeypatch.setattr(
        "sphinxsim.visualization.animation.find_ffmpeg_executable",
        lambda _explicit=None: None,
    )
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(_sample_2d_config_dict()), encoding="utf-8")
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    with pytest.raises(RuntimeError, match="sequence-dir"):
        render_run_results(
            cfg,
            output_dir,
            renderer="vtk",
            video_path=tmp_path / "animation.mp4",
        )


def test_vtk_animation_clamps_static_body_frame_count(tmp_path: Path) -> None:
    from sphinxsim.results import _collect_sequence_frames

    fluid = tmp_path / "WaterBody_0001.vtp"
    wall = tmp_path / "WallBody_0001.vtp"
    fluid.write_text("", encoding="utf-8")
    wall.write_text("", encoding="utf-8")
    monkeypatch_reader = pytest.MonkeyPatch()
    monkeypatch_reader.setattr(
        "sphinxsim.results.VTPPositionReader._read_time_value",
        lambda path: 0.0 if path.name.startswith("Wall") else float(path.stem[-4:]),
    )
    for index in range(2, 5):
        (tmp_path / f"WaterBody_{index:04d}.vtp").write_text("", encoding="utf-8")
    try:
        sequence = _collect_sequence_frames(
            tmp_path,
            ["WaterBody", "WallBody"],
        )
    finally:
        monkeypatch_reader.undo()

    assert len(sequence) == 4
    assert sequence[-1][1]["WaterBody"].path.name == "WaterBody_0004.vtp"
    assert sequence[-1][1]["WallBody"].path.name == "WallBody_0001.vtp"


def test_sequence_collection_uses_body_time_order_and_holds_last_frame(tmp_path: Path) -> None:
    from sphinxsim.results import _collect_sequence_frames

    _write_ascii_particle_vtp(tmp_path / "WaterBody_3.vtp", time_value=0.0)
    _write_ascii_particle_vtp(tmp_path / "WaterBody_2.vtp", time_value=1.0)
    _write_ascii_particle_vtp(tmp_path / "WallBody_1.vtp", time_value=0.0001)
    _write_ascii_particle_vtp(tmp_path / "WaterBody_ite_1.vtp", time_value=2.0)
    sequence = _collect_sequence_frames(tmp_path, ["WaterBody", "WallBody"])
    assert len(sequence) == 2
    assert [step["WaterBody"].path.name for _, step in sequence] == [
        "WaterBody_3.vtp", "WaterBody_2.vtp",
    ]
    assert [step["WallBody"].path.name for _, step in sequence] == [
        "WallBody_1.vtp", "WallBody_1.vtp",
    ]


@pytest.mark.parametrize("source", ["_live_output_dir", "_watch_output_dir", "_animation_output_dir", "_last_vtp_dir"])
def test_preview_vtk_animation_uses_enabled_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, source: str,
) -> None:
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    runtime = _ShellPreviewRuntime()
    runtime._last_config = SimulationConfig.model_validate(_sample_2d_config_dict())
    runtime._last_config_path = tmp_path / "config.json"
    setattr(runtime, source, tmp_path)
    _write_ascii_particle_vtp(tmp_path / "WaterBody_2.vtp", time_value=0.0)
    _write_ascii_particle_vtp(tmp_path / "WaterBody_1.vtp", time_value=1.0)
    snapshots = []
    screenshots = []
    runtime.plotter = SimpleNamespace(screenshot=lambda path: screenshots.append(path))
    monkeypatch.setattr(runtime, "pump_ui_events", lambda: None)
    monkeypatch.setattr(runtime, "_render_replay_snapshot", lambda time, frames: snapshots.append((time, frames)) or True)
    result = runtime._render_vtk_animation_from_preview(sequence_dir=tmp_path / "frames")
    assert result["frames_rendered"] == 2
    assert [entry[1]["WaterBody"].name for entry in snapshots] == [
        "WaterBody_2.vtp", "WaterBody_1.vtp",
    ]
    assert len(screenshots) == 2


@pytest.mark.parametrize("renderer", ["vtk", "cycles"])
@pytest.mark.parametrize("png_sequence", [False, True])
def test_interactive_animation_uses_scene_state_and_reports_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    renderer: str, png_sequence: bool,
) -> None:
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    runtime = _ShellPreviewRuntime()
    runtime._last_config_path = tmp_path / "case.json"
    runtime._watch_output_dir = tmp_path
    runtime.plotter = SimpleNamespace(app_window=None)
    runtime._particle_visibility = SimpleNamespace(
        shape_visibility={"shape:WallBoundary": False}, hidden={"WaterBody"}
    )
    camera = {"position": [(1, 2, 3), (0, 0, 0), (0, 1, 0)]}
    monkeypatch.setattr(runtime, "_capture_camera_state", lambda: camera)
    monkeypatch.setattr(runtime, "pump_ui_events", lambda: None)
    monkeypatch.setattr(
        "sphinxsim.visualization.animation.find_ffmpeg_executable",
        lambda: None if png_sequence else "/usr/bin/ffmpeg",
    )
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *_args: QtWidgets.QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *_args: pytest.fail("unexpected animation error"))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *_args: str(tmp_path / "frames"))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_args: (str(tmp_path / "animation"), ""))
    captured = {}
    video = {"frames": 2, "file": str(tmp_path / "animation.mp4")}

    def fake_results(*_args, **kwargs):
        captured.update(kwargs)
        return {"frames_exported": 2, "video": video}

    def fake_vtk(*args, **kwargs):
        captured.update(kwargs)
        captured["destination"] = args[0]
        return {"frames_rendered": 2, "video": video}

    monkeypatch.setattr("sphinxsim.results.render_run_results", fake_results)
    monkeypatch.setattr(runtime, "_render_vtk_animation_from_preview", fake_vtk)
    assert runtime._interactive_animation_action(renderer=renderer) == 0
    assert ("frames to" in capsys.readouterr().out) is png_sequence
    assert bool(captured["sequence_dir"]) is png_sequence
    if renderer == "cycles":
        assert captured["scene_state"].camera_state == camera
        assert captured["scene_state"].hidden_bodies == {"WaterBody", "WallBoundary"}
        assert captured["scene_state"].hidden_scene_keys == {"shape:WallBoundary"}


@requires_desktop
def test_vtk_frame_all_screenshot_reuses_plotter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    import pyvista as pv
    from sphinxsim.results import VTPPositionReader, render_run_results

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(_sample_2d_config_dict()), encoding="utf-8")
    output = tmp_path / "output"
    _write_ascii_particle_vtp(output / "WaterBody_0.vtp", time_value=0.0)
    _write_ascii_particle_vtp(output / "WaterBody_1.vtp", time_value=1.0)
    second_frame = output / "WaterBody_1.vtp"
    second_frame.write_text(
        second_frame.read_text().replace("0.1 0.1 0.0  0.3 0.1 0.0", "1.5 0.5 0.0  1.7 0.5 0.0")
    )
    _write_ascii_particle_vtp(output / "WallBoundary_0.vtp", time_value=0.0001)
    _write_ascii_shape_vtp(output / "ShapeWallBoundary.vtp")
    original_plotter = pv.Plotter
    plotters = []

    def create_plotter(*args, **kwargs):
        plotter = original_plotter(*args, **kwargs)
        plotters.append(plotter)
        return plotter

    original_time = VTPPositionReader._read_time_value
    reads = []

    def read_time(path):
        reads.append(path)
        return original_time(path)

    monkeypatch.setattr(pv, "Plotter", create_plotter)
    monkeypatch.setattr(VTPPositionReader, "_read_time_value", staticmethod(read_time))
    result = render_run_results(
        cfg, output, tmp_path / "frames.png", frame="all", resolution="320x200",
    )
    assert len(plotters) == 1
    assert len(reads) == 3
    assert result["frames_rendered"] == 2
    assert [Path(path).name for path in result["rendered_files"]] == [
        "frame_0000.png", "frame_0001.png",
    ]
    assert all(Path(path).is_file() for path in result["rendered_files"])
    assert hash_file(Path(result["rendered_files"][0])) != hash_file(Path(result["rendered_files"][1]))


@requires_desktop
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="VTK video test requires ffmpeg and ffprobe",
)
@pytest.mark.parametrize("keep_sequence", [False, True])
def test_vtk_video_encodes_real_frames(
    tmp_path: Path, keep_sequence: bool,
) -> None:
    from sphinxsim.results import render_run_results

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(_sample_2d_config_dict()), encoding="utf-8")
    output = tmp_path / "output"
    _write_ascii_particle_vtp(output / "WaterBody_0.vtp", time_value=0.0)
    _write_ascii_particle_vtp(output / "WaterBody_1.vtp", time_value=1.0)
    destination = tmp_path / "animation.mp4"
    result = render_run_results(
        cfg, output, video_path=destination, fps=24, resolution="320x200",
        sequence_dir=tmp_path / "frames" if keep_sequence else None,
    )
    assert result["video"]["frames"] == 2
    assert ("rendered_files" in result) is keep_sequence
    if keep_sequence:
        assert all(Path(path).is_file() for path in result["rendered_files"])
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(destination)],
        check=True, text=True, capture_output=True,
    )
    assert int(probe.stdout.strip()) == 2


def test_vtk_animation_does_not_enter_cycles(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from sphinxsim.results import render_run_results

    monkeypatch.setattr(
        "sphinxsim.visualization.animation.find_ffmpeg_executable",
        lambda _explicit=None: "/usr/bin/ffmpeg",
    )
    monkeypatch.setattr(
        "sphinxsim.visualization.cycles_runner.render_results_with_cycles",
        lambda *_args, **_kwargs: pytest.fail("VTK animation unexpectedly used Blender Cycles"),
    )
    monkeypatch.setattr(
        "sphinxsim.results._collect_sequence_frames",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("vtk-path")),
    )
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(_sample_2d_config_dict()), encoding="utf-8")
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    with pytest.raises(RuntimeError, match="vtk-path"):
        render_run_results(
            cfg,
            output_dir,
            renderer="vtk",
            video_path=tmp_path / "animation.mp4",
        )


@pytest.mark.parametrize("renderer", ["vtk", "cycles"])
@pytest.mark.parametrize("keep_sequence", [False, True])
def test_results_cli_animation_messages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    renderer: str, keep_sequence: bool,
) -> None:
    summary = {
        "config_file": "case.json", "output_dir": "output", "data_dir": "output",
        "quality": {}, "bodies": {}, "time_series": [],
    }
    rendered = {
        "renderer": renderer,
        "file": "animation.mp4",
        "video": {"file": "animation.mp4", "frames": 2, "fps": 30.0},
    }
    if keep_sequence:
        rendered["rendered_files"] = ["frame_0000.png", "frame_0001.png"]
    monkeypatch.setattr("sphinxsim.results.summarize_run_results", lambda *_args: summary)
    monkeypatch.setattr("sphinxsim.results.render_run_results", lambda *_args, **_kwargs: rendered)
    assert cli_main([
        "results", str(tmp_path / "case.json"), "--output-dir", str(tmp_path),
        "--renderer", renderer, "--video", str(tmp_path / "animation.mp4"),
    ]) == 0
    output = capsys.readouterr().out
    assert f"{renderer.upper()} animation saved" in output
    assert ("sequence saved" in output) is keep_sequence
    assert "screenshot saved" not in output.lower()


@pytest.mark.parametrize("keep_sequence", [False, True])
@pytest.mark.parametrize("fail_render", [False, True])
def test_cycles_video_frame_lifetime(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keep_sequence: bool, fail_render: bool,
) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(_sample_2d_config_dict()), encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    frame_directories = []
    monkeypatch.setattr("sphinxsim.visualization.animation.find_ffmpeg_executable", lambda *_args: "ffmpeg")
    monkeypatch.setattr(
        "sphinxsim.visualization.cycles_runner.export_cycles_scene_bundle",
        lambda *_args, **_kwargs: {
            "scene_file": "scene.json", "bodies_rendered": ["WaterBody"],
            "coloured_bodies": [], "frames_exported": 1,
        },
    )

    def fake_render(_scene_file, *, sequence_dir, **_kwargs):
        frame_directories.append(Path(sequence_dir))
        if fail_render:
            raise RuntimeError("blender failed")
        frame = Path(sequence_dir) / "frame_0000.png"
        frame.write_bytes(b"png")
        return {"rendered_files": [str(frame)]}

    def fake_encode(files, path, **_kwargs):
        assert Path(files[0]).is_file()
        return {"file": str(path), "bytes": 3, "sha256": "hash", "frames": 1, "fps": 30.0}

    monkeypatch.setattr("sphinxsim.visualization.cycles_runner.run_blender_cycles", fake_render)
    monkeypatch.setattr("sphinxsim.visualization.cycles_runner.encode_video", fake_encode)
    kwargs = {
        "video_path": tmp_path / "animation.mp4",
        "sequence_dir": tmp_path / "frames" if keep_sequence else None,
    }
    if fail_render:
        with pytest.raises(RuntimeError, match="blender failed"):
            render_results_with_cycles(cfg, output, **kwargs)
    else:
        result = render_results_with_cycles(cfg, output, **kwargs)
        assert ("rendered_files" in result) is keep_sequence
    assert frame_directories[0].exists() is keep_sequence


def test_cycles_video_checks_ffmpeg_before_export(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(_sample_2d_config_dict()), encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setattr("sphinxsim.visualization.animation.find_ffmpeg_executable", lambda *_args: None)
    monkeypatch.setattr(
        "sphinxsim.visualization.cycles_runner.export_cycles_scene_bundle",
        lambda *_args, **_kwargs: pytest.fail("export began without ffmpeg"),
    )
    with pytest.raises(RuntimeError, match="sequence-dir"):
        render_results_with_cycles(cfg, output, video_path=tmp_path / "animation.mp4")


@pytest.mark.parametrize("outputs", [[], ["missing.png"]])
def test_cycles_sequence_rejects_missing_rendered_frames(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outputs: list[str],
) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(_sample_2d_config_dict()), encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setattr(
        "sphinxsim.visualization.cycles_runner.export_cycles_scene_bundle",
        lambda *_args, **_kwargs: {
            "scene_file": "scene.json", "bodies_rendered": ["WaterBody"],
            "coloured_bodies": [], "frames_exported": 1,
        },
    )
    monkeypatch.setattr(
        "sphinxsim.visualization.cycles_runner.run_blender_cycles",
        lambda *_args, **_kwargs: {"rendered_files": outputs},
    )
    with pytest.raises(RuntimeError, match="expected animation frame"):
        render_results_with_cycles(cfg, output, sequence_dir=tmp_path / "frames")


def test_encode_video_rejects_missing_frame(tmp_path: Path) -> None:
    from sphinxsim.visualization.animation import encode_video

    frame = tmp_path / "frame_0000.png"
    frame.write_bytes(b"png")
    with pytest.raises(FileNotFoundError, match="frame_0001.png"):
        encode_video([frame, tmp_path / "frame_0001.png"], tmp_path / "out.mp4")


def test_cycles_runner_retains_ffmpeg_helper_imports() -> None:
    from sphinxsim.visualization import animation, cycles_runner

    assert cycles_runner.find_ffmpeg_executable is animation.find_ffmpeg_executable
    assert cycles_runner.encode_cycles_video is animation.encode_video


def test_cycles_progress_messages_include_frame_numbers() -> None:
    from sphinxsim.visualization.cycles_runner import _cycles_progress_message

    assert "2/10" in _cycles_progress_message(
        {"event": "frame_started", "frame": 2, "total_frames": 10, "output": "frame.png"}
    )
    assert _cycles_progress_message(
        {"event": "frame_finished", "frame": 10, "total_frames": 10}
    ).endswith("10/10")


def test_encode_cycles_video_runs_ffmpeg_for_sequence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from sphinxsim.visualization.cycles_runner import encode_cycles_video

    frames = []
    for index in range(2):
        frame = tmp_path / f"frame_{index:04d}.png"
        frame.write_bytes(b"png")
        frames.append(frame)
    ffmpeg = tmp_path / "ffmpeg"
    ffmpeg.write_text("#!/bin/sh\nexit 0\n")
    ffmpeg.chmod(0o755)

    captured: list[list[str]] = []

    def fake_run(command, **_kwargs):
        captured.append(list(command))
        Path(command[-1]).write_bytes(b"mp4")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("sphinxsim.visualization.cycles_runner.subprocess.run", fake_run)
    video = tmp_path / "animation.mp4"
    result = encode_cycles_video(frames, video, fps=24, ffmpeg_executable=ffmpeg)

    assert "pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p" in captured[0]
    assert result["file"] == str(video.resolve())
    assert result["frames"] == 2
    assert result["fps"] == 24.0
    assert video.read_bytes() == b"mp4"


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required",
)
@pytest.mark.parametrize("fps", [15, 24, 30, 60])
def test_encode_video_preserves_frame_count(tmp_path: Path, fps: int) -> None:
    from PIL import Image
    from sphinxsim.visualization.animation import encode_video

    frames = []
    for index in range(10):
        frame = tmp_path / f"frame_{index:04d}.png"
        Image.new("RGB", (32, 32), (index * 20, 0, 0)).save(frame)
        frames.append(frame)
    output = tmp_path / "animation.mp4"
    result = encode_video(frames, output, fps=fps)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames,r_frame_rate", "-of", "json", str(output)],
        check=True, text=True, capture_output=True,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    assert int(stream["nb_read_frames"]) == result["frames"] == len(frames)
    assert stream["r_frame_rate"] == f"{fps}/1"
    decoded = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(output), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    )
    pixels = np.frombuffer(decoded.stdout, dtype=np.uint8).reshape((len(frames), 32, 32, 3))
    for index in range(len(frames)):
        assert float(pixels[index, :, :, 0].mean()) == pytest.approx(index * 20, abs=5)


def test_preview_dock_render_menu_preserves_simulation_lifecycle_menu(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
    _ = app

    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    cfg_path = tmp_path / "case.json"
    cfg_dict = _sample_2d_config_dict()
    cfg_path.write_text(json.dumps(cfg_dict, indent=2), encoding="utf-8")
    cfg = SimulationConfig.model_validate(cfg_dict)

    main_win = QtWidgets.QMainWindow()
    runtime = _ShellPreviewRuntime()
    runtime.plotter = SimpleNamespace(
        app_window=main_win,
        clear=lambda: None,
        render=lambda: None,
        camera_position=((1.0, 0.5, 4.0), (1.0, 0.5, 0.0), (0.0, 1.0, 0.0)),
        camera=SimpleNamespace(parallel_projection=True, parallel_scale=0.75, view_angle=30.0),
    )
    runtime._using_background_plotter = True
    runtime._last_config = cfg
    runtime._last_config_path = cfg_path
    runtime._last_shape_bounds = {"WaterBody": ([0.0, 0.0], [0.5, 0.8]), "WallBoundary": ([-0.1, -0.1], [2.1, 1.1])}

    runtime._install_json_editor(
        cfg,
        config_path=cfg_path,
        with_particles=False,
        preview_actions=runtime._preview_menu_actions(),
        simulation_actions=runtime._simulation_properties_actions(),
        render_actions=runtime._render_menu_actions(),
    )

    sim_menu = main_win.findChild(QtWidgets.QMenu, "sphinxsim-simulation-properties-menu")
    preview_menu = main_win.findChild(QtWidgets.QMenu, "sphinxsim-preview-menu")
    render_menu = main_win.findChild(QtWidgets.QMenu, "sphinxsim-render-menu")
    assert sim_menu is not None
    assert len(sim_menu.actions()) == 2
    assert preview_menu is not None
    assert len(preview_menu.actions()) == 2
    assert render_menu is not None
    assert len(render_menu.actions()) == 5
    assert {action.text() for action in render_menu.actions()} >= {
        "Render with Cycles…",
        "Render animation with VTK…",
        "Render animation with Cycles…",
    }

    bundle_dir = tmp_path / "live_preview_bundle"
    exported = runtime.export_or_render_cycles(save_bundle=bundle_dir)
    assert Path(exported["scene_file"]).is_file()
    scene_spec = json.loads(Path(exported["scene_file"]).read_text(encoding="utf-8"))
    assert scene_spec["camera"]["ortho_scale"] == pytest.approx(1.5)
    main_win.close()


def test_cycles_preview_reports_body_overlap_diagnostics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from sphinxsim.visualization import cycles_runner, preview

    class FakeVisualizer:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self._shape_bounds_cache = None

        def _spatial_dim(self) -> int:
            return 2

        def _find_body_overlaps(self, _shape_bounds: dict[str, Any]) -> list[dict[str, Any]]:
            assert self._shape_bounds_cache == {
                "WaterBody": ([0.0, 0.0], [1.0, 1.0]),
            }
            return [
                {
                    "severity": "warning",
                    "body_a": "WaterBody",
                    "body_b": "WallBoundary",
                    "overlap": 0.1,
                    "spacing": 0.2,
                }
            ]

    def fake_export(_config: Any, bundle_dir: Path, **_kwargs: Any) -> dict[str, Any]:
        return {
            "bundle_dir": str(bundle_dir),
            "scene_file": str(bundle_dir / "scene.json"),
            "bodies_rendered": [],
            "meshes_exported": 0,
        }

    monkeypatch.setattr(preview, "ConfigVisualizer", FakeVisualizer)
    monkeypatch.setattr(cycles_runner, "export_cycles_scene_bundle", fake_export)

    result = render_preview_with_cycles(
        object(),
        tmp_path / "case.json",
        project_root=tmp_path,
        shape_bounds={"WaterBody": ([0.0, 0.0], [1.0, 1.0])},
        save_bundle=tmp_path / "bundle",
    )

    assert result["renderer"] == "cycles"
    assert "WaterBody / WallBoundary overlap 0.1 length units" in capsys.readouterr().err


def test_find_blender_resolves_snap_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    from sphinxsim.visualization import cycles_runner

    launcher = Path("/snap/bin/blender")
    executable = Path("/snap/blender/current/blender")
    monkeypatch.delenv("SPHINXSIM_BLENDER_EXECUTABLE", raising=False)
    monkeypatch.setattr(cycles_runner.shutil, "which", lambda _name: "/snap/bin/blender")
    monkeypatch.setattr(cycles_runner.os, "access", lambda _path, _mode: True)
    monkeypatch.setattr(cycles_runner.Path, "is_file", lambda path: path in {launcher, executable})
    monkeypatch.setattr(cycles_runner.Path, "resolve", lambda path: (
        Path("/usr/bin/snap") if path == launcher else path
    ))
    assert cycles_runner.find_blender_executable() == executable


def test_parse_resolution_validation() -> None:
    assert parse_resolution(None) == (1600, 900)
    assert parse_resolution("1920x1080") == (1920, 1080)
    with pytest.raises(ValueError):
        parse_resolution("bad")
    with pytest.raises(ValueError):
        parse_resolution("10x10")


@pytest.mark.skipif(find_blender_executable() is None, reason="Blender binary not installed locally")
def test_live_blender_preview_renders_particles_with_hidden_surfaces(tmp_path: Path) -> None:
    from PIL import Image
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    source = (
        Path(__file__).parent / "test_simulation/test_3d_simulation/cases/dambreak/config.json"
    )
    config = SimulationConfig.model_validate_json(source.read_text())
    particle = tmp_path / "WaterBody_0.vtp"
    _write_ascii_particle_vtp(particle, time_value=0.1, dim=3)
    runtime = _ShellPreviewRuntime()
    runtime._last_config = config
    runtime._last_config_path = source.resolve()
    runtime._last_shape_bounds = {}
    runtime._last_particle_vtps = {"WaterBody": particle}
    runtime._particle_visibility = SimpleNamespace(
        hidden=set(),
        shape_visibility={"shape:WaterBody": True},
        body_geometry_visibility={"surface:WaterBody": False},
    )
    runtime.plotter = SimpleNamespace(
        camera_position=((2.0, 2.0, 2.0), (0.25, 0.25, 0.25), (0.0, 1.0, 0.0)),
        camera=SimpleNamespace(parallel_projection=False, parallel_scale=1.0, view_angle=30.0),
    )
    image_path = tmp_path / "cycles-particles.png"
    result = runtime.export_or_render_cycles(
        screenshot_path=image_path, save_bundle=tmp_path / "bundle",
        samples=4, resolution="320x200", apply_overlay=False,
    )
    scene = json.loads(Path(result["scene_file"]).read_text())
    assert result["bodies_rendered"] == ["WaterBody"]
    assert scene["frames"][0]["particles"][0]["count"] == 4
    pixels = np.asarray(Image.open(image_path).convert("RGB"), dtype=np.int16)
    background = np.median(pixels[:20, :20], axis=(0, 1))
    assert np.count_nonzero(np.max(np.abs(pixels - background), axis=2) > 20) > 20


@pytest.mark.skipif(find_blender_executable() is None, reason="Blender binary not installed locally")
def test_live_blender_cycles_smoke(tmp_path: Path) -> None:
    cfg_file = tmp_path / "case.json"
    cfg_file.write_text(json.dumps(_sample_2d_config_dict(), indent=2), encoding="utf-8")
    out_dir = tmp_path / "run_01" / "output"
    _write_ascii_shape_vtp(out_dir / "ShapeWallBoundary.vtp")
    _write_ascii_particle_vtp(out_dir / "WaterBody_0001.vtp", time_value=0.1)
    out_png = tmp_path / "live_cycles.png"
    res = render_results_with_cycles(
        cfg_file,
        tmp_path / "run_01",
        out_png,
        samples=4,
        resolution="320x200",
        color_by="Velocity",
    )
    assert out_png.is_file()
    assert res["bytes"] > 0
