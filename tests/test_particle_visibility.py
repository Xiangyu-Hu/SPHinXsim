"""Particle legend controls and visibility across actor updates."""

import json
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.visualization.particle_visibility import ParticleVisibility, install_particle_menu


CASE = Path(__file__).parent / "test_simulation/test_2d_simulation/cases/column_collapse/config.json"

pytestmark = pytest.mark.skipif(
    os.environ.get("SPHINXSIM_DESKTOP_TESTS") != "1",
    reason="Real Qt/VTK rendering requires a display; Linux CI runs this under Xvfb",
)


def test_hidden_particle_does_not_change_other_legend_text_pixels():
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    plotter = pv.Plotter(off_screen=True, window_size=(800, 600))
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", config)
    try:
        controller.add_actor("GranularBody", MagicMock())
        controller.add_actor("WallBoundary", MagicMock())
        plotter.show(auto_close=False, interactive_update=True)
        before = plotter.screenshot(return_img=True)
        controller.set_visible("GranularBody", False)
        after = plotter.screenshot(return_img=True)
        renderer = plotter.renderers[0]
        left, bottom = controller.legend.GetPositionCoordinate().GetComputedDisplayValue(renderer)
        right, top = controller.legend.GetPosition2Coordinate().GetComputedDisplayValue(renderer)
        height = before.shape[0]
        from sphinxsim.visualization.preview import _ordered_body_names

        names = _ordered_body_names(config, controller.bodies)
        unchanged_index = names.index("WallBoundary")
        row_height = (top - bottom) / len(names)
        row_top = top - unchanged_index * row_height
        row_bottom = row_top - row_height
        row = np.s_[
            max(0, int(height - row_top)):min(height, int(height - row_bottom)),
            int(left):int(right),
        ]
        assert np.array_equal(before[row], after[row])
    finally:
        plotter.close()


def test_particle_legend_menu_suppresses_visibility_menu():
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtTest, QtWidgets
    from pyvistaqt import BackgroundPlotter
    from sphinxsim.visualization.preview import ConfigVisualizer

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    plotter = BackgroundPlotter(show=True, window_size=(900, 650), auto_update=False)
    controller = ParticleVisibility(plotter)
    particle_filter = install_particle_menu(plotter, controller)
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    controller.set_scene("legend-menu-overlap", config)
    visualizer = ConfigVisualizer(config, CASE.parent)
    visualizer._visibility_items = {"shape:GranularBody": "Body: GranularBody"}
    visualizer.visibility["shape:GranularBody"] = True
    visualizer.particle_visibility = controller
    visualizer.install_visibility_controls(plotter)
    try:
        mesh = pv.Sphere()
        mesh.point_data["Temperature"] = np.arange(mesh.n_points)
        actor = plotter.add_mesh(mesh, name="particle-preview-GranularBody")
        controller.add_actor("GranularBody", actor, mesh, initialized=True)
        plotter.render()
        app.processEvents()

        renderer = plotter.renderers[0]
        left, bottom = controller.legend.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        right, top = controller.legend.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        width, height = plotter.render_window.GetSize()
        position = QtCore.QPoint(
            round(((left + right) / 2) * plotter.width() / width),
            round((height - (bottom + top) / 2) * plotter.height() / height),
        )
        QtTest.QTest.mouseClick(
            plotter, QtCore.Qt.MouseButton.RightButton, pos=position
        )
        QtTest.QTest.qWait(50)

        assert particle_filter.menu is not None
        assert particle_filter.menu.objectName() == "sphinxsim-particle-context-menu"
        assert particle_filter.menu.isVisible()
        assert visualizer._visibility_filter.menu is None
    finally:
        if particle_filter.menu is not None:
            particle_filter.menu.close()
        plotter.close()


@pytest.mark.parametrize("surface", ["workbench", "shell"])
def test_particle_menus_use_top_level_window_as_parent(surface):
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtTest, QtWidgets
    from pyvistaqt import BackgroundPlotter
    from sphinxsim.ui.workbench.viewport import PreviewViewport

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    if surface == "workbench":
        window = QtWidgets.QMainWindow()
        plotter = PreviewViewport(window)
        window.setCentralWidget(plotter)
        window.show()
    else:
        plotter = BackgroundPlotter(show=True, auto_update=False, update_app_icon=False)
        window = plotter.app_window

    controller = ParticleVisibility(plotter)
    event_filter = install_particle_menu(plotter, controller)
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    controller.set_scene("run", config)
    messages = []
    previous_handler = QtCore.qInstallMessageHandler(
        lambda _level, _context, message: messages.append(message)
    )
    try:
        mesh = pv.Sphere()
        mesh.point_data["Temperature"] = np.arange(mesh.n_points)
        mesh.point_data["Velocity"] = np.tile([1.0, 2.0, 3.0], (mesh.n_points, 1))
        actor = plotter.add_mesh(mesh, name="particle-preview-GranularBody")
        controller.add_actor("GranularBody", actor, mesh, initialized=True)
        controller.set_colour("GranularBody", "Temperature")
        mesh.point_data["OriginalID"] = np.arange(mesh.n_points) + 1000
        app.processEvents()
        position = plotter.mapToGlobal(QtCore.QPoint(100, 100))
        for show_menu in (event_filter._show_menu, event_filter._show_palette_menu):
            show_menu("GranularBody", position, controller.scene_key)
            app.processEvents()
            assert event_filter.menu.isVisible()
            assert event_filter.menu.parentWidget() is window
            if show_menu == event_filter._show_menu:
                threshold = next(
                    (
                        action
                        for action in event_filter.menu.actions()
                        if action.objectName() == "sphinxsim-particle-threshold"
                    ),
                    None,
                )
                assert threshold is not None and threshold.isEnabled()
                dialog_state = {}

                def inspect_threshold_dialog():
                    dialog = app.activeModalWidget()
                    assert dialog is not None
                    field = dialog.findChild(
                        QtWidgets.QComboBox, "sphinxsim-particle-threshold-field"
                    )
                    minimum = dialog.findChild(
                        QtWidgets.QDoubleSpinBox, "sphinxsim-particle-threshold-minimum"
                    )
                    maximum = dialog.findChild(
                        QtWidgets.QDoubleSpinBox, "sphinxsim-particle-threshold-maximum"
                    )
                    assert field is not None
                    field.setCurrentText("Temperature")
                    assert field.currentText() == "Temperature"
                    assert minimum is not None and maximum is not None
                    minimum.setValue(5.0)
                    maximum.setValue(10.0)
                    dialog_state["bounds"] = (minimum.value(), maximum.value())
                    dialog.accept()

                QtCore.QTimer.singleShot(0, inspect_threshold_dialog)
                threshold.trigger()
                assert dialog_state["bounds"] == (5.0, 10.0)
                assert controller.thresholds["GranularBody"] == (
                    "Temperature",
                    5.0,
                    10.0,
                )
                assert actor.GetMapper().GetInput().GetNumberOfPoints() == 6
                event_filter.menu.close()
                plotter.render()
                displayed_mesh = actor.GetMapper().GetInput()
                point = displayed_mesh.GetPoint(0)
                renderer = plotter.renderers[0]
                renderer.SetWorldPoint(*point, 1.0)
                renderer.WorldToDisplay()
                display_x, display_y, _ = renderer.GetDisplayPoint()
                rw_width, rw_height = plotter.render_window.GetSize()
                click_position = QtCore.QPoint(
                    round(display_x * plotter.width() / rw_width),
                    round((rw_height - display_y) * plotter.height() / rw_height),
                )
                QtTest.QTest.mouseClick(
                    plotter,
                    QtCore.Qt.MouseButton.RightButton,
                    pos=click_position,
                )
                QtTest.QTest.qWait(50)
                interactor = plotter.iren.interactor
                assert interactor.GetInteractorStyle().GetState() == 0
                probe_menu = event_filter.menu
                assert probe_menu is not None
                assert probe_menu.objectName() == "sphinxsim-particle-probe-menu"
                assert probe_menu.parentWidget() is window
                picked_values = [
                    item.text()
                    for item in probe_menu.actions()
                    if item.text() and item.isEnabled() is False
                ]
                assert "OriginalID: 1005" in picked_values
                assert "Temperature: 5" in picked_values
                assert "Velocity: (1, 2, 3)" in picked_values
                probe_menu.close()
                QtTest.QTest.mouseMove(plotter, click_position + QtCore.QPoint(20, 0))
                assert interactor.GetInteractorStyle().GetState() == 0
                event_filter._show_menu(
                    "GranularBody", position, controller.scene_key
                )
                clear_threshold = next(
                    (
                        action
                        for action in event_filter.menu.actions()
                        if action.objectName() == "sphinxsim-particle-threshold-clear"
                    ),
                    None,
                )
                assert clear_threshold is not None
                clear_threshold.trigger()
                assert "GranularBody" not in controller.thresholds
                assert actor.GetMapper().GetInput().GetNumberOfPoints() == mesh.n_points
            event_filter.menu.close()
            app.processEvents()

        assert not any("must be a top level window" in message for message in messages)
    finally:
        QtCore.qInstallMessageHandler(previous_handler)
        if event_filter.menu is not None:
            event_filter.menu.close()
        plotter.close()
        window.close()


