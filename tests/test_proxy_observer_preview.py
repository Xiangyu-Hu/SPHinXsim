"""Tests for Proxy observer triangle-mesh visibility in simulation preview and animation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from sphinxsim.results import (
    ResultCatalog,
    _collect_sequence_frames,
    _select_body_frames,
    read_particle_mesh,
)
from sphinxsim.visualization.live_particles import (
    add_or_update_particle_actor,
    is_surface_mesh,
    refresh_particle_actors,
)
from sphinxsim.visualization.preview import (
    _OBSERVER_COLOUR,
    _body_colour,
    proxy_observer_names,
)


def _write_body_vtp(path: Path, *, time: float, body: str = "XmasTree") -> None:
    path.write_text(
        f"""<?xml version="1.0"?>
<VTKFile type="PolyData" version="1.0" byte_order="LittleEndian">
<PolyData>
<FieldData><DataArray type="Float64" Name="TimeValue" NumberOfTuples="1" format="ascii">{time}</DataArray></FieldData>
<Piece Name="{body}" NumberOfPoints="1" NumberOfVerts="1">
<Points><DataArray Name="Position" type="Float32" NumberOfComponents="3" format="ascii">0 0 0</DataArray></Points>
<Verts>
<DataArray type="Int32" Name="connectivity" format="ascii">0</DataArray>
<DataArray type="Int32" Name="offsets" format="ascii">1</DataArray>
</Verts>
</Piece></PolyData></VTKFile>""",
        encoding="utf-8",
    )


def _write_proxy_vtp(path: Path) -> None:
    path.write_text(
        """<?xml version="1.0"?>
