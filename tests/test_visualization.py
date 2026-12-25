"""Tests for sphinxsim.visualization (annotations, preview, CLI preview command).

PyVista is *not* required for most tests — mesh-building helpers are tested via
a thin stub.  Tests that do require PyVista are skipped automatically when the
library is not installed. Real plotter tests also require the desktop-test opt-in.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
from pathlib import Path

from typing import Any
import copy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.cli import main

# ---------------------------------------------------------------------------
# Helpers / shared fixtures
# ---------------------------------------------------------------------------

_DATA_DIR = Path(__file__).parent / "test_simulation" / "test_2d_simulation" / "cases"
_HEAT_TRANSFER_JSON = _DATA_DIR / "heat_transfer" / "config.json"

requires_desktop = pytest.mark.skipif(
    os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1",
    reason="Real rendering requires a display; Linux CI runs this under Xvfb",
)


def _minimal_fluid_config() -> dict:
    """Minimal valid fluid-dynamics config for 2-D tests."""
    return {
        "simulation_type": "fluid_dynamics",
        "geometries": {
            "system_domain": {"lower_bound": [0.0, 0.0], "upper_bound": [1.0, 1.0]},
            "global_resolution": {"particle_spacing": 0.05},
            "shapes": [
                {
                    "name": "WaterBody",
                    "type": "bounding_box",
                    "lower_bound": [0.0, 0.0],
                    "upper_bound": [0.4, 0.2],
                },
                {
                    "name": "WallBoundary",
                    "type": "bounding_box",
                    "lower_bound": [-0.05, -0.05],
                    "upper_bound": [1.05, 1.05],
                },
            ],
            "oriented_boxes": [
                {
                    "name": "Inlet",
                    "type": "boundary",
                    "center": [0.0, 0.1],
                    "normal": [1.0, 0.0],
                    "radius": 0.1,
                }
            ],
        },
        "particle_generation": {
            "bodies": [
                {"name": "WaterBody"},
                {"name": "WallBoundary", "solid_body": {}},
            ],
            "relaxation_parameters": {"total_iterations": 1},
        },
        "fluid_bodies": [
            {
                "name": "WaterBody",
                "material": {
                    "type": "weakly_compressible_fluid",
                    "density": 1000.0,
                },
            }
        ],
        "solid_bodies": [{"name": "WallBoundary", "material": {"type": "rigid_body"}}],
        "gravity": [0.0, -9.81],
        "fluid_boundary_conditions": [
            {
                "body_name": "WaterBody",
                "oriented_box": "Inlet",
                "type": "emitter",
                "inflow_speed": 1.5,
            }
        ],
        "solver_parameters": {
            "end_time": 1.0,
            "fluid_dynamics": {
                "acoustic_cfl": 0.6,
                "advection_cfl": 0.25,
            },
        },
    }


@pytest.fixture
def fluid_config() -> SimulationConfig:
    return SimulationConfig(**_minimal_fluid_config())


@pytest.fixture
def heat_config() -> SimulationConfig:
    data = json.loads(_HEAT_TRANSFER_JSON.read_text())
    return SimulationConfig(**data)


# ---------------------------------------------------------------------------
# Annotations tests
# ---------------------------------------------------------------------------

def test_particle_scalar_bar_is_reused_when_coloured_frames_update(fluid_config):
    np = pytest.importorskip("numpy")
    pytest.importorskip("vtkmodules.vtkRenderingAnnotation")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    plotter = MagicMock()
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", fluid_config)
    actor = MagicMock()
    controller.actors["WaterBody"] = actor
    controller.colouring["WaterBody"] = "Pressure"
    controller.meshes["WaterBody"] = SimpleNamespace(
        point_data={"Pressure": np.array([0.0, 1.0])},
        field_data={},
    )

    controller._apply_colouring("WaterBody")
    scalar_bar = controller.scalar_bars["WaterBody"]
    controller.meshes["WaterBody"] = SimpleNamespace(
        point_data={"Pressure": np.array([-1.0, 2.0])},
        field_data={},
    )
    controller._apply_colouring("WaterBody")

    assert controller.scalar_bars["WaterBody"] is scalar_bar
    plotter.renderers[0].AddActor.assert_called_once_with(scalar_bar)
    plotter.renderers[0].RemoveActor.assert_not_called()


@requires_desktop
def test_particle_sphere_splats_render_and_survive_actor_replacement(fluid_config):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    fluid_config.geometries.global_resolution.particle_spacing = 0.2
    mesh = pv.PolyData(np.array([[-0.2, 0, 0], [0.2, 0, 0]]))
    mesh.point_data["Pressure"] = [0.0, 1.0]
    plotter = pv.Plotter(off_screen=True, window_size=(400, 400))
    plotter.set_background("black")
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", fluid_config)
    try:
        actor = plotter.add_mesh(mesh, name="particles", color="white", style="points", point_size=5)
        controller.add_actor("WaterBody", actor, mesh, initialized=True)
        original_mapper = actor.GetMapper()
        plotter.camera_position = [(0, 0, 3), (0, 0, 0), (0, 1, 0)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 0.5
        plotter.show(auto_close=False)
        points_image = plotter.screenshot(return_img=True)

        controller.set_sphere_splats("WaterBody", True)
        assert actor.GetMapper().GetClassName() == "vtkOpenGLPointGaussianMapper"
        assert actor.GetMapper().GetScaleFactor() == pytest.approx(0.1)
        splats_image = plotter.screenshot(return_img=True)
        assert np.count_nonzero(np.any(splats_image > 10, axis=2)) > (
            2 * np.count_nonzero(np.any(points_image > 10, axis=2))
        )

        controller.set_clip_plane("WaterBody", (0, 0, 0), (1, 0, 0))
        controller.set_clipping("WaterBody", True)
        clipped_image = plotter.screenshot(return_img=True)
        assert actor.GetMapper().GetInput().GetNumberOfPoints() == 1
        assert 0 < np.count_nonzero(np.any(clipped_image > 10, axis=2)) < (
            np.count_nonzero(np.any(splats_image > 10, axis=2))
        )
        controller.set_clipping("WaterBody", False)

        controller.set_colour("WaterBody", "Pressure")
        coloured = plotter.screenshot(return_img=True)[100:300, 50:350, :3].astype(float)
        assert np.any((coloured[:, :, 0] > 1.4 * coloured[:, :, 2]) & (coloured[:, :, 0] > 30))
        assert np.any((coloured[:, :, 2] > 1.4 * coloured[:, :, 0]) & (coloured[:, :, 2] > 30))
        controller.set_visible("WaterBody", False)
        replacement = plotter.add_mesh(mesh.copy(), name="particles", color="white", style="points")
        controller.add_actor("WaterBody", replacement, replacement.GetMapper().GetInput(), initialized=True)
        assert replacement.GetMapper().GetClassName() == "vtkOpenGLPointGaussianMapper"
        assert replacement.GetMapper().GetScalarVisibility()
        assert not replacement.GetVisibility()
        controller.set_sphere_splats("WaterBody", False)
        assert replacement.GetMapper().GetClassName() != "vtkOpenGLPointGaussianMapper"
        assert replacement.GetMapper().GetScalarVisibility()
        assert not replacement.GetVisibility()

        controller.set_scene("new-run", fluid_config)
        assert not controller.sphere_splats
        assert original_mapper.GetClassName() != "vtkOpenGLPointGaussianMapper"
    finally:
        plotter.close()


@requires_desktop
@pytest.mark.parametrize("splats", [False, True])
@pytest.mark.parametrize("colour", [False, True])
def test_particle_transparency_changes_rendered_opacity(fluid_config, splats, colour):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    fluid_config.geometries.global_resolution.particle_spacing = 0.2
    mesh = pv.PolyData(np.array([[-0.2, 0, 0], [0.2, 0, 0]]))
    mesh.point_data["Pressure"] = [0.0, 1.0]
    plotter = pv.Plotter(off_screen=True, window_size=(400, 400))
    plotter.set_background("black")
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", fluid_config)
    try:
        actor = plotter.add_mesh(mesh, name="particles", color="white", style="points", point_size=10)
        controller.add_actor("WaterBody", actor, mesh, initialized=True)
        if splats:
            controller.set_sphere_splats("WaterBody", True)
        if colour:
            controller.set_colour("WaterBody", "Pressure")
        plotter.camera_position = [(0, 0, 3), (0, 0, 0), (0, 1, 0)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 0.5
        plotter.show(auto_close=False)
        assert actor.GetProperty().GetOpacity() == pytest.approx(0.95)
        transparent = plotter.screenshot(return_img=True)[100:300, 50:350]
        controller.set_opaque("WaterBody", True)
        assert actor.GetProperty().GetOpacity() == pytest.approx(1.0)
        opaque = plotter.screenshot(return_img=True)[100:300, 50:350]
        assert np.any(opaque > transparent)
        controller.set_opaque("WaterBody", False)
        assert actor.GetProperty().GetOpacity() == pytest.approx(0.95)
    finally:
        plotter.close()


def test_particle_sphere_splat_spacing_estimate_and_invalid_cloud(fluid_config):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from sphinxsim.visualization.particle_visibility import _sphere_splat_radius

    fluid_config.geometries.global_resolution.particle_spacing = None
    mesh = pv.PolyData(np.array([[0, 0, 0], [0, 1, 0], [1, 0, 0], [1, 1, 0]], dtype=float))
    assert _sphere_splat_radius(mesh, fluid_config) == pytest.approx(0.25)
    point = pv.PolyData(np.array([[0, 0, 0]], dtype=float))
    with pytest.raises(ValueError, match="Cannot estimate particle spacing"):
        _sphere_splat_radius(point, fluid_config)


def test_particle_sphere_splat_radius_uses_solid_body_refinement(fluid_config):
    from sphinxsim.visualization.particle_visibility import _sphere_splat_radius

    fluid_config.geometries.global_resolution.particle_spacing = 0.025
    wall = next(
        body for body in fluid_config.particle_generation.bodies
        if body.name == "WallBoundary"
    )
    wall.solid_body = {"refinement_to_global": 2.0}

    assert _sphere_splat_radius(SimpleNamespace(), fluid_config, "WallBoundary") == pytest.approx(
        0.00625
    )
    assert _sphere_splat_radius(SimpleNamespace(), fluid_config, "WaterBody") == pytest.approx(
        0.0125
    )


def test_heat_transfer_sphere_splats_use_shared_characteristic_resolution(heat_config):
    from sphinxsim.visualization.particle_visibility import _sphere_splat_radius

    fluid_radius = _sphere_splat_radius(SimpleNamespace(), heat_config, "WaterBody")
    wall_radius = _sphere_splat_radius(SimpleNamespace(), heat_config, "WallBoundary")

    assert fluid_radius == pytest.approx(0.008)
    assert wall_radius == pytest.approx(fluid_radius)


def test_particle_clipping_is_independent_and_survives_actor_replacement(fluid_config):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    mesh = pv.PolyData(np.array([[-1.0, 0, 0], [1.0, 0, 0]], dtype=float))

    def actor_for(data):
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(data)
        actor = vtkActor()
        actor.SetMapper(mapper)
        return actor

    plotter = SimpleNamespace(render=MagicMock())
    controller = ParticleVisibility(plotter)
    controller._update_legend = MagicMock()
    controller.set_scene("run", fluid_config)
    geometry_clipping = []
    controller.body_geometry_available = {"WaterBody"}
    controller.body_geometry_clipping = {"WaterBody": False}
    controller.body_geometry_clipping_callback = (
        lambda body, enabled, origin, normal, inverted: geometry_clipping.append(
            (body, enabled, origin, normal, inverted)
        )
    )
    water = actor_for(mesh)
    wall = actor_for(mesh.copy())
    controller.add_actor("WaterBody", water, mesh, initialized=True)
    controller.add_actor("WallBoundary", wall, mesh, initialized=True)

    controller.set_clip_plane(
        "WaterBody", (0.25, 0.0, 0.0), (2.0, 0.0, 0.0), inverted=True
    )
    controller.set_clipping("WaterBody", True)
    clipped_water = water.GetMapper().GetInput()
    assert clipped_water.GetNumberOfPoints() == 1
    assert clipped_water.GetPoint(0) == pytest.approx((1.0, 0.0, 0.0))
    assert wall.GetMapper().GetInput().GetNumberOfPoints() == 2
    with pytest.raises(ValueError, match="finite, non-zero length"):
        controller.set_clip_plane("WallBoundary", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))

    controller.set_sphere_splats("WaterBody", True)
    assert water.GetMapper().GetInput().GetNumberOfPoints() == 1
    replacement = actor_for(mesh.copy())
    controller.add_actor("WaterBody", replacement, mesh, initialized=True)
    assert replacement.GetMapper().GetInput().GetNumberOfPoints() == 1

    controller.set_body_geometry_clipping("WaterBody", True)
    controller.set_clip_plane(
        "WaterBody", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), inverted=False
    )
    assert geometry_clipping == [
        ("WaterBody", True, (0.25, 0.0, 0.0), (1.0, 0.0, 0.0), True),
        ("WaterBody", True, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), False),
    ]
    controller.set_scene("next-run", fluid_config)
    assert not controller.clipped_bodies
    assert replacement.GetMapper().GetInput().GetNumberOfPoints() == 2


@requires_desktop
def test_particle_clip_plane_changes_rendered_point_cloud(fluid_config):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    mesh = pv.PolyData(np.array([[-0.5, 0, 0], [0.5, 0, 0]], dtype=float))
    plotter = pv.Plotter(off_screen=True, window_size=(400, 400))
    plotter.set_background("black")
    controller = ParticleVisibility(plotter)
    controller._update_legend = lambda: None
    controller.set_scene("run", fluid_config)
    try:
        actor = plotter.add_mesh(mesh, color="white", style="points", point_size=20)
        controller.add_actor("WaterBody", actor, mesh)
        plotter.camera_position = [(0, 0, 3), (0, 0, 0), (0, 1, 0)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 1
        plotter.show(auto_close=False)
        before = plotter.screenshot(return_img=True)

        controller.set_clip_plane("WaterBody", (0, 0, 0), (1, 0, 0))
        controller.set_clipping("WaterBody", True)
        after = plotter.screenshot(return_img=True)

        before_pixels = np.count_nonzero(np.any(before > 10, axis=2))
        after_pixels = np.count_nonzero(np.any(after > 10, axis=2))
        assert 0 < after_pixels < before_pixels
    finally:
        plotter.close()


@requires_desktop
def test_particle_splat_invalid_frame_falls_back_and_recovers(fluid_config, caplog):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    fluid_config.geometries.global_resolution.particle_spacing = None
    valid = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
    invalid = pv.PolyData(np.array([[0, 0, 0]], dtype=float))
    plotter = pv.Plotter(off_screen=True)
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", fluid_config)
    try:
        actor = plotter.add_mesh(invalid, name="particles", color="blue", style="points")
        controller.add_actor("WaterBody", actor, invalid)
        with pytest.raises(ValueError, match="Cannot estimate particle spacing"):
            controller.set_sphere_splats("WaterBody", True)
        assert not controller.sphere_splats

        actor = plotter.add_mesh(valid, name="particles", color="blue", style="points")
        controller.add_actor("WaterBody", actor, valid)
        controller.set_sphere_splats("WaterBody", True)
        actor = plotter.add_mesh(invalid, name="particles", color="blue", style="points")
        controller.add_actor("WaterBody", actor, invalid)
        assert actor.GetMapper().GetClassName() != "vtkOpenGLPointGaussianMapper"
        assert "showing points" in caplog.text
        assert controller.sphere_splats == {"WaterBody"}
        actor = plotter.add_mesh(valid, name="particles", color="blue", style="points")
        controller.add_actor("WaterBody", actor, valid)
        assert actor.GetMapper().GetClassName() == "vtkOpenGLPointGaussianMapper"
    finally:
        plotter.close()


@requires_desktop
def test_particle_splat_selection_survives_live_and_replay(fluid_config, tmp_path):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from sphinxsim.results import ResultCatalog
    from sphinxsim.visualization.live_particles import refresh_particle_actors
    from sphinxsim.visualization.particle_visibility import ParticleVisibility
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    mesh = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
    mesh.point_data["Pressure"] = [0.0, 1.0]
    mesh.field_data["TimeValue"] = [0.0]
    first = tmp_path / "WaterBody_0000.vtp"
    second = tmp_path / "WaterBody_0001.vtp"
    mesh.save(first, binary=False)
    plotter = pv.Plotter(off_screen=True)
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", fluid_config)
    versions = {}
    colours = {"WaterBody": "blue"}
    try:
        refresh_particle_actors(plotter, tmp_path, colours, versions, ResultCatalog(), controller)
        controller.set_sphere_splats("WaterBody", True)
        controller.set_colour("WaterBody", "Pressure")
        controller.set_palette("WaterBody", "Viridis")
        controller.set_opaque("WaterBody", True)
        mesh.field_data["TimeValue"] = [1.0]
        mesh.save(second, binary=False)
        refresh_particle_actors(plotter, tmp_path, colours, versions, ResultCatalog(), controller)
        assert controller.actors["WaterBody"].GetMapper().GetClassName() == "vtkOpenGLPointGaussianMapper"
        assert controller.actors["WaterBody"].GetMapper().GetScalarVisibility()
        assert controller.actors["WaterBody"].GetProperty().GetOpacity() == pytest.approx(1.0)
        assert controller.actors["WaterBody"].GetMapper().GetLookupTable().GetColor(0) == pytest.approx(
            (0.267, 0.005, 0.329)
        )

        runtime = _ShellPreviewRuntime()
        runtime.plotter = plotter
        runtime._particle_visibility = controller
        runtime._live_output_dir = tmp_path
        runtime._live_particle_colours = colours
        runtime._live_replay_mode = True
        runtime._live_playback_queue = [(0, {"WaterBody": first})]
        runtime._refresh_live_particles()
        assert controller.actors["WaterBody"].GetMapper().GetClassName() == "vtkOpenGLPointGaussianMapper"
        assert controller.actors["WaterBody"].GetMapper().GetScalarVisibility()
        assert controller.actors["WaterBody"].GetProperty().GetOpacity() == pytest.approx(1.0)
        assert controller.palettes[("Pressure", False)] == "Viridis"
        controller.set_scene("new-run", fluid_config)
        replacement = plotter.add_mesh(mesh, name="particles", style="points", opacity=1.0)
        controller.add_actor("WaterBody", replacement, mesh, initialized=True)
        assert replacement.GetProperty().GetOpacity() == pytest.approx(0.95)
        assert not controller.opaque_bodies
        assert not controller.palettes
    finally:
        plotter.close()


@requires_desktop
def test_particle_threshold_filters_scalar_range_and_clears(fluid_config):
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    mesh = pv.PolyData(
        np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0], [3, 0, 0]], dtype=float)
    )
    mesh.point_data["Pressure"] = [0.0, 1.0, 2.0, 3.0]
    mesh.point_data["Velocity"] = [
        [0.0, 1.0],
        [1.0, 0.0],
        [2.0, 0.0],
        [3.0, 0.0],
    ]
    plotter = pv.Plotter(off_screen=True)
    controller = ParticleVisibility(plotter)
    controller.set_scene("threshold-run", fluid_config)
    try:
        actor = plotter.add_mesh(mesh, name="particle-preview-WaterBody", style="points")
        controller.add_actor("WaterBody", actor, mesh, initialized=True)

        assert controller.thresholdable_fields("WaterBody") == {"Pressure": (0.0, 3.0)}
        controller.set_threshold("WaterBody", "Pressure", 1.0, 2.0)
        filtered = actor.GetMapper().GetInput()
        assert filtered.GetNumberOfPoints() == 2
        assert np.asarray(filtered.points)[:, 0].tolist() == [1.0, 2.0]
        assert np.asarray(filtered.point_data["Pressure"]).tolist() == [1.0, 2.0]

        controller.set_clip_plane("WaterBody", (1.5, 0.0, 0.0), (1.0, 0.0, 0.0))
        controller.set_clipping("WaterBody", True)
        assert actor.GetMapper().GetInput().GetNumberOfPoints() == 1
        controller.set_clipping("WaterBody", False)
        assert actor.GetMapper().GetInput().GetNumberOfPoints() == 2

        controller.clear_threshold("WaterBody")
        assert actor.GetMapper().GetInput().GetNumberOfPoints() == 4
        with pytest.raises(ValueError, match="minimum must not exceed"):
            controller.set_threshold("WaterBody", "Pressure", 3.0, 1.0)
    finally:
        plotter.close()


@requires_desktop
def test_particle_rescale_ranges_persist_across_frames_and_reset_with_scene(fluid_config):
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    plotter = pv.Plotter(off_screen=True)
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", fluid_config)
    try:
        first = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
        first.point_data["Pressure"] = [-2.0, 4.0]
        first.field_data["ScalingReference_Pressure"] = [10.0]
        actor = plotter.add_mesh(first, color="red")
        controller.add_actor("WaterBody", actor, first, initialized=True)
        controller.set_colour("WaterBody", "Pressure")
        assert actor.GetMapper().GetScalarRange() == pytest.approx((-10, 10))
        controller.rescale_to_current_range("WaterBody")
        assert actor.GetMapper().GetScalarRange() == pytest.approx((-2, 4))

        updated = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
        updated.point_data["Pressure"] = [-100.0, 100.0]
        actor = plotter.add_mesh(updated, color="red")
        controller.add_actor("WaterBody", actor, updated, initialized=True)
        assert actor.GetMapper().GetScalarRange() == pytest.approx((-2, 4))

        controller.set_prescribed_range("WaterBody", -1.5, 3.5)
        assert actor.GetMapper().GetScalarRange() == pytest.approx((-1.5, 3.5))
        later = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
        later.point_data["Pressure"] = [-5.0, 5.0]
        actor = plotter.add_mesh(later, color="red")
        controller.add_actor("WaterBody", actor, later, initialized=True)
        assert actor.GetMapper().GetScalarRange() == pytest.approx((-1.5, 3.5))

        with pytest.raises(ValueError, match="minimum color range"):
            controller.set_prescribed_range("WaterBody", 3.5, -1.5)
        assert actor.GetMapper().GetScalarRange() == pytest.approx((-1.5, 3.5))
        controller.set_scene("new-config", fluid_config)
        assert not controller.rescale_ranges
        assert not controller.rescale_modes
    finally:
        plotter.close()


@requires_desktop
def test_particle_palette_is_shared_by_variable_and_representation(fluid_config):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    mesh = pv.PolyData(np.array([[-0.2, 0, 0], [0.2, 0, 0]]))
    mesh.point_data["Pressure"] = [0.0, 1.0]
    mesh.point_data["Velocity"] = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]
    plotter = pv.Plotter(off_screen=True, window_size=(400, 400))
    plotter.set_background("black")
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", fluid_config)
    try:
        for body in ("WaterBody", "WallBoundary"):
            actor = plotter.add_mesh(mesh.copy(), name=body, color="white", style="points", point_size=10)
            controller.add_actor(body, actor, actor.GetMapper().GetInput(), initialized=True)
            controller.set_colour(body, "Pressure")
        assert controller.scalar_bars["WaterBody"] is controller.scalar_bars["WallBoundary"]
        assert controller.scalar_bars["WaterBody"].GetTitle() == "Pressure"
        water = controller.actors["WaterBody"]
        wall = controller.actors["WallBoundary"]
        wall.SetPosition(0, 0.5, 0)
        plotter.camera_position = [(0, 0, 3), (0, 0, 0), (0, 1, 0)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 0.5
        plotter.show(auto_close=False)
        before = plotter.screenshot(return_img=True)[180:220, 100:300]
        assert water.GetMapper().GetLookupTable().GetColor(0) == pytest.approx((0.23, 0.30, 0.75))
        controller.set_palette("WaterBody", "Viridis")
        after = plotter.screenshot(return_img=True)[180:220, 100:300]
        assert np.any(before != after)
        assert water.GetMapper().GetLookupTable().GetColor(0) == pytest.approx((0.267, 0.005, 0.329))
        assert wall.GetMapper().GetLookupTable().GetColor(0) == pytest.approx((0.267, 0.005, 0.329))
        assert controller.scalar_bars["WaterBody"].GetLookupTable() == water.GetMapper().GetLookupTable()
        controller.set_sphere_splats("WaterBody", True)
        rgba = controller.meshes["WaterBody"].point_data["_sphinxsim_colour_Pressure_rgba"]
        assert rgba[0, :3] / 255.0 == pytest.approx((0.267, 0.005, 0.329), abs=0.005)
        controller.set_colour("WaterBody", "Velocity")
        assert water.GetMapper().GetLookupTable().GetColor(0) == pytest.approx((0.23, 0.30, 0.75))
        controller.set_palette("WaterBody", "Grayscale")
        assert water.GetMapper().GetLookupTable().GetColor(0) == pytest.approx((0, 0, 0))
        assert water.GetMapper().GetLookupTable().GetColor(1) == pytest.approx((1, 1, 1))
        controller.set_colour("WaterBody", None)
        controller.set_colour("WaterBody", "Pressure")
        assert controller.palettes[("Pressure", False)] == "Viridis"
        assert water.GetMapper().GetLookupTable().GetColor(0) == pytest.approx((0.267, 0.005, 0.329))
        water_mesh = controller.meshes["WaterBody"]
        controller.set_scene("run", fluid_config)
        controller.add_actor("WaterBody", water, water_mesh, initialized=True)
        assert water.GetMapper().GetLookupTable().GetColor(0) == pytest.approx((0.267, 0.005, 0.329))
        with pytest.raises(ValueError, match="Unknown particle color palette"):
            controller.set_palette("WaterBody", "invalid")
    finally:
        plotter.close()


@requires_desktop
def test_particle_variable_palette_and_range_share_by_name_and_type(fluid_config):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    plotter = pv.Plotter(off_screen=True)
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", fluid_config)
    try:
        meshes = {
            "WaterBody": ([-2.0, 1.0], 4.0),
            "WallBoundary": ([-8.0, 6.0], 10.0),
        }
        for body, (values, reference) in meshes.items():
            mesh = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
            mesh.point_data["Pressure"] = values
            mesh.field_data["ScalingReference_Pressure"] = [reference]
            actor = plotter.add_mesh(mesh, name=body, color="white")
            controller.add_actor(body, actor, mesh, initialized=True)
            controller.set_colour(body, "Pressure")

        vector = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
        vector.point_data["Pressure"] = [[0.0, 0.0], [3.0, 4.0]]
        vector.field_data["ScalingReference_Pressure"] = [20.0]
        vector_actor = plotter.add_mesh(vector, name="VectorBody", color="white")
        controller.add_actor("VectorBody", vector_actor, vector, initialized=True)
        controller.set_colour("VectorBody", "Pressure")
        assert set(controller._all_scalar_bars()) == {
            ("Pressure", False),
            ("Pressure", True),
        }

        water = controller.actors["WaterBody"]
        wall = controller.actors["WallBoundary"]
        assert water.GetMapper().GetScalarRange() == pytest.approx((-10.0, 10.0))
        assert wall.GetMapper().GetScalarRange() == pytest.approx((-10.0, 10.0))
        assert vector_actor.GetMapper().GetScalarRange() == pytest.approx((0.0, 20.0))

        controller.set_palette("WaterBody", "Viridis")
        assert controller.palettes[("Pressure", False)] == "Viridis"
        assert water.GetMapper().GetLookupTable().GetColor(-10) == pytest.approx((0.267, 0.005, 0.329))
        assert wall.GetMapper().GetLookupTable().GetColor(-10) == pytest.approx((0.267, 0.005, 0.329))
        controller.set_palette("VectorBody", "Grayscale")
        assert controller.palettes[("Pressure", True)] == "Grayscale"
        assert vector_actor.GetMapper().GetLookupTable().GetColor(0) == pytest.approx((0.0, 0.0, 0.0))

        controller.rescale_to_current_range("WaterBody")
        assert controller.rescale_ranges[("Pressure", False)] == pytest.approx((-8.0, 6.0))
        assert water.GetMapper().GetScalarRange() == pytest.approx((-8.0, 6.0))
        assert wall.GetMapper().GetScalarRange() == pytest.approx((-8.0, 6.0))
        assert vector_actor.GetMapper().GetScalarRange() == pytest.approx((0.0, 20.0))
        controller.set_prescribed_range("WallBoundary", -3.0, 7.0)
        assert water.GetMapper().GetScalarRange() == pytest.approx((-3.0, 7.0))
        assert wall.GetMapper().GetScalarRange() == pytest.approx((-3.0, 7.0))
        assert vector_actor.GetMapper().GetScalarRange() == pytest.approx((0.0, 20.0))
    finally:
        plotter.close()


class TestBodyLabel:
    def test_fluid_body_label_includes_density(self, fluid_config):
        from sphinxsim.visualization.annotations import body_label

        label = body_label("WaterBody", fluid_config)
        assert "Fluid: WaterBody" in label
        assert "1000.0" in label


    def test_fluid_body_label_omits_sound_speed(self, fluid_config):
        from sphinxsim.visualization.annotations import body_label

        label = body_label("WaterBody", fluid_config)
        assert "c=" not in label

    def test_solid_body_label(self, fluid_config):
        from sphinxsim.visualization.annotations import body_label

        label = body_label("WallBoundary", fluid_config)
        assert "Solid: WallBoundary" in label
        assert "rigid" in label

    def test_unknown_body_returns_name(self, fluid_config):
        from sphinxsim.visualization.annotations import body_label

        label = body_label("NonExistent", fluid_config)
        assert label == "NonExistent"

    def test_thermal_boundary_shown_in_fluid_label(self, heat_config):
        from sphinxsim.visualization.annotations import body_label

        # WaterBody in heat_transfer has thermal_properties
        label = body_label("WaterBody", heat_config)
        assert "Fluid: WaterBody" in label


class TestPreviewMaterialInformation:
    def _config(self, *materials):
        bodies = [
            SimpleNamespace(name=f"GranularBody{index}", material=material)
            for index, material in enumerate(materials, start=1)
        ]
        return SimpleNamespace(continuum_bodies=bodies)

    def test_formats_continuum_material_units_and_angle(self):
        from sphinxsim.config.schemas import MaterialConfig, MaterialType
        from sphinxsim.visualization.annotations import collect_preview_body_information

        material = MaterialConfig(
            type=MaterialType.GENERAL_CONTINUUM,
            density=2040.0,
            sound_speed=100.0,
            youngs_modulus=1.0e6,
            poisson_ratio=0.3,
            friction_angle=math.radians(30.0),
            cohesion=1500.0,
        )
        info = collect_preview_body_information(self._config(material))[0]

        assert info["density"] == "2040 kg/m³"
        assert info["friction_angle"] == "30.0°"
        assert info["cohesion"] == "1.5 kPa"

    def test_missing_friction_angle_and_cohesion_are_safe(self):
        from sphinxsim.config.schemas import MaterialConfig, MaterialType
        from sphinxsim.visualization.annotations import collect_preview_body_information

        material = MaterialConfig(
            type=MaterialType.GENERAL_CONTINUUM,
            density=2040.0,
            sound_speed=100.0,
            youngs_modulus=1.0e6,
            poisson_ratio=0.3,
        )
        info = collect_preview_body_information(self._config(material))[0]

        assert info["friction_angle"] == "—"
        assert info["cohesion"] == "—"

    def test_multiple_continuum_bodies_remain_separate(self):
        from sphinxsim.config.schemas import MaterialConfig, MaterialType
        from sphinxsim.visualization.annotations import collect_preview_body_information

        materials = [
            MaterialConfig(
                type=MaterialType.GENERAL_CONTINUUM,
                density=1800.0,
                sound_speed=100.0,
                youngs_modulus=1.0e6,
                poisson_ratio=0.3,
            ),
            MaterialConfig(
                type=MaterialType.GENERAL_CONTINUUM,
                density=2200.0,
                sound_speed=100.0,
                youngs_modulus=1.0e6,
                poisson_ratio=0.3,
            ),
        ]
        info = collect_preview_body_information(self._config(*materials))

        assert [item["name"] for item in info] == ["GranularBody1", "GranularBody2"]
        assert [item["density"] for item in info] == ["1800 kg/m³", "2200 kg/m³"]

    def test_plastic_continuum_shows_dilatancy_but_j2_does_not(self):
        from sphinxsim.config.schemas import MaterialConfig, MaterialType
        from sphinxsim.visualization.annotations import collect_preview_body_information

        plastic = MaterialConfig(
            type=MaterialType.PLASTIC_CONTINUUM,
            density=2040.0,
            youngs_modulus=5.8e6,
            poisson_ratio=0.3,
            friction_angle=math.radians(30.0),
            dilatancy_angle=math.radians(8.0),
            cohesion=0.0,
        )
        j2 = MaterialConfig(
            type=MaterialType.J2_PLASTICITY,
            density=2040.0,
            sound_speed=48.0,
            youngs_modulus=5.8e6,
            poisson_ratio=0.3,
            yield_stress=1000.0,
            hardening_modulus=200.0,
        )
        plastic_rows = dict(collect_preview_body_information(self._config(plastic))[0]["rows"])
        j2_rows = dict(collect_preview_body_information(self._config(j2))[0]["rows"])

        assert plastic_rows["Dilatancy angle"] == "8.0°"
        expected_sound_speed = math.sqrt(5.8e6 / (2040.0 * 3.0 * (1.0 - 2.0 * 0.3)))
        assert plastic_rows["Sound speed"] == f"{expected_sound_speed:g} m/s"
        assert "Yield stress" not in plastic_rows
        assert "Dilatancy angle" not in j2_rows
        assert "Friction angle" not in j2_rows
        assert j2_rows["Yield stress"] == "1 kPa" or j2_rows["Yield stress"] == "1000 Pa"

    def test_plastic_continuum_displays_explicit_sound_speed_override(self):
        from sphinxsim.config.schemas import MaterialConfig, MaterialType
        from sphinxsim.visualization.annotations import collect_preview_body_information

        material = MaterialConfig(
            type=MaterialType.PLASTIC_CONTINUUM,
            density=2040.0,
            sound_speed=42.0,
            youngs_modulus=5.8e6,
            poisson_ratio=0.3,
            friction_angle=math.radians(30.0),
        )

        rows = dict(collect_preview_body_information(self._config(material))[0]["rows"])
        assert rows["Sound speed"] == "42 m/s"

    def test_particle_spacing_is_displayed_from_global_resolution(self):
        from sphinxsim.visualization.annotations import particle_resolution_label

        config = SimpleNamespace(
            geometries=SimpleNamespace(
                global_resolution=SimpleNamespace(particle_spacing=0.002)
            )
        )
        assert particle_resolution_label(config) == ("Particle spacing", "0.002 m")


class TestPreviewLegend:
    def test_geometry_legend_names_each_configured_body(self, fluid_config):
        from sphinxsim.visualization.preview import _legend_entries_for_config

        entries = _legend_entries_for_config(fluid_config)
        labels = [label for label, _ in entries]

        expected_names = {
            *(body.name for body in fluid_config.fluid_bodies),
            *(body.name for body in fluid_config.solid_bodies),
            *(body.name for body in fluid_config.continuum_bodies),
        }
        assert set(labels) == expected_names
        assert len(labels) == len(expected_names)

    def test_particle_legend_colours_and_hit_testing_follow_configured_order(
        self, fluid_config
    ):
        from sphinxsim.visualization.particle_visibility import ParticleVisibility
        from sphinxsim.visualization.preview import (
            _body_colour,
            _ordered_body_names,
        )

        config = fluid_config

        class Coordinate:
            def __init__(self, value):
                self.value = value

            def GetComputedDoubleDisplayValue(self, _renderer):
                return self.value

        class Legend:
            def __init__(self):
                self.colours = {}

            def GetPositionCoordinate(self):
                return Coordinate((0.0, 0.0))

            def GetPosition2Coordinate(self):
                return Coordinate((100.0, 100.0))

            def GetPadding(self):
                return 0.0

            def SetEntryColor(self, index, *colour):
                self.colours[index] = colour

        controller = ParticleVisibility(MagicMock())
        controller.config = config
        controller.bodies = {"WallBoundary", "WaterBody"}
        controller.hidden.add("WallBoundary")
        controller.legend = Legend()

        ordered_names = _ordered_body_names(config, controller.bodies)
        assert ordered_names == ["WaterBody", "WallBoundary"]

        controller._update_legend_colours()
        assert controller.legend.colours[0] == _body_colour("WaterBody", config)
        assert controller.legend.colours[1] == pytest.approx(
            tuple(
                component * 0.75
                for component in _body_colour("WallBoundary", config)
            )
        )

        assert controller.body_at(50.0, 75.0) == "WaterBody"

        controller.body_colours["WaterBody"] = (1.0, 0.0, 0.0)
        controller._update_legend_colours()
        assert controller.legend.colours[0] == (1.0, 0.0, 0.0)
        assert controller.body_at(50.0, 25.0) == "WallBoundary"

    def test_multiple_fluid_bodies_have_distinct_render_and_legend_colours(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import (
            ConfigVisualizer,
            _body_colour,
            _legend_entries_for_config,
        )

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        second_body = copy.deepcopy(data["fluid_bodies"][0])
        second_body["name"] = "AirBody"
        second_body["material"]["density"] = 1.0
        data["fluid_bodies"].append(second_body)
        data["geometries"]["shapes"].append(
            {
                "name": "AirBody",
                "type": "bounding_box",
                "lower_bound": [0.5, 0.1],
                "upper_bound": [0.9, 0.4],
            }
        )
        data["particle_generation"]["bodies"].append({"name": "AirBody"})
        config = SimulationConfig.model_validate(data)

        water_colour = _body_colour("WaterBody", config)
        air_colour = _body_colour("AirBody", config)
        assert water_colour != air_colour

        entries = _legend_entries_for_config(config)
        assert ("WaterBody", water_colour) in entries
        assert ("AirBody", air_colour) in entries
        particle_entries = _legend_entries_for_config(
            config, {"WaterBody", "AirBody"}
        )
        assert particle_entries == [
            ("WaterBody", water_colour),
            ("AirBody", air_colour),
        ]

        visualizer = ConfigVisualizer(config, tmp_path, off_screen=True)
        visualizer._shape_bounds_cache = {
            "WaterBody": ([0.0, 0.0], [0.4, 0.2]),
            "AirBody": ([0.5, 0.1], [0.9, 0.4]),
            "WallBoundary": ([-0.05, -0.05], [1.05, 1.05]),
        }
        fake_plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            visualizer._populate_plotter(fake_plotter, vtp_dir=None)

        body_meshes = {
            call["label"]: call["color"]
            for call in fake_plotter.mesh_calls
            if call.get("label") in {"WaterBody", "AirBody"}
        }
        assert body_meshes == {
            "WaterBody": water_colour,
            "AirBody": air_colour,
        }

    def test_fluid_body_palette_does_not_repeat_after_six_bodies(self, fluid_config):
        from sphinxsim.visualization.preview import _body_colour

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        template_body = copy.deepcopy(data["fluid_bodies"][0])
        for index in range(1, 8):
            name = f"FluidBody{index}"
            body = copy.deepcopy(template_body)
            body["name"] = name
            data["fluid_bodies"].append(body)
            data["geometries"]["shapes"].append(
                {
                    "name": name,
                    "type": "bounding_box",
                    "lower_bound": [float(index), 0.0],
                    "upper_bound": [float(index) + 0.5, 0.5],
                }
            )
            data["particle_generation"]["bodies"].append({"name": name})

        config = SimulationConfig.model_validate(data)
        colours = [_body_colour(body.name, config) for body in config.fluid_bodies]

        assert len(set(colours)) == len(colours)


class TestPreviewGeometryFailure:
    def test_default_shape_has_no_preview_geometry(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["geometries"]["shapes"][0] = {
            "name": "WaterBody",
            "type": "default",
        }
        config = SimulationConfig.model_validate(data)
        visualizer = ConfigVisualizer(config, tmp_path, off_screen=True)
        visualizer._shape_bounds_cache = {
            "WaterBody": ([-1e300, -1e300], [1e300, 1e300]),
            "WallBoundary": ([-0.05, -0.05], [1.05, 1.05]),
        }

        assert visualizer._load_shape_mesh(
            config.geometries.shapes[0], vtp_dir=None, config=config
        ) is None
        assert visualizer._filter_non_geometry_bounds(
            visualizer._shape_bounds_cache
        ) == {
            "WallBoundary": ([-0.05, -0.05], [1.05, 1.05]),
        }
        lower, upper = visualizer._scene_extent(2)
        assert lower == pytest.approx([-0.105, -0.105])
        assert upper == pytest.approx([1.105, 1.105])

        vtp_dir = tmp_path / "vtp"
        vtp_dir.mkdir()
        (vtp_dir / "ShapeInlet.vtp").touch()
        visualizer._ensure_shape_geometry_available(vtp_dir=vtp_dir)
        assert visualizer._missing_shape_geometry == []

        plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            visualizer._populate_plotter(plotter, vtp_dir=vtp_dir)
        assert all(call.get("label") != "WaterBody" for call in plotter.mesh_calls)
        assert any(call.get("label") == "WallBoundary" for call in plotter.mesh_calls)

    def test_preview_fails_when_configured_shapes_have_no_native_geometry(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        with pytest.raises(RuntimeError, match="WaterBody, WallBoundary"):
            visualizer._ensure_shape_geometry_available(vtp_dir=None)

        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            visualizer._populate_plotter(_FakePlotter(), vtp_dir=None)

        with pytest.raises(RuntimeError, match="WaterBody, WallBoundary") as exc_info:
            visualizer._ensure_shapes_rendered()

        assert "Python binding library" in str(exc_info.value)

    def test_geometry_build_failure_identifies_outdated_binding(
        self, fluid_config, tmp_path, monkeypatch
    ):
        import sphinxsim.visualization.preview as preview_mod

        visualizer = preview_mod.ConfigVisualizer(
            fluid_config,
            tmp_path,
            config_path=tmp_path / "config.json",
        )
        monkeypatch.setattr(
            preview_mod,
            "load_sphinxsys_core_nd",
            lambda _ndim: SimpleNamespace(),
        )

        with pytest.raises(RuntimeError, match="binding may be out of date") as exc_info:
            visualizer._try_build_geometries(2)

        assert isinstance(exc_info.value.__cause__, AttributeError)

    def test_geometry_config_temp_is_removed_when_serialization_fails(
        self, fluid_config, tmp_path, monkeypatch
    ):
        import sphinxsim.visualization.preview as preview_mod

        visualizer = preview_mod.ConfigVisualizer(
            fluid_config,
            tmp_path,
            config_path=tmp_path / "source.json",
            output_root=tmp_path / "output",
        )
        monkeypatch.setattr(
            preview_mod, "load_sphinxsys_core_nd", lambda _ndim: SimpleNamespace()
        )

        def fail_dump(*_args, **_kwargs):
            raise TypeError("serialization failed")

        monkeypatch.setattr(preview_mod.json, "dump", fail_dump)
        with pytest.raises(RuntimeError, match="geometry generation failed"):
            visualizer._try_build_geometries(2, with_particles=True)

        assert list(tmp_path.glob("sphinxsim_preview_*.json")) == []

    def test_persistent_preview_reports_geometry_build_failure(
        self, fluid_config, tmp_path, monkeypatch, capsys
    ):
        from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

        class FailingVisualizer:
            def __init__(self, *args, **kwargs):
                pass

            def _spatial_dim(self):
                return 2

            def _try_build_geometries(self, ndim, with_particles=False):
                raise RuntimeError(
                    "C++ geometry generation failed; update the Python binding."
                )

        runtime = _ShellPreviewRuntime()
        monkeypatch.setattr(
            "sphinxsim.visualization.preview.ConfigVisualizer",
            FailingVisualizer,
        )
        with patch.dict(sys.modules, {"pyvista": MagicMock()}):
            rc = runtime.show_or_update(
                fluid_config,
                resolved_config_path=tmp_path / "config.json",
                with_particles=False,
                force=True,
            )

        assert rc == 1
        assert (
            "Preview failed: C++ geometry generation failed"
            in capsys.readouterr().err
        )
        assert runtime.last_signature is None


class TestOrientedBoxLabel:
    def test_label_includes_name_and_type(self, fluid_config):
        from sphinxsim.visualization.annotations import oriented_box_label

        ob = fluid_config.geometries.oriented_boxes[0]  # "Inlet"
        label = oriented_box_label(ob, fluid_config)
        assert "Inlet" in label
        assert "boundary" in label

    def test_label_includes_bc_type(self, fluid_config):
        from sphinxsim.visualization.annotations import oriented_box_label

        ob = fluid_config.geometries.oriented_boxes[0]  # linked to emitter BC
        label = oriented_box_label(ob, fluid_config)
        assert "emitter" in label
        assert "WaterBody" in label

    def test_label_includes_inflow_speed(self, fluid_config):
        from sphinxsim.visualization.annotations import oriented_box_label

        ob = fluid_config.geometries.oriented_boxes[0]
        label = oriented_box_label(ob, fluid_config)
        assert "1.5" in label

    def test_oriented_box_no_bc(self, heat_config):
        from sphinxsim.visualization.annotations import oriented_box_label

        # UpperWall region has no BC in heat_transfer
        ob = next(o for o in heat_config.geometries.oriented_boxes if o.name == "UpperWall")
        label = oriented_box_label(ob, heat_config)
        assert "UpperWall" in label

    def test_bi_directional_bc_shows_pressure(self, heat_config):
        from sphinxsim.visualization.annotations import oriented_box_label

        ob = next(o for o in heat_config.geometries.oriented_boxes if o.name == "Inlet")
        label = oriented_box_label(ob, heat_config)
        assert "bi_directional" in label

    def test_label_includes_relaxation_constraint_for_oriented_box(self, fluid_config):
        from sphinxsim.visualization.annotations import oriented_box_label

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["particle_generation"]["relaxation_constraints"] = [
            {
                "body_name": "WaterBody",
                "oriented_box": "Inlet",
                "type": "fixed"
            }
        ]
        cfg = SimulationConfig(**data)

        ob = cfg.geometries.oriented_boxes[0]
        label = oriented_box_label(ob, cfg)
        assert "Relaxation constraint" in label
        assert "WaterBody" in label
        assert "fixed" in label

    def test_label_does_not_use_nested_body_constraints_for_oriented_box(self, fluid_config):
        from sphinxsim.visualization.annotations import oriented_box_label

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["solid_bodies"][0]["is_moving"] = True
        data["solid_bodies"][0]["constraints"] = [
            {"type": "fixed", "region": "Inlet"}
        ]
        cfg = SimulationConfig(**data)

        ob = cfg.geometries.oriented_boxes[0]
        label = oriented_box_label(ob, cfg)
        assert "Constraint →" not in label


class TestGravityLabel:
    def test_2d_gravity_label(self, fluid_config):
        from sphinxsim.visualization.annotations import gravity_label

        label = gravity_label(fluid_config)
        assert label is not None
        assert "9.81" in label
        assert "g =" in label

    def test_no_gravity_returns_none(self, heat_config):
        from sphinxsim.visualization.annotations import gravity_label

        # heat_transfer.json has no gravity
        label = gravity_label(heat_config)
        assert label is None


class TestObserverLabel:
    def test_observer_label_includes_name_body_and_variable(self, fluid_config):
        from sphinxsim.visualization.annotations import observer_label

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["observers"] = [
            {
                "name": "ProbeA",
                "observed_body": "WaterBody",
                "variable": {"real_type": "Pressure"},
                "positions": [[0.1, 0.1]],
            }
        ]
        cfg = SimulationConfig(**data)

        label = observer_label(cfg.observers[0])
        assert "Observer: ProbeA" in label
        assert "body=WaterBody" in label
        assert "var=Pressure" in label


# ---------------------------------------------------------------------------
# ConfigVisualizer.preview — no-pyvista guard test
# ---------------------------------------------------------------------------

class TestConfigVisualizerNoPyvista:
    def test_raises_import_error_without_pyvista(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        with patch.dict(sys.modules, {"pyvista": None}):
            viz = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
            with pytest.raises(ImportError, match="PyVista"):
                viz.preview()


class TestSpatialDimensionInference:
    def test_circle_primitive_supplies_2d_dimension(self, tmp_path):
        from sphinxsim.json_editor import _config_spatial_dim
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = _minimal_fluid_config()
        data["geometries"].pop("system_domain")
        data["geometries"]["oriented_boxes"] = []
        data["geometries"]["primitives"] = [
            {"name": "Circle", "type": "circle", "center": [0, 0], "radius": 1, "resolution": 32}
        ]
        data["geometries"]["shapes"] = [
            {"name": name, "type": "multipolygon", "polygons": [
                {"operation": "union", "type": "circle", "primitive": "Circle"}
            ]}
            for name in ("WaterBody", "WallBoundary")
        ]
        data.pop("gravity")
        data["observers"] = []
        data["fluid_boundary_conditions"] = []
        config = SimulationConfig(**data)

        assert config._infer_spatial_dim() == 2
        assert ConfigVisualizer(config, tmp_path, off_screen=True)._spatial_dim() == 2
        assert _config_spatial_dim(config) == 2

    def test_named_primitives_supply_2d_dimension_without_domain_or_gravity(self, tmp_path):
        from sphinxsim.json_editor import _config_spatial_dim
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = _minimal_fluid_config()
        geometries = data["geometries"]
        geometries.pop("system_domain")
        geometries["oriented_boxes"] = []
        data.pop("gravity")
        data["fluid_boundary_conditions"] = []
        primitives = []
        for shape in geometries["shapes"]:
            primitive_name = shape["name"] + "Bounds"
            primitives.append({
                "name": primitive_name, "type": "bounding_box",
                "lower_bound": shape.pop("lower_bound"),
                "upper_bound": shape.pop("upper_bound"),
            })
            shape["primitive"] = primitive_name
        geometries["primitives"] = primitives

        config = SimulationConfig(**data)

        assert ConfigVisualizer(config, tmp_path, off_screen=True)._spatial_dim() == 2
        assert _config_spatial_dim(config) == 2

    def test_planar_simbody_constraint_is_inferred_as_2d(self, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = _minimal_fluid_config()
        data["geometries"].pop("system_domain", None)
        data.pop("gravity", None)
        data["solid_bodies"][0]["is_moving"] = True
        data["solid_bodies"][0]["constraints"] = [
            {
                "type": "simbody",
                "mobilized_body": "planar",
                "velocity": [0.0, -0.03],
                "angular_velocity": 2.0,
            }
        ]
        data["restart"] = {
            "restore_step": 0,
            "save_interval": 1000,
            "summary_enabled": True,
        }

        config = SimulationConfig(**data)
        viz = ConfigVisualizer(config, tmp_path, off_screen=True)

        assert viz._spatial_dim() == 2


class TestPreviewViewMode:
    def test_body_overlap_check_warns_at_or_below_particle_spacing(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)

        diagnostics = visualizer._find_body_overlaps(
            {
                "WaterBody": (0.0, 1.0, 0.0, 1.0, 0.0, 0.0),
                "WallBoundary": (0.96, 1.96, 0.96, 1.96, 0.0, 0.0),
            }
        )

        assert diagnostics == [
            {
                "body_a": "WaterBody",
                "body_b": "WallBoundary",
                "overlap": pytest.approx(0.04),
                "spacing": 0.05,
                "severity": "warning",
            }
        ]

    def test_body_overlap_check_errors_above_particle_spacing(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)

        diagnostics = visualizer._find_body_overlaps(
            {
                "WaterBody": (0.0, 1.0, 0.0, 1.0, 0.0, 0.0),
                "WallBoundary": (0.94, 1.94, 0.94, 1.94, 0.0, 0.0),
            }
        )

        assert diagnostics[0]["severity"] == "error"
        assert diagnostics[0]["overlap"] == pytest.approx(0.06)

    def test_body_overlap_check_ignores_touching_boxes_and_2d_z(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)

        diagnostics = visualizer._find_body_overlaps(
            {
                "WaterBody": (0.0, 1.0, 0.0, 1.0, -0.5, 0.5),
                "WallBoundary": (1.0, 2.0, 0.0, 1.0, -0.5, 0.5),
            }
        )

        assert diagnostics == []

    def test_body_overlap_check_ignores_contained_boxes(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)

        diagnostics = visualizer._find_body_overlaps(
            {
                "WaterBody": (0.0, 2.0, 0.0, 1.0, 0.0, 0.0),
                "WallBoundary": (-0.1, 5.466, -0.1, 5.466, 0.0, 0.0),
            }
        )

        assert diagnostics == []

    def test_body_overlap_check_derives_spacing_from_characteristic_length(
        self, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = _minimal_fluid_config()
        data["geometries"]["global_resolution"] = {
            "characteristic_length_particles": 20
        }
        data["characteristic_dimensions"] = [
            {"value": 2.0, "name": "Length", "hint": "test"}
        ]
        config = SimulationConfig(**data)
        visualizer = ConfigVisualizer(config, tmp_path, off_screen=True)

        assert visualizer._particle_spacing({}) == pytest.approx(0.1)

    def test_body_overlap_check_derives_spacing_from_first_shape_size(
        self, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = _minimal_fluid_config()
        data["geometries"]["global_resolution"] = {"first_shape_size_particles": 20}
        config = SimulationConfig(**data)
        visualizer = ConfigVisualizer(config, tmp_path, off_screen=True)

        assert visualizer._particle_spacing(
            {"WaterBody": (0.0, 0.4, 0.0, 0.2, 0.0, 0.0)}
        ) == pytest.approx(0.02)

    def test_body_overlap_diagnostic_formats_status(self):
        from sphinxsim.visualization.preview import format_body_overlap_diagnostics

        message = format_body_overlap_diagnostics(
            [
                {
                    "body_a": "Fluid",
                    "body_b": "Wall",
                    "overlap": 0.06,
                    "spacing": 0.05,
                    "severity": "error",
                }
            ]
        )

        assert "ERROR" in message
        assert "Fluid / Wall" in message
        assert "0.06" in message and "0.05" in message

    def test_body_overlap_diagnostics_print_to_stderr_without_changing_result(
        self, capsys
    ):
        from sphinxsim.visualization.preview import print_body_overlap_diagnostics

        print_body_overlap_diagnostics(
            [
                {
                    "body_a": "Fluid",
                    "body_b": "Wall",
                    "overlap": 0.06,
                    "spacing": 0.05,
                    "severity": "error",
                },
                {
                    "body_a": "Fluid",
                    "body_b": "Insert",
                    "overlap": 0.02,
                    "spacing": 0.05,
                    "severity": "warning",
                },
            ]
        )

        output = capsys.readouterr()
        assert "❌ ERROR: Fluid / Wall" in output.err
        assert "⚠️ WARNING: Fluid / Insert" in output.err
        assert output.out == ""

    def test_preview_axes_scale_small_coordinates_and_add_length_unit(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        visualizer._scene_bounds = (-0.002, 0.002, -0.001, 0.001, -0.0005, 0.0005)
        plotter = MagicMock()

        visualizer._show_grid(plotter, (0.5, 0.5, 0.5))

        kwargs = plotter.show_grid.call_args.kwargs
        assert kwargs["xtitle"] == "X (mm)"
        assert kwargs["ytitle"] == "Y (mm)"
        assert kwargs["ztitle"] == "Z (mm)"
        assert kwargs["axes_ranges"] == pytest.approx((-2, 2, -1, 1, -0.5, 0.5))
        assert kwargs["fmt"] == "%.2g"

    def test_preview_axes_keep_meter_scale_for_meter_sized_scene(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        visualizer._scene_bounds = (-0.5, 0.5, -0.25, 0.25, -0.1, 0.1)
        plotter = MagicMock()

        visualizer._show_grid(plotter, (0.5, 0.5, 0.5))

        kwargs = plotter.show_grid.call_args.kwargs
        assert kwargs["xtitle"] == "X (m)"
        assert kwargs["axes_ranges"] == pytest.approx(visualizer._scene_bounds)
        assert kwargs["fmt"] == "%.2g"

    def test_preview_axes_use_screen_space_text(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        plotter = MagicMock()

        visualizer._show_grid(plotter, (0.5, 0.5, 0.5))

        assert plotter.show_grid.call_args.kwargs["use_3d_text"] is False

    def test_preview_axes_preserve_tick_format_for_dambreak_scale(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        visualizer._scene_bounds = (-0.099999999, 5.366, -0.1, 2.0, -0.1, 0.5)
        plotter = MagicMock()

        visualizer._show_grid(plotter, (0.5, 0.5, 0.5))

        kwargs = plotter.show_grid.call_args.kwargs
        assert kwargs["xtitle"] == "X (m)"
        assert kwargs["axes_ranges"] == pytest.approx(visualizer._scene_bounds)
        assert kwargs["fmt"] == "%.2g"

    def test_axes_grid_visibility_controls_both_actors(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visualizer = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        axes_actor = MagicMock()
        grid_actor = MagicMock()
        visualizer._axes_actor = axes_actor
        visualizer._grid_actor = grid_actor

        visualizer.set_visibility("axes:grid", False)

        assert visualizer.visibility["axes:grid"] is False
        axes_actor.SetVisibility.assert_called_with(False)
        grid_actor.SetVisibility.assert_called_with(False)

    def test_2d_default_view_uses_orthographic_xy(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        viz = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        calls: list[str] = []

        class FakePlotter:
            def enable_2d_style(self):
                calls.append("enable_2d_style")

            def enable_parallel_projection(self):
                calls.append("enable_parallel_projection")

            def view_xy(self, negative=False):
                calls.append(f"view_xy:{negative}")

        viz._configure_default_view(FakePlotter(), ndim=2)

        assert "enable_2d_style" in calls
        assert "enable_parallel_projection" in calls
        assert "view_xy:False" in calls

    @pytest.mark.parametrize("ndim", [2, 3])
    @pytest.mark.parametrize("screenshot", [False, True])
    def test_preview_has_no_config_info_overlay(
        self, fluid_config, tmp_path, ndim, screenshot, monkeypatch
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        viz = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        plotter = MagicMock(app_window=None)
        monkeypatch.setitem(sys.modules, "pyvista", SimpleNamespace(Plotter=lambda **kwargs: plotter))
        monkeypatch.setattr(viz, "_spatial_dim", lambda: ndim)
        monkeypatch.setattr(viz, "_try_build_geometries", lambda *args, **kwargs: None)
        monkeypatch.setattr(viz, "_draw_preview_sidebar", lambda _plotter: None)
        monkeypatch.setattr(viz, "_populate_plotter", lambda *args: None)

        screenshot_path = tmp_path / "preview.png" if screenshot else None
        viz.preview(screenshot_path=screenshot_path)

        plotter.add_text.assert_not_called()
        if screenshot:
            plotter.screenshot.assert_called_once_with(str(screenshot_path))
        else:
            plotter.show.assert_called_once()


class TestPreviewObservers:
    def test_populate_plotter_renders_observer_points(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["geometries"].pop("system_domain", None)
        data["observers"] = [
            {
                "name": "ProbeA",
                "observed_body": "WaterBody",
                "variable": {"real_type": "Pressure"},
                "positions": [[0.1, 0.1], [0.2, 0.1]],
            }
        ]
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)

        class FakePlotter:
            def __init__(self):
                self.mesh_calls: list[dict[str, Any]] = []
                self.point_label_calls: list[dict[str, Any]] = []

            def add_mesh(self, mesh, **kwargs):
                self.mesh_calls.append({"mesh": mesh, **kwargs})

            def add_point_labels(self, points, labels, **kwargs):
                self.point_label_calls.append(
                    {"points": points, "labels": labels, **kwargs}
                )
                return SimpleNamespace()

            def add_text(self, *args, **kwargs):
                return None

            def add_legend(self, *args, **kwargs):
                return None

        class FakePyVista:
            @staticmethod
            def PolyData(points):
                return {"points": points}

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

        fake_plotter = FakePlotter()
        with patch.dict(sys.modules, {"pyvista": FakePyVista}):
            viz._populate_plotter(fake_plotter, vtp_dir=None)

        observer_mesh_calls = [
            call for call in fake_plotter.mesh_calls if call.get("label") == "Observer: ProbeA"
        ]
        assert len(observer_mesh_calls) == 1
        assert observer_mesh_calls[0]["color"] == (0.93, 0.13, 0.93)
        assert observer_mesh_calls[0]["point_size"] == 10

        observer_label_calls = [
            call
            for call in fake_plotter.point_label_calls
            if call["labels"] and "Observer 1" in call["labels"][0]
        ]
        assert len(observer_label_calls) == 1
        observer_annotation = next(
            entry
            for entry in viz.annotation_label_actors
            if entry["config_path"] == "observers.0"
        )
        assert observer_annotation["movable"] is False


def test_particle_label_uses_body_name():
    from sphinxsim.visualization.preview import _particle_label

    assert _particle_label("WaterBody") == "WaterBody"


def test_particle_visibility_can_toggle_body_geometry():
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    plotter = SimpleNamespace(render=MagicMock())
    visibility = {"surface:WaterBody": False}
    changed = []
    controller = ParticleVisibility(plotter)
    controller.body_geometry_visibility = visibility
    controller.body_geometry_visibility_callback = (
        lambda body, visible: changed.append((body, visible))
    )

    controller.set_body_geometry_visible("WaterBody", True)

    assert visibility["surface:WaterBody"] is True
    assert changed == [("WaterBody", True)]
    plotter.render.assert_called_once_with()


def test_body_geometry_clipping_uses_clip_plane_and_restores_mesh(fluid_config):
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersSources import vtkCubeSource
    from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

    from sphinxsim.visualization.preview import ConfigVisualizer

    source = vtkCubeSource()
    source.SetBounds(-1, 1, -1, 1, -1, 1)
    source.Update()
    mesh = vtkPolyData()
    mesh.DeepCopy(source.GetOutput())
    mapper = vtkPolyDataMapper()
    mapper.SetInputData(mesh)
    actor = vtkActor()
    actor.SetMapper(mapper)

    visualizer = ConfigVisualizer(fluid_config, Path.cwd())
    visualizer._body_shape_actors["WaterBody"] = actor
    visualizer._body_shape_meshes["WaterBody"] = mesh

    visualizer.set_body_geometry_clipping(
        "WaterBody", True, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), False
    )
    assert mapper.GetInput().GetBounds()[1] == pytest.approx(0.0)

    visualizer.set_body_geometry_clipping(
        "WaterBody", True, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), True
    )
    assert mapper.GetInput().GetBounds()[0] == pytest.approx(0.0)

    visualizer.set_body_geometry_clipping(
        "WaterBody", False, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), False
    )
    assert mapper.GetInput().GetBounds() == pytest.approx(mesh.GetBounds())


class TestPreviewGeneratedParticles:
    def test_discovers_latest_particle_vtp_per_body(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        viz = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        vtp_dir = tmp_path / "output"
        vtp_dir.mkdir(parents=True)

        # Runtime states use actual TimeValue; particle-generation iterations do not win.
        def state(name, time):
            (vtp_dir / name).write_text(
                f'<VTKFile><PolyData><FieldData><DataArray Name="TimeValue">{time}</DataArray>'
                '</FieldData></PolyData></VTKFile>'
            )
        state("WaterBody_0000.vtp", 0)
        state("WaterBody_0010.vtp", 10)
        state("WaterBody_ite_0012.vtp", 12)
        state("WallBoundary_0002.vtp", 2)
        state("WallBoundary_0001.vtp", 1)

        # Should be ignored (not body state particle files).
        (vtp_dir / "ShapeWaterBody.vtp").write_text("shape")
        (vtp_dir / "particle_generation_0004.vtp").write_text("pg")

        latest = viz._discover_latest_particle_vtps(vtp_dir)

        assert latest["WaterBody"].name == "WaterBody_0010.vtp"
        assert latest["WallBoundary"].name == "WallBoundary_0002.vtp"
        assert "particle_generation" not in latest

    def test_populate_plotter_overlays_latest_particles(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        viz = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)
        fake_latest = {
            "WaterBody": tmp_path / "WaterBody_0010.vtp",
            "WallBoundary": tmp_path / "WallBoundary_0002.vtp",
        }

        class FakeMesh:
            def __init__(self, center):
                self.center = center
                self.bounds = [0.0, 1.0, 0.0, 1.0, -0.01, 0.01]

        class FakePlotter:
            def __init__(self):
                self.mesh_calls: list[dict[str, Any]] = []
                self.point_label_calls: list[dict[str, Any]] = []

            def add_mesh(self, mesh, **kwargs):
                self.mesh_calls.append({"mesh": mesh, **kwargs})

            def add_point_labels(self, points, labels, **kwargs):
                self.point_label_calls.append({"points": points, "labels": labels, **kwargs})

            def add_text(self, *args, **kwargs):
                return None

            def add_legend(self, *args, **kwargs):
                return None

        class FakePyVista:
            @staticmethod
            def read(path):
                if "WaterBody" in path:
                    return FakeMesh([0.2, 0.2, 0.0])
                return FakeMesh([0.8, 0.8, 0.0])

            @staticmethod
            def PolyData(points):
                return FakeMesh([0.5, 0.5, 0.0])

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

            @staticmethod
            def Box(bounds):
                return FakeMesh([0.5, 0.5, 0.0])

        fake_plotter = FakePlotter()
        with patch.dict(sys.modules, {"pyvista": FakePyVista}), patch.object(
            viz,
            "_load_shape_mesh",
            side_effect=lambda shape, *_args: FakeMesh([0.2, 0.2, 0.0]),
        ):
            viz._populate_plotter(fake_plotter, vtp_dir=None, latest_particle_vtps=fake_latest)

        particle_mesh_calls = [
            call for call in fake_plotter.mesh_calls
            if call.get("name", "").startswith("particle-preview-")
        ]
        assert len(particle_mesh_calls) == 2
        assert {call["label"] for call in particle_mesh_calls} == {
            "WaterBody",
            "WallBoundary",
        }
        assert all(call.get("style") == "points" for call in particle_mesh_calls)
        assert all(call.get("point_size") == 5 for call in particle_mesh_calls)

        particle_label_calls = [
            call
            for call in fake_plotter.point_label_calls
            if call["labels"]
            and str(call["labels"][0])
            in {"WaterBody", "WallBoundary"}
        ]
        assert particle_label_calls == []

    def test_populate_plotter_shows_shapes_and_controls_when_particles_present(
        self, fluid_config, tmp_path
    ):
        from sphinxsim.visualization.preview import ConfigVisualizer

        visibility = {"shape:Obsolete": False}
        viz = ConfigVisualizer(
            fluid_config,
            tmp_path,
            off_screen=True,
            visibility=visibility,
        )
        fake_latest = {
            "WaterBody": tmp_path / "WaterBody_0010.vtp",
        }

        class FakeMesh:
            def __init__(self, center):
                self.center = center
                self.bounds = [0.0, 1.0, 0.0, 1.0, -0.01, 0.01]

        class FakePlotter:
            def __init__(self):
                self.mesh_calls: list[dict[str, Any]] = []

            def add_mesh(self, mesh, **kwargs):
                actor = SimpleNamespace(visible=True)
                actor.SetVisibility = lambda visible: setattr(actor, "visible", visible)
                self.mesh_calls.append({"mesh": mesh, "actor": actor, **kwargs})
                return actor

            def add_point_labels(self, points, labels, **kwargs):
                return None

            def add_text(self, *args, **kwargs):
                return None

            def add_legend(self, *args, **kwargs):
                return None

        class FakePyVista:
            @staticmethod
            def read(path):
                return FakeMesh([0.2, 0.2, 0.0])

            @staticmethod
            def PolyData(points):
                return FakeMesh([0.5, 0.5, 0.0])

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

            @staticmethod
            def Box(bounds):
                return FakeMesh([0.5, 0.5, 0.0])

        fake_plotter = FakePlotter()
        with patch.dict(sys.modules, {"pyvista": FakePyVista}), patch.object(
            viz,
            "_load_shape_mesh",
            side_effect=lambda shape, *_args: FakeMesh([0.2, 0.2, 0.0]),
        ):
            viz._populate_plotter(fake_plotter, vtp_dir=None, latest_particle_vtps=fake_latest)

        particle_mesh_calls = [
            call for call in fake_plotter.mesh_calls
            if call.get("name", "").startswith("particle-preview-")
        ]
        shape_mesh_calls = [
            call for call in fake_plotter.mesh_calls
            if call.get("name", "").startswith("preview-shape-")
        ]
        assert {call["label"] for call in particle_mesh_calls} == {"WaterBody"}
        assert {call["label"] for call in shape_mesh_calls} == {
            "WaterBody",
            "WallBoundary",
        }
        assert viz._visibility_items == {
            "axes:grid": "Axes and grid",
            "surface:WaterBody": "Body geometry: WaterBody",
            "surface:WallBoundary": "Body geometry: WallBoundary",
            "box:Inlet": "Region: Inlet",
        }
        assert visibility == {
            "axes:grid": True,
            "shape:WaterBody": True,
            "shape:WallBoundary": True,
            "surface:WaterBody": False,
            "surface:WallBoundary": False,
            "box:Inlet": True,
        }
        assert next(
            call["actor"].visible
            for call in shape_mesh_calls
            if call["label"] == "WaterBody"
        ) is False
        viz.set_visibility("surface:WaterBody", True)
        assert next(
            call["actor"].visible
            for call in shape_mesh_calls
            if call["label"] == "WallBoundary"
        ) is False
        viz.set_visibility("surface:WallBoundary", True)
        assert next(
            call["actor"].visible
            for call in shape_mesh_calls
            if call["label"] == "WallBoundary"
        ) is True
        assert visibility["shape:WaterBody"] is True
        assert visibility["shape:WallBoundary"] is True
        viz.set_visibility("surface:WaterBody", False)
        assert next(
            call["actor"].visible
            for call in shape_mesh_calls
            if call["label"] == "WaterBody"
        ) is False


# ---------------------------------------------------------------------------
# Body constraint label tests
# ---------------------------------------------------------------------------

class TestConstraintLabel:
    def test_fixed_constraint_label(self, fluid_config):
        from sphinxsim.visualization.annotations import body_constraint_label

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["solid_bodies"][0]["is_moving"] = True
        data["solid_bodies"][0]["constraints"] = [{"type": "fixed"}]
        cfg = SimulationConfig(**data)

        label = body_constraint_label(cfg.solid_bodies[0].constraints[0], "WallBoundary")
        assert "Constraint → WallBoundary" in label
        assert "type=fixed" in label

    def test_fixed_constraint_with_region_label(self, fluid_config):
        from sphinxsim.visualization.annotations import body_constraint_label

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["geometries"]["oriented_boxes"].append(
            {
                "name": "ClampRegion",
                "type": "region",
                "half_size": [0.1, 0.1],
                "transform": {
                    "translation": [0.5, 0.5],
                    "rotation_angle": 0.0,
                    "rotation_axis": [0.0, 0.0, 1.0],
                },
            }
        )
        data["solid_bodies"][0]["is_moving"] = True
        data["solid_bodies"][0]["constraints"] = [
            {"type": "fixed", "region": "ClampRegion"}
        ]
        cfg = SimulationConfig(**data)

        label = body_constraint_label(cfg.solid_bodies[0].constraints[0], "WallBoundary")
        assert "Constraint → WallBoundary" in label
        assert "type=fixed" in label
        assert "region=ClampRegion" in label

    def test_simbody_constraint_label(self, fluid_config):
        from sphinxsim.visualization.annotations import body_constraint_label

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        # Simbody constraints require config.restart
        data["restart"] = {
            "restore_step": 0,
            "save_interval": 1000,
            "summary_enabled": False,
        }
        data["solid_bodies"][0]["is_moving"] = True
        data["solid_bodies"][0]["constraints"] = [
            {
                "type": "simbody",
                "mobilized_body": "planar",
                "velocity": [0.0, -0.03],
                "angular_velocity": 2.0,
            }
        ]
        cfg = SimulationConfig(**data)

        label = body_constraint_label(cfg.solid_bodies[0].constraints[0], "WallBoundary")
        assert "Constraint → WallBoundary" in label
        assert "type=simbody" in label
        assert "mob=planar" in label
        assert "v=(0.0, -0.03)" in label
        assert "ω=2.0" in label


# ---------------------------------------------------------------------------
# Body constraint preview tests
# ---------------------------------------------------------------------------

class TestPreviewConstraints:
    def test_preview_renders_constraint_with_region(self, fluid_config, tmp_path, monkeypatch):
        """A constraint with a region should not raise an error during visualization."""
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["geometries"].pop("system_domain", None)
        data["geometries"]["oriented_boxes"].append(
            {
                "name": "ClampRegion",
                "type": "region",
                "half_size": [0.1, 0.1],
                "transform": {
                    "translation": [0.5, 0.5],
                    "rotation_angle": 0.0,
                    "rotation_axis": [0.0, 0.0, 1.0],
                },
            }
        )
        data["solid_bodies"][0]["is_moving"] = True
        data["solid_bodies"][0]["constraints"] = [
            {"type": "fixed", "region": "ClampRegion"}
        ]
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)

        # Mock PyVista to avoid requiring a display or actual rendering
        class MockPolyData:
            def __init__(self, points):
                self.points = points
                self.center = [0.5, 0.5, 0.0] if len(points) > 0 else [0.0, 0.0, 0.0]
                self.bounds = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]

        class MockPlotter:
            def add_mesh(self, mesh, **kwargs):
                pass

            def add_point_labels(self, points, labels, **kwargs):
                pass

            def add_text(self, *args, **kwargs):
                pass

            def add_legend(self, *args, **kwargs):
                pass

        class MockPyVista:
            def Plotter(self, **kwargs):
                return MockPlotter()

            @staticmethod
            def PolyData(points):
                return MockPolyData(points)

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

        # Mock pyvista import
        import sys

        monkeypatch.setitem(sys.modules, "pyvista", MockPyVista())

        # Should not raise an error
        try:
            plotter = MockPlotter()
            viz._populate_plotter(plotter, vtp_dir=None)
        except Exception as e:
            pytest.fail(f"_populate_plotter raised {type(e).__name__}: {e}")

    def test_preview_renders_constraint_without_region(self, fluid_config, tmp_path, monkeypatch):
        """A constraint without a region should not raise an error during visualization."""
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["geometries"].pop("system_domain", None)
        data["solid_bodies"][0]["is_moving"] = True
        data["solid_bodies"][0]["constraints"] = [{"type": "fixed"}]
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)

        # Mock PyVista to avoid requiring a display or actual rendering
        class MockPolyData:
            def __init__(self, points):
                self.points = points
                self.center = [0.5, 0.5, 0.0] if len(points) > 0 else [0.0, 0.0, 0.0]
                self.bounds = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]

        class MockPlotter:
            def add_mesh(self, mesh, **kwargs):
                pass

            def add_point_labels(self, points, labels, **kwargs):
                pass

            def add_text(self, *args, **kwargs):
                pass

            def add_legend(self, *args, **kwargs):
                pass

        class MockPyVista:
            def Plotter(self, **kwargs):
                return MockPlotter()

            @staticmethod
            def PolyData(points):
                return MockPolyData(points)

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

        # Mock pyvista import
        import sys

        monkeypatch.setitem(sys.modules, "pyvista", MockPyVista())

        # Should not raise an error
        try:
            plotter = MockPlotter()
            viz._populate_plotter(plotter, vtp_dir=None)
        except Exception as e:
            pytest.fail(f"_populate_plotter raised {type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
# CLI preview command tests (no PyVista / no C++ required)
# ---------------------------------------------------------------------------

class TestCLIPreviewCommand:
    def _write_config(self, path: Path) -> Path:
        p = path / "config.json"
        p.write_text(json.dumps(_minimal_fluid_config()))
        return p

    def test_preview_missing_pyvista_returns_nonzero(self, build_temp_path, capsys):
        cfg = self._write_config(build_temp_path)
        with patch.dict(sys.modules, {"pyvista": None}):
            rc = main(["preview", str(cfg)])
        assert rc != 0
        err = capsys.readouterr().err
        assert "PyVista" in err or "pyvista" in err.lower()

    def test_preview_missing_config_returns_nonzero(self, build_temp_path, capsys):
        with patch.dict(sys.modules, {"pyvista": MagicMock()}):
            rc = main(["preview", str(build_temp_path / "nonexistent.json")])
        assert rc != 0

    def test_preview_calls_visualizer_preview(self, build_temp_path):
        cfg = self._write_config(build_temp_path)
        mock_pv = MagicMock()
        fake_visualizer = MagicMock()

        with patch.dict(sys.modules, {"pyvista": mock_pv}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ) as MockViz:
                rc = main(["preview", str(cfg)])

        assert rc == 0
        MockViz.assert_called_once()
        fake_visualizer.preview.assert_called_once_with(
            screenshot_path=None,
            with_particles=False,
        )

    def test_preview_with_particles_flag(self, build_temp_path):
        cfg = self._write_config(build_temp_path)
        mock_pv = MagicMock()
        fake_visualizer = MagicMock()

        with patch.dict(sys.modules, {"pyvista": mock_pv}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ):
                rc = main(
                    [
                        "preview",
                        str(cfg),
                        "--with-particles",
                        "--trial-root",
                        str(build_temp_path),
                    ]
                )

        assert rc == 0
        fake_visualizer.preview.assert_called_once_with(
            screenshot_path=None,
            with_particles=True,
        )

    def test_preview_invalid_config_returns_nonzero(self, build_temp_path, capsys):
        bad = _minimal_fluid_config()
        bad["fluid_bodies"] = []  # invalid — no fluid bodies
        p = build_temp_path / "bad.json"
        p.write_text(json.dumps(bad))
        mock_pv = MagicMock()
        with patch.dict(sys.modules, {"pyvista": mock_pv}):
            rc = main(["preview", str(p)])
        assert rc != 0

    def test_preview_visualizer_exception_returns_nonzero(self, build_temp_path, capsys):
        cfg = self._write_config(build_temp_path)
        mock_pv = MagicMock()
        fake_visualizer = MagicMock()
        fake_visualizer.preview.side_effect = RuntimeError("render failed")

        with patch.dict(sys.modules, {"pyvista": mock_pv}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ):
                rc = main(["preview", str(cfg)])

        assert rc != 0
        assert "render failed" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Shell mode preview tests
# ---------------------------------------------------------------------------

class TestShellPreview:
    def _write_config(self, path: Path) -> tuple[Path, str]:
        """Write config and return (abs_path, shell-relative path)."""
        p = path / "config.json"
        p.write_text(json.dumps(_minimal_fluid_config()))
        rel = f"pytest-temp/{path.name}/config.json"
        return p, rel

    def test_shell_input_pumps_preview_events_while_waiting(self):
        from sphinxsim import cli as cli_mod

        input_can_return = threading.Event()
        pump_calls = []

        def fake_input(_prompt):
            assert input_can_return.wait(timeout=2)
            return "exit"

        runtime = SimpleNamespace(
            plotter=object(),
            _using_background_plotter=True,
            _shell_exit_requested=False,
            pump_ui_events=lambda: (pump_calls.append(True), input_can_return.set()),
        )
        with patch("builtins.input", side_effect=fake_input):
            assert cli_mod._read_shell_input("sphinxsim> ", runtime) == "exit"

        assert pump_calls

    def test_shell_input_returns_when_workspace_requests_exit(self):
        from sphinxsim import cli as cli_mod

        input_started = threading.Event()
        release_input = threading.Event()

        def fake_input(_prompt):
            input_started.set()
            release_input.wait(timeout=5)
            return "validate"

        runtime = SimpleNamespace(
            plotter=object(),
            _using_background_plotter=True,
            _shell_exit_requested=False,
        )

        def request_exit():
            assert input_started.wait(timeout=2)
            runtime._shell_exit_requested = True

        runtime.pump_ui_events = request_exit
        try:
            with patch("builtins.input", side_effect=fake_input):
                with pytest.raises(EOFError):
                    cli_mod._read_shell_input("sphinxsim> ", runtime)
        finally:
            release_input.set()

        with pytest.raises(EOFError):
            cli_mod._read_shell_input("sphinxsim> ", runtime)

    @pytest.mark.parametrize("needs_kill", [False, True])
    @pytest.mark.parametrize("interactive", [False, True])
    def test_workspace_exit_stops_foreground_simulation(
        self, tmp_path, monkeypatch, needs_kill, interactive, interactive_stdin, capsys
    ):
        from sphinxsim import cli as cli_mod

        monkeypatch.setattr(interactive_stdin, "isatty", lambda: interactive)
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(_minimal_fluid_config()), encoding="utf-8")
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = object()
        process = MagicMock()
        process.poll.return_value = None
        if needs_kill:
            process.wait.side_effect = [subprocess.TimeoutExpired("run", 2), 0]
        monkeypatch.setattr(cli_mod, "_ShellPreviewRuntime", lambda: runtime)
        monkeypatch.setattr(runtime, "pump_ui_events", runtime._on_preview_window_closed)
        with (
            patch.object(runtime, "close") as close,
            patch.object(runtime, "show_or_update", return_value=0) as show,
            patch.object(cli_mod, "_read_shell_input", return_value="run") as read,
            patch.object(cli_mod.subprocess, "Popen", return_value=process),
        ):
            assert main(["shell", str(config_path)]) == 0

        assert show.call_count == int(interactive)
        read.assert_called_once()
        process.terminate.assert_called_once_with()
        assert process.kill.call_count == int(needs_kill)
        assert process.wait.call_count == 1 + int(needs_kill)
        close.assert_called_once_with()
        assert "Simulation interrupted" in capsys.readouterr().out

    def test_shell_preview_no_pyvista_prints_error(self, build_temp_path, capsys):
        _, rel = self._write_config(build_temp_path)
        inputs = [f"load {rel}", "preview", "exit"]
        with patch.dict(sys.modules, {"pyvista": None}):
            with patch("builtins.input", side_effect=inputs):
                rc = main(["shell"])
        assert rc == 0  # shell itself exits cleanly
        err = capsys.readouterr().err
        assert "PyVista" in err or "pyvista" in err.lower()

    def test_shell_preview_before_load_errors(self, build_temp_path, capsys):
        inputs = ["preview", "exit"]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])
        assert rc == 0
        assert "No config loaded" in capsys.readouterr().err

    def test_shell_load_immediately_previews_config(
        self, build_temp_path, capsys, interactive_stdin
    ):
        _, rel = self._write_config(build_temp_path)

        inputs = [f"load {rel}", "exit"]
        with patch(
            "sphinxsim.cli._ShellPreviewRuntime.show_or_update",
            return_value=0,
        ) as mock_show_or_update:
            with patch("builtins.input", side_effect=inputs):
                rc = main(["shell"])

        assert rc == 0
        mock_show_or_update.assert_called_once()
        _, kwargs = mock_show_or_update.call_args
        assert kwargs["resolved_config_path"].name == "config.json"
        assert kwargs.get("with_particles") is False

    def test_shell_load_switch_immediately_rebinds_preview_config(
        self, build_temp_path, interactive_stdin
    ):
        config_a_dir = build_temp_path / "case-a"
        config_b_dir = build_temp_path / "case-b"
        config_a_dir.mkdir(parents=True, exist_ok=True)
        config_b_dir.mkdir(parents=True, exist_ok=True)
        config_a, _ = self._write_config(config_a_dir)
        config_b, _ = self._write_config(config_b_dir)
        config_b_data = _minimal_fluid_config()
        config_b_data["gravity"] = [0.0, -8.0]
        config_b.write_text(json.dumps(config_b_data), encoding="utf-8")

        with (
            patch(
                "sphinxsim.cli._ShellPreviewRuntime.show_or_update",
                return_value=0,
            ) as show_or_update,
            patch("builtins.input", side_effect=[f"load {config_a}", f"load {config_b}", "exit"]),
        ):
            assert main(["shell"]) == 0

        assert [
            call.kwargs["resolved_config_path"] for call in show_or_update.call_args_list
        ] == [config_a, config_b]
        assert [
            call.kwargs["with_particles"] for call in show_or_update.call_args_list
        ] == [False, False]

    def test_shell_preview_with_particles_flag(self, build_temp_path, interactive_stdin):
        _, rel = self._write_config(build_temp_path)

        inputs = [f"load {rel}", "preview --with-particles", "exit"]
        with patch(
            "sphinxsim.cli._ShellPreviewRuntime.show_or_update",
            return_value=0,
        ) as mock_show_or_update:
            with patch("builtins.input", side_effect=inputs):
                rc = main(["shell"])

        assert rc == 0
        assert [
            call.kwargs["with_particles"] for call in mock_show_or_update.call_args_list
        ] == [False, True]

    def test_shell_run_with_animation_previews_then_continues(
        self, build_temp_path, interactive_stdin
    ):
        from sphinxsim import cli as cli_mod

        _, rel = self._write_config(build_temp_path)
        inputs = [f"load {rel}", "run --with-animation", "exit"]

        with (
            patch.object(
                cli_mod._ShellPreviewRuntime,
                "show_or_update",
                return_value=0,
            ) as show_or_update,
            patch.object(
                cli_mod._ShellPreviewRuntime,
                "initialize_simulation",
                return_value=0,
            ) as initialize,
            patch.object(
                cli_mod._ShellPreviewRuntime,
                "continue_to_run",
                return_value=0,
            ) as continue_to_run,
            patch("builtins.input", side_effect=inputs),
        ):
            assert main(["shell"]) == 0

        assert [
            call.kwargs["with_particles"] for call in show_or_update.call_args_list
        ] == [False, True]
        assert show_or_update.call_args_list[-1].kwargs["force"] is True
        initialize.assert_called_once_with()
        continue_to_run.assert_called_once_with()

    def test_shell_runtime_continues_retained_particle_simulation(
        self, tmp_path, capsys
    ):
        from sphinxsim import cli as cli_mod

        calls: list[str] = []

        class FakeSimulation:
            def buildSimulation(self):
                calls.append("build")

            def initializeSimulation(self):
                calls.append("initialize")

            def run(self):
                calls.append("run")

        runtime = cli_mod._ShellPreviewRuntime()
        runtime._pending_simulation = FakeSimulation()
        runtime_config_path = tmp_path / "sphinxsim_preview.json"
        runtime_config_path.write_text("{}")
        runtime._pending_runtime_config_path = runtime_config_path

        assert runtime.continue_to_run() == 1
        assert calls == []
        assert runtime.initialize_simulation() == 0
        assert calls == ["build", "initialize"]
        assert runtime._pending_simulation is not None
        assert runtime_config_path.exists()
        assert runtime.initialize_simulation() == 1
        assert runtime.continue_to_run() == 0
        assert runtime._live_run_thread is not None
        runtime._live_run_thread.join()
        assert calls == ["build", "initialize", "run"]
        assert runtime._pending_simulation is None
        assert not runtime_config_path.exists()
        assert runtime._animation_run_succeeded
        assert "Simulation completed successfully!" in capsys.readouterr().out

    def test_shell_runtime_shows_replay_controls_when_simulation_finishes(self, tmp_path):
        from sphinxsim import cli as cli_mod

        worker = threading.Thread(target=lambda: None)
        worker.start()
        worker.join()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_result_catalog = object()
        runtime._live_run_thread = worker
        runtime._animation_run_completed = True
        runtime._animation_run_succeeded = True
        (tmp_path / "observer.dat").write_text(
            "run_time Pressure\n0.0 1.0\n", encoding="utf-8"
        )
        refresh_particle_actors = MagicMock()
        replay_animation = MagicMock(return_value=0)
        show_time_series = MagicMock()

        with patch.dict(
            sys.modules,
            {
                "pyvista": SimpleNamespace(),
                "sphinxsim.visualization.live_particles": SimpleNamespace(
                    refresh_particle_actors=refresh_particle_actors
                ),
            },
        ), patch.object(
            runtime, "replay_animation", replay_animation
        ), patch.object(runtime, "show_time_series", show_time_series):
            runtime._refresh_live_particles()

        refresh_particle_actors.assert_called_once()
        replay_animation.assert_called_once_with(_autoplay=False)
        show_time_series.assert_called_once_with(tmp_path, activate=False)
        assert runtime._live_run_thread is None

    def test_finished_run_offers_relaxation_if_simulation_snapshots_are_missing(
        self, tmp_path
    ):
        from sphinxsim import cli as cli_mod

        worker = threading.Thread(target=lambda: None)
        worker.start()
        worker.join()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_run_thread = worker
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"WaterBody"}
        runtime._animation_run_completed = True
        (tmp_path / "WaterBody_ite_1.vtp").touch()

        with patch.dict(
            sys.modules,
            {
                "pyvista": SimpleNamespace(),
                "sphinxsim.visualization.live_particles": SimpleNamespace(
                    refresh_particle_actors=MagicMock()
                ),
            },
        ), patch.object(runtime, "replay_animation", return_value=0) as replay:
            runtime._refresh_live_particles()

        replay.assert_called_once_with(relaxation=True, _autoplay=False)

    def test_shell_runtime_skips_time_series_when_no_dat_files_exist(self, tmp_path):
        from sphinxsim import cli as cli_mod

        worker = threading.Thread(target=lambda: None)
        worker.start()
        worker.join()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_run_thread = worker
        runtime._animation_run_completed = True
        runtime._animation_run_succeeded = True

        with patch.dict(
            sys.modules,
            {
                "pyvista": SimpleNamespace(),
                "sphinxsim.visualization.live_particles": SimpleNamespace(
                    refresh_particle_actors=MagicMock()
                ),
            },
        ), patch.object(
            runtime, "replay_animation", return_value=0
        ), patch.object(runtime, "show_time_series") as show_time_series, patch.object(
            runtime, "_remove_time_series_tab"
        ) as remove_time_series_tab:
            runtime._refresh_live_particles()

        show_time_series.assert_not_called()
        remove_time_series_tab.assert_called_once_with()

    def test_shell_runtime_skips_time_series_when_dat_files_have_no_series(
        self, tmp_path
    ):
        from sphinxsim import cli as cli_mod

        worker = threading.Thread(target=lambda: None)
        worker.start()
        worker.join()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_run_thread = worker
        runtime._animation_run_completed = True
        runtime._animation_run_succeeded = True
        (tmp_path / "observer.dat").write_text("", encoding="utf-8")

        with patch.dict(
            sys.modules,
            {
                "pyvista": SimpleNamespace(),
                "sphinxsim.visualization.live_particles": SimpleNamespace(
                    refresh_particle_actors=MagicMock()
                ),
            },
        ), patch.object(
            runtime, "replay_animation", return_value=0
        ), patch.object(runtime, "_remove_time_series_tab") as remove_time_series_tab:
            runtime._refresh_live_particles()

        assert runtime._live_run_thread is None
        remove_time_series_tab.assert_called_once_with()

    def test_replay_toolbar_is_restored_after_run_finishes_in_time_series_tab(
        self, monkeypatch
    ):
        pytest.importorskip("qtpy")
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

        from qtpy import QtWidgets
        from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime
        from sphinxsim.visualization.time_series import create_preview_tabs

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = QtWidgets.QMainWindow()
        tabs = create_preview_tabs(window)
        tabs.addTab(QtWidgets.QWidget(), "3D Preview")
        tabs.addTab(QtWidgets.QWidget(), "Time Series")
        tabs.setCurrentIndex(1)
        window.setCentralWidget(tabs)
        window.show()
        app.processEvents()

        runtime = _ShellPreviewRuntime()
        runtime.plotter = SimpleNamespace(app_window=window)
        runtime._using_background_plotter = True
        runtime._time_series_tabs = tabs
        runtime._ensure_replay_toolbar()
        runtime._attach_time_series_tabs(tabs)

        toolbar = runtime._replay_toolbar
        assert toolbar is not None
        assert toolbar.isHidden()

        runtime._stop_live_refresh()
        assert runtime._time_series_toolbar_visibility[toolbar] is False

        runtime._ensure_replay_toolbar()
        assert toolbar.isHidden()
        assert runtime._time_series_toolbar_visibility[toolbar] is True

        tabs.setCurrentIndex(0)
        app.processEvents()
        assert not toolbar.isHidden()
        window.close()

    def test_shell_replay_controls_wait_for_user_to_start_playback(self, tmp_path):
        from sphinxsim import cli as cli_mod

        class FakeTimer:
            created = 0

            def __init__(self):
                type(self).created += 1
                self.timeout = MagicMock()

            def setInterval(self, _interval):
                pass

            def start(self):
                pass

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._using_background_plotter = True
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"WaterBody"}
        runtime._animation_run_completed = True
        (tmp_path / "WaterBody_1.vtp").touch()
        timer = FakeTimer
        ensure_toolbar = MagicMock()

        with patch.dict(
            sys.modules,
            {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=timer))},
        ), patch.object(runtime, "_ensure_replay_toolbar", ensure_toolbar):
            assert runtime.replay_animation(_autoplay=False) == 0

            ensure_toolbar.assert_called_once_with()
            assert runtime._replay_frames == [
                (1.0, {"WaterBody": tmp_path / "WaterBody_1.vtp"})
            ]
            assert not runtime._live_replay_mode
            assert runtime._live_playback_queue == []
            assert runtime._live_refresh_timer is None
            assert FakeTimer.created == 0

            assert runtime.replay_play() == 0

        assert runtime._live_replay_mode
        assert runtime._live_playback_queue == runtime._replay_frames
        assert runtime._live_refresh_timer is not None
        assert FakeTimer.created == 1

    def test_shell_initialization_displays_real_body_state_without_running(self, tmp_path):
        from sphinxsim import cli as cli_mod

        calls = []
        runtime = cli_mod._ShellPreviewRuntime()
        simulation = MagicMock()
        simulation.buildSimulation.side_effect = lambda: calls.append("build")
        simulation.initializeSimulation.side_effect = lambda: calls.append("initialize")
        runtime._pending_simulation = simulation
        runtime.plotter = MagicMock()
        runtime._particle_visibility = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_particle_body_names = {"WaterBody"}
        runtime._live_particle_colours = {"WaterBody": (0.2, 0.5, 0.8)}
        frame = SimpleNamespace(path=tmp_path / "WaterBody_0.vtp")
        mesh = object()
        with patch("sphinxsim.results.ResultCatalog.latest", return_value={"WaterBody": frame}) as latest, \
             patch("sphinxsim.results.read_particle_mesh", return_value=mesh):
            assert runtime.initialize_simulation() == 0

        latest.assert_called_once_with(tmp_path, ["WaterBody"])
        simulation.run.assert_not_called()
        assert calls == ["build", "initialize"]
        runtime.plotter.add_mesh.assert_called_once_with(
            mesh, name="particle-preview-WaterBody", color=(0.2, 0.5, 0.8),
            opacity=0.95, style="points", point_size=5, label="WaterBody",
            reset_camera=False,
        )
        runtime._particle_visibility.add_actor.assert_called_once_with(
            "WaterBody", runtime.plotter.add_mesh.return_value, mesh, initialized=True
        )
        runtime.plotter.render.assert_called_once()

    def test_shell_initialization_failure_releases_simulation_and_config(self, tmp_path, capsys):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime._pending_simulation = MagicMock()
        runtime._pending_simulation.initializeSimulation.side_effect = RuntimeError("native failure")
        runtime._pending_runtime_config_path = tmp_path / "runtime.json"
        runtime._pending_runtime_config_path.write_text("{}")
        assert runtime.initialize_simulation() == 1
        assert runtime._pending_simulation is None
        assert not runtime._pending_initialized
        assert not (tmp_path / "runtime.json").exists()
        assert "native failure" in capsys.readouterr().err

    def test_shell_continue_start_failure_releases_config(
        self, tmp_path, monkeypatch, capsys
    ):
        from sphinxsim import cli as cli_mod
        from sphinxsim.visualization import preview_runtime as runtime_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime._pending_simulation = MagicMock()
        runtime._pending_initialized = True
        runtime._pending_runtime_config_path = tmp_path / "runtime.json"
        runtime._pending_runtime_config_path.write_text("{}", encoding="utf-8")
        runtime._start_live_refresh = MagicMock()

        class FailingThread:
            def __init__(self, **_kwargs):
                pass

            def start(self):
                raise RuntimeError("thread start failed")

        monkeypatch.setattr(runtime_mod, "Thread", FailingThread)

        assert runtime.continue_to_run() == 1
        assert runtime._live_run_thread is None
        assert runtime._pending_runtime_config_path is None
        assert not (tmp_path / "runtime.json").exists()
        assert "thread start failed" in capsys.readouterr().err

    def test_shell_initial_snapshot_error_keeps_initialized_simulation(self, tmp_path, capsys):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime._pending_simulation = MagicMock()
        runtime.plotter = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_particle_body_names = {"WaterBody"}
        with patch("sphinxsim.results.ResultCatalog.latest", return_value={}):
            assert runtime.initialize_simulation() == 1
        assert runtime._pending_initialized
        assert runtime._pending_simulation is not None
        assert "No initial body-state snapshots" in capsys.readouterr().err
        runtime.discard_pending_simulation()
        assert not runtime._pending_initialized

    def test_config_writer_removes_temp_after_write_failure(self, tmp_path, monkeypatch):
        from sphinxsim.visualization import preview_runtime as runtime_mod

        config_path = tmp_path / "config.json"
        config_path.write_text("original", encoding="utf-8")
        real_named_temporary_file = runtime_mod.tempfile.NamedTemporaryFile
        temporary_paths = []

        class FailingTemporaryFile:
            def __init__(self, *args, **kwargs):
                self.handle = real_named_temporary_file(*args, **kwargs)
                self.name = self.handle.name
                temporary_paths.append(Path(self.name))

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                self.handle.close()

            def write(self, _content):
                raise OSError("write failed")

        monkeypatch.setattr(
            runtime_mod.tempfile, "NamedTemporaryFile", FailingTemporaryFile
        )

        with pytest.raises(OSError, match="write failed"):
            runtime_mod._write_validated_config(
                config_path, SimulationConfig(**_minimal_fluid_config()), "{}"
            )

        assert config_path.read_text(encoding="utf-8") == "original"
        assert len(temporary_paths) == 1
        assert not temporary_paths[0].exists()

    def test_native_initialization_writes_and_displays_body_states(self, tmp_path):
        pytest.importorskip("pyvista")
        from sphinxsim.bindings.loader import load_sphinxsys_core_nd

        try:
            load_sphinxsys_core_nd(2)
        except ImportError as exc:
            pytest.skip(f"Native 2D binding unavailable: {exc}")

        project = Path(__file__).resolve().parents[1]
        source = _DATA_DIR / "dambreak" / "config.json"
        script = """
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch
from types import SimpleNamespace
from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.results import ResultCatalog
from sphinxsim.visualization.preview import ConfigVisualizer
from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