@pytest.mark.parametrize("surface", ["workbench", "shell"])
def test_particle_legend_menu_and_actor_replacement(surface):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from pyvistaqt import BackgroundPlotter
    from sphinxsim.ui.workbench.viewport import PreviewViewport

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    if surface == "workbench":
        plotter = PreviewViewport()
        plotter.resize(800, 600)
        plotter.show()
    else:
        plotter = BackgroundPlotter(show=True, window_size=(800, 600), auto_update=False)
    controller = ParticleVisibility(plotter)
    event_filter = install_particle_menu(plotter, controller)
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    controller.set_scene("first-run", config)
    controller.body_geometry_visibility = {"surface:GranularBody": False}
    controller.body_geometry_clipping = {"GranularBody": False}
    controller.body_geometry_available = {"GranularBody"}
    geometry_changes = []
    geometry_clip_changes = []
    controller.body_geometry_visibility_callback = (
        lambda body, visible: geometry_changes.append((body, visible))
    )
    controller.body_geometry_clipping_callback = (
        lambda body, enabled, origin, normal, inverted: geometry_clip_changes.append(
            (body, enabled, origin, normal, inverted)
        )
    )
    try:
        first = plotter.add_mesh(pv.Sphere(), name="particle-preview-GranularBody")
        second = plotter.add_mesh(pv.Sphere(center=(2, 0, 0)), name="particle-preview-WallBoundary")
        controller.add_actor("GranularBody", first)
        controller.add_actor("WallBoundary", second)
        plotter.render()
        app.processEvents()

        renderer = plotter.renderers[0]
        left, bottom = controller.legend.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        right, top = controller.legend.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        x = (left + right) / 2
        y = top - (top - bottom) / 4
        from sphinxsim.visualization.preview import _ordered_body_names

        ordered_bodies = _ordered_body_names(config, controller.bodies)
        granular_legend_index = ordered_bodies.index("GranularBody")
        assert controller.body_at(x, y) == ordered_bodies[0]
        assert controller.body_at(
            x, bottom + (top - bottom) / 4
        ) == ordered_bodies[-1]
        assert controller.body_at(left - 1, y) is None
        y = top - (top - bottom) * (
            granular_legend_index + 0.5
        ) / len(ordered_bodies)
        assert controller.body_at(x, y) == "GranularBody"
        width, height = plotter.render_window.GetSize()
        pos = QtCore.QPoint(round(x * plotter.width() / width),
                            round((height - y) * plotter.height() / height))
        QtTest.QTest.mousePress(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        drag_end = pos + QtCore.QPoint(30, 30)
        QtTest.QTest.mouseMove(plotter, drag_end)
        QtTest.QTest.mouseRelease(plotter, QtCore.Qt.MouseButton.RightButton, pos=drag_end)
        QtTest.QTest.qWait(20)
        assert event_filter.menu is None
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        menu = event_filter.menu
        assert menu is not None and menu.isVisible()
        action = menu.findChild(QtGui.QAction, "sphinxsim-particle-visibility")
        assert action.text() == "Show particles" and action.isChecked()
        geometry_action = next(
            action for action in menu.actions()
            if action.objectName() == "sphinxsim-particle-body-geometry"
        )
        assert geometry_action is not None
        assert geometry_action.text() == "Show body geometry"
        assert not geometry_action.isChecked()
        geometry_action.trigger()
        assert geometry_changes == [("GranularBody", True)]
        assert controller.body_geometry_visibility["surface:GranularBody"]
        clipping = menu.findChild(QtWidgets.QMenu, "sphinxsim-body-clipping")
        assert clipping is not None
        clip_action = next(
            item for item in clipping.actions()
            if item.objectName() == "sphinxsim-particle-clip-enabled"
        )
        assert not clip_action.isChecked()
        geometry_clip_action = next(
            item for item in clipping.actions()
            if item.objectName() == "sphinxsim-particle-geometry-clip-enabled"
        )
        assert not geometry_clip_action.isChecked()
        geometry_clip_action.trigger()
        assert geometry_clip_changes == [
            ("GranularBody", True, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), False)
        ]
        clip_action.trigger()
        assert "GranularBody" in controller.clipped_bodies
        assert first.GetMapper().GetInput().GetNumberOfPoints() < pv.Sphere().n_points
        menu.close()
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        clipping = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-body-clipping")
        configure_action = next(
            item for item in clipping.actions()
            if item.objectName() == "sphinxsim-particle-clip-configure"
        )
        preset_values = []
        dialog_styles = []

        def choose_axis_presets():
            dialog = app.activeModalWidget()
            if dialog is None:
                return
            dialog_styles.append(dialog.styleSheet())
            for axis in "xyz":
                button = dialog.findChild(
                    QtWidgets.QPushButton, f"sphinxsim-clip-normal-preset-{axis}"
                )
                normal_fields = [
                    dialog.findChild(
                        QtWidgets.QDoubleSpinBox, f"sphinxsim-clip-normal-{component}"
                    )
                    for component in "xyz"
                ]
                if button is None or any(field is None for field in normal_fields):
                    preset_values.append(None)
                    continue
                button.click()
                preset_values.append(tuple(field.value() for field in normal_fields))
            dialog.accept()

        QtCore.QTimer.singleShot(0, choose_axis_presets)
        configure_action.trigger()
        assert preset_values == [
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
        ]
        assert "background: #202329" in dialog_styles[0]
        assert controller.clip_normals["GranularBody"] == (0.0, 0.0, 1.0)
        legend = controller.legend
        initial_colour = legend.GetEntryColor(granular_legend_index)
        text = [legend.GetEntryString(i) for i in range(2)]
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        menu = event_filter.menu
        action = menu.findChild(QtGui.QAction, "sphinxsim-particle-visibility")
        action.trigger()
        assert not first.GetVisibility()
        assert second.GetVisibility()
        assert controller.legend is legend
        assert [legend.GetEntryString(i) for i in range(2)] == text
        assert legend.GetEntryColor(granular_legend_index) == pytest.approx(
            tuple(c * 0.75 for c in initial_colour)
        )
        menu.close()
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        action = event_filter.menu.findChild(QtGui.QAction, "sphinxsim-particle-visibility")
        assert not action.isChecked()
        action.trigger()
        assert first.GetVisibility()
        assert legend.GetEntryColor(granular_legend_index) == pytest.approx(
            initial_colour
        )
        event_filter.menu.close()
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        transparency = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-transparency")
        options = {action.text(): action for action in transparency.actions()}
        assert options["5% transparent"].isChecked()
        options["Opaque (0%)"].trigger()
        assert first.GetProperty().GetOpacity() == pytest.approx(1.0)
        assert second.GetProperty().GetOpacity() == pytest.approx(0.95)
        event_filter.menu.close()
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        transparency = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-transparency")
        options = {action.text(): action for action in transparency.actions()}
        assert options["Opaque (0%)"].isChecked()
        options["5% transparent"].trigger()
        assert first.GetProperty().GetOpacity() == pytest.approx(0.95)
        options["Opaque (0%)"].trigger()
        event_filter.menu.close()
        mesh = pv.Sphere()
        mesh.point_data["Pressure"] = np.linspace(-2.0, 4.0, mesh.n_points)
        mesh.field_data["ScalingReference_Pressure"] = [3.0]
        replacement = plotter.add_mesh(mesh, name="particle-preview-GranularBody", color="red")
        controller.add_actor("GranularBody", replacement, mesh, initialized=True)
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        submenu = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-colouring")
        assert submenu is not None
        actions = {action.text(): action for action in submenu.actions()}
        assert actions["Body color"].isChecked()
        actions["Pressure"].trigger()
        assert controller.colouring["GranularBody"] == "Pressure"
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((-3, 3))
        assert controller.scalar_bars["GranularBody"].GetTitle() == "Pressure"
        event_filter.menu.close()
        bar = controller.scalar_bars["GranularBody"]
        left, bottom = bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        right, top = bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        bar_x, bar_y = (left + right) / 2, (bottom + top) / 2
        assert controller.scalar_bar_at(bar_x, bar_y) == ("Pressure", False)
        bar_pos = QtCore.QPoint(round(bar_x * plotter.width() / width),
                               round((height - bar_y) * plotter.height() / height))
        old_menu = event_filter.menu
        QtTest.QTest.mousePress(plotter, QtCore.Qt.MouseButton.RightButton, pos=bar_pos)
        drag_end = bar_pos + QtCore.QPoint(30, 30)
        QtTest.QTest.mouseMove(plotter, drag_end)
        QtTest.QTest.mouseRelease(plotter, QtCore.Qt.MouseButton.RightButton, pos=drag_end)
        QtTest.QTest.qWait(20)
        assert event_filter.menu is old_menu
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=bar_pos)
        QtTest.QTest.qWait(50)
        menu = event_filter.menu
        assert menu.objectName() == "sphinxsim-particle-colour-bar-menu"
        presets = menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-colour-presets")
        palettes = {action.text(): action for action in presets.actions()}
        assert presets.title() == "Color preset"
        assert palettes["Blue to red"].isChecked()
        palettes["Viridis"].trigger()
        assert controller.palettes[("Pressure", False)] == "Viridis"
        assert replacement.GetMapper().GetLookupTable().GetColor(-3) == pytest.approx(
            (0.267, 0.005, 0.329)
        )
        rescale = menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-rescale")
        rescale_actions = {action.text(): action for action in rescale.actions()}
        assert rescale_actions["Current range"].isCheckable()
        assert rescale_actions["Prescribed range..."].isCheckable()
        rescale_actions["Current range"].trigger()
        assert controller.rescale_ranges[("Pressure", False)] == pytest.approx((-2, 4))
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((-2, 4))
        menu.close()
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=bar_pos)
        QtTest.QTest.qWait(50)
        presets = event_filter.menu.findChild(
            QtWidgets.QMenu, "sphinxsim-particle-colour-presets"
        )
        palettes = {action.text(): action for action in presets.actions()}
        assert palettes["Viridis"].isChecked()
        palettes["Grayscale"].trigger()
        assert replacement.GetMapper().GetLookupTable().GetColor(-2) == pytest.approx((0, 0, 0))
        palettes["Viridis"].trigger()
        rescale = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-rescale")
        rescale_actions = {action.text(): action for action in rescale.actions()}
        assert rescale_actions["Current range"].isChecked()

        def accept_prescribed_range():
            dialog = QtWidgets.QApplication.activeModalWidget()
            dialog.findChild(
                QtWidgets.QDoubleSpinBox, "sphinxsim-particle-range-minimum"
            ).setValue(-1.25)
            dialog.findChild(
                QtWidgets.QDoubleSpinBox, "sphinxsim-particle-range-maximum"
            ).setValue(2.5)
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()

        QtCore.QTimer.singleShot(0, accept_prescribed_range)
        rescale_actions["Prescribed range..."].trigger()
        assert controller.rescale_ranges[("Pressure", False)] == pytest.approx(
            (-1.25, 2.5)
        )
        event_filter.menu.close()
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        representation = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-representation")
        choices = {action.text(): action for action in representation.actions()}
        assert choices["Points"].isChecked()
        choices["Sphere splats"].trigger()
        assert controller.sphere_splats == {"GranularBody"}
        assert replacement.GetMapper().GetClassName() == "vtkOpenGLPointGaussianMapper"
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((-1.25, 2.5))
        assert replacement.GetMapper().GetLookupTable().GetColor(-3) == pytest.approx(
            (0.267, 0.005, 0.329)
        )
        event_filter.menu.close()
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        representation = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-representation")
        choices = {action.text(): action for action in representation.actions()}
        assert choices["Sphere splats"].isChecked()
        choices["Points"].trigger()
        assert not controller.sphere_splats
        assert replacement.GetMapper().GetClassName() != "vtkOpenGLPointGaussianMapper"
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((-1.25, 2.5))
        event_filter.menu.close()
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        representation = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-representation")
        next(action for action in representation.actions() if action.text() == "Sphere splats").trigger()
        event_filter.menu.close()
        controller.set_visible("GranularBody", False)

        replacement = plotter.add_mesh(mesh, name="particle-preview-GranularBody", color="red")
        controller.add_actor("GranularBody", replacement, mesh, initialized=True)
        assert not replacement.GetVisibility()
        assert replacement.GetMapper().GetClassName() == "vtkOpenGLPointGaussianMapper"
        assert replacement.GetMapper().GetScalarVisibility()
        assert replacement.GetProperty().GetOpacity() == pytest.approx(1.0)
        assert not controller.scalar_bars["GranularBody"].GetVisibility()
        controller.set_scene("first-run", config)
        controller.add_actor("GranularBody", replacement, mesh, initialized=True)
        assert not replacement.GetVisibility()
        assert replacement.GetMapper().GetScalarVisibility()
        controller.set_visible("GranularBody", True)
        assert replacement.GetVisibility()
        controller.set_visible("GranularBody", False)
        assert controller.scalar_bar_at(bar_x, bar_y) is None
        controller.set_scene("second-run", config)
        controller.add_actor("GranularBody", replacement)
        assert replacement.GetVisibility()
        assert replacement.GetMapper().GetClassName() != "vtkOpenGLPointGaussianMapper"
        assert not controller.colouring
        assert not controller.palettes
        assert not controller.sphere_splats
        assert replacement.GetProperty().GetOpacity() == pytest.approx(0.95)
        assert not controller.opaque_bodies
    finally:
        if event_filter.menu is not None:
            event_filter.menu.close()
        plotter.close()
        app.processEvents()


