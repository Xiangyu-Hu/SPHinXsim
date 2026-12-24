"""Unified light/dark theme registry and stylesheet builders for SPHinXsim UIs.

This module has zero heavy GUI/plotting imports at import time so CLI, results,
visualization, desktop, workbench, and chatbot code can all share the same
semantic color tokens without forcing Qt or Matplotlib dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import sys
from typing import Any, Literal, cast

ThemeName = Literal["dark", "light"]

DEFAULT_THEME: ThemeName = "dark"
VALID_THEMES: tuple[ThemeName, ...] = ("dark", "light")
THEME_ENV_VAR = "SPHINXSIM_THEME"


@dataclass(frozen=True)
class ThemeTokens:
    """Semantic color tokens for one SPHinXsim UI theme."""

    name: ThemeName
    is_dark: bool

    # Surfaces
    bg: str
    surface: str
    surface_alt: str
    surface_raised: str
    header_bg: str
    hover_bg: str
    track_bg: str

    # Text
    fg: str
    fg_strong: str
    fg_secondary: str
    fg_muted: str
    fg_toolbar: str
    fg_disabled: str
    fg_enabled_menu: str
    on_accent: str

    # Borders
    border: str
    border_subtle: str
    border_divider: str
    border_control: str
    border_input: str

    # Accent / selection
    accent: str
    accent_bg: str
    accent_hover: str
    accent_pressed_border: str
    accent_fill: str
    list_action_bg: str
    list_action_disabled_bg: str
    list_action_disabled_fg: str

    # Feedback / status
    status_bg: str
    status_border: str
    status_fg: str
    dirty_bg: str
    error_border: str
    error_bg: str
    error_fg: str

    # Matplotlib time-series plots
    plot_bg: str
    plot_axes_bg: str
    plot_fg: str
    plot_grid: str
    plot_legend_bg: str
    plot_line_colors: tuple[str, ...]

    # PyVista / VTK 3D viewport (normalized RGB 0..1)
    viewport_main_bg: tuple[float, float, float]
    viewport_sidebar_bg: tuple[float, float, float]
    viewport_label_bg: tuple[float, float, float]
    viewport_text_color: tuple[float, float, float]
    viewport_axis_color: tuple[float, float, float]
    viewport_gravity_text_color: tuple[float, float, float]
    viewport_observer_text_color: tuple[float, float, float]
    viewport_constraint_text_color: tuple[float, float, float]
    viewport_box_label_text_color: tuple[float, float, float]
    viewport_domain_color: tuple[float, float, float]


DARK_THEME = ThemeTokens(
    name="dark",
    is_dark=True,
    # Surfaces (matches existing canonical SPHinXsim dark palette)
    bg="#181a1f",
    surface="#202329",
    surface_alt="#252930",
    surface_raised="#24272d",
    header_bg="#292d34",
    hover_bg="#30343c",
    track_bg="#15171c",
    # Text
    fg="#e6e8ec",
    fg_strong="#f0f2f5",
    fg_secondary="#d7dae0",
    fg_muted="#aeb5bf",
    fg_toolbar="#c8ccd4",
    fg_disabled="#686e79",
    fg_enabled_menu="#9ac7ef",
    on_accent="#ffffff",
    # Borders
    border="#454b55",
    border_subtle="#3b4049",
    border_divider="#343a43",
    border_control="#4a505b",
    border_input="#4b515c",
    # Accent / selection
    accent="#5794cf",
    accent_bg="#315f8c",
    accent_hover="#75a9d0",
    accent_pressed_border="#80bde8",
    accent_fill="#3d75ab",
    list_action_bg="#2f6f9f",
    list_action_disabled_bg="#25313b",
    list_action_disabled_fg="#788895",
    # Feedback / status
    status_bg="#1f3042",
    status_border="#3d6f9e",
    status_fg="#d9e8f5",
    dirty_bg="#594a24",
    error_border="#ff6b5f",
    error_bg="#472522",
    error_fg="#ffffff",
    # Matplotlib
    plot_bg="#181a1f",
    plot_axes_bg="#202329",
    plot_fg="#e6e8ec",
    plot_grid="#454b55",
    plot_legend_bg="#24272d",
    plot_line_colors=(
        "#66b3ff",
        "#ffae57",
        "#66d19e",
        "#f0797d",
        "#c59aff",
        "#ffd166",
        "#64dfdf",
    ),
    # PyVista / VTK viewport
    viewport_main_bg=(0.09, 0.10, 0.12),
    viewport_sidebar_bg=(0.12, 0.14, 0.17),
    viewport_label_bg=(0.14, 0.16, 0.19),
    viewport_text_color=(0.90, 0.92, 0.95),
    viewport_axis_color=(0.55, 0.59, 0.64),
    viewport_gravity_text_color=(0.30, 0.82, 0.85),
    viewport_observer_text_color=(0.95, 0.55, 0.95),
    viewport_constraint_text_color=(0.98, 0.68, 0.36),
    viewport_box_label_text_color=(0.96, 0.75, 0.42),
    viewport_domain_color=(1.0, 1.0, 1.0),
)

LIGHT_THEME = ThemeTokens(
    name="light",
    is_dark=False,
    # Surfaces
    bg="#f4f6f8",
    surface="#ffffff",
    surface_alt="#eef1f5",
    surface_raised="#ffffff",
    header_bg="#eaeef2",
    hover_bg="#e2e7ee",
    track_bg="#dde3ea",
    # Text
    fg="#1f2328",
    fg_strong="#111418",
    fg_secondary="#32383f",
    fg_muted="#59636e",
    fg_toolbar="#32383f",
    fg_disabled="#8c959f",
    fg_enabled_menu="#0969da",
    on_accent="#ffffff",
    # Borders
    border="#d0d7de",
    border_subtle="#d8dee4",
    border_divider="#e1e6ec",
    border_control="#c5cdd6",
    border_input="#c5cdd6",
    # Accent / selection
    accent="#1f6feb",
    accent_bg="#1f6feb",
    accent_hover="#388bfd",
    accent_pressed_border="#0969da",
    accent_fill="#2f81f7",
    list_action_bg="#1f6feb",
    list_action_disabled_bg="#e2e7ee",
    list_action_disabled_fg="#8c959f",
    # Feedback / status
    status_bg="#ddf4ff",
    status_border="#54aeff",
    status_fg="#0a3069",
    dirty_bg="#fff3c4",
    error_border="#cf222e",
    error_bg="#ffebe9",
    error_fg="#82071e",
    # Matplotlib
    plot_bg="#f4f6f8",
    plot_axes_bg="#ffffff",
    plot_fg="#1f2328",
    plot_grid="#d0d7de",
    plot_legend_bg="#ffffff",
    plot_line_colors=(
        "#0969da",
        "#bc4c00",
        "#1a7f37",
        "#cf222e",
        "#8250df",
        "#9a6700",
        "#00767a",
    ),
    # PyVista / VTK viewport
    viewport_main_bg=(0.95, 0.96, 0.97),
    viewport_sidebar_bg=(0.90, 0.92, 0.94),
    viewport_label_bg=(0.96, 0.97, 0.98),
    viewport_text_color=(0.12, 0.14, 0.16),
    viewport_axis_color=(0.35, 0.39, 0.43),
    viewport_gravity_text_color=(0.00, 0.48, 0.50),
    viewport_observer_text_color=(0.55, 0.00, 0.45),
    viewport_constraint_text_color=(0.55, 0.20, 0.00),
    viewport_box_label_text_color=(0.45, 0.25, 0.00),
    viewport_domain_color=(0.35, 0.39, 0.43),
)

THEMES: dict[ThemeName, ThemeTokens] = {
    "dark": DARK_THEME,
    "light": LIGHT_THEME,
}


def normalize_theme(theme: str | ThemeTokens | None) -> ThemeName:
    """Validate and normalize a theme name, defaulting ``None`` to the active theme."""
    if theme is None:
        return _active_theme
    if isinstance(theme, ThemeTokens):
        return theme.name
    candidate = str(theme).strip().lower()
    if candidate not in THEMES:
        raise ValueError(
            f"Unknown theme {theme!r}; expected one of: {', '.join(VALID_THEMES)}"
        )
    return cast(ThemeName, candidate)


def _initial_theme() -> ThemeName:
    env_value = os.environ.get(THEME_ENV_VAR, "").strip().lower()
    if env_value in THEMES:
        return cast(ThemeName, env_value)
    return DEFAULT_THEME


_active_theme: ThemeName = _initial_theme()


def get_theme_name() -> ThemeName:
    """Return the currently active process-wide UI theme name."""
    return _active_theme


def get_theme(theme: str | ThemeTokens | None = None) -> ThemeTokens:
    """Return :class:`ThemeTokens` for *theme* or the active theme when omitted."""
    if isinstance(theme, ThemeTokens):
        return theme
    return THEMES[normalize_theme(theme)]


def set_theme(theme: str | ThemeTokens) -> ThemeTokens:
    """Set the active process-wide UI theme and return its tokens."""
    global _active_theme
    name = normalize_theme(theme)
    _active_theme = name
    return THEMES[name]


def _resolve_tokens(theme: str | ThemeTokens | None = None) -> ThemeTokens:
    return get_theme(theme)


# ---------------------------------------------------------------------------
# Persistence helpers (Qt QSettings; never called automatically at import time)
# ---------------------------------------------------------------------------


def load_saved_theme(default: str | None = None) -> ThemeName:
    """Load persisted UI theme preference from ``QSettings`` when available."""
    fallback = (
        normalize_theme(default)
        if default is not None
        else _initial_theme()
    )
    try:
        from qtpy import QtCore

        settings = QtCore.QSettings("SPHinXsim", "ui")
        stored = settings.value("theme", None)
        if isinstance(stored, str) and stored.strip().lower() in THEMES:
            return cast(ThemeName, stored.strip().lower())
    except Exception:
        pass
    return fallback


def save_theme_preference(theme: str | ThemeTokens) -> ThemeName:
    """Persist *theme* in ``QSettings`` so future sessions remember the choice."""
    name = normalize_theme(theme)
    try:
        from qtpy import QtCore

        settings = QtCore.QSettings("SPHinXsim", "ui")
        settings.setValue("theme", name)
        settings.sync()
    except Exception:
        pass
    return name


def clear_saved_theme_preference() -> None:
    """Remove any persisted UI theme override from ``QSettings``."""
    try:
        from qtpy import QtCore

        settings = QtCore.QSettings("SPHinXsim", "ui")
        settings.remove("theme")
        settings.sync()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Qt stylesheet builders
# ---------------------------------------------------------------------------


def set_windows_title_bar_theme(
    window: Any,
    theme: str | ThemeTokens | None = None,
) -> None:
    """Request Windows dark/light mode for a Qt top-level window's native title bar."""
    if sys.platform != "win32" or window is None:
        return
    tokens = _resolve_tokens(theme)
    try:
        import ctypes

        hwnd = int(window.winId())
        enabled = ctypes.c_int(1 if tokens.is_dark else 0)
        dwmapi = ctypes.windll.dwmapi
        for attribute in (20, 19):  # Windows 10 build-dependent dark-mode IDs.
            result = dwmapi.DwmSetWindowAttribute(
                hwnd,
                attribute,
                ctypes.byref(enabled),
                ctypes.sizeof(enabled),
            )
            if result == 0:
                break
        # Force Windows to repaint the non-client frame immediately when toggling
        # an already-visible window between light and dark title bars.
        swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_flags)
    except Exception:
        pass


