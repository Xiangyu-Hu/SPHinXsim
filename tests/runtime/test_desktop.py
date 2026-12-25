"""Qt editor boundary tests plus opt-in real rendering and process tests.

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
from sphinxsim.json_editor import JsonPropertyEditor


@pytest.mark.skipif(
    os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1",
    reason="Real rendering requires a display; Linux CI runs this under Xvfb",
)
@pytest.mark.parametrize("close_method", ["file_exit", "window_close"])
def test_shell_workspace_close_terminates_process_without_terminal_input(tmp_path, close_method):
    pytest.importorskip("pyvistaqt")
    project = Path(__file__).resolve().parents[2]
    script = """
import sys
from qtpy import QtCore
from sphinxsim import cli

close_method = sys.argv[1]

class InteractiveInput:
    def isatty(self):
        return True

    def readline(self, *args):
        return sys.__stdin__.readline(*args)

sys.stdin = InteractiveInput()
cli._configure_shell_readline = lambda: None
open_workspace = cli._ShellPreviewRuntime.open_workspace

def open_and_schedule_exit(runtime):
    assert open_workspace(runtime) == 0
    if close_method == "file_exit":
        close = lambda: runtime._workspace_menu_actions["exit"].trigger()
    else:
        close = runtime.plotter.app_window.close
    QtCore.QTimer.singleShot(200, close)
    return 0

cli._ShellPreviewRuntime.open_workspace = open_and_schedule_exit
raise SystemExit(cli.main(["shell"]))
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(project), env.get("PYTHONPATH", "")) if part
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script, close_method],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate()
            pytest.fail(f"Shell did not exit while stdin remained open:\n{output}")
        output, _ = process.communicate()
        assert process.returncode == 0, output
        assert "SPHinXsim interactive shell" in output
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