@pytest.mark.parametrize("window_size", [(800, 600), (1400, 800)])
def test_time_and_first_colour_legend_are_horizontally_aligned(window_size):
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    from sphinxsim.visualization.particle_time import ParticleTimeDisplay

    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    plotter = pv.Plotter(off_screen=True, window_size=window_size)
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", config)
    time_display = ParticleTimeDisplay(plotter)
    mesh = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
    mesh.point_data["Pressure"] = [0.0, 1.0]
    mesh.field_data["TimeValue"] = [0.125]
    try:
        for body in ("GranularBody", "WallBoundary"):
            actor = plotter.add_mesh(mesh.copy(), name=f"particle-preview-{body}", color="red")
            controller.add_actor(body, actor, actor.mapper.dataset, initialized=True)
            controller.set_colour(body, "Pressure")
            time_display.update(body, mesh)
        plotter.show(auto_close=False, interactive_update=True)
        renderer = plotter.renderers[0]
        assert controller.scalar_bars["GranularBody"] is controller.scalar_bars["WallBoundary"]
        assert len(controller._all_scalar_bars()) == 1
        for key, scalar_bar in controller._all_scalar_bars().items():
            left, bottom = scalar_bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
            right, top = scalar_bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
            assert controller.scalar_bar_at((left + right) / 2, (bottom + top) / 2) == key
        text = renderer.actors["particle-frame-time"]
        x, y = text.GetActualPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        bar = controller.scalar_bars["GranularBody"]
        left, bottom = bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        _, top = bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        bounds = [0.0] * 4
        text.GetBoundingBox(renderer, bounds)
        assert y == pytest.approx((bottom + top) / 2, abs=1)
        assert x + bounds[1] < left
        assert controller.scalar_bars["WallBoundary"] is bar
        controller.set_visible("GranularBody", False)
        bar = controller.scalar_bars["WallBoundary"]
        bottom = bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)[1]
        top = bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)[1]
        assert y == pytest.approx((bottom + top) / 2, abs=1)
    finally:
        plotter.close()


