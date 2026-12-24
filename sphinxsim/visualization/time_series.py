"""Qt presentation for saved observer and reduced-quantity time series."""

from __future__ import annotations

from typing import Any, Sequence

from sphinxsim.results import AnalysisError, TimeSeriesFile, draw_dat_series
from sphinxsim.ui.theme import (
    get_theme,
    preview_tabs_stylesheet,
    time_series_toolbar_stylesheet,
)


def create_preview_tabs(parent: Any, *, theme: str | None = None) -> Any:
    """Create the stable tab host used by the shell preview window."""
    try:
        from qtpy import QtWidgets
    except ImportError as exc:
        raise AnalysisError(
            "Interactive time-series plots require the visualization extra and Qt."
        ) from exc

    tabs = QtWidgets.QTabWidget(parent)
    tabs.setObjectName("sphinxsim-preview-tabs")
    tabs.setDocumentMode(True)
    tabs.setStyleSheet(preview_tabs_stylesheet(theme))

    def _apply_theme(next_theme: str | None = None) -> None:
        tokens = get_theme(next_theme)
        tabs.setStyleSheet(preview_tabs_stylesheet(tokens))
        container = getattr(tabs, "_sphinxsim_container", None)
        if container is not None:
            container.setStyleSheet(f"background: {tokens.bg};")
        toolbar = getattr(tabs, "_sphinxsim_toolbar", None)
        if toolbar is not None:
            toolbar.setStyleSheet(time_series_toolbar_stylesheet(tokens))
        series_state = getattr(tabs, "_sphinxsim_series_state", None)
        figure = getattr(tabs, "_sphinxsim_figure", None)
        canvas = getattr(tabs, "_sphinxsim_canvas", None)
        if series_state is not None and figure is not None and canvas is not None:
            files, overlay = series_state
            draw_dat_series(
                figure,
                files,
                overlay_by_variable=overlay,
                theme=tokens.name,
            )
            canvas.draw_idle()

    tabs._sphinxsim_apply_theme = _apply_theme
    return tabs


def show_time_series_tab(
    parent: Any,
    series_files: Sequence[TimeSeriesFile],
    tabs: Any | None = None,
    toolbar_before: Any | None = None,
    tab_title: str = "Time Series",
    overlay_by_variable: bool = False,
) -> Any:
    """Create or refresh a full-size time-series tab beside the spatial preview."""
    try:
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
        from matplotlib.figure import Figure
        from qtpy import QtCore, QtWidgets
    except ImportError as exc:
        raise AnalysisError(
            "Interactive time-series plots require the visualization extra and Qt."
        ) from exc

    if tabs is None:
        central_widget = parent.centralWidget()
        if (
            isinstance(central_widget, QtWidgets.QTabWidget)
            and central_widget.objectName() == "sphinxsim-preview-tabs"
        ):
            tabs = central_widget

    if tabs is None:
        horizontal_docks = [
            (dock, dock.width())
            for dock in parent.findChildren(QtWidgets.QDockWidget)
            if not dock.isHidden()
            and parent.dockWidgetArea(dock)
            in (
                QtCore.Qt.DockWidgetArea.LeftDockWidgetArea,
                QtCore.Qt.DockWidgetArea.RightDockWidgetArea,
            )
        ]
        spatial_view = parent.takeCentralWidget()
        if spatial_view is None:
            raise AnalysisError("The persistent preview has no spatial view to place in a tab.")

        tabs = create_preview_tabs(parent)
        tabs.addTab(spatial_view, "3D Preview")
        parent.setCentralWidget(tabs)
        if horizontal_docks:
            docks, widths = zip(*horizontal_docks)
            QtCore.QTimer.singleShot(
                0,
                lambda: parent.resizeDocks(
                    list(docks),
                    list(widths),
                    QtCore.Qt.Orientation.Horizontal,
                ),
            )

    if not hasattr(tabs, "_sphinxsim_figure"):
        tokens = get_theme()
        container = QtWidgets.QWidget(tabs)
        container.setStyleSheet(f"background: {tokens.bg};")
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)
        figure = Figure()
        canvas = FigureCanvasQTAgg(figure)
        canvas.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        toolbar = NavigationToolbar2QT(canvas, container)
        toolbar.setStyleSheet(time_series_toolbar_stylesheet(tokens))
        toolbar.setObjectName("sphinxsim-time-series-toolbar")
        if toolbar_before is not None:
            parent.insertToolBar(toolbar_before, toolbar)
        else:
            parent.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, toolbar)
        layout.addWidget(canvas, 1)
        tabs.addTab(container, tab_title)
        tabs._sphinxsim_container = container
        tabs._sphinxsim_figure = figure
        tabs._sphinxsim_canvas = canvas
        tabs._sphinxsim_toolbar = toolbar
    else:
        figure = tabs._sphinxsim_figure
        canvas = tabs._sphinxsim_canvas
        for index in range(tabs.count()):
            if tabs.tabText(index) in ("Time Series", "Time Series Comparison"):
                tabs.setTabText(index, tab_title)
                break

    tabs._sphinxsim_series_state = (list(series_files), overlay_by_variable)
    draw_dat_series(
        figure,
        series_files,
        overlay_by_variable=overlay_by_variable,
    )
    canvas.draw_idle()
    tab_index = next(
        (index for index in range(tabs.count()) if tabs.tabText(index) == tab_title),
        0,
    )
    tabs.setCurrentIndex(tab_index)
    return tabs
