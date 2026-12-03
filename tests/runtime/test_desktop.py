"""Qt editor boundary tests plus an opt-in real native-window process test.

The editor tests use a real QMainWindow and native property editor with a
renderer facade. Opt-in tests below exercise real native rendering and process boundaries.
"""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
from types import SimpleNamespace

import pytest

pytest.importorskip("qtpy")
pytest.importorskip("PySide6")
if not os.environ.get("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qtpy import QtCore, QtGui, QtTest, QtWidgets

from sphinxsim.cli import _ShellPreviewRuntime
from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.desktop.session import Session
from sphinxsim.desktop.presentation import Presentation


@pytest.fixture
def editor(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path = tmp_path / "config.json"
    path.write_bytes((Path(__file__).parent / "fixtures/fixed-ship.json").read_bytes())
    config = SimulationConfig.model_validate_json(path.read_text())
    window = QtWidgets.QMainWindow()
    window.setCentralWidget(QtWidgets.QLabel("Native editor boundary"))
    window.resize(1400, 900)
    window.show()
    runtime = _ShellPreviewRuntime()
    runtime.plotter = SimpleNamespace(app_window=window, reset_camera=lambda: None)
    runtime._using_background_plotter = True
    runtime.show_or_update = lambda *args, **kwargs: 0
    runtime._install_json_editor(config, config_path=path, with_particles=False)
    session = Session(tmp_path, "config.json", runtime)
    runtime.write_config = session.save
    window.activateWindow()
    assert QtTest.QTest.qWaitForWindowActive(window), "Native editor did not receive keyboard focus"
    app.processEvents()
    yield app, runtime, session, path
    window.close()
    app.processEvents()


def spacing_field(runtime):
    tree = runtime._json_editor["tree"]
    iterator = QtWidgets.QTreeWidgetItemIterator(tree)
    while iterator.value():
        item = iterator.value()
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "geometries.global_resolution.particle_spacing":
            tree.scrollToItem(item)
            return tree.itemWidget(item, 1)
        iterator += 1
    raise AssertionError("Native particle spacing field is missing")


def edit_spacing(runtime, value):
    field = spacing_field(runtime)
    field.setFocus()
    QtTest.QTest.keySequence(field, QtGui.QKeySequence.StandardKey.SelectAll)
    QtTest.QTest.keyClicks(field, value)
    return field


def test_human_edits_invalidate_old_commands_and_native_save_really_persists(editor):
    app, runtime, session, path = editor
    observed = session.handle({"operation": "status"})
    field = edit_spacing(runtime, "0.06")
    stale = {"instance_id": observed["instance_id"], "version": observed["version"], "automation_id": "turn-1"}
    with pytest.raises(ValueError, match="Editor changed"):
        session.handle({**stale, "operation": "apply", "configuration": observed["configuration"], "expected_hash": observed["saved_hash"]})
    assert session.status()["dirty"]
    assert session.status()["configuration"]["geometries"]["global_resolution"]["particle_spacing"] == .06
    QtTest.QTest.keySequence(field, QtGui.QKeySequence.StandardKey.Save)
    app.processEvents()
    assert json.loads(path.read_text())["geometries"]["global_resolution"]["particle_spacing"] == .06
    assert not session.status()["dirty"]
    current = session.status()
    payload = current["configuration"]
    payload["geometries"]["global_resolution"]["particle_spacing"] = .07
    result = session.handle({"operation": "apply", "instance_id": current["instance_id"], "version": current["version"],
        "automation_id": "turn-2", "configuration": payload, "expected_hash": current["saved_hash"]})
    assert result["configuration"]["geometries"]["global_resolution"]["particle_spacing"] == .07
    assert json.loads(path.read_text())["geometries"]["global_resolution"]["particle_spacing"] == .07


def test_native_offset_editor_saves_numbers_and_boundary_without_overwriting_invalid_input(editor):
    app, runtime, session, path = editor
    payload = json.loads(path.read_text())
    shapes = payload["geometries"]["shapes"]
    shapes.append({"name": "Offset", "type": "extrude_shape", "original": shapes[0]["name"], "thickness": "boundary"})
    config = SimulationConfig(**payload)
    session.save(path, config)
    runtime._json_editor["refresh"](config, path, False)
    for text, expected in [("-0.2", -.2), ("boundary", "boundary"), ("true", "boundary")]:
        tree = runtime._json_editor["tree"]
        iterator = QtWidgets.QTreeWidgetItemIterator(tree)
        field = None
        while iterator.value():
            item = iterator.value()
            if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == f"geometries.shapes.{len(shapes) - 1}.thickness":
                tree.scrollToItem(item)
                field = tree.itemWidget(item, 1)
                break
            iterator += 1
        assert field is not None
        field.setFocus()
        QtTest.QTest.keySequence(field, QtGui.QKeySequence.StandardKey.SelectAll)
        QtTest.QTest.keyClicks(field, text)
        QtTest.QTest.keySequence(field, QtGui.QKeySequence.StandardKey.Save)
        app.processEvents()
        assert json.loads(path.read_text())["geometries"]["shapes"][-1]["thickness"] == expected
    assert runtime._json_editor["is_dirty"]()


def test_stopping_an_automation_does_not_cancel_jobs_or_prevent_human_editing(editor):
    _, runtime, session, path = editor
    observed = session.status()
    result = session.handle({"operation": "stop", "instance_id": observed["instance_id"], "automation_id": "turn"})
    assert result["stopped"]
    with pytest.raises(ValueError, match="stopped automation"):
        session.handle({"operation": "preview", "instance_id": observed["instance_id"], "version": observed["version"],
            "automation_id": "turn", "expected_hash": observed["saved_hash"]})
    assert not list(session.jobs.directory.glob("*/cancel.json"))
    edit_spacing(runtime, "0.08")
    assert session.status()["dirty"]
    assert session.status()["configuration"]["geometries"]["global_resolution"]["particle_spacing"] == .08
    assert json.loads(path.read_text())["geometries"]["global_resolution"]["particle_spacing"] != .08


def test_translated_native_menus_keep_field_paths_and_trigger_original_actions(editor, tmp_path):
    app, runtime, _, _ = editor
    QtCore.QSettings.setPath(QtCore.QSettings.Format.NativeFormat, QtCore.QSettings.Scope.UserScope, str(tmp_path))
    intents = []
    action = runtime.plotter.app_window.addAction("Particles")
    action.triggered.connect(lambda: intents.append("particles"))
    adapter = Presentation(runtime, [("particles", "生成粒子", "Particles", action)])
    adapter.apply("zh", "light")
    app.processEvents()
    assert [a.text() for a in runtime.plotter.app_window.menuBar().actions()] == ["文件", "编辑", "视图", "仿真", "帮助"]
    assert not runtime._json_editor["is_dirty"]()
    item = next(item for item in adapter.items() if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "geometries.global_resolution.particle_spacing")
    assert item.text(0) == "粒子间距 [m]"
    menu = next(obj for obj, _, _ in adapter.labels if isinstance(obj, QtWidgets.QMenu) and obj.objectName() == "sphinxsim-menu-simulation")
    menu.popup(QtCore.QPoint(20, 20))
    app.processEvents()
    QtTest.QTest.mouseClick(menu, QtCore.Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
    assert intents == ["particles"]
    adapter.apply("en", "dark")
    assert item.text(0) == "Particle spacing [m]"
    assert not runtime._json_editor["is_dirty"]()


@pytest.mark.skipif(os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1", reason="Real native window requires bindings and a display (native Linux CI uses Xvfb)")
def test_real_native_desktop_process_renders_verified_geometry_and_captures_png(tmp_path):
    from .test_jobs import require_native, configuration
    from sphinxsim.desktop.client import request
    require_native()
    (tmp_path / "config.json").write_text(json.dumps(configuration()))
    reference = tmp_path / ".desktop.json"
    log = tmp_path / "desktop.log"
    with log.open("wb") as output:
        process = subprocess.Popen([sys.executable, "-m", "sphinxsim", "desktop", "serve", "config.json",
            "--root", str(tmp_path), "--reference-file", str(reference)], stdout=output, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 50
        while not reference.exists() and time.monotonic() < deadline and process.poll() is None:
            time.sleep(.1)
        assert reference.exists(), log.read_text()
        assert reference.stat().st_mode & 0o077 == 0
        state = request(reference, {"operation": "status"})
        request(reference, {"operation": "preview", "instance_id": state["instance_id"], "version": state["version"],
            "expected_hash": state["saved_hash"], "automation_id": "test", "submission_id": str(uuid.uuid4())})
        while time.monotonic() < deadline:
            state = request(reference, {"operation": "status"})
            if state["manifest"]:
                break
            time.sleep(.2)
        assert state["manifest"] and not state["error"], (state, log.read_text())
        captured = request(reference, {"operation": "screenshot", "instance_id": state["instance_id"], "version": state["version"], "automation_id": "test"})
        image = QtGui.QImage.fromData(base64.b64decode(captured["content"][0]["data"]))
        assert not image.isNull() and image.width() >= 800 and image.height() >= 600
        colors = {image.pixel(x, y) for x in range(0, image.width(), 10) for y in range(0, image.height(), 10)}
        assert len(colors) > 20, "Native window capture is blank or unavailable"
        source = json.loads((tmp_path / "config.json").read_text())
        source["geometries"]["global_resolution"]["particle_spacing"] = .08
        (tmp_path / "config.json").write_text(json.dumps(source))
        state = request(reference, {"operation": "status"})
        request(reference, {"operation": "result", "instance_id": state["instance_id"], "version": state["version"],
            "reference": state["reference"], "automation_id": "test"})
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            state = request(reference, {"operation": "status"})
            if state["manifest"]:
                break
            time.sleep(.1)
        assert state["manifest"] and state["read_only"]
        assert state["configuration"]["geometries"]["global_resolution"]["particle_spacing"] == .1
        restored = request(reference, {"operation": "edit", "instance_id": state["instance_id"], "version": state["version"],
            "expected_hash": state["saved_hash"], "automation_id": "test"})
        assert not restored["read_only"]
        assert restored["configuration"]["geometries"]["global_resolution"]["particle_spacing"] == .08
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_native_visibility_controls_hide_regions_and_labels_and_preserve_refresh(tmp_path, monkeypatch):
    if os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1":
        pytest.skip("Set SPHINXSIM_DESKTOP_TESTS=1 with a working Qt/OpenGL display")
    pytest.importorskip("pyvista")
    pytest.importorskip("PySide6")
    from qtpy import QtCore, QtTest, QtWidgets
    import numpy as np
    from sphinxsim import cli
    from sphinxsim.bindings.loader import load_sphinxsys_core_nd
    load_sphinxsys_core_nd(2)
    from sphinxsim.config.schemas import SimulationConfig
    monkeypatch.setattr(cli, "PROJECT_ROOT", tmp_path)
    payload = json.loads((Path(__file__).parents[2] / "examples/surface_visualization/hollow-box.json").read_text())
    for shape in payload["geometries"]["shapes"]:
        for bound in ("lower_bound", "upper_bound"):
            if bound in shape:
                shape[bound] = shape[bound][:2]
    region = payload["geometries"]["oriented_boxes"][0]
    region["half_size"] = region["half_size"][:2]
    region["transform"]["translation"] = region["transform"]["translation"][:2]
    region["transform"].pop("rotation_axis")
    payload["gravity"] = [0., -9.81]
    payload["geometries"]["shapes"] += [
        {"name": "Crossing", "type": "bounding_box", "lower_bound": [1., 1.], "upper_bound": [3., 3.]},
        {"name": "Unavailable", "type": "complex_shape", "sub_shapes": ["Outer", "Crossing"], "operations": ["union", "subtraction"]},
        {"name": "Empty", "type": "complex_shape", "sub_shapes": ["Inner", "Outer"], "operations": ["union", "subtraction"]},
        {"name": "Offset", "type": "extrude_shape", "original": "Outer", "thickness": .1},
    ]
    config = SimulationConfig(**payload)
    path = tmp_path / "config.json"
    saved = config.model_dump_json(exclude_none=True)
    path.write_text(saved)
    runtime = cli._ShellPreviewRuntime()
    try:
        assert runtime.show_or_update(config, resolved_config_path=path, with_particles=False) == 0
        plotter = runtime.plotter
        visualizer = runtime._preview_visualizer
        app = QtWidgets.QApplication.instance()
        app.processEvents()
        tree = plotter.app_window.findChild(QtWidgets.QDockWidget, "sphinxsim-visibility").widget()
        rows = {tree.topLevelItem(i).data(0, QtCore.Qt.ItemDataRole.UserRole): tree.topLevelItem(i)
                for i in range(tree.topLevelItemCount())}
        # A visible auxiliary shape must explain why no mesh is drawn, rather
        # than making unsupported output indistinguishable from an empty result.
        assert "surface unavailable" in rows["shape:Unavailable"].text(0)
        assert "Intersecting or touching" in rows["shape:Unavailable"].toolTip(0)
        assert "empty geometry" in rows["shape:Empty"].text(0)
        assert "reference surface" in rows["shape:Offset"].text(0)

        def toggle(key):
            dock = plotter.app_window.findChild(QtWidgets.QDockWidget, "sphinxsim-visibility")
            tree = dock.widget()
            row = next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
                       if tree.topLevelItem(i).data(0, QtCore.Qt.ItemDataRole.UserRole) == key)
            tree.scrollToItem(row)
            tree.setCurrentItem(row)
            tree.setFocus()
            QtTest.QTest.keyClick(tree, QtCore.Qt.Key.Key_Space)
            app.processEvents()

        key = "box:InspectionRegion"
        toggle(key)
        actors = [actor for actor, keys in visualizer._visibility_actors if key in keys]
        assert len(actors) >= 2  # Region surface and its annotation disappear together.
        assert not any(actor.GetVisibility() for actor in actors)
        toggle("shape:Wall")
        wall_actors = [actor for actor, keys in visualizer._visibility_actors if "shape:Wall" in keys]
        assert wall_actors and not any(actor.GetVisibility() for actor in wall_actors)
        plotter.camera.azimuth += 25
        camera = np.array(list(plotter.camera_position))
        assert runtime.show_or_update(config, resolved_config_path=path, with_particles=False, force=True) == 0
        refreshed = runtime._preview_visualizer
        for hidden in (key, "shape:Wall"):
            assert not any(actor.GetVisibility() for actor, keys in refreshed._visibility_actors if hidden in keys)
        np.testing.assert_allclose(list(plotter.camera_position), camera)
        assert path.read_text() == saved
        toggle(key)
        assert all(actor.GetVisibility() for actor, keys in refreshed._visibility_actors if key in keys)
        assert not any(actor.GetVisibility() for actor, keys in refreshed._visibility_actors if "shape:Wall" in keys)
        # The desktop's verified-job path must consume the same representation
        # metadata and visibility choices as a direct shell preview.
        session = Session(tmp_path, "config.json", runtime)
        observed = session.status()
        session.handle({"operation": "preview", "instance_id": observed["instance_id"], "version": observed["version"],
                        "expected_hash": observed["saved_hash"], "automation_id": "surface-test", "submission_id": str(uuid.uuid4())})
        deadline = time.monotonic() + 30
        while session.manifest is None and time.monotonic() < deadline:
            session.refresh_result()
            app.processEvents()
            time.sleep(.05)
        assert session.manifest is not None, session.jobs.status(session.reference["job_id"])
        verified = runtime._preview_visualizer
        assert verified._surface_representations["Wall"]["representation"] == "actual"
        np.testing.assert_allclose(list(plotter.camera_position), camera)
        assert not any(actor.GetVisibility() for actor, keys in verified._visibility_actors if "shape:Wall" in keys)
        toggle("shape:Wall")
        assert all(actor.GetVisibility() for actor, keys in verified._visibility_actors if "shape:Wall" in keys)
    finally:
        runtime.close()