def test_particle_colour_ranges_and_missing_fields(caplog):
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    plotter = pv.Plotter(off_screen=True)
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", config)
    mesh = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], dtype=float))
    mesh.point_data["Pressure"] = [-4.0, 0.0, 9.0]
    mesh.point_data["Velocity"] = [[3.0, 4.0, 0.0], [0, 0, 0], [6, 8, 0]]
    mesh.point_data["OriginalID"] = [0, 1, 2]
    mesh.point_data["Matrix"] = np.zeros((3, 9))
    mesh.field_data["ScalingReference_Pressure"] = [2.0]
    mesh.field_data["ScalingReference_Velocity"] = [8.0]
    try:
        actor = plotter.add_mesh(mesh, color="red", name="particle-preview-GranularBody")
        controller.add_actor("GranularBody", actor, mesh, initialized=False)
        assert not controller.colourable_fields("GranularBody")
        controller.add_actor("GranularBody", actor, mesh, initialized=True)
        assert controller.colourable_fields("GranularBody") == {
            "OriginalID": False, "Pressure": False, "Velocity": True,
        }
        controller.set_colour("GranularBody", "Pressure")
        assert actor.GetMapper().GetScalarRange() == pytest.approx((-2, 2))
        assert plotter.renderer.GetViewProps().IsItemPresent(controller.scalar_bars["GranularBody"])
        lut = actor.GetMapper().GetLookupTable()
        assert lut.GetColor(-4) == pytest.approx(lut.GetColor(-2))
        assert lut.GetColor(9) == pytest.approx(lut.GetColor(2))
        controller.set_colour("GranularBody", "Velocity")
        assert actor.GetMapper().GetScalarRange() == pytest.approx((0, 8))
        assert mesh.point_data["_sphinxsim_colour_Velocity"] == pytest.approx([5, 0, 10])
        assert "Velocity magnitude" in controller.scalar_bars["GranularBody"].GetTitle()
        controller.set_colour("GranularBody", "OriginalID")
        assert actor.GetMapper().GetScalarRange() == pytest.approx((0, 1))

        later = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
        later.point_data["Pressure"] = [0.0, 1.0]
        later.point_data["Damage"] = [0.0, 0.0]
        replacement = plotter.add_mesh(later, color="red", name="particle-preview-GranularBody")
        controller.add_actor("GranularBody", replacement, later, initialized=True)
        assert not replacement.GetMapper().GetScalarVisibility()
        assert "unavailable" in caplog.text
        assert controller.colouring["GranularBody"] == "OriginalID"
        assert "GranularBody" not in controller.scalar_bars
        later.point_data["OriginalID"] = [5, 6]
        replacement = plotter.add_mesh(later, color="red", name="particle-preview-GranularBody")
        controller.add_actor("GranularBody", replacement, later, initialized=True)
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((0, 1))

        # Unreferenced dimensionless fields (e.g. Damage=0 at initialization) default to [0, 1]
        # and keep the exact same [0, 1] range and zero-value color when Damage evolves to [0, 1].
        controller.set_colour("GranularBody", "Damage")
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((0, 1))
        initial_zero_color = replacement.GetMapper().GetLookupTable().GetColor(0.0)
        later.point_data["Damage"] = [0.0, 1.0]
        controller.add_actor("GranularBody", replacement, later, initialized=True)
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((0, 1))
        assert replacement.GetMapper().GetLookupTable().GetColor(0.0) == pytest.approx(initial_zero_color)

        controller.set_colour("GranularBody", "Pressure")
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((0, 1))
        later.field_data["ScalingReference_Pressure"] = [0.0]
        controller.set_colour("GranularBody", "Pressure")
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((0, 1))
        assert "Invalid scaling reference" in caplog.text
        later.point_data["Pressure"] = [4.0, 4.0]
        controller.set_colour("GranularBody", "Pressure")
        assert replacement.GetMapper().GetScalarRange() == pytest.approx((0, 1))
        controller.rescale_to_current_range("GranularBody")
        low, high = replacement.GetMapper().GetScalarRange()
        assert low < 4 < high
        later.point_data["Pressure"] = [np.nan, np.nan]
        controller.set_colour("GranularBody", "Pressure")
        assert not replacement.GetMapper().GetScalarVisibility()
        assert "no finite values" in caplog.text
        controller.set_colour("GranularBody", None)
        assert not replacement.GetMapper().GetScalarVisibility()
        assert not controller.scalar_bars
        controller.set_scene("another-run", config)
        assert not controller.colouring
    finally:
        plotter.close()