@pytest.mark.skipif(
    os.name != "posix" or os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1",
    reason="Requires a POSIX pseudo-terminal and a real desktop display",
)
@pytest.mark.parametrize("close_method", ["file_exit", "window_close", "terminal_exit"])
def test_shell_exit_restores_terminal_settings(tmp_path, close_method):
    import pty
    import select
    import termios

    pytest.importorskip("pyvistaqt")
    project = Path(__file__).resolve().parents[2]
    script = """
import sys
from qtpy import QtCore
from sphinxsim import cli

close_method = sys.argv[1]
open_workspace = cli._ShellPreviewRuntime.open_workspace

def open_and_schedule_exit(runtime):
    assert open_workspace(runtime) == 0
    if close_method == "file_exit":
        QtCore.QTimer.singleShot(3000, runtime._workspace_menu_actions["exit"].trigger)
    elif close_method == "window_close":
        QtCore.QTimer.singleShot(3000, runtime.plotter.app_window.close)
    return 0

cli._ShellPreviewRuntime.open_workspace = open_and_schedule_exit
raise SystemExit(cli.main(["shell"]))
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(project), env.get("PYTHONPATH", "")) if part
    )
    master, slave = pty.openpty()
    original_settings = termios.tcgetattr(slave)
    process = None
    output = bytearray()
    try:
        process = subprocess.Popen(
            [sys.executable, "-c", script, close_method],
            cwd=tmp_path,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                output.extend(os.read(master, 65536))
            if b"sphinxsim> " in output and not (termios.tcgetattr(slave)[3] & termios.ECHO):
                break
            if process.poll() is not None:
                pytest.fail(f"Shell exited before readline started ({process.returncode}):\n{output.decode(errors='replace')}")
        else:
            pytest.fail(f"Shell did not start readline:\n{output.decode(errors='replace')}")

        os.write(master, b"exit\n" if close_method == "terminal_exit" else b"unfinished")
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pytest.fail(f"Shell did not exit:\n{output.decode(errors='replace')}")
        while select.select([master], [], [], 0)[0]:
            output.extend(os.read(master, 65536))
        assert process.returncode == 0, output.decode(errors="replace")
        assert termios.tcgetattr(slave) == original_settings, output.decode(errors="replace")
        os.write(master, b"terminal-check\n")
        echoed = bytearray()
        deadline = time.monotonic() + 2
        while b"terminal-check" not in echoed and time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                echoed.extend(os.read(master, 65536))
        assert b"terminal-check" in echoed, f"Terminal did not echo input: {echoed!r}"
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)
        os.close(slave)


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


def test_json_editor_setting_column_is_wider_than_value(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    tree = runtime._json_editor["tree"]
    header = tree.header()
    assert header.sectionResizeMode(0) == QtWidgets.QHeaderView.ResizeMode.Stretch
    assert header.sectionResizeMode(1) == QtWidgets.QHeaderView.ResizeMode.Interactive
    assert header.sectionSize(0) > header.sectionSize(1)


def test_preview_hosts_the_shared_property_editor_widget(editor):
    _, runtime, _, _ = editor
    hooks = runtime._json_editor
    widget = hooks["widget"]

    assert isinstance(widget, JsonPropertyEditor)
    assert hooks["dock"].widget() is widget
    assert hooks["tree"] is widget.tree
    assert hooks["filter"] is widget.filter
    assert hooks["status"] is widget.status
    assert not widget.buttons
    assert not widget.save_shortcut.isEnabled()


def test_simulation_properties_menus_run_registered_controls(editor):
    app, runtime, _, _ = editor
    hooks = runtime._json_editor
    calls = []
    hooks["set_preview_actions"](
        [
            ("with-geometry", "With geometry", lambda: calls.append("geometry"), lambda: True),
            ("with-particles", "With particles", lambda: calls.append("particles"), lambda: True),
        ]
    )
    hooks["set_simulation_actions"](
        [
            ("run", "Run", lambda: calls.append("run"), lambda: True),
            ("initialize-only", "Initialize only", lambda: calls.append("initialize"), lambda: False),
        ]
    )
    dock = hooks["dock"]
    app.processEvents()
    button = dock.findChild(QtWidgets.QToolButton, "sphinxsim-simulation-menu-button")
    assert button is not None
    assert button.text() == "Run Simulation ▾"
    preview_button = dock.findChild(QtWidgets.QToolButton, "sphinxsim-preview-menu-button")
    assert preview_button is not None
    assert preview_button.text() == "Preview ▾"
    assert hooks["widget"].layout().indexOf(
        dock.findChild(QtWidgets.QWidget, "sphinxsim-simulation-menu-row")
    ) == 0
    preview_button.click()
    app.processEvents()
    preview_menu = runtime.plotter.app_window.findChild(
        QtWidgets.QMenu, "sphinxsim-preview-menu"
    )
    assert preview_menu is not None
    assert [action.text() for action in preview_menu.actions()] == [
        "With geometry",
        "With particles",
    ]
    assert [action.isEnabled() for action in preview_menu.actions()] == [True, True]
    preview_menu.actions()[0].trigger()
    assert calls == ["geometry"]
    preview_menu.hide()

    button.click()
    app.processEvents()
    menu = runtime.plotter.app_window.findChild(
        QtWidgets.QMenu, "sphinxsim-simulation-properties-menu"
    )
    assert menu is not None
    assert menu.parentWidget() is runtime.plotter.app_window
    assert [action.text() for action in menu.actions()] == [
        "Run",
        "Initialize only",
    ]
    assert [action.isEnabled() for action in menu.actions()] == [True, False]
    menu.actions()[0].trigger()
    assert calls == ["geometry", "run"]
    menu.hide()


def test_shell_preview_simulation_menu_maps_to_lifecycle(editor, monkeypatch):
    app, runtime, _, _ = editor
    calls = []
    monkeypatch.setattr(
        runtime, "_preview_from_editor", lambda: calls.append("preview")
    )
    monkeypatch.setattr(
        runtime, "_generate_particles_from_editor", lambda: calls.append("generate")
    )
    monkeypatch.setattr(
        runtime, "initialize_simulation", lambda: calls.append("initialize")
    )
    monkeypatch.setattr(runtime, "replay_animation", lambda: calls.append("replay"))
    monkeypatch.setattr(
        runtime,
        "_run_simulation_from_editor",
        lambda: calls.append("run"),
    )
    runtime._pending_simulation = object()
    runtime._pending_initialized = True
    runtime._json_editor["set_preview_actions"](runtime._preview_menu_actions())
    runtime._json_editor["set_simulation_actions"](
        runtime._simulation_properties_actions()
    )
    dock = runtime._json_editor["dock"]
    button = dock.findChild(QtWidgets.QToolButton, "sphinxsim-simulation-menu-button")
    assert button is not None
    button.click()
    app.processEvents()
    menu = runtime.plotter.app_window.findChild(
        QtWidgets.QMenu, "sphinxsim-simulation-properties-menu"
    )
    assert menu is not None
    assert [action.text() for action in menu.actions()] == [
        "Run",
        "Initialize only",
    ]
    preview_menu = runtime.plotter.app_window.findChild(
        QtWidgets.QMenu, "sphinxsim-preview-menu"
    )
    assert preview_menu is not None
    assert [action.text() for action in preview_menu.actions()] == [
        "With geometry",
        "With particles",
    ]
    assert [action.isEnabled() for action in menu.actions()] == [True, False]
    for action in menu.actions():
        action.trigger()

    assert calls == ["run"]
    menu.hide()
    preview_menu.hide()


@pytest.mark.parametrize(
    ("has_particles", "initialized", "expected_calls"),
    [
        (False, False, ["particles", "initialize", "continue"]),
        (True, False, ["initialize", "continue"]),
        (True, True, ["continue"]),
    ],
)
def test_run_simulation_from_editor_resumes_from_current_stage(
    editor, monkeypatch, has_particles, initialized, expected_calls
):
    _, runtime, _, path = editor
    calls = []

    runtime._animation_config = SimulationConfig.model_validate_json(path.read_text())
    runtime._animation_config_path = path
    if has_particles:
        runtime._pending_simulation = object()
    runtime._pending_initialized = initialized

    def generate_particles():
        calls.append("particles")
        runtime._pending_simulation = object()
        runtime._pending_initialized = False
        return 0

    def initialize():
        calls.append("initialize")
        runtime._pending_initialized = True
        return 0

    monkeypatch.setattr(
        runtime,
        "_generate_particles_from_editor",
        generate_particles,
    )
    monkeypatch.setattr(runtime, "initialize_simulation", initialize)
    monkeypatch.setattr(
        runtime,
        "continue_to_run",
        lambda: calls.append("continue") or 0,
    )

    assert runtime._run_simulation_from_editor() == 0
    assert calls == expected_calls


def test_run_simulation_from_editor_regenerates_for_changed_config(editor, monkeypatch):
    _, runtime, _, path = editor
    runtime._pending_simulation = object()
    runtime._pending_initialized = True
    runtime._animation_config_path = path
    runtime._animation_config = SimulationConfig.model_validate_json(path.read_text())
    payload = json.loads(path.read_text())
    payload["solver_parameters"]["end_time"] += 1.0
    path.write_text(json.dumps(payload))
    calls = []

    def generate_particles():
        calls.append("particles")
        runtime._pending_simulation = object()
        runtime._pending_initialized = False
        runtime._animation_config_path = path
        runtime._animation_config = SimulationConfig.model_validate_json(
            path.read_text()
        )
        return 0

    monkeypatch.setattr(runtime, "_generate_particles_from_editor", generate_particles)
    monkeypatch.setattr(
        runtime,
        "initialize_simulation",
        lambda: calls.append("initialize") or 0,
    )
    monkeypatch.setattr(
        runtime,
        "continue_to_run",
        lambda: calls.append("continue") or 0,
    )

    assert runtime._run_simulation_from_editor() == 0
    assert calls == ["particles", "initialize", "continue"]


def test_run_simulation_from_editor_stops_after_failed_generation(editor, monkeypatch):
    _, runtime, _, _ = editor
    calls = []
    monkeypatch.setattr(
        runtime,
        "_generate_particles_from_editor",
        lambda: calls.append("particles") or 1,
    )
    monkeypatch.setattr(
        runtime,
        "initialize_simulation",
        lambda: calls.append("initialize") or 0,
    )
    monkeypatch.setattr(
        runtime,
        "continue_to_run",
        lambda: calls.append("continue") or 0,
    )

    assert runtime._run_simulation_from_editor() == 1
    assert calls == ["particles"]


def test_run_simulation_from_editor_stops_after_failed_initialization(editor, monkeypatch):
    _, runtime, _, path = editor
    runtime._pending_simulation = object()
    runtime._animation_config_path = path
    runtime._animation_config = SimulationConfig.model_validate_json(path.read_text())
    calls = []
    monkeypatch.setattr(
        runtime,
        "initialize_simulation",
        lambda: calls.append("initialize") or 1,
    )
    monkeypatch.setattr(
        runtime,
        "continue_to_run",
        lambda: calls.append("continue") or 0,
    )

    assert runtime._run_simulation_from_editor() == 1
    assert calls == ["initialize"]


def test_simulation_menu_preview_reloads_config_and_updates_scene(editor, monkeypatch):
    _, runtime, _, path = editor
    calls = []
    monkeypatch.setattr(
        runtime,
        "show_or_update",
        lambda config, **kwargs: calls.append((config, kwargs)) or 0,
    )

    assert runtime._preview_from_editor() == 0

    assert len(calls) == 1
    config, kwargs = calls[0]
    assert config == SimulationConfig.model_validate_json(path.read_text())
    assert kwargs == {
        "resolved_config_path": path,
        "with_particles": False,
    }


def test_geometry_preview_rebuilds_after_particle_preview(editor):
    _, runtime, _, path = editor
    config = SimulationConfig.model_validate_json(path.read_text())

    assert not runtime._is_unchanged(
        config, resolved_config_path=path, with_particles=False
    )
    assert not runtime._is_unchanged(
        config, resolved_config_path=path, with_particles=True
    )
    assert not runtime._is_unchanged(
        config, resolved_config_path=path, with_particles=False
    )
    assert runtime._is_unchanged(
        config, resolved_config_path=path, with_particles=False
    )


def test_clipboard_changes_do_not_update_a_destroyed_editor_tree(editor, monkeypatch):
    app, runtime, _, _ = editor
    tree = runtime._json_editor["tree"]
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *error: errors.append(error))

    tree.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(
        tree, QtCore.QEvent.Type.DeferredDelete
    )
    app.processEvents()
    app.clipboard().setText(f"clipboard update {uuid.uuid4()}")
    app.processEvents()

    assert errors == []


def test_annotation_reveal_expands_selects_and_filters_json_path(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    filter_box = hooks["filter"]
    path = "geometries.global_resolution.particle_spacing"

    filter_box.setText("not a matching setting")
    assert hooks["reveal_path"](path)
    app.processEvents()

    item = tree.currentItem()
    assert item is not None
    assert item.data(0, QtCore.Qt.ItemDataRole.UserRole) == path
    assert item.isSelected()
    assert item.parent().isExpanded()
    assert item.parent().parent().isExpanded()
    assert filter_box.text() == ""


def test_json_context_menu_omits_preview_visibility_actions(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]

    gravity_item = next(
        item for item in _tree_items(tree)
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "gravity"
    )
    tree.scrollToItem(gravity_item)
    tree.customContextMenuRequested.emit(
        tree.visualItemRect(gravity_item).center()
    )
    app.processEvents()

    context_menu = tree.findChild(
        QtWidgets.QMenu, "sphinxsim-json-editor-list-context-menu"
    )
    assert context_menu is not None
    assert context_menu.findChild(
        QtGui.QAction, "sphinxsim-json-editor-show-annotation"
    ) is None
    assert context_menu.findChild(
        QtGui.QAction, "sphinxsim-json-editor-show-visualization"
    ) is None
    assert context_menu.findChild(
        QtGui.QAction, "sphinxsim-json-editor-value-copy"
    ) is not None

    spacing_item = next(
        item for item in _tree_items(tree)
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole)
        == "geometries.global_resolution.particle_spacing"
    )
    tree.customContextMenuRequested.emit(
        tree.visualItemRect(spacing_item).center()
    )
    app.processEvents()
    context_menu.hide()


@pytest.mark.skipif(
    os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1",
    reason="Real rendering requires a display; Linux CI runs this under Xvfb",
)
def test_preview_click_reveals_shape_and_box_with_annotation_hover_drag(editor):
    pv = pytest.importorskip("pyvista")
    vtk = pytest.importorskip("vtk")
    app, runtime, _, _ = editor
    hooks = runtime._json_editor
    tree = hooks["tree"]
    plotter = pv.Plotter(off_screen=True, window_size=(400, 400))

    class Interactor:
        def __init__(self):
            self.observers = {}
            self.position = (0, 0)

        def AddObserver(self, event, callback):
            self.observers[event] = callback
            return event

        def RemoveObserver(self, tag):
            self.observers.pop(tag, None)

        def GetEventPosition(self):
            return self.position

        def trigger(self, event):
            self.observers[event](self, event)

    interactor = Interactor()
    shape_actor = plotter.add_mesh(
        pv.Box(bounds=(-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)), opacity=0.05
    )
    oriented_box_actor = plotter.add_mesh(
        pv.Box(bounds=(1.5, 2.5, -0.5, 0.5, -0.5, 0.5)), opacity=0.5
    )
    runtime.plotter = QtWidgets.QWidget()
    runtime.plotter.resize(400, 400)
    runtime.plotter.renderer = plotter.renderer
    runtime.plotter.render_window = plotter.render_window
    runtime.plotter.iren = SimpleNamespace(interactor=interactor)
    runtime.plotter.add_point_labels = plotter.add_point_labels
    runtime.plotter.remove_actor = plotter.remove_actor
    runtime.plotter.render = plotter.render
    runtime.plotter.show()
    try:
        actor = plotter.add_point_labels(
            [(0.0, 0.0, 0.0)], ["Gravity"], point_size=0, font_size=10,
            always_visible=True,
        )
        plotter.show(auto_close=False)
        entry = {
            "actor": actor,
            "font_size": 10,
            "points": [(0.0, 0.0, 0.0)],
            "labels": ["Gravity"],
            "text_color": "white",
            "config_path": "gravity",
            "object_bounds": (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0),
        }
        visualizer = SimpleNamespace(
            annotation_label_actors=[entry],
            preview_pick_paths={
                shape_actor.GetAddressAsString(""): "geometries.shapes.0",
                oriented_box_actor.GetAddressAsString(""):
                    "geometries.oriented_boxes.0",
            },
        )
        runtime._install_annotation_hover(visualizer)
        assert entry["actor"] is actor
        assert any(value is actor for value in plotter.renderer.actors.values())

        coordinate = vtk.vtkCoordinate()
        coordinate.SetCoordinateSystemToWorld()
        coordinate.SetValue(0.0, 0.0, 0.0)
        interactor.position = coordinate.GetComputedDisplayValue(plotter.renderer)
        interactor.trigger("MouseMoveEvent")
        text_property = actor.GetMapper().GetInputConnection(0, 0).GetProducer().GetTextProperty()
        assert text_property.GetFontSize() == 14

        gravity_item = next(
            item for item in _tree_items(tree)
            if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "gravity"
        )
        tree.scrollToItem(gravity_item)
        tree.customContextMenuRequested.emit(tree.visualItemRect(gravity_item).center())
        app.processEvents()
        assert "preview_actions" not in hooks
        def widget_position(display_position):
            width, height = plotter.render_window.GetSize()
            return QtCore.QPoint(
                round(display_position[0] * runtime.plotter.width() / width),
                round(runtime.plotter.height() - display_position[1] * runtime.plotter.height() / height),
            )

        annotation_position = widget_position(interactor.position)
        revealed = []
        reveal_editor_path = hooks["reveal_path"]

        def reveal_path(path):
            revealed.append(path)
            if path == "geometries.shapes.0":
                shape_item = next(
                    item
                    for item in _tree_items(tree)
                    if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == path
                )
                shape_item.parent().setExpanded(False)
                assert not shape_item.parent().isExpanded()
                assert reveal_editor_path(path)
                assert shape_item.parent().isExpanded()

        hooks["reveal_path"] = reveal_path

        QtTest.QTest.mouseClick(
            runtime.plotter,
            QtCore.Qt.MouseButton.RightButton,
            pos=annotation_position,
        )
        app.processEvents()
        assert actor.GetVisibility()
        assert not hasattr(runtime, "_annotation_context_menu")
        settings_menu = runtime._annotation_settings_menu
        assert settings_menu is not None and settings_menu.isVisible()
        assert settings_menu.objectName() == "sphinxsim-annotation-settings-menu"
        action_texts = [action.text() for action in settings_menu.actions()]
        assert "Gravity" in action_texts
        assert any(text.startswith("Vector:") for text in action_texts)
        edit_action = settings_menu.findChild(
            QtGui.QAction, "sphinxsim-annotation-edit-json"
        )
        assert edit_action is not None and edit_action.isEnabled()
        edit_action.trigger()
        app.processEvents()
        assert revealed == ["gravity"]
        revealed.clear()

        interactor.trigger("MouseMoveEvent")
        QtTest.QTest.mouseClick(
            runtime.plotter,
            QtCore.Qt.MouseButton.LeftButton,
            pos=annotation_position,
        )
        assert actor.GetVisibility()
        assert revealed == ["gravity"]

        def click_preview_actor(target_actor, config_path):
            picker = vtk.vtkPropPicker()
            width, height = plotter.render_window.GetSize()
            position = next(
                (
                    QtCore.QPoint(x, height - y)
                    for y in range(10, height, 10)
                    for x in range(10, width, 10)
                    if (
                        picker.Pick(x, y, 0, plotter.renderer)
                        and picker.GetActor() is not None
                        and picker.GetActor().GetAddressAsString("")
                        == target_actor.GetAddressAsString("")
                        and (
                            QtCore.QPoint(x, height - y) - annotation_position
                        ).manhattanLength() > 30
                    )
                ),
                None,
            )
            assert position is not None, f"Could not find clickable actor for {config_path}"
            QtTest.QTest.mouseClick(
                runtime.plotter,
                QtCore.Qt.MouseButton.LeftButton,
                pos=position,
            )
            assert revealed[-1] == config_path

        click_preview_actor(shape_actor, "geometries.shapes.0")
        click_preview_actor(oriented_box_actor, "geometries.oriented_boxes.0")

        coordinate.SetValue(0.0, 0.0, 0.0)
        drag_start = coordinate.GetComputedDisplayValue(plotter.renderer)
        coordinate.SetValue(0.5, 0.5, 0.0)
        drag_end = coordinate.GetComputedDisplayValue(plotter.renderer)
        QtTest.QTest.mousePress(
            runtime.plotter,
            QtCore.Qt.MouseButton.LeftButton,
            pos=widget_position(drag_start),
        )
        QtTest.QTest.mouseMove(runtime.plotter, widget_position(drag_end))
        QtTest.QTest.mouseRelease(
            runtime.plotter,
            QtCore.Qt.MouseButton.LeftButton,
            pos=widget_position(drag_end),
        )
        app.processEvents()
        moved_point = tuple(entry["points"][0])
        assert moved_point != (0.0, 0.0, 0.0)
        assert runtime._annotation_ui_state["gravity"]["point"] == moved_point

        coordinate.SetValue(*moved_point)
        assert coordinate.GetComputedDisplayValue(plotter.renderer) == pytest.approx(drag_end)
        QtTest.QTest.mouseMove(runtime.plotter, QtCore.QPoint(1, 1))
        assert tuple(entry["points"][0]) == moved_point
    finally:
        runtime._remove_hover_observer()
        runtime.plotter.close()
        plotter.close()


def test_desktop_result_keeps_annotation_without_editor_visibility_toggle(
    editor, tmp_path, monkeypatch
):
    pytest.importorskip("pyvista")
    app, runtime, session, path = editor
    work = tmp_path / "job"
    result = work / "result"
    result.mkdir(parents=True)
    (work / "published.json").write_text(json.dumps({"snapshot": "new"}))
    (work / "effective-config.json").write_bytes(path.read_bytes())
    (result / "manifest.json").write_text(json.dumps({"geometry": [], "bodies": {}}))
    session.reference = {"job_id": "job"}
    session.jobs = SimpleNamespace(
        root=tmp_path,
        resolve=lambda reference: reference["job_id"],
        job_path=lambda job_id: work,
        results=lambda job_id: {"available": True, "manifest": "manifest.json"},
    )
    from sphinxsim.operations import Operations

    monkeypatch.setattr(
        Operations,
        "call",
        lambda self, name, arguments: {
            "available": True,
            "manifest": "manifest.json",
        },
    )

    class Actor:
        def __init__(self):
            self.visible = True

        def GetVisibility(self):
            return self.visible

        def SetVisibility(self, visible):
            self.visible = bool(visible)

    actor = Actor()

    class Visualizer:
        def install_visibility_controls(self, plotter):
            pass

        def __init__(self, *args, **kwargs):
            pass

        def _populate_plotter(self, *args):
            pass

        def _configure_default_view(self, *args):
            pass

        def _spatial_dim(self):
            return 3

    monkeypatch.setattr("sphinxsim.visualization.preview.ConfigVisualizer", Visualizer)
    runtime._install_annotation_hover = lambda visualizer: None
    runtime.plotter = SimpleNamespace(
        camera_position=None,
        renderer=SimpleNamespace(actors={}),
        clear=lambda: None,
        reset_camera=lambda **kwargs: None,
        render=lambda: None,
    )
    session.refresh_result()
    hooks = runtime._json_editor
    assert hooks["reveal_path"]("gravity")
    app.processEvents()
    assert "preview_actions" not in hooks
    assert actor.visible


def test_list_context_menu_adds_to_the_right_clicked_list(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    toolbar_texts = {
        button.text()
        for button in hooks["dock"].findChildren(QtWidgets.QToolButton)
    }
    assert toolbar_texts.isdisjoint(
        {"Add", "Duplicate", "Remove", "Move up", "Move down",
         "Expand", "Collapse", "Revert", "Reload"}
    )
    assert set(hooks["context_actions"]) == {
        "add", "duplicate", "remove", "up", "down"
    }
    list_item = None
    iterator = QtWidgets.QTreeWidgetItemIterator(tree)
    while iterator.value():
        candidate = iterator.value()
        if candidate.data(0, QtCore.Qt.ItemDataRole.UserRole) == "solid_bodies":
            list_item = candidate
            break
        iterator += 1
    assert list_item is not None
    tree.scrollToItem(list_item)
    app.processEvents()

    menu = tree.findChild(QtWidgets.QMenu, "sphinxsim-json-editor-list-context-menu")
    assert menu is not None
    position = tree.visualItemRect(list_item).center()
    tree.customContextMenuRequested.emit(position)
    app.processEvents()

    assert tree.currentItem() is list_item
    assert menu.isVisible()
    add_action = next(action for action in menu.actions() if action.text() == "Add")
    assert add_action.isEnabled()
    duplicate_action = next(
        action for action in menu.actions() if action.text() == "Duplicate"
    )
    assert not duplicate_action.isEnabled()
    assert "QMenu::item:enabled" in menu.styleSheet()
    assert "QMenu::item:disabled" in menu.styleSheet()
    add_action.trigger()
    app.processEvents()

    assert len(hooks["payload"]()["solid_bodies"]) == 3
    assert hooks["is_dirty"]()
    menu.hide()


def test_geometry_context_menu_offers_only_missing_properties(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    geometry = next(
        item
        for item in _tree_items(tree)
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "geometries"
    )
    menu = tree.findChild(QtWidgets.QMenu, "sphinxsim-json-editor-list-context-menu")
    assert menu is not None
    tree.customContextMenuRequested.emit(tree.visualItemRect(geometry).center())
    app.processEvents()

    property_menu = hooks["property_menu"]
    property_actions = {action.data(): action for action in property_menu.actions()}
    assert "primitives" in property_actions
    assert "shapes" not in property_actions
    property_actions["primitives"].trigger()
    app.processEvents()

    payload = hooks["payload"]()
    assert payload["geometries"]["primitives"] == [
        {
            "name": "New primitive",
            "type": "box",
            "half_size": [1.0, 1.0, 1.0],
            "transform": {
                "translation": [0.0, 0.0, 0.0],
                "rotation_angle": 0.0,
                "rotation_axis": [0.0, 0.0, 1.0],
            },
        }
    ]
    SimulationConfig.model_validate(payload)
    assert hooks["is_dirty"]()
    menu.hide()


def test_geometry_context_menu_adds_missing_property_without_crashing(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    geometry = next(
        item
        for item in _tree_items(tree)
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "geometries"
    )
    menu = tree.findChild(QtWidgets.QMenu, "sphinxsim-json-editor-list-context-menu")
    assert menu is not None
    tree.customContextMenuRequested.emit(tree.visualItemRect(geometry).center())
    app.processEvents()

    action = next(
        action
        for action in hooks["property_menu"].actions()
        if action.data() == "primitives"
    )
    menu.hide()
    action.trigger()
    app.processEvents()

    payload = hooks["payload"]()
    assert payload["geometries"]["primitives"][0]["type"] == "box"
    assert hooks["is_dirty"]()


def test_shape_list_context_menu_adds_selected_shape_variant(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    shapes = next(
        item
        for item in _tree_items(tree)
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "geometries.shapes"
    )
    menu = tree.findChild(QtWidgets.QMenu, "sphinxsim-json-editor-list-context-menu")
    assert menu is not None
    tree.customContextMenuRequested.emit(tree.visualItemRect(shapes).center())
    app.processEvents()

    variant_menu = hooks["variant_menu"]
    cylinder = next(
        action
        for action in variant_menu.actions()
        if action.data() == "cylinder"
    )
    cylinder.trigger()
    app.processEvents()

    payload = hooks["payload"]()
    added_shape = payload["geometries"]["shapes"][-1]
    assert added_shape["name"] == "New shape"
    assert added_shape["type"] == "cylinder"
    assert added_shape["radius"] == 1.0
    assert added_shape["half_height"] == 1.0
    assert added_shape["transform"]["translation"] == [0.0, 0.0, 0.0]
    SimulationConfig.model_validate(payload)
    assert hooks["is_dirty"]()
    menu.hide()


def test_field_context_menu_copies_and_pastes_values(editor):
    app, runtime, _, path = editor
    app.processEvents()
    QtWidgets.QApplication.clipboard().clear()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    payload = json.loads(path.read_text())
    payload["geometries"]["oriented_boxes"] = [
        {
            "name": "RegionA",
            "type": "region",
            "half_size": [1.0, 1.0, 1.0],
            "transform": {
                "translation": [0.0, 0.0, 0.0],
                "rotation_angle": 0.0,
                "rotation_axis": [0.0, 0.0, 1.0],
            },
        },
        {
            "name": "RegionB",
            "type": "region",
            "half_size": [1.0, 1.0, 1.0],
            "transform": {
                "translation": [0.0, 0.0, 0.0],
                "rotation_angle": 0.0,
                "rotation_axis": [0.0, 0.0, 1.0],
            },
        },
    ]
    config = SimulationConfig.model_validate(payload)
    path.write_text(json.dumps(payload))
    assert hooks["refresh"](config, path, False)
    app.processEvents()

    def field_item(path):
        return next(
            item
            for item in _tree_items(tree)
            if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == path
        )

    source_path = "geometries.oriented_boxes.0.half_size"
    target_path = "geometries.oriented_boxes.1.half_size"
    assert hooks["reveal_path"](source_path)
    app.processEvents()
    source_item = field_item(source_path)
    source_widget = tree.itemWidget(source_item, 1)
    source_widget.setText("[0.2, 0.3, 0.4]")
    app.processEvents()

    value_actions = hooks["value_actions"]
    tree.customContextMenuRequested.emit(tree.visualItemRect(source_item).center())
    app.processEvents()
    assert value_actions["copy"].isEnabled()
    assert not value_actions["paste"].isEnabled()
    menu = tree.findChild(
        QtWidgets.QMenu, "sphinxsim-json-editor-list-context-menu"
    )
    assert menu is not None
    menu.hide()
    value_actions["copy"].trigger()
    app.processEvents()
    assert QtWidgets.QApplication.clipboard().text() == "[0.2, 0.3, 0.4]"

    assert hooks["reveal_path"](target_path)
    app.processEvents()
    target_item = field_item(target_path)
    tree.customContextMenuRequested.emit(tree.visualItemRect(target_item).center())
    app.processEvents()
    assert value_actions["paste"].isEnabled()
    menu.hide()
    value_actions["paste"].trigger()
    app.processEvents()
    assert hooks["payload"]()["geometries"]["oriented_boxes"][1]["half_size"] == [
        0.2,
        0.3,
        0.4,
    ]
    assert hooks["is_dirty"]()
    assert hooks["settings_actions"]["revert"].isEnabled()


def test_object_context_menu_copies_and_pastes_transform(editor):
    app, runtime, _, path = editor
    app.processEvents()
    QtWidgets.QApplication.clipboard().clear()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    payload = json.loads(path.read_text())
    payload["geometries"]["oriented_boxes"] = [
        {
            "name": "RegionA",
            "type": "region",
            "half_size": [1.0, 1.0, 1.0],
            "transform": {
                "translation": [0.2, 0.3, 0.4],
                "rotation_angle": 0.5,
                "rotation_axis": [0.0, 0.0, 1.0],
            },
        },
        {
            "name": "RegionB",
            "type": "region",
            "half_size": [2.0, 2.0, 2.0],
            "transform": {
                "translation": [0.0, 0.0, 0.0],
                "rotation_angle": 0.0,
                "rotation_axis": [1.0, 0.0, 0.0],
            },
        },
    ]
    config = SimulationConfig.model_validate(payload)
    path.write_text(json.dumps(payload))
    assert hooks["refresh"](config, path, False)
    app.processEvents()

    def select_path(path_key):
        assert hooks["reveal_path"](path_key)
        app.processEvents()
        item = tree.currentItem()
        assert item is not None
        assert item.data(0, QtCore.Qt.ItemDataRole.UserRole) == path_key
        tree.customContextMenuRequested.emit(tree.visualItemRect(item).center())
        app.processEvents()
        return item

    menu = tree.findChild(
        QtWidgets.QMenu, "sphinxsim-json-editor-list-context-menu"
    )
    assert menu is not None
    value_actions = hooks["value_actions"]
    select_path("geometries.oriented_boxes.0.transform")
    assert value_actions["copy"].isEnabled()
    menu.hide()
    value_actions["copy"].trigger()
    app.processEvents()
    assert json.loads(QtWidgets.QApplication.clipboard().text()) == payload[
        "geometries"
    ]["oriented_boxes"][0]["transform"]

    select_path("geometries.oriented_boxes.1.transform")
    assert value_actions["paste"].isEnabled()
    menu.hide()
    value_actions["paste"].trigger()
    app.processEvents()

    updated = hooks["payload"]()["geometries"]["oriented_boxes"]
    assert updated[1]["transform"] == updated[0]["transform"]
    SimulationConfig.model_validate(hooks["payload"]())
    assert hooks["is_dirty"]()


def test_field_context_menu_rejects_incompatible_paste(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    vector_item = next(
        item
        for item in _tree_items(tree)
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole)
        == "geometries.system_domain.lower_bound"
    )
    QtWidgets.QApplication.clipboard().setText("1")
    tree.customContextMenuRequested.emit(tree.visualItemRect(vector_item).center())
    app.processEvents()
    hooks["value_actions"]["paste"].trigger()
    app.processEvents()

    assert hooks["payload"]()["geometries"]["system_domain"]["lower_bound"] == [
        0,
        0,
        0,
    ]
    assert "Cannot paste value" in hooks["status"].text()


def test_field_context_menu_removes_optional_geometry_properties(editor):
    app, runtime, _, path = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    payload = json.loads(path.read_text())
    payload["geometries"]["oriented_boxes"] = [
        {
            "name": "Emitter",
            "type": "region",
            "half_size": [0.1, 0.1, 0.1],
            "transform": {
                "translation": [0.0, 0.0, 0.0],
                "rotation_angle": 0.0,
                "rotation_axis": [0.0, 0.0, 1.0],
            },
        }
    ]
    config = SimulationConfig.model_validate(payload)
    path.write_text(json.dumps(payload))
    assert hooks["refresh"](config, path, False)
    app.processEvents()

    menu = tree.findChild(QtWidgets.QMenu, "sphinxsim-json-editor-list-context-menu")
    assert menu is not None
    remove_action = hooks["remove_property_action"]
    for field_name in ("half_size", "transform"):
        field_path = f"geometries.oriented_boxes.0.{field_name}"
        assert hooks["reveal_path"](field_path)
        app.processEvents()
        field_item = tree.currentItem()
        tree.customContextMenuRequested.emit(tree.visualItemRect(field_item).center())
        app.processEvents()
        assert remove_action.isEnabled()
        menu.hide()
        remove_action.trigger()
        app.processEvents()

    oriented_box = hooks["payload"]()["geometries"]["oriented_boxes"][0]
    assert "half_size" not in oriented_box
    assert "transform" not in oriented_box
    assert hooks["is_dirty"]()


def test_setting_header_menu_expands_and_collapses_tree(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    header = tree.header()
    menu = hooks["settings_menu"]
    assert menu.objectName() == "sphinxsim-json-editor-settings-menu"
    assert header.model().headerData(0, QtCore.Qt.Orientation.Horizontal) == "Setting ▾"
    position = QtCore.QPoint(
        header.sectionViewportPosition(0) + 10,
        header.viewport().height() // 2,
    )
    QtTest.QTest.mouseClick(
        header.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=position
    )
    app.processEvents()

    actions = hooks["settings_actions"]
    assert menu.isVisible()
    assert actions["expand"].isEnabled()
    assert actions["collapse"].isEnabled()
    assert not actions["revert"].isEnabled()
    assert actions["reload"].isEnabled()

    actions["expand"].trigger()
    app.processEvents()
    assert all(item.isExpanded() for item in _tree_items(tree) if item.childCount())
    actions["collapse"].trigger()
    app.processEvents()
    assert all(not item.isExpanded() for item in _tree_items(tree) if item.childCount())
    menu.hide()


def test_setting_header_menu_adds_a_missing_root_property(editor):
    app, runtime, _, _ = editor
    app.processEvents()
    hooks = runtime._json_editor
    tree = hooks["tree"]
    header = tree.header()
    menu = hooks["settings_menu"]
    property_menu = hooks["settings_property_menu"]
    assert "restart" not in hooks["payload"]()

    position = QtCore.QPoint(
        header.sectionViewportPosition(0) + 10,
        header.viewport().height() // 2,
    )
    QtTest.QTest.mouseClick(
        header.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=position
    )
    app.processEvents()

    assert property_menu.menuAction().isEnabled()
    restart_action = next(
        action for action in property_menu.actions() if action.data() == "restart"
    )
    restart_action.trigger()
    app.processEvents()

    assert hooks["payload"]()["restart"]["restore_step"] == 1
    assert hooks["is_dirty"]()
    hooks["validate"]()
    menu.hide()


def _tree_items(tree):
    iterator = QtWidgets.QTreeWidgetItemIterator(tree)
    while iterator.value():
        yield iterator.value()
        iterator += 1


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


def test_native_run_uses_shared_project_and_submit_operations(editor, monkeypatch):
    _, _, session, _ = editor
    from sphinxsim.operations import Operations

    calls = []
    reference = {
        "job_id": str(uuid.uuid4()),
        "request_sha256": "b" * 64,
    }

    def call(self, name, arguments):
        calls.append((name, arguments))
        if name == "project_inspect":
            return {"entry_file": "config.json", "files": []}
        return {"state": "queued", "reference": reference}

    monkeypatch.setattr(Operations, "call", call)
    state = session.status()
    result = session.handle({
        "operation": "run",
        "instance_id": state["instance_id"],
        "version": state["version"],
        "expected_hash": state["saved_hash"],
        "automation_id": "native-human",
        "submission_id": str(uuid.uuid4()),
    })

    assert [name for name, _ in calls] == ["project_inspect", "submit"]
    assert calls[1][1]["kind"] == "run"
    assert calls[0][1]["config_file"] == "config.json"
    assert calls[1][1]["project"] == {"entry_file": "config.json", "files": []}
    assert result["job"]["reference"] == reference
    assert session.reference == reference


def test_translated_native_menus_keep_field_paths_and_trigger_original_actions(editor, tmp_path):
    app, runtime, _, _ = editor
    QtCore.QSettings.setPath(QtCore.QSettings.Format.NativeFormat, QtCore.QSettings.Scope.UserScope, str(tmp_path))
    intents = []
    action = runtime.plotter.app_window.addAction("Particles")
    action.triggered.connect(lambda: intents.append("particles"))
    adapter = Presentation(
        runtime,
        [("particles", "生成粒子", "Particles", action)],
        investigation_actions=[
            ("new", "新建调查…", "New investigation…", lambda: intents.append("new")),
        ],
    )
    adapter.apply("zh", "light")
    app.processEvents()
    context_actions = runtime._json_editor["context_actions"]
    settings_actions = runtime._json_editor["settings_actions"]
    assert context_actions["add"].text() == "添加"
    assert settings_actions["expand"].text() == "展开"
    assert settings_actions["reload"].text() == "重新载入"
    assert [a.text() for a in runtime.plotter.app_window.menuBar().actions()] == ["仿真", "调查", "帮助"]
    menus = {
        obj.objectName(): obj
        for obj, _, _ in adapter.labels
        if isinstance(obj, QtWidgets.QMenu)
    }
    assert menus["sphinxsim-menu-configuration"].title() == "配置"
    assert menus["sphinxsim-menu-view"].title() == "视图"
    assert menus["sphinxsim-menu-investigation"].title() == "调查"
    investigation_action = menus["sphinxsim-menu-investigation"].actions()[0]
    assert investigation_action.objectName() == "sphinxsim-action-new"
    assert investigation_action.isEnabled()
    investigation_action.trigger()
    assert intents == ["new"]
    intents.clear()
    assert not runtime._json_editor["is_dirty"]()
    item = next(item for item in adapter.items() if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "geometries.global_resolution.particle_spacing")
    assert item.text(0) == "粒子间距 [m]"
    menu = next(obj for obj, _, _ in adapter.labels if isinstance(obj, QtWidgets.QMenu) and obj.objectName() == "sphinxsim-menu-simulation")
    menu.popup(QtCore.QPoint(20, 20))
    app.processEvents()
    QtTest.QTest.mouseClick(menu, QtCore.Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
    assert intents == ["particles"]
    adapter.apply("en", "dark")
    assert [a.text() for a in runtime.plotter.app_window.menuBar().actions()] == ["Simulation", "Investigation", "Help"]
    assert menus["sphinxsim-menu-configuration"].title() == "Configuration"
    assert menus["sphinxsim-menu-view"].title() == "View"
    assert menus["sphinxsim-menu-investigation"].title() == "Investigation"
    assert investigation_action.text() == "New investigation…"
    assert context_actions["add"].text() == "Add"
    assert settings_actions["expand"].text() == "Expand"
    assert settings_actions["reload"].text() == "Reload"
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
    from qtpy import QtCore, QtGui, QtTest, QtWidgets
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
        assert plotter.app_window.findChild(QtWidgets.QDockWidget, "sphinxsim-visibility") is None
        # A visible auxiliary shape must explain why no mesh is drawn, rather
        # than making unsupported output indistinguishable from an empty result.
        assert "surface unavailable" in visualizer._visibility_items["shape:Unavailable"]

        def toggle(key):
            event_filter = runtime._preview_visualizer._visibility_filter
            position = next(
                (
                    QtCore.QPoint(x, y)
                    for y in range(20, plotter.height(), 80)
                    for x in range(20, plotter.width(), 80)
                    if event_filter._view_is_empty(QtCore.QPoint(x, y))
                ),
                None,
            )
            assert position is not None, "Could not find an empty point in the preview"
            QtTest.QTest.mouseClick(
                plotter, QtCore.Qt.MouseButton.RightButton, pos=position
            )
            app.processEvents()
            menu = event_filter.menu
            assert menu is not None and menu.isVisible()
            assert menu.parentWidget() is plotter.app_window
            action = menu.findChild(QtGui.QAction, "sphinxsim-visibility-" + key)
            assert action is not None
            action.trigger()
            app.processEvents()

        key = "box:InspectionRegion"
        toggle("axes:grid")
        assert not visualizer._axes_actor.GetVisibility()
        assert not visualizer._grid_actor.GetVisibility()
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
        assert not refreshed._axes_actor.GetVisibility()
        assert not refreshed._grid_actor.GetVisibility()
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


@pytest.mark.skipif(
    os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1",
    reason="Real rendering requires a display; Linux CI runs this under Xvfb",
)
def test_annotation_settings_context_menu_for_gravity_box_observer_and_workbench(tmp_path, monkeypatch):
    pv = pytest.importorskip("pyvista")
    vtk = pytest.importorskip("vtk")
    from pyvistaqt import BackgroundPlotter
    from sphinxsim.config.schemas import SimulationConfig
    from sphinxsim.visualization.particle_visibility import (
        ParticleVisibility,
        install_particle_menu,
    )
    from sphinxsim.visualization.preview import ConfigVisualizer
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime
    from sphinxsim.ui.workbench.window import WorkbenchWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    case_path = tmp_path / "case.json"
    payload = {
        "simulation_type": "fluid_dynamics",
        "geometries": {
            "system_domain": {"lower_bound": [-1.0, -1.0], "upper_bound": [2.0, 2.0]},
            "global_resolution": {"particle_spacing": 0.05},
            "shapes": [
                {
                    "name": "Water",
                    "type": "bounding_box",
                    "lower_bound": [0.0, 0.0],
                    "upper_bound": [0.5, 0.5],
                },
                {
                    "name": "Wall",
                    "type": "bounding_box",
                    "lower_bound": [-0.2, -0.2],
                    "upper_bound": [0.8, 0.0],
                },
            ],
            "oriented_boxes": [
                {
                    "name": "Inlet",
                    "type": "boundary",
                    "center": [1.0, 0.5],
                    "normal": [1.0, 0.0],
                    "radius": 0.2,
                }
            ],
        },
        "particle_generation": {"bodies": [{"name": "Water"}, {"name": "Wall"}]},
        "fluid_bodies": [
            {
                "name": "Water",
                "material": {
                    "type": "weakly_compressible_fluid",
                    "density": 1000.0,
                },
            }
        ],
        "solid_bodies": [
            {
                "name": "Wall",
                "material": {"type": "rigid_body"},
            }
        ],
        "fluid_boundary_conditions": [
            {
                "body_name": "Water",
                "oriented_box": "Inlet",
                "type": "emitter",
                "inflow_speed": 1.5,
            }
        ],
        "gravity": [0.0, -9.81],
        "observers": [
            {
                "name": "Probe1",
                "observed_body": "Water",
                "variable": {"real_type": "Pressure"},
                "positions": [[0.25, 0.25]],
            }
        ],
        "solver_parameters": {"end_time": 0.1, "fluid_dynamics": {}},
    }
    case_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    config = SimulationConfig(**payload)

    def world_to_widget(plotter_widget, world_point):
        coord = vtk.vtkCoordinate()
        coord.SetCoordinateSystemToWorld()
        coord.SetValue(*world_point)
        dx, dy = coord.GetComputedDisplayValue(plotter_widget.renderer)
        width, height = plotter_widget.render_window.GetSize()
        return QtCore.QPoint(
            round(dx * plotter_widget.width() / width),
            round(plotter_widget.height() - dy * plotter_widget.height() / height),
        )

    def find_actor_widget_pos(plotter_widget, target_actor):
        picker = vtk.vtkPropPicker()
        width, height = plotter_widget.render_window.GetSize()
        for y in range(10, height, 8):
            for x in range(10, width, 8):
                if picker.Pick(x, y, 0, plotter_widget.renderer) and picker.GetActor() is target_actor:
                    return QtCore.QPoint(
                        round(x * plotter_widget.width() / width),
                        round(plotter_widget.height() - y * plotter_widget.height() / height),
                    )
        return None

    # 1. Shell/Desktop runtime: label + 3D glyph right-click & menu suppression
    plotter = BackgroundPlotter(show=True, window_size=(700, 500), auto_update=False, update_app_icon=False)
    runtime = _ShellPreviewRuntime()
    runtime.plotter = plotter
    runtime._using_background_plotter = True
    revealed = []
    runtime._json_editor = {"reveal_path": revealed.append}
    pv_ctrl = ParticleVisibility(plotter)
    pv_ctrl.set_scene("settings-menu-test", config)
    particle_filter = install_particle_menu(plotter, pv_ctrl)
    runtime._particle_visibility = pv_ctrl
    try:
        shape_actor = plotter.add_mesh(pv.Box(bounds=(-0.9, -0.5, -0.9, -0.5, -0.05, 0.05)), color="blue")
        gravity_arrow = plotter.add_mesh(pv.Arrow(start=(-0.7, 1.2, 0.0), direction=(0.0, -1.0, 0.0), scale=0.4), color="cyan")
        box_actor = plotter.add_mesh(pv.Box(bounds=(0.8, 1.2, 0.3, 0.7, -0.05, 0.05)), color="red")
        observer_actor = plotter.add_mesh(pv.PolyData([[0.25, 0.25, 0.0]]), point_size=14, render_points_as_spheres=True, color="magenta")
        particle_mesh = pv.PolyData([[0.25, 0.25, 0.0]])
        particle_mesh.point_data["Pressure"] = [42.0]
        particle_actor = plotter.add_mesh(particle_mesh, point_size=10, style="points")
        pv_ctrl.add_actor("Water", particle_actor, particle_mesh, initialized=True)

        gravity_label_actor = plotter.add_point_labels([( -0.7, 1.6, 0.0)], ["g = (0.00, -9.81) m/s²"], point_size=0, font_size=10, always_visible=True)
        box_label_actor = plotter.add_point_labels([(1.0, 0.5, 0.0)], ["Inlet [boundary]"], point_size=0, font_size=9, always_visible=True)
        observer_label_actor = plotter.add_point_labels([(0.25, 0.35, 0.0)], ["Observer 1"], point_size=0, font_size=9, always_visible=True)

        viz = ConfigVisualizer(config, tmp_path, config_path=case_path)
        viz._visibility_items = {"shape:Water": "Body: Water", "box:Inlet": "Region: Inlet"}
        viz.visibility = {"shape:Water": True, "box:Inlet": True}
        viz.particle_visibility = pv_ctrl
        viz._annotation_label_actors = [
            {"actor": gravity_label_actor, "font_size": 10, "points": [(-0.7, 1.6, 0.0)], "labels": ["g = (0.00, -9.81) m/s²"], "config_path": "gravity"},
            {"actor": box_label_actor, "font_size": 9, "points": [(1.0, 0.5, 0.0)], "labels": ["Inlet [boundary]"], "config_path": "geometries.oriented_boxes.0"},
            {"actor": observer_label_actor, "font_size": 9, "points": [(0.25, 0.35, 0.0)], "labels": ["Observer 1"], "config_path": "observers.0"},
        ]
        viz._preview_pick_paths = {
            shape_actor.GetAddressAsString(""): "geometries.shapes.0",
            gravity_arrow.GetAddressAsString(""): "gravity",
            box_actor.GetAddressAsString(""): "geometries.oriented_boxes.0",
            observer_actor.GetAddressAsString(""): "observers.0",
        }
        viz.install_visibility_controls(plotter)
        runtime._preview_visualizer = viz
        runtime._last_config = config
        runtime._install_annotation_hover(viz)
        plotter.render()
        app.processEvents()

        # Right-click gravity label (over empty background): opens settings menu, NOT visibility/particle menu
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=world_to_widget(plotter, (-0.7, 1.6, 0.0)))
        app.processEvents()
        assert runtime._annotation_settings_menu is not None and runtime._annotation_settings_menu.isVisible()
        assert viz._visibility_filter.menu is None
        assert particle_filter.menu is None
        assert any("Gravity" == a.text() for a in runtime._annotation_settings_menu.actions())
        runtime._annotation_settings_menu.findChild(QtGui.QAction, "sphinxsim-annotation-edit-json").trigger()
        assert revealed[-1] == "gravity"

        # Right-click 3D gravity arrow
        arrow_pos = find_actor_widget_pos(plotter, gravity_arrow)
        assert arrow_pos is not None
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=arrow_pos)
        app.processEvents()
        assert runtime._annotation_settings_menu is not None and runtime._annotation_settings_menu.isVisible()
        assert any("Gravity" == a.text() for a in runtime._annotation_settings_menu.actions())
        runtime._annotation_settings_menu.close()

        # Right-click 3D oriented box actor
        box_pos = find_actor_widget_pos(plotter, box_actor)
        assert box_pos is not None
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=box_pos)
        app.processEvents()
        assert runtime._annotation_settings_menu.isVisible()
        box_texts = [a.text() for a in runtime._annotation_settings_menu.actions()]
        assert "Oriented box: Inlet" in box_texts
        assert any("Water: emitter" in t for t in box_texts)
        runtime._annotation_settings_menu.findChild(QtGui.QAction, "sphinxsim-annotation-edit-json").trigger()
        assert revealed[-1] == "geometries.oriented_boxes.0"

        # Right-drag on oriented box should NOT open menu
        runtime._annotation_settings_menu.close()
        QtTest.QTest.mousePress(plotter, QtCore.Qt.MouseButton.RightButton, pos=box_pos)
        QtTest.QTest.mouseMove(plotter, box_pos + QtCore.QPoint(30, 30))
        QtTest.QTest.mouseRelease(plotter, QtCore.Qt.MouseButton.RightButton, pos=box_pos + QtCore.QPoint(30, 30))
        app.processEvents()
        assert not runtime._annotation_settings_menu.isVisible()

        # Right-click observer label (even above particle at (0.25, 0.25)) -> observer settings, NOT particle probe
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=world_to_widget(plotter, (0.25, 0.35, 0.0)))
        app.processEvents()
        assert runtime._annotation_settings_menu.isVisible()
        assert particle_filter.menu is None
        obs_texts = [a.text() for a in runtime._annotation_settings_menu.actions()]
        assert "Observer: Probe1" in obs_texts
        assert any("Pressure (scalar)" in t for t in obs_texts)
        runtime._annotation_settings_menu.findChild(QtGui.QAction, "sphinxsim-annotation-edit-json").trigger()
        assert revealed[-1] == "observers.0"

        # Right-click plain shape actor -> does NOT open annotation settings menu
        runtime._annotation_settings_menu.close()
        shape_pos = find_actor_widget_pos(plotter, shape_actor)
        assert shape_pos is not None
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=shape_pos)
        app.processEvents()
        assert not runtime._annotation_settings_menu.isVisible()
    finally:
        runtime._remove_hover_observer()
        plotter.close()
        app.processEvents()

    # 2. WorkbenchWindow: right-clicking annotation opens menu parented to window and Edit switches tab & selects item
    class _StubWebView(QtWidgets.QWidget):
        def page(self):
            return SimpleNamespace(
                profile=lambda: SimpleNamespace(setHttpAcceptLanguage=lambda _lang: None)
            )

        def setHtml(self, _html):
            pass

    monkeypatch.setattr("sphinxsim.ui.workbench.window.QWebEngineView", _StubWebView)
    monkeypatch.setattr(WorkbenchWindow, "refresh_preview", lambda self: None)
    wb_workspace = tmp_path / "wb"
    window = WorkbenchWindow(tmp_path, wb_workspace, case_path, start_chat=False)
    window.show()
    try:
        window.side_tabs.setCurrentWidget(window.chat_panel)
        wb_plotter = window.viewport
        wb_box_actor = wb_plotter.add_mesh(pv.Box(bounds=(0.8, 1.2, 0.3, 0.7, -0.05, 0.05)), color="red")
        wb_label = wb_plotter.add_point_labels([(1.0, 0.5, 0.0)], ["Inlet [boundary]"], point_size=0, font_size=9, always_visible=True)
        wb_viz = SimpleNamespace(
            config=config,
            config_path=case_path,
            annotation_label_actors=[
                {"actor": wb_label, "font_size": 9, "points": [(1.0, 0.5, 0.0)], "labels": ["Inlet [boundary]"], "config_path": "geometries.oriented_boxes.0"},
            ],
            preview_pick_paths={wb_box_actor.GetAddressAsString(""): "geometries.oriented_boxes.0"},
        )
        window._attach_viewport_annotations(wb_viz)
        wb_plotter.render()
        app.processEvents()

        QtTest.QTest.mouseClick(wb_plotter, QtCore.Qt.MouseButton.RightButton, pos=world_to_widget(wb_plotter, (1.0, 0.5, 0.0)))
        app.processEvents()
        wb_menu = window.viewport_runtime._annotation_settings_menu
        assert wb_menu is not None and wb_menu.isVisible()
        assert wb_menu.parentWidget() is window
        edit_btn = wb_menu.findChild(QtGui.QAction, "sphinxsim-annotation-edit-json")
        assert edit_btn is not None and edit_btn.isEnabled()
        edit_btn.trigger()
        app.processEvents()
        assert window.side_tabs.currentWidget() is window.editor_panel
        assert window.tabs.currentIndex() == 0
        current_item = window.editor.tree.currentItem()
        assert current_item is not None
        assert current_item.data(0, QtCore.Qt.ItemDataRole.UserRole) == "geometries.oriented_boxes.0"

        # When observing a run, Edit in JSON editor is disabled
        window.observer = SimpleNamespace()
        wb_menu.close()
        QtTest.QTest.mouseClick(wb_plotter, QtCore.Qt.MouseButton.RightButton, pos=world_to_widget(wb_plotter, (1.0, 0.5, 0.0)))
        app.processEvents()
        wb_menu = window.viewport_runtime._annotation_settings_menu
        assert wb_menu is not None and wb_menu.isVisible()
        edit_btn = wb_menu.findChild(QtGui.QAction, "sphinxsim-annotation-edit-json")
        assert edit_btn is not None and not edit_btn.isEnabled()
    finally:
        if window.viewport_runtime._annotation_settings_menu is not None:
            window.viewport_runtime._annotation_settings_menu.close()
        window.close()
        app.processEvents()