source, root = map(Path, sys.argv[1:])
data = json.loads(source.read_text())
data["geometries"]["global_resolution"]["particle_spacing"] = 0.1
data["particle_generation"]["relaxation_parameters"]["total_iterations"] = 1
data["solver_parameters"].update(end_time=0.05, output_interval=0.01)
case = root / "case.json"
case.write_text(json.dumps(data))
config = SimulationConfig.model_validate(data)
visualizer = ConfigVisualizer(config, root, config_path=case, output_root=root / "run")
vtp_dir = visualizer._try_build_geometries(2, with_particles=True)
simulation, runtime_config = visualizer.take_particle_simulation()
runtime = _ShellPreviewRuntime()
runtime._pending_simulation = simulation
runtime._pending_runtime_config_path = runtime_config
runtime._live_output_dir = vtp_dir
runtime._live_particle_body_names = visualizer._particle_generation_body_names()
runtime.plotter = MagicMock()
runtime._using_background_plotter = True
runtime._animation_output_dir = vtp_dir
runtime._animation_particle_body_names = set(runtime._live_particle_body_names)
timer = MagicMock()
with patch.dict(sys.modules, {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer))}):
    assert runtime.replay_animation(relaxation=True) == 0
    assert all("_ite_" in path.name for _, batch in runtime._live_playback_queue for path in batch.values())
    assert runtime.initialize_simulation() == 0
    timer.stop.assert_called_once()