def test_particle_colouring_survives_live_and_replay_frame_updates(tmp_path):
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    from sphinxsim.results import ResultCatalog
    from sphinxsim.visualization.live_particles import refresh_particle_actors
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    plotter = pv.Plotter(off_screen=True)
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", config)
    mesh = pv.PolyData(np.array([[0, 0, 0], [1, 0, 0]], dtype=float))
    mesh.point_data["Pressure"] = [0.1, 0.2]
    mesh.field_data["ScalingReference_Pressure"] = [2.0]
    mesh.field_data["TimeValue"] = [0.0]
    generation = tmp_path / "GranularBody_ite_0000.vtp"
    initial = tmp_path / "GranularBody_0000.vtp"
    later = tmp_path / "GranularBody_0001.vtp"
    mesh.save(generation, binary=False)
    colours = {"GranularBody": "red"}
    versions = {}
    catalog = ResultCatalog()
    try:
        refresh_particle_actors(plotter, tmp_path, colours, versions, catalog, controller)
        assert not controller.colourable_fields("GranularBody")
        mesh.save(initial, binary=False)
        refresh_particle_actors(plotter, tmp_path, colours, versions, catalog, controller)
        assert "Pressure" in controller.colourable_fields("GranularBody")
        controller.set_colour("GranularBody", "Pressure")
        mesh.point_data["Pressure"] = [5.0, 6.0]
        mesh.field_data["TimeValue"] = [0.1]
        mesh.save(later, binary=False)
        refresh_particle_actors(plotter, tmp_path, colours, versions, catalog, controller)
        actor = controller.actors["GranularBody"]
        assert actor.GetMapper().GetScalarRange() == pytest.approx((-2, 2))
        assert controller.meshes["GranularBody"].point_data["Pressure"] == pytest.approx([5, 6])

        runtime = _ShellPreviewRuntime()
        runtime.plotter = plotter
        runtime._particle_visibility = controller
        runtime._live_output_dir = tmp_path
        runtime._live_particle_colours = colours
        runtime._live_replay_mode = True
        runtime._live_playback_queue = [(0, {"GranularBody": initial}), (1, {"GranularBody": later})]
        runtime._refresh_live_particles()
        assert controller.actors["GranularBody"].GetMapper().GetScalarRange() == pytest.approx((-2, 2))
        assert controller.meshes["GranularBody"].point_data["Pressure"] == pytest.approx([0.1, 0.2])
        assert plotter.renderer.actors["particle-frame-time"].GetInput() == "Time: 0 s"
        runtime._refresh_live_particles()
        assert controller.actors["GranularBody"].GetMapper().GetScalarRange() == pytest.approx((-2, 2))
        assert controller.meshes["GranularBody"].point_data["Pressure"] == pytest.approx([5, 6])
        assert plotter.renderer.actors["particle-frame-time"].GetInput() == "Time: 0.1 s"
    finally:
        plotter.close()


def test_native_initialized_particle_colouring_persists_into_replay(tmp_path, monkeypatch):
    pv = pytest.importorskip("pyvista")
    from sphinxsim.bindings.loader import load_sphinxsys_core_nd
    from sphinxsim.results import ResultCatalog
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    try:
        core = load_sphinxsys_core_nd(2)
    except ImportError as exc:
        pytest.skip(f"Native 2D binding unavailable: {exc}")
    source = CASE.parent.parent / "dambreak" / "config.json"
    data = json.loads(source.read_text())
    data["geometries"]["global_resolution"]["particle_spacing"] = 0.1
    data["particle_generation"]["relaxation_parameters"]["total_iterations"] = 1
    data["solver_parameters"].update(end_time=0.05, output_interval=0.01)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data))
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "run"
    output.mkdir()
    simulation = core.SPHSimulation(str(path))
    simulation.resetOutputRoot(str(output), True)
    simulation.buildGeometries()
    simulation.generateParticles()
    config = SimulationConfig.model_validate(data)
    plotter = pv.Plotter(off_screen=True)
    controller = ParticleVisibility(plotter)
    controller.set_scene("run", config)
    runtime = _ShellPreviewRuntime()
    runtime.plotter = plotter
    runtime._particle_visibility = controller
    runtime._pending_simulation = simulation
    runtime._live_output_dir = output / "output"
    runtime._live_particle_body_names = {"WaterBody", "WallBoundary"}
    runtime._live_particle_colours = {"WaterBody": "blue", "WallBoundary": "grey"}
    try:
        assert runtime.initialize_simulation() == 0
        assert plotter.renderer.actors["particle-frame-time"].GetInput() == "Time: 0 s"
        assert "Pressure" in controller.colourable_fields("WaterBody")
        reference = controller.meshes["WaterBody"].field_data["ScalingReference_Pressure"][0]
        controller.set_colour("WaterBody", "Pressure")
        assert controller.actors["WaterBody"].GetMapper().GetScalarRange() == pytest.approx(
            (-reference, reference)
        )
        assert runtime.continue_to_run() == 0
        runtime._live_run_thread.join(timeout=60)
        assert runtime._animation_run_completed
        final = ResultCatalog().latest(runtime._live_output_dir, ["WaterBody"])["WaterBody"]
        assert final.time > 0
        runtime._live_replay_mode = True
        runtime._live_playback_queue = [(final.time, {"WaterBody": final.path})]
        runtime._refresh_live_particles()
        assert plotter.renderer.actors["particle-frame-time"].GetInput() == (
            f"Time: {final.time:.6g} s"
        )
        assert controller.colouring["WaterBody"] == "Pressure"
        assert controller.actors["WaterBody"].GetMapper().GetScalarRange() == pytest.approx(
            (-reference, reference)
        )
    finally:
        plotter.close()


