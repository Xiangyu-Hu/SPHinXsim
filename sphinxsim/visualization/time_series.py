"""Qt presentation for saved observer and reduced-quantity time series."""

from __future__ import annotations

from typing import Any, Sequence

from sphinxsim.results import AnalysisError, TimeSeriesFile, draw_dat_series


def create_preview_tabs(parent: Any) -> Any:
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
    tabs.setStyleSheet(
        "QTabWidget { background: #181a1f; }"
        "QTabWidget::pane { border: 0; background: #181a1f; }"
        "QTabWidget::tab-bar { background: #181a1f; }"
        "QTabBar { background: #181a1f; }"
        "QTabBar::tab { background: #24272d; color: #aeb5bf; "
        "padding: 7px 14px; border: 0; }"
        "QTabBar::tab:selected { background: #202329; color: #e6e8ec; "
        "border-bottom: 2px solid #5794cf; }"
        "QTabBar::tab:hover:!selected { background: #292d34; color: #d7dae0; }"
    )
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
        container = QtWidgets.QWidget(tabs)
        container.setStyleSheet("background: #181a1f;")
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)
        figure = Figure()
        canvas = FigureCanvasQTAgg(figure)
        canvas.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        toolbar = NavigationToolbar2QT(canvas, container)
        toolbar.setStyleSheet(
            "QToolBar { background: #202329; border: 0; border-bottom: 1px solid #343a43; "
            "spacing: 3px; }"
            "QToolBar QToolButton { background: #202329; color: #c8ccd4; "
            "border: 1px solid #343a43; border-radius: 3px; padding: 2px; }"
            "QToolBar QToolButton:hover { background: #292d34; border-color: #454b55; }"
            "QToolBar QToolButton:disabled { color: #68707a; border-color: #292d34; }"
        )
        toolbar.setObjectName("sphinxsim-time-series-toolbar")
        if toolbar_before is not None:
            parent.insertToolBar(toolbar_before, toolbar)
        else:
            parent.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, toolbar)
        layout.addWidget(canvas, 1)
        tabs.addTab(container, tab_title)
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