def viewport_label_colors(
    theme: str | ThemeTokens | None,
    role: str = "body",
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return ``(text_color, background_color)`` RGB tuples for a 3D label *role*."""
    t = _resolve_tokens(theme)
    text_by_role = {
        "gravity": t.viewport_gravity_text_color,
        "observer": t.viewport_observer_text_color,
        "constraint": t.viewport_constraint_text_color,
        "box": t.viewport_box_label_text_color,
        "body": t.viewport_text_color,
    }
    return (text_by_role.get(role, t.viewport_text_color), t.viewport_label_bg)


def build_palette(theme: str | ThemeTokens | None = None) -> Any:
    """Build a ``QPalette`` matching *theme*."""
    from qtpy import QtGui

    t = _resolve_tokens(theme)
    palette = QtGui.QPalette()
    roles = (
        ("Window", t.bg),
        ("WindowText", t.fg),
        ("Base", t.surface),
        ("AlternateBase", t.surface_alt),
        ("Text", t.fg),
        ("Button", t.surface_raised),
        ("ButtonText", t.fg),
        ("Highlight", t.accent_bg),
        ("HighlightedText", t.on_accent),
        ("ToolTipBase", t.surface_raised),
        ("ToolTipText", t.fg),
    )
    for role, color in roles:
        palette.setColor(getattr(QtGui.QPalette.ColorRole, role), QtGui.QColor(color))
    palette.setColor(
        QtGui.QPalette.ColorGroup.Disabled,
        QtGui.QPalette.ColorRole.Text,
        QtGui.QColor(t.fg_muted),
    )
    palette.setColor(
        QtGui.QPalette.ColorGroup.Disabled,
        QtGui.QPalette.ColorRole.ButtonText,
        QtGui.QColor(t.fg_disabled),
    )
    return palette


def workspace_window_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"QMainWindow {{ background: {t.bg}; color: {t.fg}; }}"
        f"QMenuBar {{ background: {t.surface}; color: {t.fg}; border-bottom: 1px solid {t.border_subtle}; min-height: 30px; }}"
        "QMenuBar::item { padding: 6px 10px; background: transparent; }"
        f"QMenuBar::item:selected {{ background: {t.hover_bg}; color: {t.fg_strong}; }}"
        "QWidget#sphinxsim-window-controls { background: transparent; }"
        "QToolButton#sphinxsim-window-min, QToolButton#sphinxsim-window-max, QToolButton#sphinxsim-window-close { "
        f"background: transparent; color: {t.fg}; border: 0; border-radius: 0; "
        "min-width: 42px; min-height: 30px; padding: 0; font-size: 13px; }"
        f"QToolButton#sphinxsim-window-min:hover, QToolButton#sphinxsim-window-max:hover {{ background: {t.hover_bg}; color: {t.fg_strong}; }}"
        "QToolButton#sphinxsim-window-close:hover { background: #e81123; color: #ffffff; }"
        "QLabel#sphinxsim-menubar-logo { background: transparent; }"
        f"QMenu {{ background: {t.surface_raised}; color: {t.fg}; border: 1px solid {t.border}; }}"
        "QMenu::item { padding: 5px 24px 5px 10px; }"
        f"QMenu::item:selected {{ background: {t.accent_bg}; color: {t.on_accent}; }}"
        f"QMenu::item:disabled {{ color: {t.fg_disabled}; }}"
        f"QToolBar {{ background: {t.surface}; border: 0; border-bottom: 1px solid {t.border_subtle}; spacing: 3px; }}"
        "QToolBar QToolButton { min-width: 26px; min-height: 26px; padding: 2px; "
        f"background: {t.surface_raised}; color: {t.fg_strong}; border: 1px solid {t.border_control}; border-radius: 3px; }}"
        f"QToolBar QToolButton:hover {{ background: {t.hover_bg}; color: {t.fg_strong}; border-color: {t.accent_hover}; }}"
        f"QToolBar QToolButton:pressed {{ background: {t.accent_bg}; color: {t.on_accent}; border-color: {t.accent_pressed_border}; }}"
        f"QToolBar QToolButton:disabled {{ background: {t.surface}; color: {t.fg_disabled}; border-color: {t.border_divider}; }}"
        f"QStatusBar {{ background: {t.surface}; color: {t.fg_toolbar}; border-top: 1px solid {t.border_subtle}; }}"
        f"QSplitter::handle {{ background: {t.border_subtle}; }}"
        f"QSplitter::handle:hover {{ background: {t.accent}; }}"
        f"QLabel {{ color: {t.fg}; }}"
        f"QCheckBox {{ color: {t.fg}; }}"
        f"QLineEdit, QComboBox {{ background: {t.bg}; color: {t.fg}; border: 1px solid {t.border_input}; border-radius: 3px; padding: 2px 6px; }}"
        f"QLineEdit:focus, QComboBox:focus {{ border-color: {t.accent}; }}"
        f"QComboBox QAbstractItemView {{ background: {t.surface_raised}; color: {t.fg}; selection-background-color: {t.accent_bg}; selection-color: {t.on_accent}; }}"
        f"QPushButton {{ background: {t.surface_raised}; color: {t.fg}; border: 1px solid {t.border_control}; border-radius: 3px; padding: 4px 10px; }}"
        f"QPushButton:hover {{ background: {t.hover_bg}; border-color: {t.accent_hover}; }}"
        f"QPushButton:pressed {{ background: {t.accent_bg}; color: {t.on_accent}; border-color: {t.accent_pressed_border}; }}"
        f"QPushButton:disabled {{ color: {t.fg_disabled}; border-color: {t.border_divider}; }}"
        f"QPlainTextEdit, QTextEdit {{ background: {t.surface}; color: {t.fg}; border: 1px solid {t.border}; }}"
        f"QDockWidget {{ color: {t.fg}; background: {t.bg}; }}"
        f"QDockWidget::title {{ padding: 7px 8px; background: {t.surface}; color: {t.fg_strong}; border-bottom: 1px solid {t.border_subtle}; text-align: left; }}"
    )


def dock_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"QDockWidget {{ color: {t.fg}; background: {t.bg}; }}"
        f"QDockWidget::title {{ padding: 7px 8px; background: {t.surface}; color: {t.fg_strong}; "
        f"border-bottom: 1px solid {t.border_subtle}; text-align: left; }}"
    )


def filter_box_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"min-height: 27px; padding: 1px 7px; border: 1px solid {t.border}; border-radius: 3px; "
        f"background: {t.surface_raised}; color: {t.fg}; selection-background-color: {t.accent_bg};"
        f" selection-color: {t.on_accent};"
    )


def tree_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"QTreeWidget {{ border: 1px solid {t.border}; border-radius: 3px; background: {t.surface}; color: {t.fg}; }}"
        f"QHeaderView::section {{ padding: 5px 7px; border: 0; border-bottom: 1px solid {t.border}; "
        f"background: {t.header_bg}; color: {t.fg_strong}; font-weight: 600; }}"
        f"QTreeWidget::item {{ min-height: 30px; color: {t.fg}; }}"
        f"QTreeWidget::item:alternate {{ background: {t.surface_alt}; }}"
        f"QTreeWidget::item:selected {{ background: {t.accent_bg}; color: {t.on_accent}; }}"
        "QLineEdit, QComboBox { min-height: 25px; padding: 1px 6px; "
        f"border: 1px solid {t.border_input}; border-radius: 3px; background: {t.bg}; color: {t.fg}; }}"
        f"QLineEdit:focus, QComboBox:focus {{ border: 1px solid {t.accent}; }}"
        f"QLineEdit::selection {{ background: {t.accent_bg}; color: {t.on_accent}; }}"
        f"QComboBox QAbstractItemView {{ background: {t.surface_raised}; color: {t.fg}; border: 1px solid {t.border_input}; "
        f"selection-background-color: {t.accent_bg}; selection-color: {t.on_accent}; outline: 0; }}"
    )


def status_banner_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"padding: 7px 9px; border: 1px solid {t.status_border}; border-radius: 4px; "
        f"background: {t.status_bg}; color: {t.status_fg};"
    )


def menu_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"QMenu {{ background: {t.surface_raised}; color: {t.fg}; border: 1px solid {t.border}; }}"
        "QMenu::item { padding: 6px 24px 6px 10px; }"
        f"QMenu::item:enabled {{ color: {t.fg_enabled_menu}; font-weight: 600; }}"
        f"QMenu::item:enabled:selected {{ background: {t.accent_bg}; color: {t.on_accent}; }}"
        f"QMenu::item:disabled {{ color: {t.fg_disabled}; }}"
    )


def combo_view_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"QAbstractItemView {{ background: {t.surface_raised}; color: {t.fg}; "
        f"selection-background-color: {t.accent_bg}; selection-color: {t.on_accent}; }}"
    )


def tool_button_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        "QToolButton { min-height: 26px; padding: 2px 9px; "
        f"background: {t.surface_raised}; color: {t.fg_strong}; border: 1px solid {t.border_control}; "
        "border-radius: 3px; }"
        f"QToolButton:hover {{ background: {t.hover_bg}; border-color: {t.accent_hover}; }}"
        f"QToolButton:pressed {{ background: {t.accent_bg}; color: {t.on_accent}; border-color: {t.accent_pressed_border}; }}"
    )


def editor_content_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return f"""
        QWidget#sphinxsim-json-editor-content {{ background: {t.bg}; color: {t.fg}; }}
        QLabel {{ color: {t.fg_secondary}; }}
        QToolButton {{ min-height: 24px; padding: 2px 8px; border: 1px solid {t.border_control};
            border-radius: 3px; background: {t.surface_raised}; color: {t.fg_secondary}; }}
        QToolButton:hover {{ background: {t.hover_bg}; border-color: {t.accent_hover}; }}
        QToolButton:disabled {{ color: {t.fg_disabled}; border-color: {t.border_divider}; }}
        QToolButton#sphinxsim-json-editor-list-action {{ background: {t.list_action_bg}; color: {t.on_accent}; }}
        QToolButton#sphinxsim-json-editor-list-action:disabled {{ background: {t.list_action_disabled_bg}; color: {t.list_action_disabled_fg}; }}
        QLineEdit, QComboBox {{ min-height: 25px; padding: 1px 6px; border: 1px solid {t.border_input};
            border-radius: 3px; background: {t.bg}; color: {t.fg}; }}
        QLineEdit:focus, QComboBox:focus {{ border-color: {t.accent}; }}
        QComboBox QAbstractItemView {{ background: {t.surface_raised}; color: {t.fg};
            selection-background-color: {t.accent_bg}; selection-color: {t.on_accent}; }}
        QTreeWidget {{ border: 1px solid {t.border}; border-radius: 3px;
            background: {t.surface}; color: {t.fg}; }}
        QTreeWidget::item {{ min-height: 30px; color: {t.fg}; }}
        QTreeWidget::item:alternate {{ background: {t.surface_alt}; }}
        QTreeWidget::item:selected {{ background: {t.accent_bg}; color: {t.on_accent}; }}
        QHeaderView::section {{ padding: 5px 7px; border: 0; border-bottom: 1px solid {t.border};
            background: {t.header_bg}; color: {t.fg_strong}; font-weight: 600; }}
    """


def invalid_field_stylesheet(
    theme: str | ThemeTokens | None = None,
    *,
    include_text_color: bool = False,
) -> str:
    t = _resolve_tokens(theme)
    color_part = f" color: {t.error_fg};" if include_text_color else ""
    return f"border: 2px solid {t.error_border}; background: {t.error_bg};{color_part}"


def replay_toolbar_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        "QToolBar#sphinxsim-replay-toolbar { "
        f"background: {t.surface}; border: 0; border-bottom: 1px solid {t.border_subtle}; "
        "spacing: 4px; padding: 2px 6px; }"
        f"QToolBar#sphinxsim-replay-toolbar QLabel {{ color: {t.fg_secondary}; padding: 0 4px; }}"
        "QToolBar#sphinxsim-replay-toolbar QToolButton { "
        "min-width: 28px; min-height: 24px; padding: 2px 6px; "
        f"background: {t.surface_raised}; color: {t.fg_strong}; border: 1px solid {t.border_control}; border-radius: 3px; "
        "font-weight: 600; }"
        "QToolBar#sphinxsim-replay-toolbar QToolButton:hover { "
        f"background: {t.hover_bg}; color: {t.fg_strong}; border-color: {t.accent_hover}; }}"
        "QToolBar#sphinxsim-replay-toolbar QToolButton:pressed, "
        "QToolBar#sphinxsim-replay-toolbar QToolButton:checked { "
        f"background: {t.accent_bg}; color: {t.on_accent}; border-color: {t.accent_pressed_border}; }}"
        "QToolBar#sphinxsim-replay-toolbar QToolButton:disabled { "
        f"background: {t.surface}; color: {t.fg_disabled}; border-color: {t.border_divider}; }}"
        "QToolBar#sphinxsim-replay-toolbar QSpinBox { "
        "min-height: 22px; min-width: 84px; padding: 1px 6px; "
        f"background: {t.bg}; color: {t.fg_strong}; border: 1px solid {t.border_control}; border-radius: 3px; }}"
        "QToolBar#sphinxsim-replay-toolbar QComboBox { "
        "min-height: 22px; padding: 1px 6px; "
        f"background: {t.bg}; color: {t.fg_strong}; border: 1px solid {t.border_control}; border-radius: 3px; }}"
        "QToolBar#sphinxsim-replay-toolbar QComboBox QAbstractItemView { "
        f"background: {t.bg}; color: {t.fg_strong}; selection-background-color: {t.accent_bg}; selection-color: {t.on_accent}; }}"
        "QToolBar#sphinxsim-replay-toolbar QSlider::groove:horizontal { "
        f"height: 6px; background: {t.track_bg}; border: 1px solid {t.border_subtle}; border-radius: 3px; }}"
        "QToolBar#sphinxsim-replay-toolbar QSlider::sub-page:horizontal { "
        f"background: {t.accent_fill}; border-radius: 3px; }}"
        "QToolBar#sphinxsim-replay-toolbar QSlider::handle:horizontal { "
        f"width: 12px; margin: -4px 0; background: {t.fg}; "
        f"border: 1px solid {t.accent}; border-radius: 6px; }}"
    )


def preview_tabs_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"QTabWidget {{ background: {t.bg}; }}"
        f"QTabWidget::pane {{ border: 0; background: {t.bg}; }}"
        f"QTabWidget::tab-bar {{ background: {t.bg}; }}"
        f"QTabBar {{ background: {t.bg}; }}"
        f"QTabBar::tab {{ background: {t.surface_raised}; color: {t.fg_muted}; "
        "padding: 7px 14px; border: 0; }"
        f"QTabBar::tab:selected {{ background: {t.surface}; color: {t.fg}; "
        f"border-bottom: 2px solid {t.accent}; }}"
        f"QTabBar::tab:hover:!selected {{ background: {t.header_bg}; color: {t.fg_secondary}; }}"
    )


def time_series_toolbar_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"QToolBar {{ background: {t.surface}; border: 0; border-bottom: 1px solid {t.border_divider}; "
        "spacing: 3px; }"
        f"QToolBar QToolButton {{ background: {t.surface}; color: {t.fg_toolbar}; "
        f"border: 1px solid {t.border_divider}; border-radius: 3px; padding: 2px; }}"
        f"QToolBar QToolButton:hover {{ background: {t.header_bg}; border-color: {t.border}; }}"
        f"QToolBar QToolButton:disabled {{ color: {t.fg_disabled}; border-color: {t.header_bg}; }}"
    )


def clip_plane_dialog_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return f"""
        QDialog#sphinxsim-particle-clip-plane-dialog {{
            background: {t.surface};
            color: {t.fg};
        }}
        QLabel, QCheckBox {{
            color: {t.fg};
        }}
        QDoubleSpinBox {{
            min-height: 22px;
            padding: 2px 6px;
            border: 1px solid {t.border_input};
            border-radius: 3px;
            background: {t.bg};
            color: {t.fg};
        }}
        QDoubleSpinBox:focus {{
            border-color: {t.accent};
        }}
        QCheckBox {{
            spacing: 8px;
        }}
        QCheckBox::indicator {{
            width: 14px;
            height: 14px;
            border: 1px solid {t.border_input};
            background: {t.bg};
        }}
        QCheckBox::indicator:checked {{
            background: {t.accent_bg};
            border-color: {t.accent};
        }}
        QPushButton {{
            min-width: 56px;
            padding: 5px 10px;
            border: 1px solid {t.border_control};
            border-radius: 3px;
            background: {t.surface_raised};
            color: {t.fg};
        }}
        QPushButton:hover {{
            background: {t.hover_bg};
            border-color: {t.accent_hover};
        }}
        QPushButton:pressed {{
            background: {t.accent_bg};
            color: {t.on_accent};
            border-color: {t.accent_pressed_border};
        }}
    """


def workbench_sidebar_stylesheet(theme: str | ThemeTokens | None = None) -> str:
    t = _resolve_tokens(theme)
    return (
        f"QTabWidget::pane {{ border: 0; background: {t.bg}; }}"
        f"QTabBar::tab {{ background: {t.surface_raised}; color: {t.fg_muted}; padding: 8px 12px; border: 0; }}"
        f"QTabBar::tab:selected {{ background: {t.surface}; color: {t.fg}; border-bottom: 2px solid {t.accent}; }}"
        f"QTabBar::tab:hover:!selected {{ background: {t.header_bg}; color: {t.fg_secondary}; }}"
    )


def _logo_asset_paths() -> list[Path]:
    """Return available SPHinXsys logo files ordered from smallest to largest."""
    repo_root = Path(__file__).resolve().parents[2]
    candidates = (
        repo_root / "assets" / "images" / "logo-16x16.ico",
        repo_root / "assets" / "images" / "logo-32x32.ico",
        repo_root / "assets" / "images" / "logo.png",
        repo_root / "docs" / "images" / "logo.png",
    )
    return [path for path in candidates if path.is_file()]


def load_app_icon() -> Any:
    """Load the multi-resolution SPHinXsys ``QIcon`` from repository assets."""
    from qtpy import QtGui

    icon = QtGui.QIcon()
    for path in _logo_asset_paths():
        added = QtGui.QIcon(str(path))
        if added.isNull():
            continue
        if path.suffix.lower() == ".png":
            pixmap = QtGui.QPixmap(str(path))
            if not pixmap.isNull():
                icon.addPixmap(pixmap)
                continue
        for size in added.availableSizes():
            pixmap = added.pixmap(size)
            if not pixmap.isNull():
                icon.addPixmap(pixmap)
    return icon


def install_menubar_logo(window: Any, icon: Any = None, *, force: bool = False) -> bool:
    """Place the SPHinXsys logo at the left end of *window*'s menu bar.

    Windows displays ``windowIcon`` natively on the left end of the title bar;
    Linux desktop environments such as GNOME often hide title-bar icons, so a
    compact top-left corner widget keeps the logo visible in-window.
    """
    if window is None or (not force and sys.platform == "win32"):
        return False
    menu_bar_fn = getattr(window, "menuBar", None)
    if not callable(menu_bar_fn):
        return False
    try:
        from qtpy import QtCore, QtWidgets

        menu_bar = menu_bar_fn()
        if not isinstance(menu_bar, QtWidgets.QMenuBar):
            return False
        existing = menu_bar.cornerWidget(QtCore.Qt.Corner.TopLeftCorner)
        if existing is not None and existing.objectName() == "sphinxsim-menubar-logo":
            return True
        resolved_icon = icon if icon is not None else load_app_icon()
        if resolved_icon is None or resolved_icon.isNull():
            return False
        pixmap = resolved_icon.pixmap(18, 18)
        if pixmap.isNull():
            return False
        label = QtWidgets.QLabel(menu_bar)
        label.setObjectName("sphinxsim-menubar-logo")
        label.setPixmap(pixmap)
        label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        label.setContentsMargins(8, 0, 6, 0)
        label.setToolTip("SPHinXsys / SPHinXsim")
        label.setStyleSheet("QLabel#sphinxsim-menubar-logo { background: transparent; }")
        menu_bar.setCornerWidget(label, QtCore.Qt.Corner.TopLeftCorner)
        return True
    except Exception:
        return False


def apply_window_icon(window: Any, *, menubar_logo: bool = True) -> Any:
    """Apply the SPHinXsys icon to *window*, ``QApplication``, and optionally menu bar."""
    if window is None:
        return None
    try:
        from qtpy import QtWidgets

        icon = load_app_icon()
        if icon.isNull():
            return None
        set_icon = getattr(window, "setWindowIcon", None)
        if callable(set_icon):
            set_icon(icon)
        app = QtWidgets.QApplication.instance()
        if app is not None and hasattr(app, "setWindowIcon"):
            app.setWindowIcon(icon)
        if menubar_logo:
            install_menubar_logo(window, icon)
        return icon
    except Exception:
        return None


def _build_titlebar_filter_class() -> type:
    from qtpy import QtCore

    class _TitleBarEventFilter(QtCore.QObject):
        """Enable dragging, double-click maximize, and edge resizing on frameless windows."""

        _RESIZE_MARGIN = 6

        def __init__(self, window: Any, menu_bar: Any, max_button: Any) -> None:
            super().__init__(window)
            self._window = window
            self._menu_bar = menu_bar
            self._max_button = max_button
            self._drag_offset: Any = None
            self._active_cursor: Any = None
            self._in_filter = False
            self._sync_max_button()

        def _sync_max_button(self) -> None:
            if self._max_button is None:
                return
            maximized = bool(self._window.isMaximized())
            glyph = "❐" if maximized else "□"
            if self._max_button.text() != glyph:
                self._max_button.setText(glyph)
                self._max_button.setToolTip("Restore" if maximized else "Maximize")

        def _toggle_maximize(self) -> None:
            if self._window.isMaximized():
                self._window.showNormal()
            else:
                self._window.showMaximized()
            self._sync_max_button()

        def _is_drag_surface(self, watched: Any, event: Any) -> bool:
            if watched is self._menu_bar:
                return self._menu_bar.actionAt(event.position().toPoint()) is None
            return getattr(watched, "objectName", lambda: "")() == "sphinxsim-menubar-logo"

        def _resize_edges(self, pos: Any) -> Any:
            if self._window.isMaximized() or self._window.isFullScreen():
                return QtCore.Qt.Edge(0)
            margin = self._RESIZE_MARGIN
            w, h = self._window.width(), self._window.height()
            x, y = pos.x(), pos.y()
            edges = QtCore.Qt.Edge(0)
            if x <= margin:
                edges |= QtCore.Qt.Edge.LeftEdge
            elif x >= w - margin:
                edges |= QtCore.Qt.Edge.RightEdge
            if y <= margin:
                edges |= QtCore.Qt.Edge.TopEdge
            elif y >= h - margin:
                edges |= QtCore.Qt.Edge.BottomEdge
            return edges

        def eventFilter(self, watched: Any, event: Any) -> bool:
            if self._in_filter:
                return False
            self._in_filter = True
            try:
                etype = event.type()
                if watched is self._window:
                    if etype == QtCore.QEvent.Type.WindowStateChange:
                        self._sync_max_button()
                    elif etype == QtCore.QEvent.Type.HoverMove:
                        edges = self._resize_edges(event.position().toPoint())
                        if edges in (
                            QtCore.Qt.Edge.LeftEdge | QtCore.Qt.Edge.TopEdge,
                            QtCore.Qt.Edge.RightEdge | QtCore.Qt.Edge.BottomEdge,
                        ):
                            desired = QtCore.Qt.CursorShape.SizeFDiagCursor
                        elif edges in (
                            QtCore.Qt.Edge.RightEdge | QtCore.Qt.Edge.TopEdge,
                            QtCore.Qt.Edge.LeftEdge | QtCore.Qt.Edge.BottomEdge,
                        ):
                            desired = QtCore.Qt.CursorShape.SizeBDiagCursor
                        elif edges in (QtCore.Qt.Edge.LeftEdge, QtCore.Qt.Edge.RightEdge):
                            desired = QtCore.Qt.CursorShape.SizeHorCursor
                        elif edges in (QtCore.Qt.Edge.TopEdge, QtCore.Qt.Edge.BottomEdge):
                            desired = QtCore.Qt.CursorShape.SizeVerCursor
                        else:
                            desired = None
                        if desired != self._active_cursor:
                            self._active_cursor = desired
                            if desired is None:
                                self._window.unsetCursor()
                            else:
                                self._window.setCursor(desired)
                    elif (
                        etype == QtCore.QEvent.Type.MouseButtonPress
                        and event.button() == QtCore.Qt.MouseButton.LeftButton
                    ):
                        edges = self._resize_edges(event.position().toPoint())
                        if edges:
                            handle = self._window.windowHandle()
                            if handle is not None and hasattr(handle, "startSystemResize"):
                                if handle.startSystemResize(edges):
                                    return True
                    return False

                if etype not in (
                    QtCore.QEvent.Type.MouseButtonDblClick,
                    QtCore.QEvent.Type.MouseButtonPress,
                    QtCore.QEvent.Type.MouseMove,
                    QtCore.QEvent.Type.MouseButtonRelease,
                ):
                    return False

                if etype == QtCore.QEvent.Type.MouseButtonRelease:
                    self._drag_offset = None
                    return False

                if etype == QtCore.QEvent.Type.MouseMove:
                    if self._drag_offset is not None and (
                        event.buttons() & QtCore.Qt.MouseButton.LeftButton
                    ):
                        self._window.move(event.globalPosition().toPoint() - self._drag_offset)
                        return True
                    return False

                if not self._is_drag_surface(watched, event):
                    return False

                if etype == QtCore.QEvent.Type.MouseButtonDblClick:
                    if event.button() == QtCore.Qt.MouseButton.LeftButton:
                        self._toggle_maximize()
                        return True
                elif etype == QtCore.QEvent.Type.MouseButtonPress:
                    if event.button() == QtCore.Qt.MouseButton.LeftButton:
                        # Prefer native OS move (Wayland/X11/Windows/macOS); fall back to manual move.
                        handle = self._window.windowHandle()
                        if handle is not None and hasattr(handle, "startSystemMove"):
                            if handle.startSystemMove():
                                return True
                        self._drag_offset = (
                            event.globalPosition().toPoint() - self._window.frameGeometry().topLeft()
                        )
                        return True
                return False
            finally:
                self._in_filter = False

    return _TitleBarEventFilter


def install_integrated_title_bar(window: Any, *, icon: Any = None) -> Any:
    """Merge the SPHinXsys logo, top-level menus, and window buttons into one top bar.

    Uses a frameless window with ``QMenuBar`` corner widgets so ``window.menuBar()``
    and its ``actions()`` remain native and completely intact (VS Code-style header).
    """
    if window is None:
        return None
    try:
        from qtpy import QtCore, QtWidgets

        menu_bar_fn = getattr(window, "menuBar", None)
        if not callable(menu_bar_fn):
            return None
        menu_bar = menu_bar_fn()
        if not isinstance(menu_bar, QtWidgets.QMenuBar):
            return None

        resolved_icon = icon if icon is not None else apply_window_icon(window, menubar_logo=False)

        # Configure frameless window while retaining system minimize/maximize/close flags.
        flags = window.windowFlags()
        if not (flags & QtCore.Qt.WindowType.FramelessWindowHint):
            was_visible = window.isVisible()
            window.setWindowFlags(
                flags
                | QtCore.Qt.WindowType.FramelessWindowHint
                | QtCore.Qt.WindowType.WindowSystemMenuHint
                | QtCore.Qt.WindowType.WindowMinMaxButtonsHint
                | QtCore.Qt.WindowType.WindowCloseButtonHint
            )
            window.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover, True)
            if was_visible:
                window.show()

        install_menubar_logo(window, resolved_icon, force=True)

        existing_controls = menu_bar.cornerWidget(QtCore.Qt.Corner.TopRightCorner)
        if existing_controls is not None and existing_controls.objectName() == "sphinxsim-window-controls":
            controls = existing_controls
            max_button = controls.findChild(QtWidgets.QToolButton, "sphinxsim-window-max")
        else:
            controls = QtWidgets.QWidget(menu_bar)
            controls.setObjectName("sphinxsim-window-controls")
            layout = QtWidgets.QHBoxLayout(controls)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)

            min_btn = QtWidgets.QToolButton(controls)
            min_btn.setObjectName("sphinxsim-window-min")
            min_btn.setText("—")
            min_btn.setToolTip("Minimize")
            min_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            min_btn.clicked.connect(window.showMinimized)
            layout.addWidget(min_btn)

            max_button = QtWidgets.QToolButton(controls)
            max_button.setObjectName("sphinxsim-window-max")
            max_button.setText("❐" if window.isMaximized() else "□")
            max_button.setToolTip("Restore" if window.isMaximized() else "Maximize")
            max_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

            def _toggle_max() -> None:
                if window.isMaximized():
                    window.showNormal()
                else:
                    window.showMaximized()

            max_button.clicked.connect(_toggle_max)
            layout.addWidget(max_button)

            close_btn = QtWidgets.QToolButton(controls)
            close_btn.setObjectName("sphinxsim-window-close")
            close_btn.setText("✕")
            close_btn.setToolTip("Close")
            close_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            close_btn.clicked.connect(window.close)
            layout.addWidget(close_btn)

            menu_bar.setCornerWidget(controls, QtCore.Qt.Corner.TopRightCorner)

        if not hasattr(window, "_sphinxsim_titlebar_filter"):
            filter_cls = _build_titlebar_filter_class()
            event_filter = filter_cls(window, menu_bar, max_button)
            window._sphinxsim_titlebar_filter = event_filter
            window.installEventFilter(event_filter)
            menu_bar.installEventFilter(event_filter)
        logo = menu_bar.cornerWidget(QtCore.Qt.Corner.TopLeftCorner)
        if logo is not None and hasattr(window, "_sphinxsim_titlebar_filter"):
            logo.installEventFilter(window._sphinxsim_titlebar_filter)

        return resolved_icon
    except Exception:
        return None


def apply_qt_theme(window: Any, theme: str | ThemeTokens | None = None) -> ThemeTokens:
    """Apply palette, OS color scheme hint, title-bar mode, and stylesheet to a Qt window."""
    tokens = _resolve_tokens(theme)
    if window is None:
        return tokens
    try:
        from qtpy import QtCore, QtWidgets

        app = QtWidgets.QApplication.instance()
        style_hints = app.styleHints() if app is not None else None
        set_scheme = getattr(style_hints, "setColorScheme", None)
        color_scheme = getattr(QtCore.Qt, "ColorScheme", None)
        if callable(set_scheme) and color_scheme is not None:
            set_scheme(color_scheme.Dark if tokens.is_dark else color_scheme.Light)
    except Exception:
        pass
    set_windows_title_bar_theme(window, tokens)
    set_palette = getattr(window, "setPalette", None)
    if callable(set_palette):
        try:
            set_palette(build_palette(tokens))
        except Exception:
            pass
    set_style = getattr(window, "setStyleSheet", None)
    if callable(set_style):
        set_style(workspace_window_stylesheet(tokens))
    return tokens


def apply_viewport_theme(plotter: Any, theme: str | ThemeTokens | None = None) -> ThemeTokens:
    """Update PyVista / VTK plotter renderer background colors for *theme*."""
    tokens = _resolve_tokens(theme)
    if plotter is None:
        return tokens
    renderers = getattr(plotter, "renderers", None)
    try:
        if renderers is not None and len(renderers) >= 2:
            renderers[0].SetBackground(tokens.viewport_main_bg)
            renderers[1].SetBackground(tokens.viewport_sidebar_bg)
        elif renderers is not None and len(renderers) == 1:
            renderers[0].SetBackground(tokens.viewport_main_bg)
        else:
            set_bg = getattr(plotter, "set_background", None)
            if callable(set_bg):
                set_bg(tokens.viewport_main_bg)
    except Exception:
        set_bg = getattr(plotter, "set_background", None)
        if callable(set_bg):
            try:
                set_bg(tokens.viewport_main_bg)
            except Exception:
                pass
    render = getattr(plotter, "render", None)
    if callable(render):
        try:
            render()
        except Exception:
            pass
    return tokens