def test_scalar_bar_font_size_linked_width_and_mouse_drag_orientation():
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtTest, QtWidgets
    from pyvistaqt import BackgroundPlotter

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    plotter = BackgroundPlotter(show=True, window_size=(900, 650), auto_update=False)
    controller = ParticleVisibility(plotter)
    event_filter = install_particle_menu(plotter, controller)
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    controller.set_scene("drag-scene", config)
    try:
        mesh = pv.PolyData(np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=float))
        mesh.point_data["Damage"] = [0.0, 1.0]
        actor = plotter.add_mesh(mesh, name="particle-preview-GranularBody", color="orange")
        controller.add_actor("GranularBody", actor, mesh, initialized=True)
        controller.set_colour("GranularBody", "Damage")
        plotter.render()
        app.processEvents()

        bar = controller.scalar_bars["GranularBody"]
        renderer = plotter.renderers[0]
        default_w, default_h = bar.GetWidth(), bar.GetHeight()
        assert bar.GetOrientation() == 0
        assert bar.GetBarRatio() == pytest.approx(0.375)
        assert bar.GetUnconstrainedFontSize()
        assert bar.GetTitleTextProperty().GetFontSize() == 12

        def widget_point_for_bar_center() -> QtCore.QPoint:
            left, bottom = bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
            right, top = bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
            rw_w, rw_h = plotter.render_window.GetSize()
            cx = 0.5 * (left + right)
            cy = 0.5 * (bottom + top)
            return QtCore.QPoint(
                round(cx * plotter.width() / rw_w),
                round((rw_h - cy) * plotter.height() / rw_h),
            )

        def widget_point_for_norm(nx: float, ny: float) -> QtCore.QPoint:
            return QtCore.QPoint(
                round(nx * plotter.width()),
                round((1.0 - ny) * plotter.height()),
            )

        # 1. Right-click menu Font size preset ("Large (16)") scales bar width & height proportionally
        QtTest.QTest.mouseClick(
            plotter, QtCore.Qt.MouseButton.RightButton, pos=widget_point_for_bar_center()
        )
        QtTest.QTest.qWait(40)
        font_menu = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-font-size")
        assert font_menu is not None
        font_actions = {a.text(): a for a in font_menu.actions()}
        assert font_actions["Medium (12)"].isChecked()
        font_actions["Large (16)"].trigger()
        assert bar.GetTitleTextProperty().GetFontSize() == 16
        assert bar.GetWidth() == pytest.approx(default_w * (16 / 12))
        assert bar.GetHeight() == pytest.approx(default_h * (16 / 12))
        event_filter.menu.close()

        # Custom font size dialog
        QtTest.QTest.mouseClick(
            plotter, QtCore.Qt.MouseButton.RightButton, pos=widget_point_for_bar_center()
        )
        QtTest.QTest.qWait(40)
        font_menu = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-font-size")
        custom_action = next(
            a for a in font_menu.actions() if a.objectName() == "sphinxsim-particle-font-size-custom"
        )

        def accept_custom_font():
            dlg = QtWidgets.QApplication.activeModalWidget()
            spin = dlg.findChild(QtWidgets.QSpinBox, "sphinxsim-particle-font-size-spinbox")
            spin.setValue(18)
            dlg.findChild(QtWidgets.QDialogButtonBox).button(
                QtWidgets.QDialogButtonBox.StandardButton.Ok
            ).click()

        QtCore.QTimer.singleShot(0, accept_custom_font)
        custom_action.trigger()
        assert bar.GetTitleTextProperty().GetFontSize() == 18
        assert bar.GetWidth() == pytest.approx(default_w * (18 / 12))
        event_filter.menu.close()

        # Reset back to Medium (12) for clean drag geometry assertions
        controller.set_scalar_bar_font_size("GranularBody", 12)

        # 2. Dragging with LeftButton does NOT rotate camera or change cursor to hand,
        #    and keeps Horizontal at top/bottom/center
        cam_before = tuple(tuple(p) for p in plotter.camera_position)
        start = widget_point_for_bar_center()
        top_center = widget_point_for_norm(0.50, 0.92)
        QtTest.QTest.mouseMove(plotter, start)
        assert plotter.cursor().shape() not in (
            QtCore.Qt.CursorShape.OpenHandCursor,
            QtCore.Qt.CursorShape.ClosedHandCursor,
        )
        QtTest.QTest.mousePress(plotter, QtCore.Qt.MouseButton.LeftButton, pos=start)
        assert plotter.cursor().shape() not in (
            QtCore.Qt.CursorShape.OpenHandCursor,
            QtCore.Qt.CursorShape.ClosedHandCursor,
        )
        QtTest.QTest.mouseMove(plotter, top_center)
        QtTest.QTest.mouseRelease(plotter, QtCore.Qt.MouseButton.LeftButton, pos=top_center)
        app.processEvents()

        cam_after = tuple(tuple(p) for p in plotter.camera_position)
        assert np.allclose(cam_after, cam_before)
        assert bar.GetOrientation() == 0
        assert bar.GetPosition()[1] > 0.75

        # 3. Dragging near the LEFT boundary flips to Vertical, docks to left margin (0.03),
        #    and matches horizontal colored-strip thickness & length
        h_left, h_bottom = bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        h_right, h_top = bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        horiz_strip_len = h_right - h_left
        horiz_strip_thick = (h_top - h_bottom) * bar.GetBarRatio()

        left_edge = widget_point_for_norm(0.08, 0.50)
        QtTest.QTest.mousePress(
            plotter, QtCore.Qt.MouseButton.LeftButton, pos=widget_point_for_bar_center()
        )
        QtTest.QTest.mouseMove(plotter, left_edge)
        QtTest.QTest.mouseRelease(plotter, QtCore.Qt.MouseButton.LeftButton, pos=left_edge)
        app.processEvents()
        assert bar.GetOrientation() == 1
        assert bar.GetBarRatio() == pytest.approx(0.305)
        assert bar.GetPosition()[0] == pytest.approx(0.03)
        assert bar.GetHeight() > bar.GetWidth()
        v_left, v_bottom = bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        v_right, v_top = bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        vert_box_len = v_top - v_bottom
        vert_strip_thick = (v_right - v_left) * bar.GetBarRatio()
        assert vert_strip_thick == pytest.approx(horiz_strip_thick, rel=0.06)
        assert vert_box_len == pytest.approx(horiz_strip_len, rel=0.08)

        vert_base_w, vert_base_h = bar.GetWidth(), bar.GetHeight()
        controller.set_scalar_bar_font_size("GranularBody", 16)
        assert bar.GetPosition()[0] == pytest.approx(0.03)
        assert bar.GetWidth() == pytest.approx(vert_base_w * (16 / 12))
        assert bar.GetHeight() == pytest.approx(vert_base_h * (16 / 12))
        controller.set_scalar_bar_font_size("GranularBody", 12)

        # 4. Dragging back to the interior restores Horizontal orientation
        mid_center = widget_point_for_norm(0.50, 0.50)
        QtTest.QTest.mousePress(
            plotter, QtCore.Qt.MouseButton.LeftButton, pos=widget_point_for_bar_center()
        )
        QtTest.QTest.mouseMove(plotter, mid_center)
        QtTest.QTest.mouseRelease(plotter, QtCore.Qt.MouseButton.LeftButton, pos=mid_center)
        app.processEvents()
        assert bar.GetOrientation() == 0
        assert bar.GetWidth() > bar.GetHeight()

        # 5. Dragging near the RIGHT boundary flips to Vertical, docks right edge to 0.97,
        #    and stays right-aligned across font size and frame updates
        right_edge = widget_point_for_norm(0.92, 0.55)
        QtTest.QTest.mousePress(
            plotter, QtCore.Qt.MouseButton.LeftButton, pos=widget_point_for_bar_center()
        )
        QtTest.QTest.mouseMove(plotter, right_edge)
        QtTest.QTest.mouseRelease(plotter, QtCore.Qt.MouseButton.LeftButton, pos=right_edge)
        app.processEvents()
        assert bar.GetOrientation() == 1
        assert bar.GetPosition()[0] + bar.GetWidth() == pytest.approx(0.97)
        controller.set_scalar_bar_font_size("GranularBody", 16)
        assert bar.GetPosition()[0] + bar.GetWidth() == pytest.approx(0.97)
        controller.set_scalar_bar_font_size("GranularBody", 12)
        saved_pos = bar.GetPosition()

        next_mesh = pv.PolyData(np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=float))
        next_mesh.point_data["Damage"] = [0.2, 0.9]
        controller.add_actor("GranularBody", actor, next_mesh, initialized=True)
        assert bar.GetOrientation() == 1
        assert bar.GetPosition() == pytest.approx(saved_pos)

        controller.set_scene("fresh-scene", config)
        assert not controller.scalar_bar_positions
        assert not controller.scalar_bar_orientations
        assert not controller.scalar_bar_font_sizes
    finally:
        if event_filter.menu is not None:
            event_filter.menu.close()
        plotter.close()
        app.processEvents()