assert runtime._pending_initialized
assert runtime_config.exists()
frames = ResultCatalog().latest(vtp_dir, sorted(runtime._live_particle_body_names))
assert frames and all(frame.time == 0 for frame in frames.values())
assert runtime.plotter.add_mesh.call_count == len(frames)
assert any(call.args[0].point_data for call in runtime.plotter.add_mesh.call_args_list)
assert runtime._live_run_thread is None
runtime._using_background_plotter = False
assert runtime.continue_to_run() == 0
runtime._live_run_thread.join(timeout=60)
assert not runtime._live_run_thread.is_alive()
assert runtime._animation_run_completed
assert not runtime_config.exists()
final_frames = ResultCatalog().latest(vtp_dir, sorted(runtime._live_particle_body_names))
assert max(frame.time for frame in final_frames.values()) > 0
runtime._using_background_plotter = True
with patch.dict(sys.modules, {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer))}):
    assert runtime.replay_animation() == 0
    assert all("_ite_" not in path.name for _, batch in runtime._live_playback_queue for path in batch.values())
"""
        env = os.environ.copy()
        env["PYTHONPATH"] = str(project) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, "-c", script, str(source), str(tmp_path)],
            cwd=tmp_path, env=env, text=True, encoding="utf-8", capture_output=True, timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    def test_shell_initialize_command_and_slash_form(self):
        from sphinxsim import cli as cli_mod

        with patch.object(cli_mod._ShellPreviewRuntime, "initialize_simulation", return_value=0) as initialize, \
             patch("builtins.input", side_effect=["initialize-simulation", "/initialize-simulation", "exit"]):
            assert main(["shell"]) == 0
        assert initialize.call_count == 2

    @pytest.mark.parametrize("interactive", [False, True])
    def test_shell_lifecycle_commands_do_not_discard_retained_simulation(
        self, monkeypatch, interactive
    ):
        from sphinxsim import cli as cli_mod

        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: interactive))
        calls = []
        with patch.object(cli_mod, "_configure_shell_readline"), \
             patch.object(cli_mod._ShellPreviewRuntime, "open_workspace"), \
             patch.object(cli_mod._ShellPreviewRuntime, "close",
                          side_effect=lambda: calls.append("close")), \
             patch.object(cli_mod._ShellPreviewRuntime, "initialize_simulation",
                          side_effect=lambda: calls.append("initialize")), \
             patch.object(cli_mod._ShellPreviewRuntime, "continue_to_run",
                          side_effect=lambda *_: calls.append("run")), \
             patch.object(cli_mod._ShellPreviewRuntime, "discard_pending_simulation",
                          side_effect=lambda: calls.append("discard")), \
             patch("builtins.input", side_effect=["initialize-simulation", "continue-to-run", "validate", "exit"]):
            assert main(["shell"]) == 0
        assert calls == ["initialize", "run", "discard", "close"]

    def test_shell_animation_does_not_run_if_initialization_fails(self, build_temp_path):
        from sphinxsim import cli as cli_mod

        _, rel = self._write_config(build_temp_path)
        with patch.object(cli_mod._ShellPreviewRuntime, "show_or_update", return_value=0), \
             patch.object(cli_mod._ShellPreviewRuntime, "initialize_simulation", return_value=1), \
             patch.object(cli_mod._ShellPreviewRuntime, "continue_to_run") as run, \
             patch("builtins.input", side_effect=[f"load {rel}", "run --with-animation", "exit"]):
            assert main(["shell"]) == 0
        run.assert_not_called()

    def test_shell_runtime_refreshes_after_run_finishes_before_next_poll(self, tmp_path):
        from sphinxsim import cli as cli_mod

        class FakeTimer:
            def __init__(self):
                self.timeout = MagicMock()
                self.interval = None

            def setInterval(self, interval):
                self.interval = interval

            def start(self):
                pass

            def stop(self):
                pass

        class FakeSimulation:
            def buildSimulation(self):
                pass

            def initializeSimulation(self):
                pass

            def run(self):
                for step in (1, 2):
                    (tmp_path / f"WaterBody_{step}.vtp").touch()

        timer = FakeTimer()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime._pending_simulation = FakeSimulation()
        runtime._pending_initialized = True
        runtime._using_background_plotter = True
        runtime._live_output_dir = tmp_path
        runtime._live_particle_body_names = {"WaterBody"}
        runtime._live_particle_colours = {"WaterBody": "blue"}
        runtime.plotter = MagicMock()
        observed_colours = {}

        def refresh(*args):
            observed_colours.update(args[2])

        with patch.dict(
            sys.modules,
            {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer))},
        ), patch.dict(sys.modules, {"pyvista": SimpleNamespace()}), patch(
            "sphinxsim.visualization.live_particles.refresh_particle_actors",
            side_effect=refresh,
        ) as refresh_particles:
            assert runtime.continue_to_run() == 0
            runtime._live_run_thread.join()
            runtime.pump_ui_events()
            runtime.pump_ui_events()
            runtime._refresh_live_particles()

        assert timer.interval == 75
        refresh_particles.assert_called_once()
        assert observed_colours == {"WaterBody": "blue"}
        assert runtime._live_refresh_timer is None

    def test_shell_runtime_refreshes_through_shared_particle_updater(self, tmp_path):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_particle_body_names = {"WaterBody"}
        runtime._live_run_thread = SimpleNamespace(is_alive=lambda: True)

        with patch.dict(sys.modules, {"pyvista": SimpleNamespace()}), patch(
            "sphinxsim.visualization.live_particles.refresh_particle_actors"
        ) as refresh:
            for _ in range(2):
                runtime._refresh_live_particles()

        assert refresh.call_count == 2
        assert refresh.call_args_list[0].args[4] is refresh.call_args_list[1].args[4]
        assert runtime._live_refresh_timer is None

    def test_replay_separates_relaxation_from_simulation_and_preserves_pending(self, tmp_path):
        from sphinxsim import cli as cli_mod

        timer = MagicMock()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._using_background_plotter = True
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"Water", "Water_Extra"}
        runtime._pending_simulation = MagicMock()
        for name in ("Water_ite_10.vtp", "Water_ite_2.vtp", "Water_2.vtp",
                     "Water_Extra_ite_2.vtp", "Water_Extra_2.vtp", "Water_10.vtp"):
            (tmp_path / name).touch()

        with patch.dict(sys.modules, {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer))}):
            assert runtime.replay_animation(relaxation=True) == 0
            assert [step for step, _ in runtime._live_playback_queue] == [2, 10]
            assert set(runtime._live_playback_queue[0][1]) == {"Water", "Water_Extra"}
            assert all("_ite_" in path.name for _, batch in runtime._live_playback_queue
                       for path in batch.values())
            runtime._animation_run_completed = True
            assert runtime.replay_animation() == 0
            assert [step for step, _ in runtime._live_playback_queue] == [2, 10]
            assert all("_ite_" not in path.name for _, batch in runtime._live_playback_queue
                       for path in batch.values())
        assert runtime._pending_simulation is not None

    def test_initialization_stops_relaxation_timer_and_preserves_output_context(self, tmp_path):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime._pending_simulation = MagicMock()
        runtime.plotter = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_particle_body_names = {"WaterBody"}
        runtime._live_refresh_timer = MagicMock()
        timer = runtime._live_refresh_timer
        runtime._live_replay_mode = True
        runtime._live_playback_queue = [(1, {"WaterBody": tmp_path / "WaterBody_ite_1.vtp"})]
        with patch.object(runtime, "_show_initialized_particles") as show:
            assert runtime.initialize_simulation() == 0
        timer.stop.assert_called_once()
        assert runtime._live_output_dir == tmp_path
        assert runtime._live_particle_body_names == {"WaterBody"}
        assert not runtime._live_playback_queue
        show.assert_called_once()

    def test_completed_relaxation_playback_keeps_initialization_context(self, tmp_path):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._pending_simulation = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_particle_body_names = {"WaterBody"}
        runtime._live_refresh_timer = MagicMock()
        runtime._live_replay_mode = True
        runtime._live_playback_queue = [(1, {"WaterBody": tmp_path / "WaterBody_ite_1.vtp"})]
        with patch.dict(sys.modules, {"pyvista": SimpleNamespace(read=str)}), \
             patch.object(runtime, "_show_initialized_particles") as show:
            runtime._refresh_live_particles()
            assert runtime.initialize_simulation() == 0
        assert runtime._live_output_dir == tmp_path
        assert runtime._live_particle_body_names == {"WaterBody"}
        show.assert_called_once()

    def test_particle_preview_starts_relaxation_playback(self, tmp_path, fluid_config):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._using_background_plotter = True
        visualizer = MagicMock()
        visualizer._spatial_dim.return_value = 2
        visualizer._try_build_geometries.return_value = tmp_path
        visualizer._discover_latest_particle_vtps.return_value = {}
        visualizer._particle_generation_body_names.return_value = {"WaterBody"}
        simulation = MagicMock()
        visualizer.take_particle_simulation.return_value = (simulation, None)
        (tmp_path / "WaterBody_ite_1.vtp").touch()
        timer = MagicMock()
        with patch("sphinxsim.visualization.preview.ConfigVisualizer", return_value=visualizer), \
             patch.dict(sys.modules, {
                 "pyvista": MagicMock(),
                 "qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer)),
             }), \
             patch.object(runtime, "_install_json_editor", return_value=True), \
             patch.object(runtime, "_install_annotation_hover"), \
             patch.object(runtime, "_ensure_replay_toolbar") as ensure_toolbar:
            assert runtime.show_or_update(
                fluid_config, resolved_config_path=tmp_path / "case.json", with_particles=True
            ) == 0

        visualizer._discover_latest_particle_vtps.assert_called_once_with(tmp_path, generation_only=True)
        assert runtime._pending_simulation is simulation
        assert runtime._live_replay_mode
        assert runtime._live_playback_queue[0][1]["WaterBody"].name == "WaterBody_ite_1.vtp"
        timer.start.assert_called_once()
        ensure_toolbar.assert_called_once_with()

    def test_relaxation_replay_reports_missing_snapshots(self, tmp_path, capsys):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"WaterBody"}
        (tmp_path / "WaterBody_1.vtp").touch()
        assert runtime.replay_animation(relaxation=True) == 1
        assert "No relaxation particle snapshots" in capsys.readouterr().err

    def test_automatic_relaxation_reports_unavailable_qt_without_failing_preview(
        self, tmp_path, fluid_config, capsys
    ):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        visualizer = MagicMock()
        visualizer._spatial_dim.return_value = 2
        visualizer._try_build_geometries.return_value = tmp_path
        visualizer._discover_latest_particle_vtps.return_value = {}
        visualizer._particle_generation_body_names.return_value = {"WaterBody"}
        simulation = MagicMock()
        visualizer.take_particle_simulation.return_value = (simulation, None)
        (tmp_path / "WaterBody_ite_1.vtp").touch()
        with patch("sphinxsim.visualization.preview.ConfigVisualizer", return_value=visualizer), \
             patch.dict(sys.modules, {"pyvista": MagicMock()}), \
             patch.object(runtime, "_install_annotation_hover"):
            assert runtime.show_or_update(
                fluid_config, resolved_config_path=tmp_path / "case.json", with_particles=True
            ) == 0
        assert runtime._pending_simulation is simulation
        assert "Relaxation playback unavailable" in capsys.readouterr().err

    def test_shell_runtime_polls_live_snapshots_every_75ms(self):
        from sphinxsim import cli as cli_mod

        class FakeTimer:
            def __init__(self):
                self.timeout = MagicMock()
                self.interval = None

            def setInterval(self, interval):
                self.interval = interval

            def start(self):
                pass

        timer = FakeTimer()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._live_output_dir = Path(".")
        runtime._live_particle_body_names = {"WaterBody"}
        runtime._live_run_thread = SimpleNamespace(is_alive=lambda: True)
        runtime._using_background_plotter = True
        with patch.dict(
            sys.modules,
            {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer))},
        ), patch.dict(sys.modules, {"pyvista": SimpleNamespace()}), patch(
            "sphinxsim.visualization.live_particles.refresh_particle_actors"
        ) as refresh:
            runtime._start_live_refresh()
            assert timer.interval == 75
            runtime._refresh_live_particles()
            assert timer.interval == 75

        refresh.assert_called_once()

    def test_shell_runtime_skips_empty_particle_mesh(self, tmp_path):
        from sphinxsim import cli as cli_mod

        plotter = MagicMock()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = plotter
        runtime._live_output_dir = tmp_path
        runtime._live_particle_body_names = {"WaterBody"}
        (tmp_path / "WaterBody_1.vtp").touch()

        with patch.dict(
            sys.modules,
            {"pyvista": SimpleNamespace(read=lambda _path: SimpleNamespace(n_points=0))},
        ):
            runtime._refresh_live_particles()
            runtime._refresh_live_particles()

        plotter.add_mesh.assert_not_called()

    @pytest.mark.parametrize("hidden_by", ["particle menu", "body visibility"])
    def test_shell_live_and_replay_frames_keep_particle_visibility(self, tmp_path, fluid_config, hidden_by):
        from sphinxsim import cli as cli_mod
        from sphinxsim.visualization.particle_visibility import ParticleVisibility

        plotter = MagicMock()
        actors = [MagicMock(), MagicMock()]
        plotter.add_mesh.side_effect = actors
        visibility = ParticleVisibility(plotter)
        visibility.set_scene("run", fluid_config)
        if hidden_by == "particle menu":
            visibility.hidden.add("WaterBody")
        else:
            visibility.shape_visibility["shape:WaterBody"] = False
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = plotter
        runtime._particle_visibility = visibility
        runtime._live_output_dir = tmp_path
        runtime._live_replay_mode = True
        runtime._live_playback_queue = [
            (1, {"WaterBody": tmp_path / "WaterBody_1.vtp"}),
            (2, {"WaterBody": tmp_path / "WaterBody_2.vtp"}),
        ]
        with patch.object(visibility, "_update_legend"), patch.dict(
            sys.modules,
            {"pyvista": SimpleNamespace(read=lambda _path: SimpleNamespace(n_points=1))},
        ):
            runtime._refresh_live_particles()
            runtime._refresh_live_particles()

        for actor in actors:
            actor.SetVisibility.assert_called_once_with(False)
        assert visibility.actors["WaterBody"] is actors[-1]

    def test_live_and_replay_updates_reuse_actor_and_keep_editor_visibility(
        self, tmp_path, fluid_config
    ):
        from unittest.mock import call

        from sphinxsim import cli as cli_mod
        from sphinxsim.visualization.live_particles import refresh_particle_actors
        from sphinxsim.visualization.particle_visibility import ParticleVisibility

        actor = MagicMock()
        plotter = MagicMock()
        plotter.renderer.actors = {"particle-preview-WaterBody": actor}
        visibility = ParticleVisibility(plotter)
        visibility.set_scene("run", fluid_config)
        first_mesh = SimpleNamespace(points=[], point_data={}, field_data={})
        live_mesh = SimpleNamespace(points=[], point_data={}, field_data={})
        replay_mesh = SimpleNamespace(
            n_points=1, points=[], point_data={}, field_data={}
        )
        with patch.object(visibility, "_update_legend"):
            visibility.add_actor("WaterBody", actor, first_mesh)
            actor.SetVisibility(False)

        frame = SimpleNamespace(path=tmp_path / "WaterBody_1.vtp", version=1, generation=False)
        catalog = MagicMock()
        catalog.latest.return_value = {"WaterBody": frame}
        with patch(
            "sphinxsim.visualization.live_particles.read_particle_mesh",
            return_value=live_mesh,
        ), patch.object(visibility, "_update_legend"):
            refresh_particle_actors(
                plotter, tmp_path, {"WaterBody": "blue"}, {}, catalog, visibility
            )

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = plotter
        runtime._particle_visibility = visibility
        runtime._live_output_dir = tmp_path
        runtime._particle_time_display = MagicMock()
        runtime._live_replay_mode = True
        runtime._live_playback_queue = [
            (2, {"WaterBody": tmp_path / "WaterBody_2.vtp"}),
        ]
        with patch.object(visibility, "_update_legend"), patch.dict(
            sys.modules,
            {"pyvista": SimpleNamespace(read=lambda _path: replay_mesh)},
        ):
            runtime._refresh_live_particles()

        plotter.add_mesh.assert_not_called()
        assert visibility.actors["WaterBody"] is actor
        actor.SetVisibility.assert_has_calls([call(True), call(False)], any_order=False)
        assert (
            actor.GetMapper().SetInputData.call_args_list[-1].args[0]
            is replay_mesh
        )

    def test_shell_runtime_replays_recorded_frames_at_25_fps(self, tmp_path):
        from sphinxsim import cli as cli_mod

        class FakeTimer:
            def __init__(self):
                self.timeout = MagicMock()
                self.interval = None

            def setInterval(self, interval):
                self.interval = interval

            def start(self):
                pass

            def stop(self):
                pass

        timer = FakeTimer()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._using_background_plotter = True
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"WaterBody"}
        runtime._animation_run_completed = True
        (tmp_path / "WaterBody_1.vtp").touch()
        (tmp_path / "WaterBody_2.vtp").touch()

        with patch.dict(
            sys.modules,
            {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer))},
        ):
            assert runtime.replay_animation() == 0

        assert timer.interval == 40
        assert len(runtime._live_playback_queue) == 2
        assert runtime._live_replay_mode is True
        with patch.dict(
            sys.modules,
            {
                "pyvista": SimpleNamespace(
                    read=lambda path: SimpleNamespace(n_points=10, path=path)
                )
            },
        ):
            runtime._refresh_live_particles()
            runtime._refresh_live_particles()

        assert runtime.plotter.add_mesh.call_count == 2
        assert all(
            call.kwargs["reset_camera"] is False
            for call in runtime.plotter.add_mesh.call_args_list
        )
        assert runtime._live_replay_mode is False
        assert runtime._live_refresh_timer is None

    def test_shell_runtime_does_not_replay_before_run_finishes(self, tmp_path, capsys):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"WaterBody"}

        assert runtime.replay_animation() == 1
        assert "Run the simulation before replaying" in capsys.readouterr().err

    def test_shell_runtime_replays_snapshots_after_continued_run_fails(
        self, tmp_path, capsys
    ):
        from sphinxsim import cli as cli_mod

        class FakeSimulation:
            def run(self):
                raise RuntimeError("solver failed after writing snapshots")

        runtime = cli_mod._ShellPreviewRuntime()
        runtime._pending_simulation = FakeSimulation()
        runtime._pending_initialized = True
        runtime._using_background_plotter = True
        runtime.plotter = MagicMock()
        runtime._live_output_dir = tmp_path
        runtime._live_particle_body_names = {"WaterBody"}
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"WaterBody"}
        (tmp_path / "WaterBody_1.vtp").touch()
        timer = MagicMock()

        with patch.dict(
            sys.modules,
            {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer))},
        ):
            assert runtime.continue_to_run() == 0
            runtime._live_run_thread.join()
            assert runtime._animation_run_completed
            assert runtime.replay_animation() == 0

        assert len(runtime._live_playback_queue) == 1
        assert "solver failed after writing snapshots" in capsys.readouterr().err

    def test_shell_runtime_opens_window_for_replay_after_regular_run(self, tmp_path):
        from sphinxsim import cli as cli_mod

        class FakeTimer:
            def __init__(self):
                self.timeout = MagicMock()

            def setInterval(self, _interval):
                pass

            def start(self):
                pass

        timer = FakeTimer()
        plotter = MagicMock()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"WaterBody"}
        runtime._animation_run_completed = True
        runtime._animation_config = SimulationConfig(**_minimal_fluid_config())
        runtime._animation_config_path = tmp_path / "config.json"
        (tmp_path / "WaterBody_1.vtp").touch()

        def create_preview(*_args, **_kwargs):
            runtime.plotter = plotter
            runtime._using_background_plotter = True
            return 0

        with patch.dict(
            sys.modules,
            {"qtpy": SimpleNamespace(QtCore=SimpleNamespace(QTimer=lambda: timer))},
        ), patch.object(
            runtime, "show_or_update", side_effect=create_preview
        ) as show_or_update:
            assert runtime.replay_animation() == 0

        show_or_update.assert_called_once_with(
            runtime._animation_config,
            resolved_config_path=runtime._animation_config_path,
            with_particles=False,
            force=True,
        )
        assert runtime.plotter is plotter
        assert runtime._using_background_plotter is True

    def test_shell_replay_command_calls_runtime(self):
        from sphinxsim import cli as cli_mod

        with patch.object(
            cli_mod._ShellPreviewRuntime, "replay_animation", return_value=0
        ) as replay:
            with patch("builtins.input", side_effect=["replay", "exit"]):
                assert main(["shell"]) == 0

        replay.assert_called_once_with()

    @pytest.mark.parametrize("interactive", [False, True])
    def test_shell_relaxation_replay_and_slash_form_preserve_simulation(
        self, monkeypatch, interactive
    ):
        from sphinxsim import cli as cli_mod

        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: interactive))
        calls = []
        with patch.object(cli_mod, "_configure_shell_readline"), \
             patch.object(cli_mod._ShellPreviewRuntime, "open_workspace"), \
             patch.object(cli_mod._ShellPreviewRuntime, "close",
                          side_effect=lambda: calls.append("close")), \
             patch.object(cli_mod._ShellPreviewRuntime, "replay_animation",
                          side_effect=lambda **kwargs: calls.append(kwargs)), \
             patch.object(cli_mod._ShellPreviewRuntime, "initialize_simulation",
                          side_effect=lambda: calls.append("initialize")), \
             patch.object(cli_mod._ShellPreviewRuntime, "discard_pending_simulation",
                          side_effect=lambda: calls.append("discard")), \
             patch("builtins.input", side_effect=[
                 "replay --relaxation", "/replay --relaxation", "initialize-simulation", "exit"
             ]):
            assert main(["shell"]) == 0
        assert calls == [{"relaxation": True}, {"relaxation": True}, "initialize", "close"]

    def test_shell_continue_to_run_uses_fixed_refresh_interval(self):
        from sphinxsim import cli as cli_mod

        with patch.object(cli_mod._ShellPreviewRuntime, "continue_to_run", return_value=0) as continue_to_run:
            with patch("builtins.input", side_effect=["continue-to-run", "exit"]):
                assert main(["shell"]) == 0

        continue_to_run.assert_called_once_with()

    def test_shell_continue_to_run_rejects_removed_refresh_interval(self, capsys):
        from sphinxsim import cli as cli_mod

        with patch.object(cli_mod._ShellPreviewRuntime, "continue_to_run", return_value=0) as continue_to_run:
            with patch("builtins.input", side_effect=["continue-to-run --refresh-interval 2.5", "exit"]):
                assert main(["shell"]) == 0

        continue_to_run.assert_not_called()
        assert "Usage: continue-to-run" in capsys.readouterr().err

    def test_shell_runtime_releases_pending_simulation_for_other_command(self, build_temp_path):
        _, rel = self._write_config(build_temp_path)
        pending_simulation = object()

        with patch.dict(sys.modules, {"pyvista": MagicMock()}):
            with patch(
                "sphinxsim.cli._ShellPreviewRuntime.show_or_update",
                return_value=0,
            ):
                with patch.object(
                    __import__("sphinxsim.cli", fromlist=["_ShellPreviewRuntime"])._ShellPreviewRuntime,
                    "discard_pending_simulation",
                ) as discard:
                    with patch("builtins.input", side_effect=[f"load {rel}", "preview", "exit"]):
                        rc = main(["shell"])

        assert rc == 0
        assert discard.call_count >= 2

    @pytest.mark.parametrize("emits_close_signal", [False, True])
    def test_shell_runtime_close_releases_pending_simulation(
        self, tmp_path, emits_close_signal
    ):
        from sphinxsim import cli as cli_mod

        runtime = cli_mod._ShellPreviewRuntime()
        simulation = MagicMock()
        simulation._is_subprocess_simulation = True
        runtime._pending_simulation = simulation
        runtime._pending_runtime_config_path = tmp_path / "runtime.json"
        runtime._pending_runtime_config_path.write_text("{}", encoding="utf-8")
        runtime._pending_initialized = True
        plotter = MagicMock()
        if emits_close_signal:
            plotter.close.side_effect = runtime._on_preview_window_closed
        runtime.plotter = plotter

        runtime.close()

        plotter.close.assert_called_once_with()
        simulation.close.assert_called_once_with()
        assert runtime._pending_simulation is None
        assert runtime._pending_runtime_config_path is None
        assert not runtime._pending_initialized
        assert not (tmp_path / "runtime.json").exists()

    def test_shell_runtime_does_not_require_legacy_view_widgets(self, tmp_path, monkeypatch):
        from sphinxsim import cli as cli_mod

        cfg = SimulationConfig(**_minimal_fluid_config())
        runtime = cli_mod._ShellPreviewRuntime()

        class FakeVisualizer:
            used_cpp_bounds = False

            def __init__(self, *args, **kwargs):
                pass

            def _spatial_dim(self):
                return 2

            def _populate_plotter(self, plotter, vtp_dir, latest_particle_vtps):
                return None

            def install_visibility_controls(self, plotter):
                return None

            def _configure_default_view(self, plotter, ndim):
                return None

            def _try_build_geometries(self, ndim, with_particles=False):
                return None

            def _discover_latest_particle_vtps(self, vtp_dir):
                return {}

        class FakePlotter:
            def clear(self):
                pass

            def add_axes(self):
                pass

            def show_grid(self, **kwargs):
                pass

            def show(self, **kwargs):
                pass

            def render(self):
                pass

        class FakePyVista:
            def Plotter(self, **kwargs):
                return FakePlotter()

        monkeypatch.setitem(sys.modules, "pyvista", FakePyVista())
        monkeypatch.setitem(sys.modules, "pyvistaqt", None)
        monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)

        with patch("sphinxsim.visualization.preview.ConfigVisualizer", FakeVisualizer):
            rc = runtime.show_or_update(
                cfg,
                resolved_config_path=tmp_path / "config.json",
                with_particles=False,
            )

        assert rc == 0
        assert not runtime._using_background_plotter

    @pytest.mark.parametrize("same_path", [True, False])
    def test_shell_preview_camera_is_preserved_only_for_same_path(
        self, tmp_path, monkeypatch, same_path
    ):
        from sphinxsim import cli as cli_mod

        cfg = SimulationConfig(**_minimal_fluid_config())
        config_path = tmp_path / "config.json"

        class FakeCamera:
            parallel_projection = True
            parallel_scale = 3.5
            view_angle = 27.0

        class FakePlotter:
            def __init__(self):
                self.camera = FakeCamera()
                self.camera_position = [
                    (4.0, 5.0, 6.0),
                    (0.5, 0.5, 0.0),
                    (0.0, 1.0, 0.0),
                ]

            def clear(self):
                pass

            def add_axes(self):
                pass

            def show_grid(self, **kwargs):
                pass

            def render(self):
                pass

        class FakeVisualizer:
            def install_visibility_controls(self, plotter):
                pass

            used_cpp_bounds = False
            legend_actor = None

            def __init__(self, *args, **kwargs):
                pass

            def _spatial_dim(self):
                return 2

            def _try_build_geometries(self, ndim, with_particles=False):
                return None

            def _discover_latest_particle_vtps(self, vtp_dir, generation_only=False):
                return {}

            def _populate_plotter(self, *args):
                pass

            def take_particle_simulation(self):
                return None

            def _particle_generation_body_names(self):
                return []

            def _configure_default_view(self, plotter, ndim):
                plotter.camera_position = [
                    (0.0, 0.0, 10.0),
                    (0.0, 0.0, 0.0),
                    (0.0, 1.0, 0.0),
                ]
                plotter.camera.parallel_scale = 10.0

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = FakePlotter()
        runtime._using_background_plotter = True
        runtime._preview_spatial_dim = 2
        runtime._preview_path = (
            config_path if same_path else tmp_path / "different-config.json"
        )
        runtime._json_editor = {"refresh": lambda *_args: True}
        monkeypatch.setitem(sys.modules, "pyvista", SimpleNamespace())
        monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)

        with patch("sphinxsim.visualization.preview.ConfigVisualizer", FakeVisualizer):
            result = runtime.show_or_update(
                cfg,
                resolved_config_path=config_path,
                with_particles=True,
                force=True,
            )

        assert result == 0
        if same_path:
            assert runtime.plotter.camera_position == (
                (4.0, 5.0, 6.0),
                (0.5, 0.5, 0.0),
                (0.0, 1.0, 0.0),
            )
            assert runtime.plotter.camera.parallel_scale == 3.5
        else:
            assert runtime.plotter.camera_position == [
                (0.0, 0.0, 10.0),
                (0.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
            ]
            assert runtime.plotter.camera.parallel_scale == 10.0
        assert runtime.plotter.camera.parallel_projection is True
        assert runtime.plotter.camera.view_angle == 27.0

    def test_shell_runtime_rebinds_editor_when_preview_path_changes(self, tmp_path, monkeypatch):
        """An existing editor must follow the newly loaded shell config file."""
        from sphinxsim import cli as cli_mod

        cfg = SimulationConfig(**_minimal_fluid_config())
        config_a = tmp_path / "preview-a.json"
        config_b = tmp_path / "preview-b.json"
        visualizer_paths: list[Path] = []
        visibility_states: list[dict[str, bool]] = []

        class FakeVisualizer:
            used_cpp_bounds = False
            legend_actor = None
            _body_shape_actors = {}

            def __init__(self, _config, _project_root, *, config_path, off_screen, visibility):
                visualizer_paths.append(config_path)
                visibility_states.append(visibility)

            def _spatial_dim(self):
                return 2

            def _populate_plotter(self, plotter, vtp_dir, latest_particle_vtps):
                return None

            def install_visibility_controls(self, plotter):
                return None

            def _configure_default_view(self, plotter, ndim):
                return None

            def set_body_geometry_clipping(self, *args):
                return None

            def _try_build_geometries(self, ndim, with_particles=False):
                return None

            def _discover_latest_particle_vtps(self, vtp_dir):
                return {}

        class FakePlotter:
            def clear(self):
                return None

            def add_axes(self):
                return None

            def show_grid(self, **kwargs):
                return None

            def render(self):
                return None

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = FakePlotter()
        runtime._using_background_plotter = True
        refresh_editor = MagicMock()
        runtime._json_editor = {"refresh": refresh_editor}
        runtime._particle_visibility = MagicMock()

        monkeypatch.setitem(sys.modules, "pyvista", SimpleNamespace())
        monkeypatch.setitem(sys.modules, "pyvistaqt", SimpleNamespace(BackgroundPlotter=object))
        monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)

        with patch("sphinxsim.visualization.preview.ConfigVisualizer", FakeVisualizer):
            assert runtime.show_or_update(cfg, resolved_config_path=config_a, with_particles=False) == 0
            runtime._preview_visibility["shape:WaterBody"] = False
            changed_cfg = SimulationConfig(**_minimal_fluid_config())
            changed_cfg.gravity[1] = -8.0
            assert runtime.show_or_update(
                changed_cfg,
                resolved_config_path=config_a,
                with_particles=False,
                force=True,
            ) == 0
            assert runtime.show_or_update(
                changed_cfg,
                resolved_config_path=config_b,
                with_particles=False,
                force=True,
            ) == 0

        assert visualizer_paths == [config_a.resolve(), config_a.resolve(), config_b.resolve()]
        assert [call.args[1] for call in refresh_editor.call_args_list] == [
            config_a.resolve(),
            config_a.resolve(),
            config_b.resolve(),
        ]
        assert visibility_states[0] is visibility_states[1]
        assert visibility_states[1] == {"shape:WaterBody": False}
        assert visibility_states[2] is not visibility_states[1]
        assert visibility_states[2] == {}
        scene_keys = [
            call.args[0]
            for call in runtime._particle_visibility.set_scene.call_args_list
        ]
        assert scene_keys[0] == scene_keys[1]
        assert scene_keys[1] != scene_keys[2]

    def test_shell_runtime_removes_replaced_pending_simulation_config(self, tmp_path, monkeypatch):
        from sphinxsim import cli as cli_mod

        cfg = SimulationConfig(**_minimal_fluid_config())
        old_config = tmp_path / "old-runtime.json"
        new_config = tmp_path / "new-runtime.json"
        old_config.write_text("{}", encoding="utf-8")
        new_config.write_text("{}", encoding="utf-8")

        class FakeVisualizer:
            def install_visibility_controls(self, plotter):
                pass

            legend_actor = None

            def __init__(self, *_args, **_kwargs):
                pass

            def _spatial_dim(self):
                return 2

            def _try_build_geometries(self, _ndim, with_particles=False):
                return None

            def _discover_latest_particle_vtps(self, _vtp_dir, generation_only=False):
                return {}

            def _populate_plotter(self, *_args):
                return None

            def _configure_default_view(self, *_args):
                return None

            def take_particle_simulation(self):
                return object(), new_config

            def _particle_generation_body_names(self):
                return []

        class FakePlotter:
            def clear(self):
                return None

            def add_axes(self):
                return None

            def show_grid(self, **_kwargs):
                return None

            def show(self, **_kwargs):
                return None

            def render(self):
                return None

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = FakePlotter()
        runtime._pending_simulation = object()
        runtime._pending_runtime_config_path = old_config
        runtime._install_annotation_hover = lambda _visualizer: None
        runtime.replay_animation = MagicMock()

        monkeypatch.setitem(sys.modules, "pyvista", SimpleNamespace())
        monkeypatch.setitem(sys.modules, "pyvistaqt", None)
        monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)

        with patch("sphinxsim.visualization.preview.ConfigVisualizer", FakeVisualizer):
            assert runtime.show_or_update(
                cfg,
                resolved_config_path=tmp_path / "config.json",
                with_particles=True,
            ) == 0

        assert not old_config.exists()
        assert new_config.exists()
        assert runtime._pending_runtime_config_path == new_config
        runtime.discard_pending_simulation()
        assert not new_config.exists()

    def test_shell_runtime_preserves_editor_when_preview_reset_is_canceled(
        self, tmp_path, monkeypatch
    ):
        """Canceling the warning must leave both editor and preview state untouched."""
        from sphinxsim import cli as cli_mod

        cfg = SimulationConfig(**_minimal_fluid_config())
        config_path = tmp_path / "config.json"
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._using_background_plotter = True
        refresh_editor = MagicMock(return_value=False)
        runtime._json_editor = {"refresh": refresh_editor}

        monkeypatch.setitem(sys.modules, "pyvista", SimpleNamespace())

        assert (
            runtime.show_or_update(
                cfg,
                resolved_config_path=config_path,
                with_particles=False,
            )
            == 0
        )

        refresh_editor.assert_called_once_with(cfg, config_path, False)
        assert runtime.last_signature is None
        runtime.plotter.clear.assert_not_called()

    def test_shell_runtime_recreates_preview_after_user_closes_window(self, tmp_path, monkeypatch):
        """Closing the native Qt window must allow the same config to reopen."""
        from sphinxsim import cli as cli_mod
        import sphinxsim.visualization.preview_runtime as preview_runtime_mod

        cfg = SimulationConfig(**_minimal_fluid_config())
        config_path = tmp_path / "config.json"

        class FakeVisualizer:
            used_cpp_bounds = False

            def __init__(self, *args, **kwargs):
                pass

            def _spatial_dim(self):
                return 2

            def _populate_plotter(self, plotter, vtp_dir, latest_particle_vtps):
                return None

            def install_visibility_controls(self, plotter):
                return None

            def _configure_default_view(self, plotter, ndim):
                return None

            def _try_build_geometries(self, ndim, with_particles=False):
                return None

            def _discover_latest_particle_vtps(self, vtp_dir):
                return {}

        class FakeSignal:
            def __init__(self):
                self.callback = None

            def connect(self, callback):
                self.callback = callback

            def emit(self):
                assert self.callback is not None
                self.callback()

        class FakeBackgroundPlotter:
            instances: list["FakeBackgroundPlotter"] = []

            def __init__(self, **kwargs):
                self.app_window = SimpleNamespace(signal_close=FakeSignal())
                self.instances.append(self)

            def clear(self):
                return None

            def add_axes(self):
                return None

            def show_grid(self, **kwargs):
                return None

            def render(self):
                return None

        runtime = cli_mod._ShellPreviewRuntime()
        monkeypatch.setattr(runtime, "_install_json_editor", MagicMock())
        monkeypatch.setattr(
            preview_runtime_mod, "_shell_preview_window_class", lambda: object
        )
        monkeypatch.setitem(sys.modules, "pyvista", SimpleNamespace())
        monkeypatch.setitem(sys.modules, "pyvistaqt", SimpleNamespace(BackgroundPlotter=FakeBackgroundPlotter))
        monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)

        with patch("sphinxsim.visualization.preview.ConfigVisualizer", FakeVisualizer):
            assert runtime.show_or_update(cfg, resolved_config_path=config_path, with_particles=False) == 0
            first_plotter = runtime.plotter
            assert first_plotter is FakeBackgroundPlotter.instances[0]

            first_plotter.app_window.signal_close.emit()
            assert runtime.plotter is None
            assert runtime.last_signature is None
            assert runtime._shell_exit_requested

            assert runtime.show_or_update(cfg, resolved_config_path=config_path, with_particles=False) == 0

        assert len(FakeBackgroundPlotter.instances) == 2
        assert runtime.plotter is FakeBackgroundPlotter.instances[1]

    def test_shell_runtime_hover_enlarges_annotation_font(self):
        from sphinxsim import cli as cli_mod

        class FakeTextProperty:
            def __init__(self, size=8):
                self.size = size

            def SetFontSize(self, size):
                self.size = int(size)

        class FakeMapper:
            def __init__(self, prop):
                self.prop = prop

            def GetLabelTextProperty(self):
                return self.prop

            def Modified(self):
                return None

        class FakeActor:
            def __init__(self, size=8):
                self.prop = FakeTextProperty(size=size)
                self.mapper = FakeMapper(self.prop)

            def GetMapper(self):
                return self.mapper

            def Modified(self):
                return None

        class FakeInteractor:
            def __init__(self):
                self._observers = {}
                self._next_tag = 1
                self._pos = (0, 0)

            def AddObserver(self, event_name, callback):
                tag = self._next_tag
                self._next_tag += 1
                self._observers[event_name] = callback
                return tag

            def RemoveObserver(self, tag):
                return None

            def GetEventPosition(self):
                return self._pos

            def trigger_mouse_move(self, x, y):
                self._pos = (x, y)
                callback = self._observers.get("MouseMoveEvent")
                if callback is not None:
                    callback(self, "MouseMoveEvent")

        class FakeCoordinate:
            def __init__(self):
                self._value = (0.0, 0.0, 0.0)

            def SetCoordinateSystemToWorld(self):
                return None

            def SetValue(self, x, y, z):
                self._value = (float(x), float(y), float(z))

            def GetComputedDisplayValue(self, renderer):
                return (int(self._value[0]), int(self._value[1]))

        class FakeVtkModule:
            def __init__(self, actor):
                self.actor = actor

            def vtkCoordinate(self):
                return FakeCoordinate()

        class FakeIrenWrapper:
            def __init__(self, interactor):
                self.interactor = interactor

        class FakePlotter:
            def __init__(self, interactor):
                self.iren = FakeIrenWrapper(interactor)
                self.renderer = object()

            def render(self):
                return None

        actor = FakeActor(size=8)
        interactor = FakeInteractor()

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = FakePlotter(interactor)
        runtime._using_background_plotter = True

        class FakeVisualizer:
            @property
            def annotation_label_actors(self):
                return [{
                    "actor": actor,
                    "font_size": 8,
                    "points": [(20.0, 20.0, 0.0)],
                    "labels": ["demo annotation"],
                    "text_color": "white",
                    "config_path": "geometries.oriented_boxes.0",
                }]

        with patch.dict(sys.modules, {"vtk": FakeVtkModule(actor)}):
            runtime._install_annotation_hover(FakeVisualizer())

        assert actor.prop.size == 8
        interactor.trigger_mouse_move(55, 24)
        assert actor.prop.size == 12
        interactor.trigger_mouse_move(1, 1)
        assert actor.prop.size == 8

    def test_hover_rebuild_rebinds_annotation_and_preserves_visibility(self):
        from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

        class Actor:
            def __init__(self):
                self.visible = True

            def GetMapper(self):
                return object()

            def GetVisibility(self):
                return self.visible

            def SetVisibility(self, visible):
                self.visible = bool(visible)

        class Interactor:
            def __init__(self):
                self.observers = {}

            def AddObserver(self, event, callback):
                self.observers[event] = callback
                return event

            def GetEventPosition(self):
                return (20, 20)

            def trigger(self, event):
                self.observers[event](self, event)

        class Coordinate:
            def SetCoordinateSystemToWorld(self):
                pass

            def SetValue(self, *args):
                pass

            def GetComputedDisplayValue(self, renderer):
                return (20, 20)

        entry = {
            "actor": Actor(),
            "font_size": 8,
            "points": [(0.0, 0.0, 0.0)],
            "labels": ["label"],
            "config_path": "gravity",
            "label_options": {
                "shape_color": (0.2, 0.2, 0.2),
                "shape_opacity": 0.96,
                "background_opacity": 0.96,
            },
        }

        class Visualizer:
            annotation_label_actors = [entry]

        interactor = Interactor()
        runtime = _ShellPreviewRuntime()
        runtime._using_background_plotter = True
        runtime.plotter = SimpleNamespace(
            iren=SimpleNamespace(interactor=interactor),
            renderer=object(),
            remove_actor=lambda *args, **kwargs: None,
            add_point_labels=MagicMock(side_effect=lambda *args, **kwargs: Actor()),
        )
        revealed = []
        runtime._json_editor = {"reveal_path": revealed.append}
        visualizer = Visualizer()
        with patch.dict(sys.modules, {"vtk": SimpleNamespace(vtkCoordinate=Coordinate)}):
            runtime._install_annotation_hover(visualizer)

        for key, value in entry["label_options"].items():
            assert runtime.plotter.add_point_labels.call_args.kwargs[key] == value
        interactor.trigger("MouseMoveEvent")
        entry["actor"].SetVisibility(False)
        interactor.trigger("MouseMoveEvent")
        assert not entry["actor"].GetVisibility()
        assert revealed == []

    def test_annotation_visibility_and_position_persist_for_same_config(self):
        from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

        class Actor:
            def __init__(self):
                self.visible = True

            def GetMapper(self):
                return object()

            def GetVisibility(self):
                return self.visible

            def SetVisibility(self, visible):
                self.visible = bool(visible)

        class Renderer:
            def SetWorldPoint(self, x, y, z, w):
                self.world = (x, y, z, w)

            def WorldToDisplay(self):
                self.display = self.world[:3]

            def GetDisplayPoint(self):
                return self.display

            def SetDisplayPoint(self, x, y, z):
                self.display = (x, y, z)

            def DisplayToWorld(self):
                self.world = (*self.display, 1.0)

            def GetWorldPoint(self):
                return self.world

        class Interactor:
            def __init__(self):
                self.observers = {}
                self.position = (20, 20)

            def AddObserver(self, event, callback):
                self.observers[event] = callback
                return event

            def RemoveObserver(self, tag):
                self.observers.pop(tag, None)

            def GetEventPosition(self):
                return self.position

            def trigger(self, event, x, y):
                self.position = (x, y)
                self.observers[event](self, event)

        class Coordinate:
            def SetCoordinateSystemToWorld(self):
                pass

            def SetValue(self, *args):
                pass

            def GetComputedDisplayValue(self, renderer):
                return (20, 20)

        class Visualizer:
            def __init__(self, entry, config_path=Path("same-preview.json")):
                self.annotation_label_actors = [entry]
                self.config_path = config_path

        interactor = Interactor()
        renderer = Renderer()
        runtime = _ShellPreviewRuntime()
        runtime._using_background_plotter = True
        runtime.plotter = SimpleNamespace(
            iren=SimpleNamespace(interactor=interactor),
            renderer=renderer,
            remove_actor=lambda *args, **kwargs: None,
            add_point_labels=MagicMock(side_effect=lambda *args, **kwargs: Actor()),
            render=lambda: None,
        )
        config_path = Path("same-preview.json")
        runtime._annotation_ui_state_path = str(config_path.resolve())
        runtime._annotation_ui_state = {
            "gravity": {"visible": False, "point": (8.0, 9.0, 5.0)}
        }

        def make_entry():
            return {
                "actor": Actor(),
                "font_size": 8,
                "points": [(5.0, 5.0, 5.0)],
                "labels": ["label"],
                "config_path": "gravity",
                "object_bounds": (0, 10, 0, 10, 0, 10),
            }

        with patch.dict(sys.modules, {"vtk": SimpleNamespace(vtkCoordinate=Coordinate)}):
            entry = make_entry()
            runtime._install_annotation_hover(Visualizer(entry, config_path))
            assert entry["points"][0] == (8.0, 9.0, 5.0)
            assert not entry["actor"].GetVisibility()
            assert runtime.plotter.add_point_labels.call_args.args[0][0] == (
                8.0,
                9.0,
                5.0,
            )

            rebuilt_entry = make_entry()
            runtime._install_annotation_hover(Visualizer(rebuilt_entry, config_path))
            assert rebuilt_entry["points"][0] == (8.0, 9.0, 5.0)
            assert not rebuilt_entry["actor"].GetVisibility()

            other_entry = make_entry()
            runtime._install_annotation_hover(
                Visualizer(other_entry, Path("different-preview.json"))
            )
            assert other_entry["points"][0] == (5.0, 5.0, 5.0)
            assert runtime._annotation_ui_state["gravity"] == {"visible": True}

            from sphinxsim.visualization.preview import ConfigVisualizer

            entry = make_entry()
            entry["visibility_keys"] = ("box:region", "shape:body")
            visualizer = ConfigVisualizer(
                None, Path("."), config_path=config_path,
                visibility={"box:region": False, "shape:body": True},
            )
            visualizer._annotation_label_actors = [entry]
            visualizer._register_visibility(entry["actor"], *entry["visibility_keys"])
            runtime._preview_visualizer = visualizer
            runtime._install_annotation_hover(visualizer)
            assert not entry["actor"].GetVisibility()
            visualizer.set_visibility("box:region", True)
            assert entry["actor"].GetVisibility()
            visualizer.set_annotation_visibility(entry["actor"], False)
            visualizer.set_visibility("shape:body", False)
            visualizer.set_visibility("shape:body", True)
            assert not entry["actor"].GetVisibility()
            runtime._rebuild_label_actor(entry, 12)
            assert not entry["actor"].GetVisibility()
            visualizer.set_annotation_visibility(entry["actor"], True)
            assert entry["actor"].GetVisibility()
            visualizer.set_visibility("box:region", False)
            visualizer.set_annotation_visibility(entry["actor"], True)
            assert not entry["actor"].GetVisibility()

    def test_shell_help_mentions_preview(self, build_temp_path, capsys):
        inputs = ["help", "exit"]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])
        assert rc == 0
        assert "preview" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Screenshot tests
# ---------------------------------------------------------------------------

class TestScreenshot:
    """Tests for the screenshot output feature."""

    def test_preview_does_not_request_legacy_view_widgets(self, tmp_path, monkeypatch):
        """preview() should rely on the native plotter UI instead of in-canvas view widgets."""
        import sphinxsim.visualization.preview as pv_mod

        cfg = SimulationConfig(**_minimal_fluid_config())

        class WidgetlessPlotter:
            app_window = None
            window_size = (800, 600)

            def add_mesh(self, mesh, **kwargs):
                pass

            def add_point_labels(self, points, labels, **kwargs):
                pass

            def add_text(self, *args, **kwargs):
                pass

            def add_legend(self, *args, **kwargs):
                pass

            def show(self):
                pass

            def enable_2d_style(self):
                pass

            def enable_parallel_projection(self):
                pass

            def view_xy(self, negative=False):
                pass

            def __getattr__(self, name):
                if name == "add_radio_button_widget":
                    raise AssertionError("legacy in-canvas view widgets should not be requested")

                def _noop(*args, **kwargs):
                    pass

                return _noop

        class WidgetlessMockPyVista:
            def Plotter(self, **kwargs):
                return WidgetlessPlotter()

            @staticmethod
            def PolyData(points):
                class MockPolyData:
                    def __init__(self, pts):
                        self.points = pts
                        self.center = [0.5, 0.5, 0.0] if len(pts) > 0 else [0.0, 0.0, 0.0]
                        self.bounds = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]

                return MockPolyData(points)

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

            @staticmethod
            def Box(bounds):
                class MockBox:
                    def __init__(self):
                        self.bounds = bounds

                return MockBox()

        monkeypatch.setitem(sys.modules, "pyvista", WidgetlessMockPyVista())

        viz = pv_mod.ConfigVisualizer(cfg, tmp_path, off_screen=False)
        viz.preview()

    def test_preview_screenshot_calls_plotter_screenshot(self, tmp_path, monkeypatch):
        """preview() with screenshot_path should call plotter.screenshot() instead of plotter.show()."""
        import sphinxsim.visualization.preview as pv_mod

        cfg = SimulationConfig(**_minimal_fluid_config())

        screenshot_calls: list[str] = []
        show_calls: list[int] = []

        class ScreenshotMockPlotter:
            window_size = (800, 600)

            def add_mesh(self, mesh, **kwargs):
                pass

            def add_point_labels(self, points, labels, **kwargs):
                pass

            def add_text(self, *args, **kwargs):
                pass

            def add_legend(self, *args, **kwargs):
                pass

            def screenshot(self, path):
                screenshot_calls.append(path)

            def show(self):
                show_calls.append(1)

            def __getattr__(self, name):
                def _noop(*args, **kwargs):
                    pass
                return _noop

        class ScreenshotMockPyVista:
            def Plotter(self, **kwargs):
                return ScreenshotMockPlotter()

            @staticmethod
            def PolyData(points):
                class MockPolyData:
                    def __init__(self, pts):
                        self.points = pts
                        self.center = [0.5, 0.5, 0.0] if len(pts) > 0 else [0.0, 0.0, 0.0]
                        self.bounds = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]

                return MockPolyData(points)

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

            @staticmethod
            def Box(bounds):
                class MockBox:
                    def __init__(self):
                        self.bounds = bounds
                return MockBox()

        monkeypatch.setitem(sys.modules, "pyvista", ScreenshotMockPyVista())

        viz = pv_mod.ConfigVisualizer(cfg, tmp_path, off_screen=False)
        out_file = str(tmp_path / "screenshot.png")
        viz.preview(screenshot_path=out_file)

        assert len(screenshot_calls) == 1
        assert screenshot_calls[0] == out_file
        assert len(show_calls) == 0  # show() should NOT be called when screenshot_path is set

    def test_preview_without_screenshot_calls_show(self, tmp_path, monkeypatch):
        """preview() without screenshot_path should call plotter.show() and NOT plotter.screenshot()."""
        import sphinxsim.visualization.preview as pv_mod

        cfg = SimulationConfig(**_minimal_fluid_config())

        screenshot_calls: list[str] = []
        show_calls: list[int] = []

        class ShowMockPlotter:
            app_window = None
            window_size = (800, 600)

            def add_mesh(self, mesh, **kwargs):
                pass

            def add_point_labels(self, points, labels, **kwargs):
                pass

            def add_text(self, *args, **kwargs):
                pass

            def add_legend(self, *args, **kwargs):
                pass

            def screenshot(self, path):
                screenshot_calls.append(path)

            def show(self):
                show_calls.append(1)

            def __getattr__(self, name):
                def _noop(*args, **kwargs):
                    pass
                return _noop

        class ShowMockPyVista:
            def Plotter(self, **kwargs):
                return ShowMockPlotter()

            @staticmethod
            def PolyData(points):
                class MockPolyData:
                    def __init__(self, pts):
                        self.points = pts
                        self.center = [0.5, 0.5, 0.0] if len(pts) > 0 else [0.0, 0.0, 0.0]
                        self.bounds = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]

                return MockPolyData(points)

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

            @staticmethod
            def Box(bounds):
                class MockBox:
                    def __init__(self):
                        self.bounds = bounds
                return MockBox()

        monkeypatch.setitem(sys.modules, "pyvista", ShowMockPyVista())

        viz = pv_mod.ConfigVisualizer(cfg, tmp_path, off_screen=False)
        viz.preview()

        assert len(show_calls) == 1
        assert len(screenshot_calls) == 0

    def test_preview_refreshes_shape_bounds_cache_on_rerun(self, tmp_path, monkeypatch):
        """A rerun should discard stale bounds and rebuild the cache from the current geometry."""
        import sphinxsim.visualization.preview as pv_mod

        cfg = SimulationConfig(**_minimal_fluid_config())

        class CacheRefreshPlotter:
            app_window = None
            window_size = (800, 600)

            def add_mesh(self, *args, **kwargs):
                pass

            def add_point_labels(self, *args, **kwargs):
                pass

            def add_text(self, *args, **kwargs):
                pass

            def add_legend(self, *args, **kwargs):
                pass

            def add_axes(self, *args, **kwargs):
                pass

            def show_grid(self, *args, **kwargs):
                pass

            def show(self, *args, **kwargs):
                pass

            def __getattr__(self, name):
                def _noop(*args, **kwargs):
                    pass

                return _noop

        class CacheRefreshPyVista:
            def Plotter(self, **kwargs):
                return CacheRefreshPlotter()

            @staticmethod
            def PolyData(points):
                class MockPolyData:
                    def __init__(self, pts):
                        self.points = pts
                        self.center = [0.5, 0.5, 0.0] if len(pts) > 0 else [0.0, 0.0, 0.0]
                        self.bounds = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]

                return MockPolyData(points)

            @staticmethod
            def Arrow(start, direction, scale):
                return {
                    "type": "arrow",
                    "start": start,
                    "direction": direction,
                    "scale": scale,
                }

            @staticmethod
            def Box(bounds):
                class MockBox:
                    def __init__(self):
                        self.bounds = bounds

                return MockBox()

        monkeypatch.setitem(sys.modules, "pyvista", CacheRefreshPyVista())

        viz = pv_mod.ConfigVisualizer(cfg, tmp_path, off_screen=False)
        viz._shape_bounds_cache = {
            "stale": ([9.0, 9.0], [10.0, 10.0]),
        }

        def fake_try_build_geometries(self, ndim, with_particles=False):
            assert self._shape_bounds_cache is None
            self._shape_bounds_cache = {
                "WaterBody": ([0.0, 0.0], [0.4, 0.2]),
                "WallBoundary": ([0.0, 0.0], [0.4, 0.2]),
            }
            return None

        monkeypatch.setattr(pv_mod.ConfigVisualizer, "_try_build_geometries", fake_try_build_geometries)
        monkeypatch.setattr(pv_mod.ConfigVisualizer, "_populate_plotter", lambda *args, **kwargs: None)

        viz.preview()

        assert viz._shape_bounds_cache == {
            "WaterBody": ([0.0, 0.0], [0.4, 0.2]),
            "WallBoundary": ([0.0, 0.0], [0.4, 0.2]),
        }


class TestCLIScreenshotCommand:
    """CLI tests for the --screenshot flag."""

    def _write_config(self, path: Path) -> Path:
        p = path / "config.json"
        p.write_text(json.dumps(_minimal_fluid_config()))
        return p

    def test_screenshot_flag_passes_screenshot_path(self, build_temp_path):
        """--screenshot FILE should pass screenshot_path to visualizer.preview()."""
        cfg = self._write_config(build_temp_path)
        mock_pv = MagicMock()
        fake_visualizer = MagicMock()

        with patch.dict(sys.modules, {"pyvista": mock_pv}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ) as MockViz:
                rc = main(["preview", str(cfg), "--screenshot", "output.png"])

        assert rc == 0
        fake_visualizer.preview.assert_called_once_with(
            screenshot_path="output.png",
            with_particles=False,
        )

    def test_screenshot_short_flag_passes_screenshot_path(self, build_temp_path):
        """-s FILE should pass screenshot_path to visualizer.preview()."""
        cfg = self._write_config(build_temp_path)
        mock_pv = MagicMock()
        fake_visualizer = MagicMock()

        with patch.dict(sys.modules, {"pyvista": mock_pv}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ):
                rc = main(["preview", str(cfg), "-s", "out.png"])

        assert rc == 0
        fake_visualizer.preview.assert_called_once_with(
            screenshot_path="out.png",
            with_particles=False,
        )

    def test_screenshot_implies_off_screen(self, build_temp_path):
        """--screenshot should cause ConfigVisualizer to be constructed with off_screen=True."""
        cfg = self._write_config(build_temp_path)
        mock_pv = MagicMock()
        fake_visualizer = MagicMock()

        with patch.dict(sys.modules, {"pyvista": mock_pv}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ) as MockViz:
                rc = main(["preview", str(cfg), "--screenshot", "shot.png"])

        assert rc == 0
        _, kwargs = MockViz.call_args
        assert kwargs.get("off_screen") is True

    def test_no_screenshot_does_not_force_off_screen(self, build_temp_path):
        """Without --screenshot, off_screen should remain False (unless --off-screen is given)."""
        cfg = self._write_config(build_temp_path)
        mock_pv = MagicMock()
        fake_visualizer = MagicMock()

        with patch.dict(sys.modules, {"pyvista": mock_pv}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ) as MockViz:
                rc = main(["preview", str(cfg)])

        assert rc == 0
        _, kwargs = MockViz.call_args
        assert kwargs.get("off_screen") is False


class TestShellScreenshot:
    """Shell mode tests for the --screenshot flag."""

    def _write_config(self, path: Path) -> tuple[Path, str]:
        p = path / "config.json"
        p.write_text(json.dumps(_minimal_fluid_config()))
        rel = f"pytest-temp/{path.name}/config.json"
        return p, rel

    def test_shell_screenshot_passes_screenshot_path(self, build_temp_path):
        """Shell mode: 'preview --screenshot FILE' should pass screenshot_path to preview()."""
        _, rel = self._write_config(build_temp_path)
        fake_visualizer = MagicMock()

        inputs = [f"load {rel}", "preview --screenshot shell_out.png", "exit"]
        with patch.dict(sys.modules, {"pyvista": MagicMock()}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ):
                with patch("builtins.input", side_effect=inputs):
                    rc = main(["shell"])

        assert rc == 0
        fake_visualizer.preview.assert_called_once_with(
            screenshot_path="shell_out.png",
            with_particles=False,
        )

    def test_shell_screenshot_short_flag(self, build_temp_path):
        """Shell mode: 'preview -s FILE' should pass screenshot_path to preview()."""
        _, rel = self._write_config(build_temp_path)
        fake_visualizer = MagicMock()

        inputs = [f"load {rel}", "preview -s short.png", "exit"]
        with patch.dict(sys.modules, {"pyvista": MagicMock()}):
            with patch(
                "sphinxsim.visualization.preview.ConfigVisualizer",
                return_value=fake_visualizer,
            ):
                with patch("builtins.input", side_effect=inputs):
                    rc = main(["shell"])

        assert rc == 0
        fake_visualizer.preview.assert_called_once_with(
            screenshot_path="short.png",
            with_particles=False,
        )


# ---------------------------------------------------------------------------
# Gravity arrow preview tests
# ---------------------------------------------------------------------------

class _FakeMesh:
    """Lightweight stand-in for a PyVista mesh with bounds/center."""

    def __init__(self, bounds: tuple[float, ...]):
        # bounds is a flat tuple (x0, x1, y0, y1, z0, z1)
        self.bounds = bounds
        x0, x1, y0, y1, z0, z1 = bounds
        self.center = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)


class _FakePlotter:
    """Records all add_* calls for later assertions."""

    def __init__(self):
        self.mesh_calls: list[dict[str, Any]] = []
        self.label_calls: list[dict[str, Any]] = []
        self.text_calls: list[dict[str, Any]] = []

    def add_mesh(self, mesh, **kwargs):
        self.mesh_calls.append({"mesh": mesh, **kwargs})

    def add_point_labels(self, points, labels, **kwargs):
        self.label_calls.append({"points": points, "labels": labels, **kwargs})

    def add_text(self, *args, **kwargs):
        self.text_calls.append({"args": args, **kwargs})

    def add_legend(self, *args, **kwargs):
        return None


class _FakePyVista:
    """Mock pyvista module providing Box, Arrow, PolyData, read."""

    @staticmethod
    def Box(bounds):
        return _FakeMesh(bounds=bounds)

    @staticmethod
    def Arrow(start, direction, scale):
        # Match PyVista's requirement: both vectors must be 3-D.
        if len(start) != 3 or len(direction) != 3:
            raise ValueError("Arrow start and direction must be 3-D vectors")
        return {"type": "arrow", "start": start, "direction": direction, "scale": scale}

    @staticmethod
    def PolyData(points):
        return _FakeMesh(bounds=(0.0, 1.0, 0.0, 1.0, 0.0, 0.0))

    @staticmethod
    def read(path):
        return _FakeMesh(bounds=(0.0, 1.0, 0.0, 1.0, 0.0, 0.0))


class TestPreviewGravityArrow:
    """Tests that the gravity arrow is rendered in the preview plotter."""

    def test_dambreak_emitter_annotation_has_visible_background(self, tmp_path, monkeypatch):
        from sphinxsim.visualization.preview import ConfigVisualizer

        config_path = (
            Path(__file__).parent
            / "test_simulation"
            / "test_3d_simulation"
            / "cases"
            / "dambreak"
            / "config.json"
        )
        config = SimulationConfig.model_validate_json(config_path.read_text())
        viz = ConfigVisualizer(config, tmp_path, off_screen=True)
        monkeypatch.setattr(
            viz, "_load_oriented_box_mesh",
            lambda ob, vtp_dir: _FakeMesh((0.4, 0.6, 1.4, 1.6, 0.1, 0.4)),
        )
        plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(plotter, vtp_dir=None)

        emitter = next(
            call for call in plotter.label_calls
            if any("Emitter" in label for label in call["labels"])
        )
        from sphinxsim.ui.theme import get_theme

        assert emitter["fill_shape"]
        assert emitter["shape_color"] == get_theme().viewport_label_bg
        assert emitter["shape_opacity"] == 1.0
        observer = next(
            call for call in plotter.label_calls if call["labels"] == ["Observer 1"]
        )
        assert observer["shape_opacity"] == 0.96

    @requires_desktop
    def test_dambreak_emitter_background_survives_hover_and_toggle(self, tmp_path, monkeypatch):
        pv = pytest.importorskip("pyvista")
        import numpy as np

        from sphinxsim.visualization.preview import ConfigVisualizer
        from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime
        from sphinxsim.ui.theme import get_theme

        config_path = (
            Path(__file__).parent
            / "test_simulation"
            / "test_3d_simulation"
            / "cases"
            / "dambreak"
            / "config.json"
        )
        config = SimulationConfig.model_validate_json(config_path.read_text())
        viz = ConfigVisualizer(config, tmp_path, off_screen=True)
        monkeypatch.setattr(
            viz, "_load_oriented_box_mesh",
            lambda ob, vtp_dir: pv.Box(bounds=(0.4, 0.6, 1.4, 1.6, 0.1, 0.4)),
        )
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        try:
            viz._populate_plotter(plotter, vtp_dir=None)
            entry = next(
                item for item in viz.annotation_label_actors
                if item["config_path"] == "geometries.oriented_boxes.0"
            )
            actor = entry["actor"]
            mapper = actor.GetMapper()
            label_bg = get_theme().viewport_label_bg
            assert mapper.GetBackgroundOpacity() == pytest.approx(1.0)
            assert mapper.GetBackgroundColor() == pytest.approx(label_bg, abs=0.01)
            assert _ShellPreviewRuntime._set_label_font_size(actor, 12)

            plotter.view_xy()
            plotter.show(auto_close=False)
            shown = plotter.screenshot(return_img=True)
            actor.SetVisibility(False)
            plotter.render()
            hidden = plotter.screenshot(return_img=True)
            changed = np.any(shown != hidden, axis=2)
            label_color = np.rint(np.asarray(label_bg) * 255).astype(int)
            label_background = np.all(
                np.abs(shown.astype(int) - label_color) <= 8, axis=2
            )
            assert np.any(changed & label_background)

            actor.SetVisibility(True)
            plotter.render()
            assert np.any(plotter.screenshot(return_img=True) != hidden)
        finally:
            plotter.close()

    def test_gravity_arrow_added_when_gravity_set(self, fluid_config, tmp_path):
        """When gravity is set, _populate_plotter should add an arrow mesh."""
        from sphinxsim.visualization.preview import ConfigVisualizer

        viz = ConfigVisualizer(fluid_config, tmp_path, off_screen=True)

        fake_plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(fake_plotter, vtp_dir=None)

        # An arrow mesh should have been added with the gravity colour and label.
        arrow_calls = [c for c in fake_plotter.mesh_calls if c.get("label") == "Gravity"]
        assert len(arrow_calls) == 1
        assert arrow_calls[0]["color"] == (0.00, 0.48, 0.50)

        # The arrow direction should match the gravity direction (normalised).
        arrow = arrow_calls[0]["mesh"]
        assert arrow["direction"] == (0.0, -1.0, 0.0)

        # The gravity text label should have been rendered.
        assert len(fake_plotter.label_calls) > 0 or len(fake_plotter.text_calls) > 0

    def test_no_gravity_arrow_when_gravity_unset(self, fluid_config, tmp_path):
        """When gravity is None, no arrow mesh should be added."""
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["gravity"] = None
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)

        fake_plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(fake_plotter, vtp_dir=None)

    def test_overlapping_shape_annotations_are_deconflicted(self, fluid_config, tmp_path):
        """Labels for overlapping shapes should not end up at the same anchor."""
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        # Force both shapes to the same center so naive labeling would collide.
        data["geometries"]["shapes"][1]["lower_bound"] = [0.0, 0.0]
        data["geometries"]["shapes"][1]["upper_bound"] = [0.4, 0.2]
        cfg = SimulationConfig(**data)

        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)
        viz._shape_bounds_cache = {
            "WaterBody": ([0.0, 0.0], [0.4, 0.2]),
            "WallBoundary": ([0.0, 0.0], [0.4, 0.2]),
        }

        fake_plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(fake_plotter, vtp_dir=None)

        body_labels = [
            call for call in fake_plotter.label_calls
            if call.get("labels") and any(
                str(lbl) in {"WaterBody", "WallBoundary"}
                for lbl in call["labels"]
            )
        ]
        assert body_labels == []

    def test_gravity_arrow_3d(self, tmp_path):
        """A 3-D gravity vector should produce an arrow with 3-D direction."""
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = _minimal_fluid_config()
        data["geometries"]["system_domain"] = {
            "lower_bound": [0.0, 0.0, 0.0],
            "upper_bound": [1.0, 1.0, 1.0],
        }
        data["geometries"]["shapes"] = [
            {
                "name": "WaterBody",
                "type": "bounding_box",
                "lower_bound": [0.0, 0.0, 0.0],
                "upper_bound": [0.4, 0.2, 0.4],
            },
            {
                "name": "WallBoundary",
                "type": "bounding_box",
                "lower_bound": [-0.05, -0.05, -0.05],
                "upper_bound": [1.05, 1.05, 1.05],
            },
        ]
        data["geometries"]["oriented_boxes"][0]["center"] = [0.0, 0.1, 0.0]
        data["geometries"]["oriented_boxes"][0]["normal"] = [1.0, 0.0, 0.0]
        data["gravity"] = [0.0, 0.0, -9.81]
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)

        fake_plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(fake_plotter, vtp_dir=None)

        arrow_calls = [c for c in fake_plotter.mesh_calls if c.get("label") == "Gravity"]
        assert len(arrow_calls) == 1
        arrow = arrow_calls[0]["mesh"]
        assert arrow["direction"] == (0.0, 0.0, -1.0)

    def test_zero_gravity_skips_arrow(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["gravity"] = [0.0, 0.0]
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)
        fake_plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(fake_plotter, vtp_dir=None)

        assert not [call for call in fake_plotter.mesh_calls if call.get("label") == "Gravity"]

    def test_non_vertical_gravity_uses_normalized_direction_and_y_scale(self, fluid_config, tmp_path):
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["geometries"]["system_domain"] = {
            "lower_bound": [0.0, 0.0],
            "upper_bound": [2.0, 4.0],
        }
        data["gravity"] = [3.0, -4.0]
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)
        fake_plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(fake_plotter, vtp_dir=None)

        arrow = next(call["mesh"] for call in fake_plotter.mesh_calls if call.get("label") == "Gravity")
        assert arrow["direction"] == (0.6, -0.8, 0.0)
        assert arrow["scale"] == pytest.approx(0.8)


def test_scalar_bar_headless_font_width_link_and_boundary_orientation(fluid_config):
    from sphinxsim.visualization.particle_visibility import ParticleVisibility

    fake_plotter = MagicMock()
    fake_plotter.renderers = [MagicMock()]
    controller = ParticleVisibility(fake_plotter)
    controller.set_scene("headless-bar", fluid_config)

    bar = MagicMock()
    controller.actors["WaterBody"] = MagicMock()
    controller.colouring["WaterBody"] = "Pressure"
    controller.meshes["WaterBody"] = SimpleNamespace(
        point_data={"Pressure": [0.0, 1.0]}
    )
    controller.scalar_bars["WaterBody"] = bar
    controller.scalar_bar_keys["WaterBody"] = ("Pressure", False)
    controller._layout_scalar_bars()

    bar.SetOrientationToHorizontal.assert_called()
    assert bar.SetBarRatio.call_args.args[0] == pytest.approx(0.375)
    assert bar.SetWidth.call_args.args[0] == pytest.approx(0.19)
    assert bar.SetHeight.call_args.args[0] == pytest.approx(0.10)
    assert bar.GetTitleTextProperty.return_value.SetFontSize.call_args.args[0] == 12

    # Increasing font size proportionally widens the color bar
    controller.set_scalar_bar_font_size("WaterBody", 18)
    assert bar.GetTitleTextProperty.return_value.SetFontSize.call_args.args[0] == 18
    assert bar.SetWidth.call_args.args[0] == pytest.approx(0.19 * (18 / 12))
    assert bar.SetHeight.call_args.args[0] == pytest.approx(0.10 * (18 / 12))

    controller.set_scalar_bar_font_size("WaterBody", 12)
    with pytest.raises(ValueError, match="Font size"):
        controller.set_scalar_bar_font_size("WaterBody", 2)

    # Moving to top/bottom center keeps horizontal orientation
    assert controller.move_scalar_bar("WaterBody", 0.50, 0.90) == "horizontal"
    assert controller.move_scalar_bar("WaterBody", 0.50, 0.08) == "horizontal"

    # Moving near left or right boundary switches to vertical orientation, docks to 0.03 / 0.97,
    # and matches strip dimensions
    assert controller.move_scalar_bar("WaterBody", 0.08, 0.50) == "vertical"
    bar.SetOrientationToVertical.assert_called()
    assert bar.SetBarRatio.call_args.args[0] == pytest.approx(0.305)
    w_vert, h_vert = bar.SetWidth.call_args.args[0], bar.SetHeight.call_args.args[0]
    assert h_vert > w_vert
    assert w_vert == pytest.approx(0.0686, rel=0.05)
    assert h_vert == pytest.approx(0.3465, rel=0.05)
    assert bar.SetPosition.call_args.args[0] == pytest.approx(0.03)

    # Moving back into interior restores horizontal orientation, and right edge docks to 0.97 - w
    assert controller.move_scalar_bar("WaterBody", 0.50, 0.50) == "horizontal"
    assert controller.move_scalar_bar("WaterBody", 0.92, 0.50) == "vertical"
    assert bar.SetPosition.call_args.args[0] + bar.SetWidth.call_args.args[0] == pytest.approx(0.97)


class TestOrientedBoxArrowGlyphs:
    def test_2d_boundary_normal_and_region_transformed_xaxis_arrows_are_smaller_than_gravity(
        self, fluid_config, tmp_path, monkeypatch
    ):
        import math
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = copy.deepcopy(fluid_config.model_dump(exclude_none=True))
        data["geometries"]["system_domain"] = {
            "lower_bound": [0.0, 0.0],
            "upper_bound": [2.0, 4.0],
        }
        data["geometries"]["primitives"] = [
            {
                "name": "RefBox",
                "type": "box",
                "half_size": [0.1, 0.05],
                "transform": {
                    "translation": [1.0, 1.0],
                    "rotation_angle": "pi  / 2.0",
                },
            }
        ]
        data["geometries"]["oriented_boxes"] = [
            {
                "name": "Inlet",
                "type": "boundary",
                "center": [0.0, 0.5],
                "normal": [3.0, 4.0],
                "radius": 0.1,
            },
            {
                "name": "RotatedRegion",
                "type": "region",
                "half_size": [0.2, 0.1],
                "transform": {
                    "translation": [0.8, 0.6],
                    "rotation_angle": math.pi / 3.0,
                },
            },
            {
                "name": "PrimitiveRegion",
                "type": "region",
                "primitive": "RefBox",
            },
            {
                "name": "LargeWallRegion",
                "type": "region",
                "half_size": [1.0, 1.0],
                "transform": {
                    "translation": [1.0, 2.0],
                    "rotation_angle": 0.0,
                },
            },
        ]
        data["gravity"] = [0.0, -9.81]
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)
        centers = {
            "Inlet": (0.0, 0.2, 0.4, 0.6, 0.0, 0.0),
            "RotatedRegion": (0.7, 0.9, 0.5, 0.7, 0.0, 0.0),
            "PrimitiveRegion": (0.9, 1.1, 0.9, 1.1, 0.0, 0.0),
            "LargeWallRegion": (0.0, 2.0, 1.0, 3.0, 0.0, 0.0),
        }
        monkeypatch.setattr(
            viz, "_load_oriented_box_mesh", lambda ob, _vtp: _FakeMesh(centers[ob.name])
        )

        fake_plotter = _FakePlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(fake_plotter, vtp_dir=None)

        gravity_arrow = next(
            c["mesh"] for c in fake_plotter.mesh_calls if c.get("label") == "Gravity"
        )
        inlet_call = next(
            c for c in fake_plotter.mesh_calls if c.get("name") == "preview-oriented-box-arrow-Inlet"
        )
        region_call = next(
            c for c in fake_plotter.mesh_calls if c.get("name") == "preview-oriented-box-arrow-RotatedRegion"
        )
        prim_call = next(
            c for c in fake_plotter.mesh_calls if c.get("name") == "preview-oriented-box-arrow-PrimitiveRegion"
        )
        large_call = next(
            c for c in fake_plotter.mesh_calls if c.get("name") == "preview-oriented-box-arrow-LargeWallRegion"
        )

        assert inlet_call["mesh"]["direction"] == pytest.approx((0.6, 0.8, 0.0))
        assert inlet_call["mesh"]["start"] == pytest.approx((0.1, 0.5, 0.0))
        assert region_call["mesh"]["direction"] == pytest.approx(
            (math.cos(math.pi / 3.0), math.sin(math.pi / 3.0), 0.0)
        )
        assert prim_call["mesh"]["direction"] == pytest.approx((0.0, 1.0, 0.0), abs=1e-12)

        # Scaled with each box's own characteristic size (0.8 * box_size)
        assert inlet_call["mesh"]["scale"] == pytest.approx(0.8 * (2.0 * 0.1))
        assert region_call["mesh"]["scale"] == pytest.approx(0.8 * math.sqrt(0.4 * 0.2))
        assert prim_call["mesh"]["scale"] == pytest.approx(0.8 * math.sqrt(0.2 * 0.1))
        assert region_call["mesh"]["scale"] == pytest.approx(2.0 * prim_call["mesh"]["scale"])

        # Large boxes cap at 0.75 * gravity_arrow_length so every box arrow stays < gravity
        assert large_call["mesh"]["scale"] == pytest.approx(0.75 * gravity_arrow["scale"])
        for call in (inlet_call, region_call, prim_call, large_call):
            assert 0.0 < call["mesh"]["scale"] < gravity_arrow["scale"]

    def test_3d_oriented_box_arrows_follow_rodrigues_transform_and_visibility(
        self, tmp_path, monkeypatch
    ):
        import math
        from sphinxsim.visualization.preview import ConfigVisualizer

        data = _minimal_fluid_config()
        data["geometries"]["system_domain"] = {
            "lower_bound": [0.0, 0.0, 0.0],
            "upper_bound": [1.0, 2.0, 1.0],
        }
        data["geometries"]["shapes"] = [
            {
                "name": "WaterBody",
                "type": "bounding_box",
                "lower_bound": [0.0, 0.0, 0.0],
                "upper_bound": [0.4, 0.2, 0.4],
            },
            {
                "name": "WallBoundary",
                "type": "bounding_box",
                "lower_bound": [-0.05, -0.05, -0.05],
                "upper_bound": [1.05, 1.05, 1.05],
            },
        ]
        data["geometries"]["oriented_boxes"] = [
            {
                "name": "Inlet",
                "type": "boundary",
                "center": [0.0, 0.1, 0.2],
                "normal": [0.0, 0.0, -2.0],
                "radius": 0.05,
            },
            {
                "name": "YawedRegion",
                "type": "region",
                "half_size": [0.1, 0.1, 0.1],
                "transform": {
                    "translation": [0.5, 0.5, 0.5],
                    "rotation_angle": math.pi / 2.0,
                    "rotation_axis": [0.0, 1.0, 0.0],
                },
            },
            {
                "name": "SurfaceBoundary",
                "type": "boundary",
                "center": [0.5, 0.8, 0.5],
                "normal": [0.0, -1.0, 0.0],
                "surface_half_size": [0.06, 0.15],
            },
        ]
        data["gravity"] = [0.0, -9.81, 0.0]
        cfg = SimulationConfig(**data)
        viz = ConfigVisualizer(cfg, tmp_path, off_screen=True)
        monkeypatch.setattr(
            viz,
            "_load_oriented_box_mesh",
            lambda ob, _vtp: _FakeMesh((0.4, 0.6, 0.4, 0.6, 0.4, 0.6)),
        )

        class _TrackingPlotter(_FakePlotter):
            def add_mesh(self, mesh, **kwargs):
                super().add_mesh(mesh, **kwargs)
                actor = SimpleNamespace(
                    mesh=mesh,
                    kwargs=kwargs,
                    SetVisibility=MagicMock(),
                )
                actor.GetAddressAsString = lambda _prefix: f"Addr={id(actor)}"
                return actor

        plotter = _TrackingPlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(plotter, vtp_dir=None)

        inlet_arrow = next(
            c["mesh"] for c in plotter.mesh_calls if c.get("name") == "preview-oriented-box-arrow-Inlet"
        )
        region_arrow = next(
            c["mesh"] for c in plotter.mesh_calls if c.get("name") == "preview-oriented-box-arrow-YawedRegion"
        )
        surface_arrow = next(
            c["mesh"] for c in plotter.mesh_calls if c.get("name") == "preview-oriented-box-arrow-SurfaceBoundary"
        )
        gravity_arrow = next(
            c["mesh"] for c in plotter.mesh_calls if c.get("label") == "Gravity"
        )

        assert inlet_arrow["direction"] == pytest.approx((0.0, 0.0, -1.0))
        assert inlet_arrow["scale"] == pytest.approx(0.8 * (2.0 * 0.05))
        # +90 deg around +Y maps +X -> -Z
        assert region_arrow["direction"] == pytest.approx((0.0, 0.0, -1.0), abs=1e-12)
        assert region_arrow["scale"] == pytest.approx(0.8 * 0.2)
        assert surface_arrow["scale"] == pytest.approx(0.8 * (2.0 * 0.06))
        assert surface_arrow["scale"] < gravity_arrow["scale"]
        pick_paths = list(viz.preview_pick_paths.values())
        assert pick_paths.count("geometries.oriented_boxes.0") == 2
        assert pick_paths.count("geometries.oriented_boxes.1") == 2
        assert pick_paths.count("geometries.oriented_boxes.2") == 2
        region_actors = [
            actor for actor, keys in viz._visibility_actors
            if "box:YawedRegion" in keys
        ]
        assert len(region_actors) == 2
        viz.set_visibility("box:YawedRegion", False)
        assert all(
            actor.SetVisibility.call_args.args == (False,)
            for actor in region_actors
        )


class TestReplayControlBarLogic:
    def test_replay_step_navigation_loop_and_direct_step_selection(self, tmp_path):
        from sphinxsim import cli as cli_mod

        class FakeTimer:
            def __init__(self):
                self.timeout = MagicMock()
                self.interval = None
                self.started = False
                self.stopped = False

            def setInterval(self, interval):
                self.interval = interval

            def start(self):
                self.started = True

            def stop(self):
                self.stopped = True

        timers: list[FakeTimer] = []

        def make_timer():
            t = FakeTimer()
            timers.append(t)
            return t

        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = MagicMock()
        runtime._using_background_plotter = True
        runtime._animation_output_dir = tmp_path
        runtime._animation_particle_body_names = {"WaterBody"}
        runtime._animation_run_completed = True
        for seq in (0, 10, 20, 30):
            (tmp_path / f"WaterBody_{seq:04d}.vtp").touch()

        fake_pv = SimpleNamespace(
            read=lambda path: SimpleNamespace(n_points=4, path=Path(path).name)
        )
        fake_qt = SimpleNamespace(
            QtCore=SimpleNamespace(QTimer=make_timer, QSignalBlocker=MagicMock),
            QtWidgets=SimpleNamespace(QMainWindow=type("DummyMainWindow", (), {})),
        )

        with patch.dict(sys.modules, {"pyvista": fake_pv, "qtpy": fake_qt}):
            assert runtime.replay_animation() == 0
            assert [seq for seq, _ in runtime._replay_frames] == [0.0, 10.0, 20.0, 30.0]
            assert runtime._live_replay_mode is True

            # Advance two ticks -> lands on index 1 (seq 10)
            runtime._refresh_live_particles()
            assert runtime._replay_index == 0
            runtime._refresh_live_particles()
            assert runtime._replay_index == 1

            # Pause, step forward, step backward, first, last, and direct go_to_step
            runtime.replay_pause()
            assert runtime._live_replay_mode is False
            assert runtime.replay_step_forward() is True
            assert runtime._replay_index == 2
            assert runtime._active_particle_vtp_map()["WaterBody"].name == "WaterBody_0020.vtp"

            assert runtime.replay_step_backward() is True
            assert runtime._replay_index == 1
            assert runtime.replay_last_step() is True
            assert runtime._replay_index == 3
            assert runtime.replay_first_step() is True
            assert runtime._replay_index == 0

            # Pick arbitrary step 2 directly
            assert runtime.replay_go_to_step(2) is True
            assert runtime._replay_index == 2
            assert runtime._active_particle_vtp_map()["WaterBody"].name == "WaterBody_0020.vtp"

            # Resume play from step 2 -> queues remaining step 3
            assert runtime.replay_play() == 0
            assert runtime._live_replay_mode is True
            assert [seq for seq, _ in runtime._live_playback_queue] == [30.0]

            # Enable loop -> after step 3 finishes, playback wraps back to step 0
            runtime.replay_set_loop(True)
            runtime._refresh_live_particles()
            assert runtime._replay_index == 3
            assert runtime._live_replay_mode is True
            runtime._refresh_live_particles()
            assert runtime._replay_index == 0

            # Disable loop -> finishes cleanly at end while keeping _replay_frames intact
            runtime.replay_set_loop(False)
            while runtime._live_replay_mode:
                runtime._refresh_live_particles()
            assert runtime._replay_index == 3
            assert len(runtime._replay_frames) == 4

            # Pressing Play from the last frame restarts from frame 0
            assert runtime.replay_play() == 0
            assert [seq for seq, _ in runtime._live_playback_queue] == [0.0, 10.0, 20.0, 30.0]


def test_time_series_tab_preserves_visible_dock_width(monkeypatch):
    pytest.importorskip("qtpy")
    pytest.importorskip("matplotlib")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    from qtpy import QtCore, QtWidgets
    from sphinxsim.results import TimeSeriesFile
    from sphinxsim.visualization.time_series import show_time_series_tab

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = QtWidgets.QMainWindow()
    window.resize(1400, 800)
    window.setCentralWidget(QtWidgets.QWidget())
    dock = QtWidgets.QDockWidget("Simulation Properties", window)
    dock.setMinimumWidth(260)
    dock.setWidget(QtWidgets.QWidget(dock))
    window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
    window.show()
    window.resizeDocks([dock], [360], QtCore.Qt.Orientation.Horizontal)
    app.processEvents()
    original_width = dock.width()

    show_time_series_tab(
        window,
        [TimeSeriesFile("Observer", [0.0, 1.0], [("Pressure", [1.0, 2.0])])],
    )
    app.processEvents()
    app.processEvents()

    assert dock.isVisible()
    assert dock.width() == original_width
    window.close()


def test_time_series_refresh_keeps_figure_sized_to_preview_canvas(monkeypatch):
    pytest.importorskip("qtpy")
    pytest.importorskip("matplotlib")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    from qtpy import QtWidgets
    from sphinxsim.results import TimeSeriesFile
    from sphinxsim.visualization.time_series import (
        create_preview_tabs,
        show_time_series_tab,
    )

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = QtWidgets.QMainWindow()
    window.resize(1400, 800)
    tabs = create_preview_tabs(window)
    tabs.addTab(QtWidgets.QWidget(), "3D Preview")
    window.setCentralWidget(tabs)
    window.show()
    app.processEvents()

    def series(name):
        return TimeSeriesFile(name, [0.0, 1.0], [("Pressure", [1.0, 2.0])])

    tabs = show_time_series_tab(window, [series("Observer")], tabs)
    app.processEvents()
    canvas = tabs._sphinxsim_canvas
    canvas_width = canvas.width()
    figure_width = tabs._sphinxsim_figure.get_size_inches()[0]
    assert canvas_width > 1000
    assert figure_width == pytest.approx(canvas_width / tabs._sphinxsim_figure.dpi)

    show_time_series_tab(
        window,
        [series("Observer"), series("Energy"), series("Force")],
        tabs,
    )
    app.processEvents()
    assert canvas.width() == canvas_width
    assert tabs._sphinxsim_figure.get_size_inches()[0] == pytest.approx(
        canvas.width() / tabs._sphinxsim_figure.dpi
    )
    window.close()


def test_time_series_comparison_uses_and_restores_the_shared_full_size_tab(monkeypatch):
    pytest.importorskip("qtpy")
    pytest.importorskip("matplotlib")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    from qtpy import QtWidgets
    from sphinxsim.results import TimeSeriesFile
    from sphinxsim.visualization.time_series import (
        create_preview_tabs,
        show_time_series_tab,
    )

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = QtWidgets.QMainWindow()
    tabs = create_preview_tabs(window)
    tabs.addTab(QtWidgets.QWidget(), "3D Preview")
    window.setCentralWidget(tabs)
    comparison = TimeSeriesFile(
        "run_001 / Observer.dat",
        [0.0, 1.0],
        [("Pressure", [1.0, 2.0])],
    )
    show_time_series_tab(
        window,
        [comparison],
        tabs,
        tab_title="Time Series Comparison",
    )
    assert tabs.tabText(1) == "Time Series Comparison"
    show_time_series_tab(window, [comparison], tabs)
    assert tabs.tabText(1) == "Time Series"
    window.close()


def test_shell_runtime_can_add_time_series_tab_without_activating_it(
    tmp_path, monkeypatch
):
    pytest.importorskip("qtpy")
    pytest.importorskip("matplotlib")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    from qtpy import QtWidgets
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime
    from sphinxsim.visualization.time_series import create_preview_tabs

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = QtWidgets.QMainWindow()
    tabs = create_preview_tabs(window)
    tabs.addTab(QtWidgets.QWidget(), "3D Preview")
    window.setCentralWidget(tabs)
    window.show()
    app.processEvents()
    (tmp_path / "observer.dat").write_text(
        "run_time Pressure\n0.0 1.0\n", encoding="utf-8"
    )
    runtime = _ShellPreviewRuntime()
    runtime.plotter = SimpleNamespace(app_window=window)
    runtime._using_background_plotter = True
    runtime._time_series_tabs = tabs

    runtime.show_time_series(tmp_path, activate=False)
    assert tabs.currentIndex() == 0
    assert tabs.tabText(1) == "Time Series"

    runtime.show_time_series(tmp_path)
    assert tabs.currentIndex() == 1
    runtime._remove_time_series_tab()
    assert tabs.count() == 1
    assert tabs.tabText(0) == "3D Preview"
    assert tabs.currentIndex() == 0
    assert runtime._time_series_plot_toolbar is None
    assert not hasattr(tabs, "_sphinxsim_figure")
    window.close()


def test_preview_tab_header_unused_area_uses_dark_background(monkeypatch):
    pytest.importorskip("qtpy")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    from qtpy import QtCore, QtGui, QtWidgets
    from sphinxsim.visualization.time_series import create_preview_tabs

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = QtWidgets.QMainWindow()
    tabs = create_preview_tabs(window)
    tabs.addTab(QtWidgets.QWidget(), "3D Preview")
    tabs.addTab(QtWidgets.QWidget(), "Time Series")
    window.setCentralWidget(tabs)
    window.resize(800, 500)
    window.show()
    app.processEvents()

    tab_bar = tabs.tabBar()
    blank_x = tab_bar.tabRect(1).right() + 20
    image = QtGui.QImage(
        tab_bar.size(),
        QtGui.QImage.Format.Format_ARGB32,
    )
    image.fill(QtCore.Qt.GlobalColor.transparent)
    tab_bar.render(image)

    assert blank_x < tab_bar.width()
    assert image.pixelColor(blank_x, tab_bar.height() // 2).name() == "#181a1f"
    window.close()
    app.processEvents()


def test_shell_preview_tab_host_keeps_vtk_interactor_mounted(monkeypatch):
    pytest.importorskip("qtpy")
    pytest.importorskip("matplotlib")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("pyvista")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    import pyvista as pv
    from pyvistaqt import BackgroundPlotter
    from qtpy import QtCore, QtTest, QtWidgets
    from sphinxsim.results import TimeSeriesFile
    from sphinxsim.visualization.preview_runtime import (
        _ShellPreviewRuntime,
        _shell_preview_window_class,
    )
    from sphinxsim.visualization.time_series import show_time_series_tab

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    plotter = BackgroundPlotter(
        show=False,
        off_screen=True,
        app_window_class=_shell_preview_window_class(),
        update_app_icon=False,
    )
    try:
        plotter.add_mesh(pv.Sphere())
        plotter.app_window.show()
        app.processEvents()
        plotter.Initialize()
        tabs = plotter.app_window.centralWidget()
        spatial_tab = tabs.widget(0)
        assert tabs.objectName() == "sphinxsim-preview-tabs"
        assert tabs.count() == 1
        assert spatial_tab is plotter.frame
        assert not plotter.app_window.windowIcon().isNull()
        camera_toolbar = plotter.default_camera_tool_bar
        saved_camera_toolbar = plotter.saved_cameras_tool_bar
        saved_camera_toolbar.hide()
        replay_toolbar = QtWidgets.QToolBar("Replay Controls", plotter.app_window)
        plotter.app_window.addToolBar(replay_toolbar)
        replay_toolbar.show()
        runtime = _ShellPreviewRuntime()
        runtime.plotter = plotter
        runtime._replay_toolbar = replay_toolbar

        show_time_series_tab(
            plotter.app_window,
            [TimeSeriesFile("Observer", [0.0, 1.0], [("Pressure", [1.0, 2.0])])],
            tabs=tabs,
            toolbar_before=camera_toolbar,
        )
        runtime._time_series_tabs = tabs
        assert plotter.app_window.centralWidget() is tabs
        assert tabs.widget(0) is spatial_tab
        assert tabs.count() == 2

        runtime._attach_time_series_tabs(tabs)
        app.processEvents()
        plot_toolbar = tabs._sphinxsim_toolbar
        assert plot_toolbar is not None
        assert (
            plotter.app_window.toolBarArea(plot_toolbar)
            == QtCore.Qt.ToolBarArea.TopToolBarArea
        )
        assert plot_toolbar.isVisible()
        assert camera_toolbar.isHidden()
        assert saved_camera_toolbar.isHidden()
        assert replay_toolbar.isHidden()

        tabs.setCurrentIndex(0)
        app.processEvents()
        assert camera_toolbar.isVisible()
        assert saved_camera_toolbar.isHidden()
        assert replay_toolbar.isVisible()
        assert not plot_toolbar.isVisible()

        input_events = []
        plotter.AddObserver("LeftButtonPressEvent", lambda *_: input_events.append(True))
        QtTest.QTest.mouseClick(
            plotter,
            QtCore.Qt.MouseButton.LeftButton,
            pos=QtCore.QPoint(100, 100),
        )
        app.processEvents()
        assert input_events
    finally:
        plotter.close()


class TestAnnotationSettingsContextHelpers:
    def test_parse_annotation_settings_target(self):
        from sphinxsim.visualization.annotations import parse_annotation_settings_target

        assert parse_annotation_settings_target("gravity") == ("gravity", None)
        assert parse_annotation_settings_target("geometries.oriented_boxes.0") == (
            "oriented_box",
            0,
        )
        assert parse_annotation_settings_target("observers.2") == ("observer", 2)
        assert parse_annotation_settings_target("geometries.shapes.0") is None
        assert parse_annotation_settings_target("solid_bodies.0.constraints.0") is None
        assert parse_annotation_settings_target("observers.abc") is None
        assert parse_annotation_settings_target(None) is None

    def test_annotation_settings_rows_cover_gravity_oriented_box_and_observer(self):
        from sphinxsim.config.schemas import SimulationConfig
        from sphinxsim.visualization.annotations import annotation_settings_rows

        payload = _minimal_fluid_config()
        payload["geometries"]["primitives"] = [
            {
                "name": "RegionPrim",
                "type": "box",
                "half_size": [0.2, 0.1],
                "transform": {"translation": [0.5, 0.25], "rotation_angle": "pi  / 4.0"},
            }
        ]
        payload["geometries"]["oriented_boxes"] = [
            {
                "name": "Inlet",
                "type": "boundary",
                "center": [0.1, 0.2],
                "normal": [1.0, 0.0],
                "radius": 0.05,
            },
            {
                "name": "Zone",
                "type": "region",
                "primitive": "RegionPrim",
            },
        ]
        payload["fluid_boundary_conditions"] = [
            {
                "body_name": "WaterBody",
                "oriented_box": "Inlet",
                "type": "emitter",
                "inflow_speed": 1.25,
            }
        ]
        payload["observers"] = [
            {
                "name": "PressureProbe",
                "observed_body": "WaterBody",
                "variable": {"real_type": "Pressure"},
                "positions": [[0.2, 0.1], [0.4, 0.1]],
            }
        ]
        config = SimulationConfig(**payload)

        gravity_details = annotation_settings_rows(config, "gravity")
        assert gravity_details is not None
        g_title, g_rows = gravity_details
        assert g_title == "Gravity"
        assert dict(g_rows)["Vector"] == "(0, -9.81) m/s²"
        assert dict(g_rows)["Magnitude"] == "9.81 m/s²"
        assert "WaterBody" in dict(g_rows)["Bodies"]

        inlet_details = annotation_settings_rows(config, "geometries.oriented_boxes.0")
        assert inlet_details is not None
        inlet_title, inlet_rows = inlet_details
        assert inlet_title == "Oriented box: Inlet"
        inlet_map = dict(inlet_rows)
        assert inlet_map["Type"] == "boundary"
        assert inlet_map["Center"] == "(0.1, 0.2) m"
        assert inlet_map["Normal"] == "(1, 0)"
        assert inlet_map["Radius"] == "0.05 m"
        assert "WaterBody: emitter" in inlet_map["Fluid BC"]

        zone_details = annotation_settings_rows(config, "geometries.oriented_boxes.1")
        assert zone_details is not None
        zone_title, zone_rows = zone_details
        assert zone_title == "Oriented box: Zone"
        zone_map = dict(zone_rows)
        assert zone_map["Primitive"] == "RegionPrim"
        assert zone_map["Half size"] == "(0.2, 0.1) m"
        assert zone_map["Translation"] == "(0.5, 0.25) m"

        obs_details = annotation_settings_rows(config, "observers.0")
        assert obs_details is not None
        obs_title, obs_rows = obs_details
        assert obs_title == "Observer: PressureProbe"
        obs_map = dict(obs_rows)
        assert obs_map["Body"] == "WaterBody"
        assert obs_map["Variable"] == "Pressure (scalar)"
        assert obs_map["Position 1"] == "(0.2, 0.1) m"
        assert obs_map["Position 2"] == "(0.4, 0.1) m"

        assert annotation_settings_rows(config, "observers.9") is None
        assert annotation_settings_rows(config, "geometries.shapes.0") is None
        assert annotation_settings_rows(None, "gravity") is None

    def test_populate_plotter_registers_gravity_and_observer_pick_targets(self):
        import gc

        from sphinxsim.config.schemas import SimulationConfig
        from sphinxsim.visualization.preview import ConfigVisualizer

        payload = _minimal_fluid_config()
        payload["observers"] = [
            {
                "name": "VelocityProbe",
                "observed_body": "WaterBody",
                "variable": {"vector_type": "Velocity"},
                "positions": [[0.2, 0.2]],
            }
        ]
        config = SimulationConfig(**payload)
        viz = ConfigVisualizer(config, Path("."))

        class _TrackingPlotter(_FakePlotter):
            def __init__(self):
                super().__init__()
                self.actors = []

            def add_mesh(self, mesh, **kwargs):
                gc.collect()
                super().add_mesh(mesh, **kwargs)
                actor = SimpleNamespace(
                    mesh=mesh,
                    kwargs=kwargs,
                    SetVisibility=MagicMock(),
                )
                actor.GetAddressAsString = lambda _prefix: f"Addr={id(actor)}"
                self.actors.append(actor)
                return actor

        plotter = _TrackingPlotter()
        with patch.dict(sys.modules, {"pyvista": _FakePyVista}):
            viz._populate_plotter(plotter, vtp_dir=None)

        actors = {actor.kwargs.get("label"): actor for actor in plotter.actors}
        assert viz.preview_pick_paths[actors["Gravity"].GetAddressAsString("")] == "gravity"
        assert viz.preview_pick_paths[actors["Observer: VelocityProbe"].GetAddressAsString("")] == "observers.0"


def test_shell_workspace_installs_simulation_investigation_and_help_menus(monkeypatch, tmp_path):
    pytest.importorskip("qtpy")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("pyvista")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    from qtpy import QtWidgets
    from sphinxsim.config.schemas import SimulationConfig
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    project_a = tmp_path / "project_a"
    project_b = tmp_path / "project_b"
    project_c = tmp_path / "project_c"
    empty_dir = tmp_path / "empty_dir"
    project_a.mkdir()
    project_b.mkdir()
    project_c.mkdir()
    empty_dir.mkdir()

    payload_a = _minimal_fluid_config()
    payload_b = _minimal_fluid_config()
    payload_b["solver_parameters"]["end_time"] = 2.5

    cfg_a_path = project_a / "config.json"
    cfg_a_path.write_text(json.dumps(payload_a, indent=2), encoding="utf-8")
    cfg_b_path = project_b / "config.json"
    cfg_b_path.write_text(json.dumps(payload_b, indent=2), encoding="utf-8")
    (project_c / "metadata.json").write_text('{"note": "not a config"}', encoding="utf-8")
    cfg_c_path = project_c / "case_c.json"
    cfg_c_path.write_text(json.dumps(payload_b, indent=2), encoding="utf-8")

    cfg_a = SimulationConfig(**payload_a)
    runtime = _ShellPreviewRuntime()
    investigation_actions: list[str] = []
    runtime._shell_investigation_action_callback = investigation_actions.append
    opened_paths: list[Path] = []
    runtime._on_config_opened = opened_paths.append
    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._try_build_geometries",
        lambda self, ndim, with_particles=False: None,
    )
    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._ensure_shape_geometry_available",
        lambda self, vtp_dir, allow_missing_geometry=False: None,
    )
    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._populate_plotter",
        lambda self, plotter, vtp_dir, latest_particle_vtps=None: None,
    )

    try:
        assert (
            runtime.show_or_update(
                cfg_a, resolved_config_path=cfg_a_path, with_particles=False
            )
            == 0
        )
        app.processEvents()
        window = runtime.plotter.app_window
        assert window.windowTitle() == "SPHinXsim - Simulation Workspace"
        status_text = window.statusBar().currentMessage()
        assert "Configuration: config.json" in status_text
        assert "Simulation: preview ready" in status_text
        assert "No investigation selected" in status_text

        top_menus = [action.text() for action in window.menuBar().actions()]
        assert top_menus == ["Simulation", "Investigation", "Setting", "Help"]

        simulation_menu = window.menuBar().actions()[0].menu()
        assert simulation_menu is not None
        simulation_actions = simulation_menu.actions()
        assert simulation_actions[-1].text() == "Exit"
        simulation_submenus = {
            action.text(): action.menu()
            for action in simulation_actions
            if action.menu() is not None
        }
        assert {"Project", "Preview", "Run Simulation", "Render", "Configuration", "View"} <= set(simulation_submenus)
        project_labels = [
            action.text() for action in simulation_submenus["Project"].actions()
        ]
        assert project_labels == [
            "Open Project Folder…",
            "Open Configuration…",
        ]
        assert [
            action.text() for action in simulation_submenus["Configuration"].actions()
        ] == [
            "Save Configuration",
            "Reload Configuration",
        ]
        assert [
            action.text() for action in simulation_submenus["View"].actions()
        ] == ["Properties", "Fit Model", "Save Screenshot…"]
        setting_menu = window.menuBar().actions()[2].menu()
        assert setting_menu is not None
        assert setting_menu.objectName() == "sphinxsim-menu-setting"
        theme_menu = setting_menu.actions()[0].menu()
        assert theme_menu is not None
        assert [action.text() for action in theme_menu.actions()] == ["Dark", "Light"]
        setting_labels = [
            action.text() for action in setting_menu.actions() if not action.isSeparator()
        ]
        assert setting_labels == [
            "Theme",
            "Properties Panel",
            "Reset Window Layout",
            "Reset Settings to Defaults",
        ]
        from qtpy import QtCore
        from sphinxsim.ui import theme as theme_mod

        QtCore.QSettings.setPath(
            QtCore.QSettings.Format.NativeFormat,
            QtCore.QSettings.Scope.UserScope,
            str(tmp_path / "settings"),
        )
        previous_theme = theme_mod.get_theme_name()
        try:
            theme_menu.actions()[1].trigger()  # Light
            app.processEvents()
            assert theme_mod.get_theme_name() == "light"
            assert theme_mod.LIGHT_THEME.bg in window.styleSheet()
            assert theme_menu.actions()[1].isChecked()
            assert not theme_menu.actions()[0].isChecked()

            setting_menu.findChild(
                QtWidgets.QAction if hasattr(QtWidgets, "QAction") else type(setting_menu.actions()[0]),
                "sphinxsim-action-setting-reset-defaults",
            ).trigger()
            app.processEvents()
            assert theme_mod.get_theme_name() == "dark"
            assert theme_mod.DARK_THEME.bg in window.styleSheet()
            assert theme_menu.actions()[0].isChecked()
        finally:
            theme_mod.set_theme(previous_theme)
        investigation_menu = window.menuBar().actions()[1].menu()
        assert investigation_menu is not None
        return_to_case = next(
            action
            for action in investigation_menu.actions()
            if action.objectName() == "sphinxsim-action-investigation-return-to-case"
        )
        return_to_case.trigger()
        assert investigation_actions == ["return-to-case"]
        investigation_menu.actions()[0].trigger()
        assert investigation_actions == ["return-to-case", "new"]
        runtime.set_workspace_status(
            "investigation", "Investigation: Hull sensitivity | 0 runs"
        )
        assert "Investigation: Hull sensitivity | 0 runs" in window.statusBar().currentMessage()
        assert runtime._workspace_menu_actions["save"].isEnabled()
        assert runtime._workspace_menu_actions["reload"].isEnabled()
        assert runtime._workspace_menu_actions["screenshot"].isEnabled()
        assert runtime._workspace_menu_actions["run"].isEnabled()

        # Simulation-specific menus remain in the Simulation Properties dock.
        assert window.findChild(QtWidgets.QToolButton, "sphinxsim-preview-menu-button") is not None
        assert window.findChild(QtWidgets.QToolButton, "sphinxsim-simulation-menu-button") is not None
        assert window.findChild(QtWidgets.QToolButton, "sphinxsim-render-menu-button") is not None

        # Open Project Folder reads config.json in the selected folder.
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getExistingDirectory",
            staticmethod(lambda *_args, **_kwargs: str(project_b)),
        )
        assert runtime._open_project_folder_dialog() == 0
        app.processEvents()
        assert runtime._preview_path == cfg_b_path.resolve()
        assert runtime._project_dir == project_b.resolve()
        assert opened_paths == [cfg_b_path.resolve()]
        assert runtime._json_editor["config_path"]().resolve() == cfg_b_path.resolve()
        assert runtime._json_editor["payload"]()["solver_parameters"]["end_time"] == 2.5

        # Folder with metadata.json + single valid config loads the valid config.
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getExistingDirectory",
            staticmethod(lambda *_args, **_kwargs: str(project_c)),
        )
        assert runtime._open_project_folder_dialog() == 0
        assert runtime._preview_path == cfg_c_path.resolve()

        # Folder without JSON files warns and leaves current configuration active.
        warnings_seen: list[str] = []
        monkeypatch.setattr(
            QtWidgets.QMessageBox,
            "warning",
            staticmethod(lambda _parent, _title, text: warnings_seen.append(text)),
        )
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getExistingDirectory",
            staticmethod(lambda *_args, **_kwargs: str(empty_dir)),
        )
        assert runtime._open_project_folder_dialog() == 1
        assert warnings_seen
        assert runtime._preview_path == cfg_c_path.resolve()

        # Open Configuration loads an arbitrary JSON file.
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getOpenFileName",
            staticmethod(lambda *_args, **_kwargs: (str(cfg_a_path), "JSON (*.json)")),
        )
        assert runtime._open_config_dialog() == 0
        assert runtime._preview_path == cfg_a_path.resolve()

        # Save Screenshot delegates to plotter.screenshot.
        shot_path = tmp_path / "workspace.png"
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getSaveFileName",
            staticmethod(lambda *_args, **_kwargs: (str(shot_path), "PNG (*.png)")),
        )
        captured_shots: list[str] = []
        monkeypatch.setattr(
            runtime.plotter, "screenshot", lambda target: captured_shots.append(str(target))
        )
        assert runtime._save_screenshot_from_menu() == 0
        assert captured_shots == [str(shot_path)]
    finally:
        runtime.close()


def test_shell_workspace_time_series_host_updates_menu_action_state(monkeypatch, tmp_path):
    pytest.importorskip("qtpy")
    pytest.importorskip("matplotlib")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("pyvista")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    from qtpy import QtWidgets
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    out_dir = tmp_path / "run_out"
    out_dir.mkdir()
    (out_dir / "Observer_Pressure.dat").write_text("run_time Pressure\n0.0 1.0\n1.0 2.0\n", encoding="utf-8")

    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(_minimal_fluid_config(), indent=2), encoding="utf-8")

    runtime = _ShellPreviewRuntime()
    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._try_build_geometries",
        lambda self, ndim, with_particles=False: None,
    )
    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._ensure_shape_geometry_available",
        lambda self, vtp_dir, allow_missing_geometry=False: None,
    )
    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._populate_plotter",
        lambda self, plotter, vtp_dir, latest_particle_vtps=None: None,
    )

    try:
        runtime.show_time_series(out_dir)
        app.processEvents()
        window = runtime.plotter.app_window
        assert [a.text() for a in window.menuBar().actions()] == [
            "Simulation", "Investigation", "Setting", "Help"
        ]
        assert not runtime._workspace_menu_actions["save"].isEnabled()
        assert not runtime._workspace_menu_actions["reload"].isEnabled()

        assert runtime._open_config_file(cfg_path) == 0
        app.processEvents()
        assert runtime._workspace_menu_actions["save"].isEnabled()
        assert runtime._workspace_menu_actions["reload"].isEnabled()
    finally:
        runtime.close()


@pytest.mark.parametrize("accept_close", [False, True])
def test_workspace_file_exit_respects_window_close(monkeypatch, accept_close):
    pytest.importorskip("qtpy")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from qtpy import QtWidgets
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Window(QtWidgets.QMainWindow):
        def closeEvent(self, event):
            if accept_close:
                event.accept()
            else:
                event.ignore()

    window = Window()
    runtime = _ShellPreviewRuntime()
    runtime.plotter = SimpleNamespace(app_window=window)
    runtime._install_workspace_menu_bar()
    window.show()
    app.processEvents()

    runtime._workspace_menu_actions["exit"].trigger()

    assert runtime._shell_exit_requested is accept_close
    assert window.isVisible() is not accept_close
    window.deleteLater()
    app.processEvents()


def test_bare_shell_opens_visualization_workspace_and_loads_via_file_menu(
    monkeypatch, tmp_path, interactive_stdin, capsys
):
    pytest.importorskip("qtpy")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("pyvista")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    import threading
    from qtpy import QtWidgets
    from sphinxsim import cli as cli_mod
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    project_dir = tmp_path / "demo_project"
    project_dir.mkdir()
    cfg_path = project_dir / "config.json"
    cfg_path.write_text(json.dumps(_minimal_fluid_config(), indent=2), encoding="utf-8")

    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._try_build_geometries",
        lambda self, ndim, with_particles=False: None,
    )
    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._ensure_shape_geometry_available",
        lambda self, vtp_dir, allow_missing_geometry=False: None,
    )
    monkeypatch.setattr(
        "sphinxsim.visualization.preview.ConfigVisualizer._populate_plotter",
        lambda self, plotter, vtp_dir, latest_particle_vtps=None: None,
    )
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getExistingDirectory",
        staticmethod(lambda *_args, **_kwargs: str(project_dir)),
    )

    created_runtimes: list[_ShellPreviewRuntime] = []
    real_runtime_cls = _ShellPreviewRuntime

    def make_runtime():
        rt = real_runtime_cls()
        created_runtimes.append(rt)
        return rt

    monkeypatch.setattr(cli_mod, "_ShellPreviewRuntime", make_runtime)
    loaded_on_main_thread = threading.Event()
    load_errors: list[BaseException] = []
    orig_pump_ui_events = real_runtime_cls.pump_ui_events

    def load_via_gui_main_thread():
        try:
            rt = created_runtimes[0]
            window = rt.plotter.app_window
            assert window.windowTitle() == "SPHinXsim - Simulation Workspace"
            assert [a.text() for a in window.menuBar().actions()] == [
                "Simulation", "Investigation", "Setting", "Help"
            ]
            assert not rt._workspace_menu_actions["save"].isEnabled()
            assert rt._json_editor is None
            assert rt._open_project_folder_dialog() == 0
            app.processEvents()
            assert rt._json_editor is not None
            assert rt._particle_visibility is not None
            assert rt._workspace_menu_actions["save"].isEnabled()
        except BaseException as exc:
            load_errors.append(exc)
        finally:
            loaded_on_main_thread.set()

    def wrapped_pump_ui_events(self):
        orig_pump_ui_events(self)
        if not loaded_on_main_thread.is_set() and created_runtimes:
            load_via_gui_main_thread()

    monkeypatch.setattr(real_runtime_cls, "pump_ui_events", wrapped_pump_ui_events)

    def scripted_input(_prompt=""):
        if scripted_input.step == 0:
            scripted_input.step = 1
            assert loaded_on_main_thread.wait(timeout=5.0)
            assert not load_errors, repr(load_errors)
            return "validate"
        return "exit"

    scripted_input.step = 0
    monkeypatch.setattr("builtins.input", scripted_input)

    assert main(["shell"]) == 0
    captured = capsys.readouterr()
    assert f"Reloaded and validated config: {cfg_path.resolve()}" in captured.out
    assert created_runtimes[0].plotter is None


def test_open_workspace_returns_nonzero_without_pyvistaqt(monkeypatch):
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    runtime = _ShellPreviewRuntime()
    with patch.dict(sys.modules, {"pyvistaqt": None}):
        assert runtime.open_workspace() == 1
        assert runtime.plotter is None