<VTKFile type="PolyData" version="1.0" byte_order="LittleEndian">
<PolyData>
<Piece NumberOfPoints="3" NumberOfVerts="0" NumberOfLines="0" NumberOfStrips="0" NumberOfPolys="1">
<Points>
<DataArray type="Float64" NumberOfComponents="3" format="ascii">
0 0 0
1 0 0
0 1 0
</DataArray>
</Points>
<Polys>
<DataArray type="Int32" Name="connectivity" format="ascii">0 1 2</DataArray>
<DataArray type="Int32" Name="offsets" format="ascii">3</DataArray>
</Polys>
<CellData>
<DataArray Name="Velocity" type="Float32" NumberOfComponents="3" format="ascii">
1 2 3
</DataArray>
</CellData>
</Piece></PolyData></VTKFile>""",
        encoding="utf-8",
    )


def _minimal_config():
    return SimpleNamespace(
        fluid_bodies=[SimpleNamespace(name="WaterBody")],
        solid_bodies=[SimpleNamespace(name="XmasTree")],
        continuum_bodies=[],
        observers=[
            SimpleNamespace(name="FluidObserver", type="Eulerian"),
            SimpleNamespace(name="SolidObserver", type="Lagrangian"),
            SimpleNamespace(name="XmasTreeProxy", type="Proxy"),
        ],
    )


def test_proxy_observer_names_and_colour():
    cfg = _minimal_config()
    assert proxy_observer_names(cfg) == {"XmasTreeProxy"}
    assert _body_colour("XmasTreeProxy", cfg) == _OBSERVER_COLOUR


def test_catalog_reads_proxy_vtp_without_time_value_when_allowed(tmp_path):
    _write_proxy_vtp(tmp_path / "XmasTreeProxy_0000115960.vtp")

    assert ResultCatalog().latest(tmp_path, ["XmasTreeProxy"]) == {}

    frames = ResultCatalog().latest(
        tmp_path,
        ["XmasTreeProxy"],
        allow_missing_time_names=["XmasTreeProxy"],
    )
    assert frames["XmasTreeProxy"].path.name == "XmasTreeProxy_0000115960.vtp"
    assert frames["XmasTreeProxy"].time == pytest.approx(0.115960)
    assert frames["XmasTreeProxy"].generation is False


def test_catalog_still_ignores_incomplete_proxy_vtp(tmp_path):
    _write_proxy_vtp(tmp_path / "XmasTreeProxy_0000000000.vtp")
    (tmp_path / "XmasTreeProxy_0000115960.vtp").write_text(
        "<VTKFile><PolyData><Piece>", encoding="utf-8"
    )

    frames = ResultCatalog().latest(
        tmp_path,
        ["XmasTreeProxy"],
        allow_missing_time_names=["XmasTreeProxy"],
    )
    assert frames["XmasTreeProxy"].path.name == "XmasTreeProxy_0000000000.vtp"


def test_sequence_and_frame_selection_align_proxy_and_body(tmp_path):
    _write_body_vtp(tmp_path / "XmasTree_0000000000.vtp", time=0.0)
    _write_body_vtp(tmp_path / "XmasTree_0000115960.vtp", time=0.115960039)
    _write_proxy_vtp(tmp_path / "XmasTreeProxy_0000000000.vtp")
    _write_proxy_vtp(tmp_path / "XmasTreeProxy_0000115960.vtp")

    seq = _collect_sequence_frames(
        tmp_path,
        ["XmasTree", "XmasTreeProxy"],
        allow_missing_time_names=["XmasTreeProxy"],
    )
    assert len(seq) == 2
    assert set(seq[1][1]) == {"XmasTree", "XmasTreeProxy"}
    assert seq[1][1]["XmasTreeProxy"].path.name == "XmasTreeProxy_0000115960.vtp"

    selected = _select_body_frames(
        tmp_path,
        ["XmasTree", "XmasTreeProxy"],
        "0",
        allow_missing_time_names=["XmasTreeProxy"],
    )
    assert set(selected) == {"XmasTree", "XmasTreeProxy"}
    assert selected["XmasTreeProxy"].time == pytest.approx(0.0)


def test_read_particle_mesh_promotes_proxy_cell_data_and_renders_as_surface(tmp_path):
    proxy_path = tmp_path / "XmasTreeProxy_0000115960.vtp"
    _write_proxy_vtp(proxy_path)

    mesh = read_particle_mesh(proxy_path)
    assert is_surface_mesh(mesh) is True
    assert "Velocity" in mesh.cell_data
    assert "Velocity" in mesh.point_data
    assert np.allclose(mesh.point_data["Velocity"][0], [1.0, 2.0, 3.0])

    plotter = MagicMock()
    plotter.renderer.actors = {}
    add_or_update_particle_actor(plotter, "XmasTreeProxy", mesh, _OBSERVER_COLOUR)
    kwargs = plotter.add_mesh.call_args.kwargs
    assert kwargs["style"] == "surface"
    assert "point_size" not in kwargs


def test_refresh_particle_actors_skips_time_display_for_proxy(tmp_path):
    _write_body_vtp(tmp_path / "XmasTree_0000115960.vtp", time=0.115960)
    _write_proxy_vtp(tmp_path / "XmasTreeProxy_0000115960.vtp")

    plotter = MagicMock()
    plotter.renderer.actors = {}
    time_display = MagicMock()
    versions = {}
    refresh_particle_actors(
        plotter,
        tmp_path,
        {"XmasTree": (0.5, 0.5, 0.5), "XmasTreeProxy": _OBSERVER_COLOUR},
        versions,
        ResultCatalog(),
        time_display=time_display,
        proxy_body_names=["XmasTreeProxy"],
    )

    assert set(versions) == {"XmasTree", "XmasTreeProxy"}
    updated_bodies = [call.args[0] for call in time_display.update.call_args_list]
    assert updated_bodies == ["XmasTree"]


def test_real_xmas_tree_proxy_vtp_if_present():
    sample = Path(
        "/home/xyhu/SPHinXsim/.build-temp/test_simulation/output_backup/XmasTreeProxy_0000115960.vtp"
    )
    if not sample.is_file():
        pytest.skip("Sample XmasTreeProxy VTP not present")
    mesh = read_particle_mesh(sample)
    assert is_surface_mesh(mesh)
    assert mesh.n_points == 115124
    assert mesh.n_cells == 230244
    assert "Velocity" in mesh.point_data