def test_long_variable_name_is_never_clipped_on_unmaximized_window():
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("PySide6")
    from PySide6 import QtTest, QtWidgets
    from pyvistaqt import BackgroundPlotter

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    mesh = pv.PolyData(np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=float))
    mesh.point_data["HourglassStressDivergence"] = [0.0, 1.0]

    # 1. Interactive BackgroundPlotter resize + VTK actor bounding-box verification
    plotter = BackgroundPlotter(show=True, window_size=(1100, 700), auto_update=False)
    plotter.set_background("black")
    controller = ParticleVisibility(plotter)
    install_particle_menu(plotter, controller)
    controller.set_scene("clip-check", config)
    try:
        actor = plotter.add_mesh(
            mesh.copy(), name="particle-preview-GranularBody", color="black", opacity=0.0
        )
        controller.add_actor("GranularBody", actor, actor.mapper.dataset, initialized=True)
        controller.set_colour("GranularBody", "HourglassStressDivergence")

        # Shrink window to unmaximized size and wait for X11/Windows ConfigureNotify + relayout timer
        plotter.app_window.resize(680, 460)
        QtTest.QTest.qWait(80)
        plotter.render()
        app.processEvents()

        renderer = plotter.renderers[0]
        title_actor = controller.scalar_bar_titles[("HourglassStressDivergence", False)]
        rw_w, rw_h = plotter.render_window.GetSize()

        def title_screen_box() -> tuple[float, float, float, float]:
            tx, ty = title_actor.GetPosition()
            bbox = [0.0, 0.0, 0.0, 0.0]
            title_actor.GetBoundingBox(renderer, bbox)
            return tx + bbox[0], tx + bbox[1], ty + bbox[2], ty + bbox[3]

        x_min, x_max, y_min, y_max = title_screen_box()
        assert x_min >= 5.0
        assert x_max <= rw_w - 5.0
        assert y_min >= 3.0
        assert y_max <= rw_h - 3.0

        # Left vertical boundary: title left-aligns with bar left edge and stays unclipped
        assert controller.move_scalar_bar("GranularBody", 0.05, 0.50) == "vertical"
        app.processEvents()
        bar = controller.scalar_bars["GranularBody"]
        bar_left_px, _ = bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        x_min, x_max, y_min, y_max = title_screen_box()
        assert x_min == pytest.approx(bar_left_px, abs=2.0)
        assert x_max <= rw_w - 5.0

        # Right vertical boundary: title right-aligns with bar right edge and stays unclipped
        assert controller.move_scalar_bar("GranularBody", 0.50, 0.50) == "horizontal"
        assert controller.move_scalar_bar("GranularBody", 0.95, 0.92) == "vertical"
        app.processEvents()
        bar_right_px, _ = bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        x_min, x_max, y_min, y_max = title_screen_box()
        assert x_max == pytest.approx(bar_right_px, abs=2.0)
        assert x_min >= 5.0
        assert y_max <= rw_h - 3.0
    finally:
        plotter.close()
        app.processEvents()

    # 2. Off-screen VTK screenshot pixel check on unmaximized (680, 460) window
    off_plotter = pv.Plotter(off_screen=True, window_size=(680, 460))
    off_plotter.set_background("black")
    off_ctrl = ParticleVisibility(off_plotter)
    off_ctrl.set_scene("clip-pixels", config)
    try:
        off_actor = off_plotter.add_mesh(
            mesh.copy(), name="particle-preview-GranularBody", color="black", opacity=0.0
        )
        off_ctrl.add_actor("GranularBody", off_actor, off_actor.mapper.dataset, initialized=True)
        if off_ctrl.legend is not None:
            off_ctrl.legend.SetVisibility(False)
        off_ctrl.set_colour("GranularBody", "HourglassStressDivergence")
        off_plotter.show(auto_close=False, interactive_update=True)

        for target_x in (0.05, 0.95):
            off_ctrl.move_scalar_bar("GranularBody", 0.50, 0.50)
            assert off_ctrl.move_scalar_bar("GranularBody", target_x, 0.90) == "vertical"
            img = off_plotter.screenshot(return_img=True)
            ys, xs = np.where(np.any(img > 15, axis=2))
            assert xs.min() >= 5
            assert xs.max() <= 680 - 6
            assert ys.min() >= 3
    finally:
        off_plotter.close()


def test_replay_mode_selector_switches_paused_sequences(tmp_path):
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("PySide6")
    from PySide6 import QtWidgets
    from pyvistaqt import BackgroundPlotter
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    plotter = BackgroundPlotter(show=True, window_size=(960, 620), auto_update=False)
    runtime = _ShellPreviewRuntime()
    runtime.plotter = plotter
    runtime._using_background_plotter = True
    runtime._animation_output_dir = tmp_path
    runtime._animation_particle_body_names = {"GranularBody"}
    pending = MagicMock()
    runtime._pending_simulation = pending
    mesh = pv.PolyData(np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]))
    for filename in ("GranularBody_ite_1.vtp", "GranularBody_0.vtp"):
        mesh.save(str(tmp_path / filename))

    try:
        assert runtime.replay_animation(relaxation=True, _automatic=True) == 0
        app.processEvents()
        toolbar = runtime._replay_toolbar
        assert toolbar is not None and toolbar.isVisible()
        mode = toolbar.findChild(QtWidgets.QComboBox, "sphinxsim-replay-mode")
        assert mode.currentText() == "Particle relaxation"
        assert not mode.model().item(0).isEnabled()
        assert mode.model().item(1).isEnabled()
        assert runtime._live_replay_mode
        assert runtime._pending_simulation is pending

        runtime._animation_run_completed = True
        simulation_snapshot = tmp_path / "GranularBody_0.vtp"
        simulation_snapshot.unlink()
        assert runtime.replay_animation(relaxation=True, _autoplay=False) == 0
        assert not mode.model().item(0).isEnabled()
        mesh.save(str(simulation_snapshot))
        assert runtime.replay_animation() == 0
        assert mode.currentText() == "Simulation"
        assert mode.model().item(0).isEnabled()
        assert mode.model().item(1).isEnabled()

        mode.setCurrentIndex(1)
        assert runtime._replay_relaxation
        assert runtime._replay_index == 0
        assert not runtime._live_replay_mode
        assert runtime._active_particle_vtp_map()["GranularBody"].name == "GranularBody_ite_1.vtp"
        assert runtime._pending_simulation is pending

        mode.setCurrentIndex(0)
        assert not runtime._replay_relaxation
        assert runtime._replay_index == 0
        assert not runtime._live_replay_mode
        assert runtime._active_particle_vtp_map()["GranularBody"].name == "GranularBody_0.vtp"

        runtime._live_run_thread = MagicMock()
        runtime._live_run_thread.is_alive.return_value = True
        mode.setCurrentIndex(1)
        assert mode.currentText() == "Simulation"
        assert not mode.isEnabled()
        assert not runtime._replay_relaxation
        runtime._live_run_thread = None
        runtime._sync_replay_toolbar_ui()

        (tmp_path / "GranularBody_ite_1.vtp").unlink()
        mode.setCurrentIndex(1)
        assert mode.currentText() == "Simulation"
        assert not runtime._live_replay_mode
        assert not mode.model().item(1).isEnabled()
        assert "Replay unavailable" in plotter.app_window.statusBar().currentMessage()
    finally:
        runtime._stop_live_refresh()
        plotter.close()
        app.processEvents()


def test_paraview_style_replay_control_bar_buttons_slider_and_step_picker(tmp_path):
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("PySide6")
    from PySide6 import QtWidgets
    from pyvistaqt import BackgroundPlotter
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    plotter = BackgroundPlotter(show=True, window_size=(960, 620), auto_update=False)
    runtime = _ShellPreviewRuntime()
    runtime.plotter = plotter
    runtime._using_background_plotter = True
    runtime._particle_visibility = ParticleVisibility(plotter)
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    runtime._particle_visibility.set_scene("replay-bar-scene", config)

    for idx, val in enumerate((0.1, 0.4, 0.7, 1.0)):
        mesh = pv.PolyData(np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=float))
        mesh.point_data["Damage"] = [0.0, val]
        mesh.field_data["TimeValue"] = [idx * 0.05]
        mesh.save(str(tmp_path / f"GranularBody_{idx:04d}.vtp"))

    runtime._animation_output_dir = tmp_path
    runtime._animation_particle_body_names = {"GranularBody"}
    runtime._animation_run_completed = True

    try:
        assert runtime.replay_animation() == 0
        app.processEvents()
        toolbar = plotter.app_window.findChild(QtWidgets.QToolBar, "sphinxsim-replay-toolbar")
        assert toolbar is not None
        assert toolbar.isVisible()

        first_btn = toolbar.findChild(QtWidgets.QToolButton, "sphinxsim-replay-first")
        prev_btn = toolbar.findChild(QtWidgets.QToolButton, "sphinxsim-replay-prev")
        play_btn = toolbar.findChild(QtWidgets.QToolButton, "sphinxsim-replay-play-pause")
        next_btn = toolbar.findChild(QtWidgets.QToolButton, "sphinxsim-replay-next")
        last_btn = toolbar.findChild(QtWidgets.QToolButton, "sphinxsim-replay-last")
        slider = toolbar.findChild(QtWidgets.QSlider, "sphinxsim-replay-slider")
        spinbox = toolbar.findChild(QtWidgets.QSpinBox, "sphinxsim-replay-step-spinbox")
        close_btn = toolbar.findChild(QtWidgets.QToolButton, "sphinxsim-replay-close")

        # Pause playback via Play/Pause button
        assert play_btn.isChecked()
        play_btn.click()
        app.processEvents()
        assert not runtime._live_replay_mode
        assert not play_btn.isChecked()

        # First / Forward / Last / Back buttons
        first_btn.click()
        app.processEvents()
        runtime._particle_visibility.set_colour("GranularBody", "Damage")
        assert runtime._replay_index == 0
        assert not first_btn.isEnabled()
        assert next_btn.isEnabled()

        next_btn.click()
        app.processEvents()
        assert runtime._replay_index == 1
        assert np.max(runtime._particle_visibility.meshes["GranularBody"].point_data["Damage"]) == pytest.approx(0.4)

        last_btn.click()
        app.processEvents()
        assert runtime._replay_index == 3
        assert not last_btn.isEnabled()
        assert np.max(runtime._particle_visibility.meshes["GranularBody"].point_data["Damage"]) == pytest.approx(1.0)

        prev_btn.click()
        app.processEvents()
        assert runtime._replay_index == 2
        assert np.max(runtime._particle_visibility.meshes["GranularBody"].point_data["Damage"]) == pytest.approx(0.7)

        # Pick step via slider and spinbox
        slider.setValue(0)
        app.processEvents()
        assert runtime._replay_index == 0
        assert spinbox.value() == 0

        spinbox.setValue(3)
        app.processEvents()
        assert runtime._replay_index == 3
        assert slider.value() == 3

        # Close button hides toolbar cleanly
        close_btn.click()
        app.processEvents()
        assert not toolbar.isVisible()
    finally:
        runtime._stop_live_refresh()
        plotter.close()
        app.processEvents()


