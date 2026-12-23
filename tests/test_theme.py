"""Tests for the unified SPHinXsim light/dark theme system."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

from sphinxsim.ui import theme as theme_mod


@pytest.fixture(autouse=True)
def _restore_active_theme():
    previous = theme_mod.get_theme_name()
    try:
        yield
    finally:
        theme_mod.set_theme(previous)


def test_theme_tokens_and_normalization():
    assert theme_mod.normalize_theme("DARK") == "dark"
    assert theme_mod.normalize_theme(" Light ") == "light"
    with pytest.raises(ValueError, match="Unknown theme"):
        theme_mod.normalize_theme("solarized")

    dark = theme_mod.get_theme("dark")
    light = theme_mod.get_theme("light")
    assert dark.is_dark is True
    assert light.is_dark is False
    assert dark.bg != light.bg
    assert dark.surface != light.surface
    assert dark.viewport_main_bg != light.viewport_main_bg
    assert dark.plot_bg != light.plot_bg
    assert dark.surface == "#202329"
    assert dark.bg == "#181a1f"


def test_set_theme_updates_active_theme_and_env_default(monkeypatch):
    theme_mod.set_theme("light")
    assert theme_mod.get_theme_name() == "light"
    assert theme_mod.get_theme().name == "light"
    theme_mod.set_theme("dark")
    assert theme_mod.get_theme_name() == "dark"

    monkeypatch.setenv(theme_mod.THEME_ENV_VAR, "light")
    assert theme_mod._initial_theme() == "light"
    monkeypatch.setenv(theme_mod.THEME_ENV_VAR, "invalid")
    assert theme_mod._initial_theme() == theme_mod.DEFAULT_THEME


def test_stylesheet_builders_reflect_theme():
    dark_menu = theme_mod.menu_stylesheet("dark")
    light_menu = theme_mod.menu_stylesheet("light")
    for sheet in (dark_menu, light_menu):
        assert "QMenu::item:enabled" in sheet
        assert "QMenu::item:disabled" in sheet
    assert theme_mod.DARK_THEME.surface_raised in dark_menu
    assert theme_mod.LIGHT_THEME.surface_raised in light_menu

    assert "#202329" in theme_mod.clip_plane_dialog_stylesheet("dark")
    assert theme_mod.LIGHT_THEME.surface in theme_mod.clip_plane_dialog_stylesheet("light")
    assert theme_mod.DARK_THEME.error_bg in theme_mod.invalid_field_stylesheet("dark")
    assert theme_mod.LIGHT_THEME.error_bg in theme_mod.invalid_field_stylesheet("light")
    assert theme_mod.LIGHT_THEME.accent in theme_mod.workbench_sidebar_stylesheet("light")
    assert theme_mod.LIGHT_THEME.surface in theme_mod.replay_toolbar_stylesheet("light")
    assert theme_mod.LIGHT_THEME.bg in theme_mod.preview_tabs_stylesheet("light")
    assert theme_mod.LIGHT_THEME.surface in theme_mod.time_series_toolbar_stylesheet("light")


def test_chainlit_config_uses_explicit_theme():
    from sphinxsim.ui.chatbot.application import build_chainlit_config

    assert 'default_theme = "light"' in build_chainlit_config(theme="light")
    dark_cfg = build_chainlit_config(theme="dark", language="en-US")
    assert 'default_theme = "dark"' in dark_cfg
    assert 'language = "en-US"' in dark_cfg


def test_draw_dat_series_switches_between_dark_and_light():
    from matplotlib.colors import to_hex
    from matplotlib.figure import Figure

    from sphinxsim.results import TimeSeriesFile, draw_dat_series

    series = [TimeSeriesFile("Observer.dat", [0.0, 1.0], [("Pressure", [1.0, 2.0])])]
    fig_dark = Figure()
    draw_dat_series(fig_dark, series, theme="dark")
    assert to_hex(fig_dark.get_facecolor()) == theme_mod.DARK_THEME.plot_bg
    assert to_hex(fig_dark.axes[0].get_facecolor()) == theme_mod.DARK_THEME.plot_axes_bg

    fig_light = Figure()
    draw_dat_series(fig_light, series, theme="light")
    assert to_hex(fig_light.get_facecolor()) == theme_mod.LIGHT_THEME.plot_bg
    assert to_hex(fig_light.axes[0].get_facecolor()) == theme_mod.LIGHT_THEME.plot_axes_bg
    assert to_hex(fig_light.axes[0].get_legend().get_texts()[0].get_color()) == theme_mod.LIGHT_THEME.plot_fg
    assert fig_light.axes[0].lines[0].get_color() == theme_mod.LIGHT_THEME.plot_line_colors[0]


def test_apply_viewport_theme_updates_single_and_dual_renderers():
    single = MagicMock()
    single.renderers = [MagicMock()]
    theme_mod.apply_viewport_theme(single, "light")
    single.renderers[0].SetBackground.assert_called_with(theme_mod.LIGHT_THEME.viewport_main_bg)

    dual = MagicMock()
    dual.renderers = [MagicMock(), MagicMock()]
    theme_mod.apply_viewport_theme(dual, "dark")
    dual.renderers[0].SetBackground.assert_called_with(theme_mod.DARK_THEME.viewport_main_bg)
    dual.renderers[1].SetBackground.assert_called_with(theme_mod.DARK_THEME.viewport_sidebar_bg)


def test_cli_accepts_theme_flag_for_ui_commands():
    from sphinxsim.cli import _build_parser

    parser = _build_parser()
    wb = parser.parse_args(["workbench", "--theme", "light"])
    assert wb.theme == "light"
    pv = parser.parse_args(["preview", "config.json", "--theme", "light"])
    assert pv.theme == "light"
    dt = parser.parse_args(["desktop", "serve", "config.json", "--reference-file", "ref.json", "--theme", "light"])
    assert dt.theme == "light"


def test_json_editor_and_presentation_switch_themes_without_dark_leaks(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    qt_widgets = pytest.importorskip("qtpy.QtWidgets")
    qt_core = pytest.importorskip("qtpy.QtCore")
    qt_gui = pytest.importorskip("qtpy.QtGui")
    from pathlib import Path

    from sphinxsim.config.schemas import SimulationConfig
    from sphinxsim.desktop.presentation import Presentation
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    app = qt_widgets.QApplication.instance() or qt_widgets.QApplication([])
    qt_core.QSettings.setPath(
        qt_core.QSettings.Format.NativeFormat,
        qt_core.QSettings.Scope.UserScope,
        str(tmp_path),
    )
    config_path = (
        Path(__file__).resolve().parents[1]
        / "tests/test_simulation/test_2d_simulation/cases/column_collapse/config.json"
    )
    config = SimulationConfig.model_validate_json(config_path.read_text(encoding="utf-8"))
    window = qt_widgets.QMainWindow()
    runtime = _ShellPreviewRuntime()
    runtime.plotter = MagicMock(app_window=window)
    runtime.plotter.renderers = [MagicMock()]
    runtime._install_json_editor(
        config,
        config_path=config_path,
        with_particles=False,
    )
    action = window.addAction("Run")
    presentation = Presentation(runtime, [("run", "运行", "Run", action)])

    # Trigger a dirty row so we verify dirty highlights recolor on theme switch.
    tree = runtime._json_editor["tree"]
    first_item = tree.topLevelItem(0)
    first_item.setBackground(0, qt_gui.QColor(theme_mod.DARK_THEME.dirty_bg))
    context_menu = tree.findChild(qt_widgets.QMenu, "sphinxsim-json-editor-list-context-menu")

    presentation.apply("en", "light")
    app.processEvents()
    assert theme_mod.LIGHT_THEME.surface_raised in context_menu.styleSheet()
    assert theme_mod.DARK_THEME.surface_raised not in context_menu.styleSheet()
    assert theme_mod.LIGHT_THEME.status_bg in runtime._json_editor["status"].styleSheet()
    assert theme_mod.LIGHT_THEME.bg in window.styleSheet()
    assert presentation.theme_actions["light"].isChecked()
    assert not presentation.theme_actions["dark"].isChecked()
    runtime.plotter.renderers[0].SetBackground.assert_called_with(
        theme_mod.LIGHT_THEME.viewport_main_bg
    )

    presentation.apply("zh", "dark")
    app.processEvents()
    assert theme_mod.DARK_THEME.surface_raised in context_menu.styleSheet()
    assert theme_mod.DARK_THEME.status_bg in runtime._json_editor["status"].styleSheet()
    assert presentation.theme_actions["dark"].isChecked()
    assert presentation.theme_actions["light"].text() == "浅色"
    assert presentation.theme_actions["dark"].text() == "深色"
    window.close()


def test_viewport_legend_gravity_observer_and_domain_follow_theme():
    from types import SimpleNamespace

    from sphinxsim.visualization.preview import _draw_legend
    from sphinxsim.visualization.preview_runtime import _ShellPreviewRuntime

    for role in ("gravity", "observer", "constraint", "box", "body"):
        dark_fg, dark_bg = theme_mod.viewport_label_colors("dark", role)
        light_fg, light_bg = theme_mod.viewport_label_colors("light", role)
        assert dark_bg != light_bg
        assert dark_fg != light_fg

    plotter = MagicMock()
    plotter.renderers = [MagicMock(), MagicMock()]
    title_actor = MagicMock()
    content_actor = MagicMock()
    plotter.renderers[1].actors = {
        "preview-sidebar-title": title_actor,
        "preview-sidebar-content": content_actor,
    }
    legend = MagicMock()
    plotter.add_legend.return_value = legend
    domain_actor = MagicMock()

    _draw_legend(plotter, [("Water", (0.2, 0.4, 0.8))], theme="light")
    assert plotter.add_legend.call_args.kwargs["bcolor"] == theme_mod.LIGHT_THEME.viewport_sidebar_bg
    legend.SetBackgroundColor.assert_called_with(*theme_mod.LIGHT_THEME.viewport_sidebar_bg)
    legend.GetEntryTextProperty().SetColor.assert_called_with(
        theme_mod.LIGHT_THEME.viewport_text_color
    )

    gravity_entry = {
        "actor": MagicMock(),
        "font_size": 10,
        "points": [(0.0, 0.0, 0.0)],
        "labels": ["g = -9.81"],
        "text_color": theme_mod.DARK_THEME.viewport_gravity_text_color,
        "label_options": {
            "shape_color": theme_mod.DARK_THEME.viewport_label_bg,
            "background_color": theme_mod.DARK_THEME.viewport_label_bg,
        },
        "theme_role": "gravity",
        "config_path": "gravity",
    }
    observer_entry = {
        "actor": MagicMock(),
        "font_size": 9,
        "points": [(1.0, 0.0, 0.0)],
        "labels": ["O1"],
        "text_color": theme_mod.DARK_THEME.viewport_observer_text_color,
        "label_options": {
            "shape_color": theme_mod.DARK_THEME.viewport_label_bg,
            "background_color": theme_mod.DARK_THEME.viewport_label_bg,
        },
        "theme_role": "observer",
        "config_path": "observers.0",
    }
    runtime = _ShellPreviewRuntime()
    runtime.plotter = plotter
    runtime._preview_visualizer = SimpleNamespace(
        _annotation_label_actors=[gravity_entry, observer_entry],
        _domain_actor=domain_actor,
        _legend_entries=[("Water", (0.2, 0.4, 0.8))],
        legend_actor=legend,
        replace_visibility_actor=MagicMock(),
    )

    runtime.apply_theme("light")
    assert gravity_entry["text_color"] == theme_mod.LIGHT_THEME.viewport_gravity_text_color
    assert gravity_entry["label_options"]["background_color"] == theme_mod.LIGHT_THEME.viewport_label_bg
    assert observer_entry["text_color"] == theme_mod.LIGHT_THEME.viewport_observer_text_color
    assert observer_entry["label_options"]["shape_color"] == theme_mod.LIGHT_THEME.viewport_label_bg
    domain_actor.GetProperty().SetColor.assert_called_with(*theme_mod.LIGHT_THEME.viewport_domain_color)
    title_actor.GetTextProperty().SetColor.assert_called_with(*theme_mod.LIGHT_THEME.viewport_text_color)
    content_actor.GetTextProperty().SetColor.assert_called_with(*theme_mod.LIGHT_THEME.viewport_text_color)
    plotter.show_grid.assert_called_with(
        font_size=10, color=theme_mod.LIGHT_THEME.viewport_axis_color, bold=False
    )
    plotter.remove_legend.assert_called()
    assert plotter.add_point_labels.call_count == 2


def test_apply_window_icon_and_menubar_logo():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    qt_core = pytest.importorskip("qtpy.QtCore")
    qt_widgets = pytest.importorskip("qtpy.QtWidgets")

    app = qt_widgets.QApplication.instance() or qt_widgets.QApplication([])
    window = qt_widgets.QMainWindow()
    window.menuBar().addMenu("Simulation")
    icon = theme_mod.apply_window_icon(window)
    assert icon is not None
    assert not icon.isNull()
    assert not window.windowIcon().isNull()
    assert not app.windowIcon().isNull()

    assert theme_mod.install_menubar_logo(window, icon, force=True) is True
    corner = window.menuBar().cornerWidget(qt_core.Qt.Corner.TopLeftCorner)
    assert corner is not None
    assert corner.objectName() == "sphinxsim-menubar-logo"
    assert [a.text() for a in window.menuBar().actions()] == ["Simulation"]
    window.close()


def test_install_integrated_title_bar_layout_and_controls():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    qt_core = pytest.importorskip("qtpy.QtCore")
    qt_widgets = pytest.importorskip("qtpy.QtWidgets")

    window = qt_widgets.QMainWindow()
    for label in ("Simulation", "Investigation", "Setting", "Help"):
        window.menuBar().addMenu(label)
    icon = theme_mod.install_integrated_title_bar(window)
    assert icon is not None and not icon.isNull()
    assert window.windowFlags() & qt_core.Qt.WindowType.FramelessWindowHint

    logo = window.menuBar().cornerWidget(qt_core.Qt.Corner.TopLeftCorner)
    controls = window.menuBar().cornerWidget(qt_core.Qt.Corner.TopRightCorner)
    assert logo is not None and logo.objectName() == "sphinxsim-menubar-logo"
    assert controls is not None and controls.objectName() == "sphinxsim-window-controls"
    assert controls.findChild(qt_widgets.QToolButton, "sphinxsim-window-min") is not None
    assert controls.findChild(qt_widgets.QToolButton, "sphinxsim-window-max") is not None
    assert controls.findChild(qt_widgets.QToolButton, "sphinxsim-window-close") is not None
    assert [a.text() for a in window.menuBar().actions()] == [
        "Simulation", "Investigation", "Setting", "Help"
    ]
    assert "#sphinxsim-window-close:hover" in theme_mod.workspace_window_stylesheet("dark")
    assert "#sphinxsim-window-close:hover" in theme_mod.workspace_window_stylesheet("light")
    window.close()