def test_particle_vector_arrows_menu_scaling_clipping_and_color_bar():
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    pytest.importorskip("pyvistaqt")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtTest, QtWidgets
    from pyvistaqt import BackgroundPlotter

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    plotter = BackgroundPlotter(show=True, window_size=(800, 600), auto_update=False)
    controller = ParticleVisibility(plotter)
    event_filter = install_particle_menu(plotter, controller)
    config = SimulationConfig.model_validate_json(CASE.read_text(encoding="utf-8"))
    spacing = float(config.geometries.global_resolution.particle_spacing or 0.002)
    controller.set_scene("vector-scene", config)
    try:
        mesh = pv.PolyData(
            np.array(
                [
                    [0.0, 0.0, 0.0],
                    [spacing * 4.0, 0.0, 0.0],
                    [spacing * 8.0, 0.0, 0.0],
                ],
                dtype=float,
            )
        )
        mesh.point_data["Pressure"] = [-1.0, 0.0, 1.0]
        mesh.point_data["Velocity"] = np.array(
            [[1.0, 0.0, 0.0], [2.0, 0.0, 0.0], [8.0, 0.0, 0.0]], dtype=float
        )
        mesh.field_data["ScalingReference_Velocity"] = [4.0]
        actor = plotter.add_mesh(mesh, name="particle-preview-GranularBody", color="white")
        controller.add_actor("GranularBody", actor, mesh, initialized=True)
        plotter.render()
        app.processEvents()

        renderer = plotter.renderers[0]
        left, bottom = controller.legend.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        right, top = controller.legend.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        width, height = plotter.render_window.GetSize()
        x = (left + right) / 2
        y = (bottom + top) / 2
        pos = QtCore.QPoint(
            round(x * plotter.width() / width),
            round((height - y) * plotter.height() / height),
        )
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        menu = event_filter.menu
        vectors_menu = menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-vectors")
        assert vectors_menu is not None
        actions = {action.text(): action for action in vectors_menu.actions() if action.text()}
        assert actions["Off"].isChecked()
        assert "Pressure" not in actions
        actions["Velocity"].trigger()
        assert controller.vector_fields["GranularBody"] == "Velocity"
        vec_actor = controller.vector_actors["GranularBody"]
        assert vec_actor.GetVisibility()
        assert "GranularBody" in controller.vector_scalar_bars
        # Arrow X extent starts at particle x=0 and is bounded by 3 * spacing from last point
        xmin, xmax, _, _, _, _ = vec_actor.GetMapper().GetInput().GetBounds()
        assert xmin == pytest.approx(0.0, abs=1e-6)
        assert xmax == pytest.approx(spacing * 8.0 + 3.0 * spacing, abs=1e-6)
        menu.close()

        # Right-click the vector scalar bar and switch palette to Viridis
        vec_bar = controller.vector_scalar_bars["GranularBody"]
        b_left, b_bottom = vec_bar.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        b_right, b_top = vec_bar.GetPosition2Coordinate().GetComputedDoubleDisplayValue(renderer)
        bar_pos = QtCore.QPoint(
            round(((b_left + b_right) / 2) * plotter.width() / width),
            round((height - (b_bottom + b_top) / 2) * plotter.height() / height),
        )
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=bar_pos)
        QtTest.QTest.qWait(50)
        bar_menu = event_filter.menu
        assert bar_menu.objectName() == "sphinxsim-particle-colour-bar-menu"
        presets = bar_menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-colour-presets")
        palette_actions = {a.text(): a for a in presets.actions()}
        palette_actions["Viridis"].trigger()
        assert controller.palettes[("Velocity", True)] == "Viridis"
        bar_menu.close()

        # Configure arrow settings via dialog (2x spacing, solid Yellow)
        QtTest.QTest.mouseClick(plotter, QtCore.Qt.MouseButton.RightButton, pos=pos)
        QtTest.QTest.qWait(50)
        vectors_menu = event_filter.menu.findChild(QtWidgets.QMenu, "sphinxsim-particle-vectors")
        settings_action = next(
            a for a in vectors_menu.actions()
            if a.objectName() == "sphinxsim-particle-vector-settings"
        )

        def accept_vector_settings():
            dialog = app.activeModalWidget()
            assert dialog is not None
            dialog.findChild(QtWidgets.QDoubleSpinBox, "sphinxsim-vector-scale-factor").setValue(2.0)
            mode_combo = dialog.findChild(QtWidgets.QComboBox, "sphinxsim-vector-colour-mode")
            mode_combo.setCurrentIndex(1)
            solid_combo = dialog.findChild(QtWidgets.QComboBox, "sphinxsim-vector-solid-colour")
            solid_combo.setCurrentIndex(1)  # Yellow
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()

        QtCore.QTimer.singleShot(0, accept_vector_settings)
        settings_action.trigger()
        assert controller.vector_max_scale_factors["GranularBody"] == pytest.approx(2.0)
        assert controller.vector_colour_modes["GranularBody"] == "solid"
        assert "GranularBody" not in controller.vector_scalar_bars
        assert not vec_actor.GetMapper().GetScalarVisibility()
        _, xmax_after, _, _, _, _ = vec_actor.GetMapper().GetInput().GetBounds()
        assert xmax_after == pytest.approx(spacing * 8.0 + 2.0 * spacing, abs=1e-6)

        # Clipping keeps only particles <= clip origin, updating arrows too; hiding particles leaves arrows visible
        controller.set_clip_plane("GranularBody", (spacing * 5.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        controller.set_clipping("GranularBody", True)
        _, xmax_clipped, _, _, _, _ = vec_actor.GetMapper().GetInput().GetBounds()
        assert xmax_clipped < spacing * 6.0
        controller.set_visible("GranularBody", False)
        assert not actor.GetVisibility()
        assert vec_actor.GetVisibility()
    finally:
        if event_filter.menu is not None:
            event_filter.menu.close()
        plotter.close()
        app.processEvents()
