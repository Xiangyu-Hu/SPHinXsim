"""Persistent interactive preview runtime and lifecycle management."""

from __future__ import annotations

import copy
import json
import math
import os
import sys
import tempfile
import warnings
from pathlib import Path
from threading import Thread
from typing import Any, Callable

from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.json_editor import JsonEditorMixin
from sphinxsim.json_editor.editor import apply_workspace_window_theme
from sphinxsim.llm.common import dump_simulation_config_json


def _find_project_root(start: str | None = None) -> str:
    start = start or str(Path(__file__).resolve().parent)
    current = start
    while current != os.path.dirname(current):
        if os.path.exists(os.path.join(current, "pyproject.toml")) and os.path.isfile(
            os.path.join(current, "sphinxsim", "cli.py")
        ):
            return current
        current = os.path.dirname(current)
    return os.getcwd()


PROJECT_ROOT = Path(_find_project_root())
_LIVE_PREVIEW_MAX_FPS = 25
_LIVE_REFRESH_INTERVAL_MS = 75


def _shell_preview_window_class() -> type:
    from pyvistaqt.window import MainWindow
    from sphinxsim.ui.theme import install_integrated_title_bar
    from sphinxsim.visualization.time_series import create_preview_tabs

    class ShellPreviewWindow(MainWindow):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._sphinxsim_preview_tabs = create_preview_tabs(self)
            super().setCentralWidget(self._sphinxsim_preview_tabs)
            icon = install_integrated_title_bar(self)
            if icon is None or icon.isNull():
                warnings.warn(
                    f"Could not load SPHinXsys window icon from {PROJECT_ROOT / 'assets' / 'images'}",
                    RuntimeWarning,
                    stacklevel=2,
                )

        def setCentralWidget(self, widget: Any) -> None:
            self._sphinxsim_preview_tabs.addTab(widget, "3D Preview")

    return ShellPreviewWindow


def _remove_temporary_file(path: Path | None, purpose: str) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        warnings.warn(
            f"Could not remove temporary {purpose} file {path}: {exc}",
            RuntimeWarning,
            stacklevel=2,
        )


def _write_validated_config(
    path: Path, config: SimulationConfig, content: str | None = None
) -> str:
    """Atomically replace *path* with *content* (default: canonical validated JSON)."""
    if content is None:
        content = dump_simulation_config_json(config, indent=2)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            suffix=".json",
            prefix=f".{path.stem}.",
            dir=path.parent,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(content)
        os.replace(temporary_file.name, path)
        temporary_path = None
    finally:
        _remove_temporary_file(temporary_path, "configuration")
    return content


class _ShellPreviewRuntime(JsonEditorMixin):
    """Persistent shell preview runtime.

    Keeps a non-blocking plotter window alive across `preview` commands and
    updates its scene in place.
    """

    def __init__(self, *, config_type=None, write_config=None) -> None:
        self.config_type = config_type or SimulationConfig
        self.write_config = write_config or _write_validated_config
        self._trial_store_factory = None
        self._trial_store: Any | None = None
        self._trial_id: str | None = None
        self.plotter: Any | None = None
        self.last_signature: str | None = None
        self._using_background_plotter = False
        self._preview_visibility: dict[str, bool] = {}
        self._preview_geometry_clipping: dict[str, bool] = {}
        self._preview_visualizer: Any | None = None
        self._preview_path: Path | None = None
        self._preview_spatial_dim: int | None = None
        self._time_series_tabs: Any | None = None
        self._connected_time_series_tabs: Any | None = None
        self._hover_interactor: Any | None = None
        self._hover_observer_tag: Any | None = None
        self._annotation_interaction_filter: Any | None = None
        self._annotation_settings_menu: Any | None = None
        self._annotation_ui_state: dict[str, dict[str, Any]] = {}
        self._annotation_ui_state_path: str | None = None
        self._json_editor: Any | None = None
        self._particle_visibility: Any | None = None
        self._particle_menu_filter: Any | None = None
        self._particle_time_display: Any | None = None
        self._particle_scene_path: Path | None = None
        self._particle_scene_generation = 0
        self._pending_simulation: Any | None = None
        self._pending_runtime_config_path: Path | None = None
        self._pending_initialized = False
        self._active_run_simulation: Any | None = None
        self._live_run_thread: Thread | None = None
        self._live_refresh_timer: Any | None = None
        self._live_output_dir: Path | None = None
        self._live_particle_body_names: set[str] = set()
        self._live_proxy_body_names: set[str] = set()
        self._live_particle_colours: dict[str, Any] = {}
        self._live_particle_versions: dict[str, Any] = {}
        self._live_result_catalog: Any | None = None
        self._live_playback_queue: list[tuple[float, dict[str, Path]]] = []
        self._live_replay_mode = False
        self._replay_frames: list[tuple[float, dict[str, Path]]] = []
        self._replay_index: int = -1
        self._replay_loop = False
        self._replay_relaxation = False
        self._replay_available_modes: set[bool] = set()
        self._replay_toolbar: Any | None = None
        self._replay_ui: dict[str, Any] | None = None
        self._time_series_toolbar_visibility: dict[Any, bool] | None = None
        self._time_series_plot_toolbar: Any | None = None
        self._animation_output_dir: Path | None = None
        self._animation_particle_body_names: set[str] = set()
        self._animation_proxy_body_names: set[str] = set()
        self._animation_particle_colours: dict[str, Any] = {}
        self._animation_config: SimulationConfig | None = None
        self._animation_config_path: Path | None = None
        self._animation_run_completed = False
        self._animation_run_succeeded = False
        self._watch_timer: Any | None = None
        self._watch_config_path: Path | None = None
        self._watch_config_digest: str | None = None
        self._watch_output_dir: Path | None = None
        self._watch_with_particles = False
        self._watch_particle_versions: dict[str, Any] = {}
        self._watch_particle_colours: dict[str, Any] = {}
        self._watch_proxy_body_names: set[str] = set()
        self._watch_result_catalog: Any | None = None
        self._agent_observer: Any | None = None
        self._watching_guard = False
        self._last_vtp_dir: Path | None = None
        self._last_particle_vtps: dict[str, Path] = {}
        self._last_shape_bounds: dict[str, Any] | None = None
        self._last_config: SimulationConfig | None = None
        self._last_config_path: Path | None = None
        self._preview_refresh_cancelled = False
        self._project_dir: Path | None = None
        self._on_config_opened: Callable[[Path], None] | None = None
        self._workspace_menu_actions: dict[str, Any] = {}
        self._shell_investigation_action_callback: Callable[[str], None] | None = None
        self._workspace_status_parts = {
            "configuration": "No configuration loaded",
            "simulation": "Simulation: idle",
            "investigation": "No investigation selected",
            "geometry": "",
        }
        self._workspace_simulation_state = "Simulation: idle"
        self._workspace_status_timer: Any | None = None
        self._last_workspace_status_message: str | None = None
        self._shell_exit_requested = False

    def _reset_preview_state(self) -> None:
        """Forget all state associated with a closed preview window."""
        if self._workspace_status_timer is not None:
            self._workspace_status_timer.stop()
        self._remove_hover_observer()
        self.stop_file_watch()
        self._stop_live_refresh()
        active_sim = self._active_run_simulation
        self._active_run_simulation = None
        if getattr(active_sim, "_is_subprocess_simulation", False) is True:
            active_sim.close()
        self.discard_pending_simulation()
        self._agent_observer = None
        self.plotter = None
        self._replay_toolbar = None
        self._replay_ui = None
        self._time_series_toolbar_visibility = None
        self._time_series_plot_toolbar = None
        self._replay_frames = []
        self._replay_index = -1
        self._replay_loop = False
        self._replay_relaxation = False
        self._replay_available_modes.clear()
        self._particle_time_display = None
        self._json_editor = None
        self._preview_visualizer = None
        self._particle_visibility = None
        self._particle_menu_filter = None
        self._particle_scene_path = None
        self._time_series_tabs = None
        self._connected_time_series_tabs = None
        self.last_signature = None
        self._using_background_plotter = False
        self._last_vtp_dir = None
        self._last_particle_vtps = {}
        self._last_shape_bounds = None
        self._last_config = None
        self._last_config_path = None
        self._preview_refresh_cancelled = False
        self._workspace_menu_actions = {}
        self._workspace_status_timer = None
        self._last_workspace_status_message = None
        self._workspace_status_parts = {
            "configuration": "No configuration loaded",
            "simulation": "Simulation: idle",
            "investigation": "No investigation selected",
            "geometry": "",
        }
        self._workspace_simulation_state = "Simulation: idle"
        self._annotation_ui_state.clear()
        self._annotation_ui_state_path = None

    def _on_preview_window_closed(self, *_args: Any) -> None:
        """Handle a user closing the Qt window outside the shell command loop."""
        self._shell_exit_requested = True
        self._reset_preview_state()

    def _watch_preview_window_close(self) -> None:
        """Synchronize pyvistaqt's native close signal with this runtime."""
        if self.plotter is None:
            return
        app_window = getattr(self.plotter, "app_window", None)
        signal_close = getattr(app_window, "signal_close", None)
        if signal_close is None:
            return
        try:
            signal_close.connect(self._on_preview_window_closed)
        except Exception:
            pass

    def _time_series_control_toolbars(self) -> list[Any]:
        if self.plotter is None:
            return []
        return [
            toolbar
            for toolbar in (
                getattr(self.plotter, "default_camera_tool_bar", None),
                getattr(self.plotter, "saved_cameras_tool_bar", None),
                self._replay_toolbar,
            )
            if toolbar is not None
        ]

    def _set_time_series_toolbar_visibility(self, active: bool) -> None:
        toolbars = self._time_series_control_toolbars()
        if active:
            if self._time_series_toolbar_visibility is None:
                self._time_series_toolbar_visibility = {}
            for toolbar in toolbars:
                if toolbar not in self._time_series_toolbar_visibility:
                    self._time_series_toolbar_visibility[toolbar] = not toolbar.isHidden()
                toolbar.hide()
            if self._time_series_plot_toolbar is not None:
                self._time_series_plot_toolbar.show()
            return

        visibility = self._time_series_toolbar_visibility
        self._time_series_toolbar_visibility = None
        if visibility is not None:
            for toolbar, was_visible in visibility.items():
                toolbar.setVisible(was_visible)
        if self._time_series_plot_toolbar is not None:
            self._time_series_plot_toolbar.hide()

    def _on_preview_tab_changed(self, index: int) -> None:
        self._set_time_series_toolbar_visibility(index == 1)

    def _attach_time_series_tabs(self, tabs: Any) -> None:
        if self._connected_time_series_tabs is not tabs:
            tabs.currentChanged.connect(self._on_preview_tab_changed)
            self._connected_time_series_tabs = tabs
        self._time_series_tabs = tabs
        self._time_series_plot_toolbar = getattr(tabs, "_sphinxsim_toolbar", None)
        self._on_preview_tab_changed(tabs.currentIndex())

    def close(self) -> None:
        plotter = self.plotter
        if plotter is not None:
            try:
                plotter.close()
            except Exception:
                pass
        self._reset_preview_state()

    def show_time_series(
        self, output_dir: str | Path, *, activate: bool = True
    ) -> None:
        """Display saved observer/reduced-quantity series in the persistent Qt window."""
        from sphinxsim.results import (
            AnalysisError,
            read_dat_series,
            resolve_run_data_dir,
        )

        data_dir = resolve_run_data_dir(output_dir)
        series_files = read_dat_series(data_dir)

        try:
            from qtpy import QtWidgets
        except ImportError as exc:
            raise AnalysisError(
                "Interactive time-series plots require the visualization extra and Qt."
            ) from exc

        if self.plotter is None:
            try:
                from pyvistaqt import BackgroundPlotter
            except ImportError as exc:
                raise AnalysisError(
                    "Interactive time-series plots require pyvistaqt; install sphinxsim[visualization]."
                ) from exc
            self._create_workspace_plotter(BackgroundPlotter)

        if not self._using_background_plotter:
            raise AnalysisError(
                "Interactive time-series plots require the Qt-backed persistent preview."
            )

        app_window = getattr(self.plotter, "app_window", None)
        if not isinstance(app_window, QtWidgets.QMainWindow):
            raise AnalysisError("The persistent preview window cannot host a time-series tab.")

        from sphinxsim.visualization.time_series import show_time_series_tab

        current_tab_index = (
            self._time_series_tabs.currentIndex()
            if self._time_series_tabs is not None
            else 0
        )
        self._time_series_tabs = show_time_series_tab(
            app_window,
            series_files,
            self._time_series_tabs,
            toolbar_before=getattr(self.plotter, "default_camera_tool_bar", None),
        )
        if not activate:
            self._time_series_tabs.setCurrentIndex(current_tab_index)
        self._attach_time_series_tabs(self._time_series_tabs)

    def show_time_series_comparison(
        self, series_files: Any, *, overlay_by_variable: bool = False
    ) -> None:
        """Display multiple saved runs' series in the persistent full-size tab."""
        try:
            from qtpy import QtWidgets
        except ImportError as exc:
            from sphinxsim.results import AnalysisError
            raise AnalysisError(
                "Interactive time-series plots require the visualization extra and Qt."
            ) from exc

        if self.plotter is None:
            try:
                from pyvistaqt import BackgroundPlotter
            except ImportError as exc:
                from sphinxsim.results import AnalysisError
                raise AnalysisError(
                    "Interactive time-series plots require pyvistaqt; install sphinxsim[visualization]."
                ) from exc
            self._create_workspace_plotter(BackgroundPlotter)
        if not self._using_background_plotter:
            from sphinxsim.results import AnalysisError
            raise AnalysisError(
                "Interactive time-series plots require the Qt-backed persistent preview."
            )

        app_window = getattr(self.plotter, "app_window", None)
        if not isinstance(app_window, QtWidgets.QMainWindow):
            from sphinxsim.results import AnalysisError
            raise AnalysisError("The persistent preview window cannot host a time-series tab.")

        from sphinxsim.visualization.time_series import show_time_series_tab

        self._time_series_tabs = show_time_series_tab(
            app_window,
            series_files,
            self._time_series_tabs,
            toolbar_before=getattr(self.plotter, "default_camera_tool_bar", None),
            tab_title="Time Series Comparison",
            overlay_by_variable=overlay_by_variable,
        )
        self._attach_time_series_tabs(self._time_series_tabs)

    def replay_saved_run(self, config_path: str | Path, output_dir: str | Path) -> int:
        """Load and play snapshots from one completed, isolated investigation run."""
        from sphinxsim.visualization.preview import _body_colour, proxy_observer_names

        config_path = Path(config_path).resolve(strict=True)
        output_dir = Path(output_dir).resolve(strict=True)
        config = SimulationConfig.model_validate_json(config_path.read_text(encoding="utf-8"))
        body_names = {
            body.name
            for body in (
                *config.fluid_bodies,
                *config.solid_bodies,
                *config.continuum_bodies,
            )
        }
        proxy_names = proxy_observer_names(config)
        names = body_names | proxy_names
        if not names:
            raise ValueError("The selected configuration defines no particle bodies.")
        if not any(output_dir.glob("*.vtp")):
            raise ValueError("The selected run has no saved VTP frames to animate.")

        self._stop_live_refresh()
        self._animation_output_dir = output_dir
        self._animation_particle_body_names = names
        self._animation_proxy_body_names = set(proxy_names)
        self._animation_particle_colours = {
            name: _body_colour(name, config) for name in names
        }
        self._animation_config = config
        self._animation_config_path = config_path
        self._animation_run_completed = True
        self._animation_run_succeeded = True
        self._last_config = config
        self._last_config_path = config_path
        return self.replay_animation()

    def _remove_time_series_tab(self) -> None:
        tabs = self._time_series_tabs
        if tabs is None:
            return

        tab_index = next(
            (
                index
                for index in range(tabs.count())
                if tabs.tabText(index) in ("Time Series", "Time Series Comparison")
            ),
            -1,
        )
        if tab_index < 0:
            return

        self._set_time_series_toolbar_visibility(False)
        if tabs.currentIndex() == tab_index:
            tabs.setCurrentIndex(0)

        toolbar = self._time_series_plot_toolbar
        if toolbar is not None:
            app_window = getattr(self.plotter, "app_window", None)
            if app_window is not None:
                app_window.removeToolBar(toolbar)
            toolbar.hide()
            toolbar.deleteLater()

        tab = tabs.widget(tab_index)
        tabs.removeTab(tab_index)
        tab.deleteLater()
        for attribute in (
            "_sphinxsim_figure",
            "_sphinxsim_canvas",
            "_sphinxsim_toolbar",
        ):
            if hasattr(tabs, attribute):
                delattr(tabs, attribute)
        self._time_series_plot_toolbar = None

    def discard_pending_simulation(self) -> None:
        """Release a simulation retained by ``preview --with-particles``."""
        simulation = self._pending_simulation
        self._pending_simulation = None
        self._pending_initialized = False
        if getattr(simulation, "_is_subprocess_simulation", False) is True:
            simulation.close()
        runtime_config_path = self._pending_runtime_config_path
        self._pending_runtime_config_path = None
        _remove_temporary_file(runtime_config_path, "preview configuration")

    def stop_file_watch(self) -> None:
        """Stop polling a watched configuration file and output directory."""
        timer = self._watch_timer
        self._watch_timer = None
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
        self._watch_config_path = None
        self._watch_config_digest = None
        self._watch_output_dir = None
        self._watch_particle_versions = {}
        self._watch_particle_colours = {}
        self._watch_proxy_body_names = set()
        self._watch_result_catalog = None

    @staticmethod
    def _digest_file(path: Path) -> str | None:
        import hashlib

        try:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return None

    def _update_watch_colours(self, config: SimulationConfig) -> None:
        from sphinxsim.visualization.preview import _body_colour, proxy_observer_names

        bodies = config.fluid_bodies + config.continuum_bodies + config.solid_bodies
        proxy_names = proxy_observer_names(config)
        self._watch_proxy_body_names = set(proxy_names)
        self._watch_particle_colours = {
            name: _body_colour(name, config)
            for name in [body.name for body in bodies] + sorted(proxy_names)
        }

    def check_watched_files(self) -> bool:
        """Poll watched ``config.json`` and ``output_dir`` once; return True if updated."""
        if self._watching_guard:
            return False
        self._watching_guard = True
        changed = False
        try:
            if self._agent_observer is not None and self.plotter is not None:
                try:
                    self._agent_observer.tick()
                    return True
                except Exception:
                    return False

            config_path = self._watch_config_path
            if config_path is not None and config_path.is_file():
                digest = self._digest_file(config_path)
                if digest is not None and digest != self._watch_config_digest:
                    editor = self._json_editor
                    is_dirty = (
                        editor.get("is_dirty")
                        if isinstance(editor, dict)
                        else None
                    )
                    if callable(is_dirty) and is_dirty():
                        status = editor.get("status") if isinstance(editor, dict) else None
                        if status is not None:
                            status.setText(
                                "External change detected on disk. Reload or save when ready."
                            )
                    else:
                        try:
                            from sphinxsim.config.migrations import migrate_legacy_configuration
                            from sphinxsim.runtime.physics import check_config

                            raw = migrate_legacy_configuration(
                                json.loads(config_path.read_text(encoding="utf-8"))
                            )
                            normalized, _ = check_config(raw)
                            updated_cfg = SimulationConfig.model_validate(normalized)
                            self._watch_config_digest = digest
                            self._update_watch_colours(updated_cfg)
                            rc = self.show_or_update(
                                updated_cfg,
                                resolved_config_path=config_path,
                                with_particles=self._watch_with_particles,
                                force=True,
                            )
                            if rc == 0:
                                changed = True
                        except Exception as exc:
                            print(
                                f"⚠️ Watched config {config_path} has errors; retaining last valid scene: {exc}",
                                file=sys.stderr,
                            )
                            self._watch_config_digest = digest

            output_dir = self._watch_output_dir
            if (
                output_dir is not None
                and self.plotter is not None
                and output_dir.exists()
                and self._watch_particle_colours
            ):
                from sphinxsim.visualization.live_particles import refresh_particle_actors

                if self._watch_result_catalog is None:
                    from sphinxsim.results import ResultCatalog

                    self._watch_result_catalog = ResultCatalog()
                if self._particle_time_display is None:
                    from sphinxsim.visualization.particle_time import ParticleTimeDisplay

                    self._particle_time_display = ParticleTimeDisplay(self.plotter)
                before = dict(self._watch_particle_versions)
                refresh_kwargs = (
                    {"proxy_body_names": self._watch_proxy_body_names}
                    if self._watch_proxy_body_names
                    else {}
                )
                refresh_particle_actors(
                    self.plotter,
                    output_dir,
                    self._watch_particle_colours,
                    self._watch_particle_versions,
                    self._watch_result_catalog,
                    self._particle_visibility,
                    self._particle_time_display,
                    **refresh_kwargs,
                )
                if self._watch_particle_versions != before:
                    try:
                        self.plotter.render()
                    except Exception:
                        pass
                    changed = True
            return changed
        finally:
            self._watching_guard = False

    def start_file_watch(
        self,
        config_path: Path,
        *,
        config: SimulationConfig | None = None,
        output_dir: Path | None = None,
        with_particles: bool = False,
        interval_ms: int = 500,
    ) -> bool:
        """Start watching *config_path* and optional *output_dir* for disk updates."""
        self.stop_file_watch()
        self._agent_observer = None
        resolved = Path(config_path).resolve()
        self._watch_config_path = resolved
        self._watch_config_digest = self._digest_file(resolved)
        self._watch_output_dir = Path(output_dir).resolve() if output_dir is not None else None
        self._watch_with_particles = with_particles
        self._watch_particle_versions = {}
        if config is not None:
            self._update_watch_colours(config)
        elif resolved.is_file():
            try:
                from sphinxsim.config.migrations import migrate_legacy_configuration
                from sphinxsim.runtime.physics import check_config

                normalized, _ = check_config(
                    migrate_legacy_configuration(json.loads(resolved.read_text(encoding="utf-8")))
                )
                self._update_watch_colours(SimulationConfig.model_validate(normalized))
            except Exception:
                self._watch_particle_colours = {}

        if self._watch_output_dir is not None and self.plotter is not None:
            self.check_watched_files()

        if not self._using_background_plotter or self.plotter is None:
            return False
        try:
            from qtpy import QtCore
        except ImportError:
            return False
        timer = QtCore.QTimer()
        timer.setInterval(max(100, int(interval_ms)))
        timer.timeout.connect(self.check_watched_files)
        timer.start()
        self._watch_timer = timer
        return True

    def observe_agent_workflow(self, workspace: Path, workflow_id: str) -> int:
        """Observe an AgentCAE workflow directly inside the persistent shell preview."""
        from sphinxsim.visualization.agent_preview import (
            AgentPreviewObserver,
            WorkflowPreviewSource,
        )

        resolved_workspace = Path(workspace).resolve()
        workflow_file = resolved_workspace / "store/workflows" / workflow_id / "workflow.json"
        if not workflow_file.is_file():
            raise ValueError(f"Workflow {workflow_id!r} not found in {resolved_workspace}")
        source = WorkflowPreviewSource(resolved_workspace, workflow_id)

        if self.plotter is None:
            if sys.platform.startswith("linux"):
                os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
            from pyvistaqt import BackgroundPlotter
            from sphinxsim.visualization.particle_visibility import (
                ParticleVisibility,
                install_particle_menu,
            )

            self.plotter = BackgroundPlotter(
                title=f"SPHinXsim - Agent Preview ({workflow_id})",
                show=True,
                shape=(1, 2),
                border=False,
                window_size=(1400, 800),
                app_window_class=_shell_preview_window_class(),
                update_app_icon=False,
            )
            self._using_background_plotter = True
            self._watch_preview_window_close()
            self._particle_visibility = ParticleVisibility(self.plotter)
            self._particle_menu_filter = install_particle_menu(
                self.plotter, self._particle_visibility
            )

        self.stop_file_watch()
        self._stop_live_refresh()
        self._agent_observer = AgentPreviewObserver(
            source, self.plotter, PROJECT_ROOT, self._particle_visibility
        )
        self.check_watched_files()
        if self._using_background_plotter:
            from qtpy import QtCore

            timer = QtCore.QTimer()
            timer.setInterval(750)
            timer.timeout.connect(self.check_watched_files)
            timer.start()
            self._watch_timer = timer
        return 0

    def _stop_live_refresh(
        self,
        *,
        preserve_context: bool = False,
        preserve_replay: bool = False,
    ) -> None:
        timer = self._live_refresh_timer
        self._live_refresh_timer = None
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
        if not preserve_context:
            self._live_output_dir = None
            self._live_particle_body_names = set()
            self._live_proxy_body_names = set()
            self._live_particle_colours = {}
            self._live_particle_versions = {}
        elif not preserve_replay:
            self._live_particle_versions = {}
        self._live_result_catalog = None
        self._live_playback_queue = []
        self._live_replay_mode = False
        if not preserve_replay:
            self._replay_frames = []
            self._replay_index = -1
            if self._replay_toolbar is not None:
                try:
                    self._replay_toolbar.hide()
                    if self._time_series_toolbar_visibility is not None:
                        self._time_series_toolbar_visibility[self._replay_toolbar] = False
                except Exception:
                    pass
        else:
            self._sync_replay_toolbar_ui()

    def _render_replay_snapshot(
        self, sequence: float, body_snapshots: dict[str, Path]
    ) -> bool:
        from sphinxsim.results import promote_surface_cell_data
        from sphinxsim.visualization.live_particles import add_or_update_particle_actor

        updated = False
        for body_name, vtp_path in body_snapshots.items():
            try:
                with warnings.catch_warnings():
                    warnings.filterwarnings("ignore", message=".*vtkXMLPolyDataReader.*")
                    import pyvista as pv

                    mesh = pv.read(str(vtp_path))
            except Exception:
                continue
            if getattr(mesh, "n_points", None) == 0:
                continue
            mesh = promote_surface_cell_data(mesh)
            updated = True
            self._live_particle_versions[body_name] = (str(vtp_path), sequence)
            actor = add_or_update_particle_actor(
                self.plotter,
                body_name,
                mesh,
                self._live_particle_colours.get(body_name),
            )
            generation = vtp_path.stem[len(body_name) + 1 :].startswith("ite_")
            if self._particle_visibility is not None:
                self._particle_visibility.add_actor(
                    body_name, actor, mesh, initialized=not generation
                )
            if body_name not in self._live_proxy_body_names:
                self._update_particle_time(body_name, mesh, generation=generation)
        if updated and self.plotter is not None:
            self.plotter.render()
        return updated

    def _display_replay_frame(self, index: int) -> bool:
        if not self._replay_frames or self.plotter is None:
            return False
        clamped = max(0, min(int(index), len(self._replay_frames) - 1))
        self._replay_index = clamped
        sequence, body_snapshots = self._replay_frames[clamped]
        updated = self._render_replay_snapshot(sequence, body_snapshots)
        self._sync_replay_toolbar_ui()
        return updated

    def _ensure_replay_toolbar(self) -> Any | None:
        if self.plotter is None or not self._using_background_plotter:
            return None
        try:
            from qtpy import QtCore, QtWidgets
        except ImportError:
            return None

        app_window = getattr(self.plotter, "app_window", None)
        if not isinstance(app_window, QtWidgets.QMainWindow):
            return None

        if self._replay_toolbar is None:
            toolbar = QtWidgets.QToolBar("Replay Controls", app_window)
            toolbar.setObjectName("sphinxsim-replay-toolbar")
            toolbar.setMovable(True)
            from sphinxsim.ui.theme import replay_toolbar_stylesheet

            toolbar.setStyleSheet(replay_toolbar_stylesheet())

            mode = QtWidgets.QComboBox(toolbar)
            mode.setObjectName("sphinxsim-replay-mode")
            mode.setToolTip("Choose which particle snapshots to replay")
            mode.addItem("Simulation", False)
            mode.addItem("Particle relaxation", True)
            mode.currentIndexChanged.connect(self._select_replay_mode)
            toolbar.addWidget(mode)

            def _make_btn(
                obj_name: str,
                text: str,
                tooltip: str,
                callback: Callable[..., Any],
                *,
                checkable: bool = False,
            ) -> Any:
                btn = QtWidgets.QToolButton(toolbar)
                btn.setObjectName(obj_name)
                btn.setText(text)
                btn.setToolTip(tooltip)
                btn.setCheckable(checkable)
                if checkable:
                    btn.toggled.connect(callback)
                else:
                    btn.clicked.connect(lambda _checked=False: callback())
                toolbar.addWidget(btn)
                return btn

            first_btn = _make_btn(
                "sphinxsim-replay-first", "|<", "First step", self.replay_first_step
            )
            prev_btn = _make_btn(
                "sphinxsim-replay-prev", "<", "Back step", self.replay_step_backward
            )
            play_btn = QtWidgets.QToolButton(toolbar)
            play_btn.setObjectName("sphinxsim-replay-play-pause")
            play_btn.setText("▶")
            play_btn.setToolTip("Play / Pause")
            play_btn.setCheckable(True)
            play_btn.clicked.connect(lambda _checked=False: self.replay_toggle_play())
            toolbar.addWidget(play_btn)
            next_btn = _make_btn(
                "sphinxsim-replay-next", ">", "Forward step", self.replay_step_forward
            )
            last_btn = _make_btn(
                "sphinxsim-replay-last", ">|", "Last step", self.replay_last_step
            )
            loop_btn = _make_btn(
                "sphinxsim-replay-loop",
                "↻ Loop",
                "Loop playback",
                self.replay_set_loop,
                checkable=True,
            )

            toolbar.addSeparator()
            step_label = QtWidgets.QLabel("Step:", toolbar)
            toolbar.addWidget(step_label)

            slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal, toolbar)
            slider.setObjectName("sphinxsim-replay-slider")
            slider.setMinimumWidth(180)
            slider.setMaximumWidth(320)
            slider.setToolTip("Drag to pick a step")
            slider.valueChanged.connect(self.replay_go_to_step)
            toolbar.addWidget(slider)

            spinbox = QtWidgets.QSpinBox(toolbar)
            spinbox.setObjectName("sphinxsim-replay-step-spinbox")
            spinbox.setKeyboardTracking(False)
            spinbox.setToolTip("Pick step index")
            spinbox.valueChanged.connect(self.replay_go_to_step)
            toolbar.addWidget(spinbox)

            info_label = QtWidgets.QLabel("", toolbar)
            info_label.setObjectName("sphinxsim-replay-frame-info")
            toolbar.addWidget(info_label)

            close_btn = _make_btn(
                "sphinxsim-replay-close",
                "✕",
                "Hide replay controls",
                self._close_replay_toolbar,
            )

            app_window.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, toolbar)
            self._replay_toolbar = toolbar
            self._replay_ui = {
                "mode": mode,
                "first": first_btn,
                "prev": prev_btn,
                "play": play_btn,
                "next": next_btn,
                "last": last_btn,
                "loop": loop_btn,
                "slider": slider,
                "spinbox": spinbox,
                "info": info_label,
                "close": close_btn,
            }

        self._replay_toolbar.show()
        if self._time_series_toolbar_visibility is not None:
            self._time_series_toolbar_visibility[self._replay_toolbar] = True
        self._sync_replay_toolbar_ui()
        if self._time_series_tabs is not None:
            self._on_preview_tab_changed(self._time_series_tabs.currentIndex())
        return self._replay_toolbar

    def _close_replay_toolbar(self) -> None:
        self.replay_pause()
        if self._replay_toolbar is not None:
            self._replay_toolbar.hide()
            if self._time_series_toolbar_visibility is not None:
                self._time_series_toolbar_visibility[self._replay_toolbar] = False

    def _sync_replay_toolbar_ui(self) -> None:
        if self._replay_ui is None:
            return
        try:
            from qtpy import QtCore
        except ImportError:
            return

        total = len(self._replay_frames)
        max_idx = max(0, total - 1)
        has_frame = 0 <= self._replay_index < total
        cur_idx = self._replay_index if has_frame else 0
        playing = bool(self._live_replay_mode)

        ui = self._replay_ui
        mode = ui["mode"]
        with QtCore.QSignalBlocker(mode):
            mode.setCurrentIndex(1 if self._replay_relaxation else 0)
        running = self._live_run_thread is not None and self._live_run_thread.is_alive()
        mode.setEnabled(not running)
        for index, relaxation in enumerate((False, True)):
            item = mode.model().item(index)
            available = relaxation in self._replay_available_modes
            item.setEnabled(available and not running)
            item.setToolTip(
                "" if available else (
                    "No relaxation snapshots available" if relaxation
                    else "Simulation replay requires a completed run and snapshots"
                )
            )
        ui["first"].setEnabled(total > 0 and (not has_frame or cur_idx > 0))
        ui["prev"].setEnabled(total > 0 and cur_idx > 0)
        ui["play"].setEnabled(total > 0)
        ui["next"].setEnabled(total > 0 and (not has_frame or cur_idx < max_idx))
        ui["last"].setEnabled(total > 0 and (not has_frame or cur_idx < max_idx))

        with QtCore.QSignalBlocker(ui["play"]):
            ui["play"].setChecked(playing)
            ui["play"].setText("⏸" if playing else "▶")
            ui["play"].setToolTip("Pause" if playing else "Play")

        with QtCore.QSignalBlocker(ui["loop"]):
            ui["loop"].setChecked(bool(self._replay_loop))

        with QtCore.QSignalBlocker(ui["slider"]):
            ui["slider"].setRange(0, max_idx)
            ui["slider"].setValue(cur_idx)
            ui["slider"].setEnabled(total > 1)

        with QtCore.QSignalBlocker(ui["spinbox"]):
            ui["spinbox"].setRange(0, max_idx)
            ui["spinbox"].setSuffix(f" / {max_idx}")
            ui["spinbox"].setValue(cur_idx)
            ui["spinbox"].setEnabled(total > 1)

        if total > 0 and 0 <= self._replay_index < total:
            seq = self._replay_frames[self._replay_index][0]
            seq_str = str(int(seq)) if float(seq).is_integer() else f"{seq:g}"
            prefix = "ite" if self._replay_relaxation else "frame"
            ui["info"].setText(f"({prefix} {seq_str})")
        else:
            ui["info"].setText("")

    def _select_replay_mode(self, index: int) -> None:
        if self._replay_ui is None or index not in (0, 1):
            return
        relaxation = index == 1
        if relaxation == self._replay_relaxation:
            return
        if self._live_run_thread is not None and self._live_run_thread.is_alive():
            self._sync_replay_toolbar_ui()
            return
        self.replay_pause()
        if self.replay_animation(relaxation=relaxation, _autoplay=False) != 0:
            self._sync_replay_toolbar_ui()
            window = getattr(self.plotter, "app_window", None)
            if window is not None:
                window.statusBar().showMessage(
                    "Replay unavailable; check the shell for details.", 5000
                )
            return
        self.replay_go_to_step(0)

    def replay_pause(self) -> None:
        """Pause active replay playback while keeping the current frame and controls."""
        self._stop_live_refresh(preserve_context=True, preserve_replay=True)

    def replay_play(self) -> int:
        """Start or resume replay playback from the current step."""
        if not self._replay_frames:
            return self.replay_animation(relaxation=self._replay_relaxation)
        if self._live_replay_mode:
            return 0
        try:
            from qtpy import QtCore
        except ImportError as exc:
            print(
                f"❌ Animation replay requires Qt (`pyvistaqt` with `PySide6` or `PyQt5`): {exc}",
                file=sys.stderr,
            )
            return 1

        total = len(self._replay_frames)
        if self._replay_index < 0 or self._replay_index >= total - 1:
            start_idx = 0
        else:
            start_idx = self._replay_index + 1

        self._stop_live_refresh(preserve_context=True, preserve_replay=True)
        self._live_playback_queue = list(self._replay_frames[start_idx:])
        self._live_replay_mode = True
        timer = QtCore.QTimer()
        timer.setInterval(round(1000 / _LIVE_PREVIEW_MAX_FPS))
        timer.timeout.connect(self._refresh_live_particles)
        timer.start()
        self._live_refresh_timer = timer
        self._sync_replay_toolbar_ui()
        return 0

    def replay_toggle_play(self) -> int:
        """Toggle between playing and paused replay states."""
        if self._live_replay_mode:
            self.replay_pause()
            return 0
        return self.replay_play()

    def replay_go_to_step(self, index: int) -> bool:
        """Pause playback and display the requested 0-based replay step."""
        if not self._replay_frames:
            return False
        self.replay_pause()
        return self._display_replay_frame(index)

    def replay_first_step(self) -> bool:
        """Jump to the first available replay step."""
        return self.replay_go_to_step(0)

    def replay_last_step(self) -> bool:
        """Jump to the last available replay step."""
        if not self._replay_frames:
            return False
        return self.replay_go_to_step(len(self._replay_frames) - 1)

    def replay_step_backward(self) -> bool:
        """Step backward by one frame."""
        if not self._replay_frames:
            return False
        cur = self._replay_index if self._replay_index >= 0 else 0
        return self.replay_go_to_step(max(0, cur - 1))

    def replay_step_forward(self) -> bool:
        """Step forward by one frame."""
        if not self._replay_frames:
            return False
        next_idx = 0 if self._replay_index < 0 else min(len(self._replay_frames) - 1, self._replay_index + 1)
        return self.replay_go_to_step(next_idx)

    def replay_set_loop(self, enabled: bool) -> None:
        """Enable or disable looping at the end of replay playback."""
        self._replay_loop = bool(enabled)
        self._sync_replay_toolbar_ui()

    def _refresh_live_particles(self) -> None:
        """Refresh the latest body snapshots or advance an explicitly requested replay."""
        if self.plotter is None or self._live_output_dir is None:
            return

        try:
            import pyvista  # noqa: F401
        except ImportError:
            return

        if not self._live_replay_mode:
            from sphinxsim.visualization.live_particles import refresh_particle_actors

            if self._live_result_catalog is None:
                from sphinxsim.results import ResultCatalog

                self._live_result_catalog = ResultCatalog()
            previous_versions = self._live_particle_versions.copy()
            refresh_kwargs = (
                {"proxy_body_names": self._live_proxy_body_names}
                if self._live_proxy_body_names
                else {}
            )
            refresh_particle_actors(
                self.plotter,
                self._live_output_dir,
                self._live_particle_colours,
                self._live_particle_versions,
                self._live_result_catalog,
                self._particle_visibility,
                self._particle_time_display,
                **refresh_kwargs,
            )
            if self._live_particle_versions != previous_versions:
                self.plotter.render()
            thread = self._live_run_thread
            if thread is not None and not thread.is_alive():
                output_dir = self._live_output_dir
                self._stop_live_refresh()
                self._live_run_thread = None
                if self._animation_run_completed:
                    snapshots = self._replay_snapshots()
                    if not snapshots[False] and snapshots[True]:
                        self.replay_animation(relaxation=True, _autoplay=False)
                    else:
                        self.replay_animation(_autoplay=False)
                if self._animation_run_succeeded and output_dir is not None:
                    from sphinxsim.results import (
                        NoTimeSeriesError,
                        resolve_run_data_dir,
                    )

                    data_dir = resolve_run_data_dir(output_dir)
                    if not any(data_dir.glob("*.dat")):
                        self._remove_time_series_tab()
                    else:
                        try:
                            self.show_time_series(output_dir, activate=False)
                        except NoTimeSeriesError:
                            self._remove_time_series_tab()
                        else:
                            print(f"📈 Showing recorded time series from: {output_dir}")
            return

        if self._live_replay_mode and not self._live_playback_queue:
            if self._replay_loop and self._replay_frames:
                self._live_playback_queue = list(self._replay_frames)
            else:
                self._stop_live_refresh(preserve_context=True, preserve_replay=True)
                return

        sequence, body_snapshots = self._live_playback_queue.pop(0)
        if self._replay_frames:
            self._replay_index = next(
                (i for i, (seq, _) in enumerate(self._replay_frames) if seq == sequence),
                self._replay_index + 1,
            )
        self._render_replay_snapshot(sequence, body_snapshots)
        self._sync_replay_toolbar_ui()

        if self._live_replay_mode and not self._live_playback_queue:
            if self._replay_loop and self._replay_frames:
                self._live_playback_queue = list(self._replay_frames)
            else:
                self._stop_live_refresh(preserve_context=True, preserve_replay=True)
                print("✅ Particle animation replay completed.")

    def _start_live_refresh(self) -> None:
        self._stop_live_refresh(preserve_context=True, preserve_replay=False)
        from sphinxsim.results import ResultCatalog

        self._live_result_catalog = ResultCatalog()
        self._live_playback_queue = []
        self._live_replay_mode = False
        if not self._using_background_plotter or self.plotter is None:
            return
        try:
            from qtpy import QtCore
        except ImportError:
            return
        timer = QtCore.QTimer()
        timer.setInterval(_LIVE_REFRESH_INTERVAL_MS)
        timer.timeout.connect(self._refresh_live_particles)
        timer.start()
        self._live_refresh_timer = timer

    def _replay_snapshots(self) -> dict[bool, dict[float, dict[str, Path]]]:
        snapshots: dict[bool, dict[float, dict[str, Path]]] = {False: {}, True: {}}
        if self._animation_output_dir is None:
            return snapshots
        names = sorted(self._animation_particle_body_names, key=len, reverse=True)
        for vtp_path in self._animation_output_dir.glob("*.vtp"):
            for body_name in names:
                prefix = f"{body_name}_"
                if not vtp_path.stem.startswith(prefix):
                    continue
                suffix = vtp_path.stem[len(prefix):]
                generation = suffix.startswith("ite_")
                try:
                    sequence = float(suffix[4:] if generation else suffix)
                except ValueError:
                    break
                if math.isfinite(sequence):
                    snapshots[generation].setdefault(sequence, {})[body_name] = vtp_path
                break
        return snapshots

    def replay_animation(
        self,
        *,
        relaxation: bool = False,
        _automatic: bool = False,
        _autoplay: bool = True,
    ) -> int:
        """Load simulation or relaxation snapshots and optionally play them at up to 25 FPS."""
        def unavailable(message: str) -> int:
            prefix = "⚠️ Relaxation playback unavailable:" if _automatic else "❌"
            print(f"{prefix} {message}", file=sys.stderr)
            return 1

        thread = self._live_run_thread
        if thread is not None and thread.is_alive():
            return unavailable("Wait for the simulation to finish before replaying.")
        if not relaxation and not self._animation_run_completed:
            return unavailable("Run the simulation before replaying.")
        if self._animation_output_dir is None or not self._animation_particle_body_names:
            return unavailable(
                "No particle animation is available. Run 'run --with-animation', "
                "or run 'preview --with-particles', 'initialize-simulation', "
                "and 'continue-to-run'."
            )
        all_snapshots = self._replay_snapshots()
        snapshots = all_snapshots[relaxation]
        self._replay_available_modes = {
            mode for mode, mode_snapshots in all_snapshots.items()
            if mode_snapshots and (mode or self._animation_run_completed)
        }

        if not snapshots:
            kind = "relaxation" if relaxation else "simulation"
            return unavailable(f"No {kind} particle snapshots found in {self._animation_output_dir}.")

        if self.plotter is None:
            if self._animation_config is None or self._animation_config_path is None:
                return unavailable("The configuration for this particle animation is unavailable.")
            rc = self.show_or_update(
                self._animation_config,
                resolved_config_path=self._animation_config_path,
                with_particles=False,
                force=True,
            )
            if rc != 0:
                return rc
        if not self._using_background_plotter:
            return unavailable("Animation replay requires the Qt-backed persistent preview.")

        try:
            from qtpy import QtCore
        except ImportError as exc:
            return unavailable(
                f"Animation replay requires Qt (`pyvistaqt` with `PySide6` or `PyQt5`): {exc}"
            )

        self._stop_live_refresh()
        self._live_output_dir = self._animation_output_dir
        self._live_particle_body_names = set(self._animation_particle_body_names)
        self._live_proxy_body_names = set(self._animation_proxy_body_names)
        self._live_particle_colours = dict(self._animation_particle_colours)
        self._live_particle_versions = {
            body_name: float("-inf")
            for body_name in self._live_particle_body_names
        }
        frames = [
            (sequence, body_snapshots)
            for sequence, body_snapshots in sorted(snapshots.items())
        ]
        self._replay_frames = frames
        self._replay_relaxation = relaxation
        self._replay_index = -1
        self._live_playback_queue = list(frames) if _autoplay else []
        self._live_replay_mode = _autoplay
        self._ensure_replay_toolbar()
        if not _autoplay:
            self._sync_replay_toolbar_ui()
            print(
                f"ℹ️ Loaded {len(frames)} particle frames. "
                "Press Play to start replay."
            )
            return 0
        timer = QtCore.QTimer()
        timer.setInterval(round(1000 / _LIVE_PREVIEW_MAX_FPS))
        timer.timeout.connect(self._refresh_live_particles)
        timer.start()
        self._live_refresh_timer = timer
        self._sync_replay_toolbar_ui()
        print(
            f"▶️ Replaying {len(self._live_playback_queue)} particle frames "
            f"at up to {_LIVE_PREVIEW_MAX_FPS} FPS."
        )
        return 0

    def initialize_simulation(self) -> int:
        """Build and initialize the retained simulation without running it."""
        simulation = self._pending_simulation
        if simulation is None:
            print(
                "No particle-preview simulation is available. Run 'preview --with-particles' first.",
                file=sys.stderr,
            )
            return 1
        if self._pending_initialized:
            print("Simulation is already initialized. Run 'continue-to-run' to start it.", file=sys.stderr)
            return 1

        self._stop_live_refresh(preserve_context=True)
        try:
            self._animation_run_completed = False
            simulation.buildSimulation()
            print("✅ Simulation built")
            simulation.initializeSimulation()
            print("✅ Simulation initialized")
        except Exception as exc:
            self.discard_pending_simulation()
            try:
                self._mark_trial_finished("failed", error=str(exc)[:500])
            except (OSError, RuntimeError, TypeError, ValueError) as state_exc:
                print(
                    f"❌ Could not record staged trial failure: {state_exc}",
                    file=sys.stderr,
                )
            self._workspace_simulation_state = "Simulation: initialization failed"
            self._sync_workspace_simulation_status()
            print(f"❌ Simulation initialization failed: {exc}", file=sys.stderr)
            return 1

        self._pending_initialized = True
        self._workspace_simulation_state = "Simulation: initialized"
        self._sync_workspace_simulation_status()
        if self.plotter is not None:
            try:
                self._show_initialized_particles()
            except (ImportError, OSError, ValueError, RuntimeError) as exc:
                print(f"❌ Could not display initialized particles: {exc}", file=sys.stderr)
                return 1
        return 0

    def _show_initialized_particles(self) -> None:
        from sphinxsim.results import ResultCatalog, read_particle_mesh
        from sphinxsim.visualization.live_particles import add_or_update_particle_actor

        if self._live_output_dir is None:
            raise RuntimeError("The simulation output directory is unavailable.")
        latest_kwargs = (
            {"allow_missing_time_names": self._live_proxy_body_names}
            if self._live_proxy_body_names
            else {}
        )
        frames = ResultCatalog().latest(
            self._live_output_dir,
            sorted(self._live_particle_body_names),
            **latest_kwargs,
        )
        if not frames:
            raise RuntimeError(f"No initial body-state snapshots found in {self._live_output_dir}.")
        for body_name, frame in frames.items():
            mesh = read_particle_mesh(frame.path)
            actor = add_or_update_particle_actor(
                self.plotter,
                body_name,
                mesh,
                self._live_particle_colours.get(body_name),
            )
            if self._particle_visibility is not None:
                self._particle_visibility.add_actor(body_name, actor, mesh, initialized=True)
            if body_name not in self._live_proxy_body_names:
                self._update_particle_time(body_name, mesh)
        self.plotter.render()

    def _update_particle_time(self, body: str, mesh: Any, *, generation: bool = False) -> None:
        if self._particle_time_display is None:
            from sphinxsim.visualization.particle_time import ParticleTimeDisplay

            self._particle_time_display = ParticleTimeDisplay(self.plotter)
        self._particle_time_display.update(body, mesh, generation=generation)

    def continue_to_run(self) -> int:
        """Run the initialized simulation and refresh the latest particle snapshots."""
        simulation = self._pending_simulation
        if simulation is None or not self._pending_initialized:
            print(
                "No initialized simulation is available. Run 'preview --with-particles' "
                "then 'initialize-simulation' first.",
                file=sys.stderr,
            )
            return 1
        if self._trial_store is not None and self._trial_id is not None:
            try:
                self._mark_trial_finished("running")
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                print(f"❌ Could not start staged trial: {exc}", file=sys.stderr)
                return 1
        runtime_config_path = self._pending_runtime_config_path
        self._pending_simulation = None
        self._pending_runtime_config_path = None
        self._pending_initialized = False
        self._animation_run_succeeded = False
        self._workspace_simulation_state = "Simulation: running"
        self._sync_workspace_simulation_status()
        previous_thread = self._live_run_thread
        run_thread: Thread | None = None
        run_started = False

        try:
            print("\n🚀 Running simulation...")
            self._active_run_simulation = simulation
            self._start_live_refresh()

            def run_simulation() -> None:
                try:
                    simulation.run()
                    if getattr(simulation, "_is_subprocess_simulation", False) is True:
                        simulation.close()
                    _remove_temporary_file(runtime_config_path, "preview configuration")
                except Exception as exc:
                    try:
                        self._mark_trial_finished("failed", error=str(exc))
                    except (OSError, RuntimeError, TypeError, ValueError) as state_exc:
                        print(
                            f"❌ Could not record staged trial failure: {state_exc}",
                            file=sys.stderr,
                        )
                    self._workspace_simulation_state = "Simulation: failed"
                    print(f"❌ Continued run failed: {exc}", file=sys.stderr)
                else:
                    try:
                        self._mark_trial_finished("succeeded")
                    except (OSError, RuntimeError, TypeError, ValueError) as state_exc:
                        self._workspace_simulation_state = "Simulation: failed"
                        print(
                            f"❌ Solver completed, but the staged trial could not be "
                            f"marked successful: {state_exc}",
                            file=sys.stderr,
                        )
                    else:
                        self._animation_run_succeeded = True
                        self._workspace_simulation_state = "Simulation: completed"
                        print("✅ Simulation completed successfully!")
                finally:
                    self._animation_run_completed = True
                    if self._active_run_simulation is simulation:
                        self._active_run_simulation = None
                    if self._live_output_dir is not None:
                        self._watch_output_dir = self._live_output_dir
                    if getattr(simulation, "_is_subprocess_simulation", False) is True:
                        simulation.close()
                    _remove_temporary_file(runtime_config_path, "preview configuration")

            run_thread = Thread(target=run_simulation, daemon=True)
            self._live_run_thread = run_thread
            run_thread.start()
            run_started = True
            print(
                f"ℹ️ Preview checks for the latest body snapshots every "
                f"{_LIVE_REFRESH_INTERVAL_MS} ms."
            )
            return 0
        except Exception as exc:
            print(f"❌ Continued run failed: {exc}", file=sys.stderr)
            return 1
        finally:
            if not run_started:
                try:
                    self._mark_trial_finished(
                        "failed",
                        error="Solver worker could not be started",
                    )
                except (OSError, RuntimeError, TypeError, ValueError) as state_exc:
                    print(
                        f"❌ Could not record staged trial failure: {state_exc}",
                        file=sys.stderr,
                    )
                if self._active_run_simulation is simulation:
                    self._active_run_simulation = None
                if getattr(simulation, "_is_subprocess_simulation", False) is True:
                    simulation.close()
                if self._live_run_thread is run_thread:
                    self._live_run_thread = previous_thread
                _remove_temporary_file(runtime_config_path, "preview configuration")

    def _mark_trial_finished(self, state: str, **details: Any) -> None:
        if self._trial_store is None or self._trial_id is None:
            return
        self._trial_store.transition(self._trial_id, state, **details)

    def pump_ui_events(self) -> None:
        """Keep the persistent preview responsive while shell work blocks."""
        if self.plotter is None:
            return

        try:
            if self._using_background_plotter:
                app = getattr(self.plotter, "app", None)
                if app is not None and hasattr(app, "processEvents"):
                    app.processEvents()
                    return

                try:
                    from PySide6.QtWidgets import QApplication  # type: ignore[import]
                except Exception:
                    try:
                        from PyQt5.QtWidgets import QApplication  # type: ignore[import]
                    except Exception:
                        QApplication = None  # type: ignore[misc,assignment]

                if QApplication is not None:
                    app = QApplication.instance()
                    if app is not None:
                        app.processEvents()
                        return

            if hasattr(self.plotter, "render"):
                self.plotter.render()
        except Exception:
            pass

    @staticmethod
    def _set_label_font_size(actor: Any, size: int) -> bool:
        try:
            mapper = actor.GetMapper()
            if hasattr(mapper, "GetLabelTextProperty"):
                text_prop = mapper.GetLabelTextProperty()
            else:
                connection = mapper.GetInputConnection(0, 0)
                text_prop = connection.GetProducer().GetTextProperty()
            text_prop.SetFontSize(int(size))
            if hasattr(mapper, "Modified"):
                mapper.Modified()
            if hasattr(actor, "Modified"):
                actor.Modified()
            return True
        except Exception:
            return False

    def _rebuild_label_actor(self, entry: dict[str, Any], font_size: int) -> Any | None:
        if self.plotter is None:
            return entry.get("actor")

        actor = entry.get("actor")
        get_visibility = getattr(actor, "GetVisibility", None)
        visible = bool(get_visibility()) if callable(get_visibility) else True
        if actor is not None:
            try:
                self.plotter.remove_actor(actor, render=False)
            except TypeError:
                try:
                    self.plotter.remove_actor(actor)
                except Exception:
                    pass
            except Exception:
                pass

        points = entry.get("points")
        labels = entry.get("labels")
        text_color = entry.get("text_color", "white")
        if not points or not labels:
            return actor

        try:
            new_actor = self.plotter.add_point_labels(
                points,
                labels,
                point_size=0,
                font_size=int(font_size),
                text_color=text_color,
                always_visible=True,
                show_points=False, **entry.get("label_options", {}),
            )
        except Exception:
            return actor

        if new_actor is not None:
            new_actor.SetVisibility(visible)
        if self._preview_visualizer is not None and entry.get("visibility_keys"):
            self._preview_visualizer.replace_visibility_actor(actor, new_actor, *entry["visibility_keys"])
        entry["actor"] = new_actor
        return new_actor

    @staticmethod
    def _set_label_anchor(actor: Any, point: tuple[float, float, float]) -> bool:
        try:
            mapper = actor.GetMapper()
            datasets = []
            get_input = getattr(mapper, "GetInput", None)
            if callable(get_input):
                datasets.append(get_input())
            get_connection = getattr(mapper, "GetInputConnection", None)
            if callable(get_connection):
                connection = get_connection(0, 0)
                producer = connection.GetProducer() if connection is not None else None
                if producer is not None:
                    get_input_data = getattr(producer, "GetInputDataObject", None)
                    if callable(get_input_data):
                        datasets.append(get_input_data(0, 0))
                    get_input = getattr(producer, "GetInput", None)
                    if callable(get_input):
                        datasets.append(get_input())
            for dataset in datasets:
                if dataset is None:
                    continue
                points = dataset.GetPoints()
                if points is None or points.GetNumberOfPoints() == 0:
                    continue
                points.SetPoint(0, *point)
                points.Modified()
                dataset.Modified()
                mapper.Modified()
                actor.Modified()
                return True
        except Exception:
            return False
        return False

    @staticmethod
    def _world_to_display(
        renderer: Any, point: tuple[float, float, float]
    ) -> tuple[float, float, float]:
        renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.0)
        renderer.WorldToDisplay()
        return tuple(float(value) for value in renderer.GetDisplayPoint())

    @staticmethod
    def _display_to_world(
        renderer: Any, x: float, y: float, depth: float
    ) -> tuple[float, float, float]:
        renderer.SetDisplayPoint(float(x), float(y), float(depth))
        renderer.DisplayToWorld()
        world = renderer.GetWorldPoint()
        if len(world) >= 4 and world[3] != 0.0:
            return tuple(float(world[index] / world[3]) for index in range(3))
        return tuple(float(world[index]) for index in range(3))

    def _project_object_bounds(
        self, renderer: Any, bounds: Any
    ) -> tuple[float, float, float, float] | None:
        try:
            values = tuple(float(value) for value in bounds)
        except (TypeError, ValueError):
            return None
        if len(values) != 6 or not all(math.isfinite(value) for value in values):
            return None

        projected = []
        for x in (values[0], values[1]):
            for y in (values[2], values[3]):
                for z in (values[4], values[5]):
                    try:
                        px, py, _ = self._world_to_display(renderer, (x, y, z))
                    except Exception:
                        return None
                    if math.isfinite(px) and math.isfinite(py):
                        projected.append((px, py))
        if not projected:
            return None
        xs, ys = zip(*projected)
        return min(xs), min(ys), max(xs), max(ys)

    def _unproject_within_object_bounds(
        self,
        renderer: Any,
        bounds: Any,
        x: float,
        y: float,
        depth: float,
    ) -> tuple[float, float, float] | None:
        projected_bounds = self._project_object_bounds(renderer, bounds)
        if projected_bounds is None:
            return None
        left, bottom, right, top = projected_bounds
        return self._display_to_world(
            renderer,
            min(max(float(x), left), right),
            min(max(float(y), bottom), top),
            depth,
        )

    def _remove_hover_observer(self) -> None:
        menu = self._annotation_settings_menu
        self._annotation_settings_menu = None
        if menu is not None:
            menu.close()
            menu.deleteLater()
        if self.plotter is not None and hasattr(
            self.plotter, "_sphinxsim_annotation_context_target_at"
        ):
            self.plotter._sphinxsim_annotation_context_target_at = None
        if self._annotation_interaction_filter is not None and self.plotter is not None:
            remove_filter = getattr(self.plotter, "removeEventFilter", None)
            if callable(remove_filter):
                remove_filter(self._annotation_interaction_filter)
        self._annotation_interaction_filter = None
        if self._hover_interactor is not None and self._hover_observer_tag is not None:
            try:
                self._hover_interactor.RemoveObserver(self._hover_observer_tag)
            except Exception:
                pass
        self._hover_interactor = None
        self._hover_observer_tag = None

    def _install_annotation_hover(self, visualizer: Any) -> None:
        self._remove_hover_observer()

        if self.plotter is None:
            return

        # Hover effects are intended for the persistent Qt-backed preview.
        # The plain Plotter fallback can become less responsive under extra
        # interactor callbacks while the shell waits for input.
        if not self._using_background_plotter:
            return

        entries = getattr(visualizer, "annotation_label_actors", None) or []
        pick_paths = getattr(visualizer, "preview_pick_paths", {})
        if not entries and not pick_paths:
            return

        iren_wrapper = getattr(self.plotter, "iren", None)
        interactor = getattr(iren_wrapper, "interactor", None)
        renderer = getattr(self.plotter, "renderer", None)
        if interactor is None or renderer is None:
            return

        try:
            import vtk  # type: ignore[import]
        except Exception:
            return

        try:
            from qtpy import QtCore, QtWidgets
        except Exception:
            QtCore = QtWidgets = None

        config_path = getattr(visualizer, "config_path", None) or self._last_config_path
        session_path = str(Path(config_path).resolve()) if config_path is not None else None
        if self._annotation_ui_state_path != session_path:
            self._annotation_ui_state.clear()
            self._annotation_ui_state_path = session_path

        spec_entries: list[dict[str, Any]] = []
        hover_coordinate = vtk.vtkCoordinate()
        hover_coordinate.SetCoordinateSystemToWorld()

        def _apply_size(spec_index: int, font_size: int) -> None:
            entry = spec_entries[spec_index]
            actor = entry.get("actor")
            if actor is not None and self._set_label_font_size(actor, font_size):
                return

            self._rebuild_label_actor(entry, font_size)

        for entry in entries:
            actor = entry.get("actor") if isinstance(entry, dict) else None
            if actor is None:
                continue
            base_size = int(entry.get("font_size", 8))
            hover_size = max(base_size + 4, 12)
            spec_index = len(spec_entries)
            entry["base_size"] = base_size
            entry["hover_size"] = hover_size
            spec_entries.append(entry)
            state_key = str(entry.get("config_path") or f"annotation:{spec_index}")
            entry["ui_state_key"] = state_key
            state = self._annotation_ui_state.setdefault(state_key, {"visible": True})
            saved_point = state.get("point")
            if (
                entry.get("movable", True)
                and isinstance(saved_point, (tuple, list))
                and len(saved_point) == 3
            ):
                restored_point = tuple(float(value) for value in saved_point)
                try:
                    display_x, display_y, depth = self._world_to_display(
                        renderer, restored_point
                    )
                    clamped_point = self._unproject_within_object_bounds(
                        renderer,
                        entry.get("object_bounds"),
                        display_x,
                        display_y,
                        depth,
                    )
                    if clamped_point is not None:
                        restored_point = clamped_point
                except Exception:
                    pass
                entry["points"] = [restored_point]
                state["point"] = restored_point
                self._set_label_anchor(actor, entry["points"][0])
            set_annotation_visibility = getattr(visualizer, "set_annotation_visibility", None)
            if callable(set_annotation_visibility):
                set_annotation_visibility(actor, state.get("visible", True))
            else:
                set_visibility = getattr(actor, "SetVisibility", None)
                if callable(set_visibility):
                    set_visibility(bool(state.get("visible", True)))
            _apply_size(spec_index, base_size)

        if not spec_entries and not pick_paths:
            return

        active_spec_index: int | None = None

        def _estimate_label_bounds(
            entry: dict[str, Any], dx: float, dy: float
        ) -> tuple[float, float, float, float]:
            labels = entry.get("labels") or []
            text = str(labels[0]) if labels else ""
            lines = text.splitlines() or [text]
            max_chars = max((len(line) for line in lines), default=1)
            font_size = int(entry.get("base_size", 8))
            if active_spec_index is not None and spec_entries[active_spec_index] is entry:
                font_size = int(entry.get("hover_size", font_size))
            width = max(12.0, float(max_chars) * float(font_size) * 0.62 + 8.0)
            height = max(12.0, float(len(lines)) * float(font_size) * 1.35 + 4.0)
            pad = 6.0
            return (dx - pad, dy - pad, dx + width + pad, dy + height + pad)

        def _annotation_at_position(x: float, y: float) -> int | None:
            new_spec_index: int | None = None
            best_inside_score = float("inf")
            best_anchor_distance_sq = float(16 * 16)
            for idx, entry in enumerate(spec_entries):
                actor = entry.get("actor")
                get_visibility = getattr(actor, "GetVisibility", None)
                if callable(get_visibility) and not get_visibility():
                    continue
                points = entry.get("points") or []
                if not points:
                    continue
                anchor = points[0]
                try:
                    hover_coordinate.SetValue(float(anchor[0]), float(anchor[1]), float(anchor[2]))
                    dx, dy = hover_coordinate.GetComputedDisplayValue(renderer)
                except Exception:
                    continue

                left, bottom, right, top = _estimate_label_bounds(entry, float(dx), float(dy))
                if left <= x <= right and bottom <= y <= top:
                    center_x = 0.5 * (left + right)
                    center_y = 0.5 * (bottom + top)
                    inside_score = (center_x - x) ** 2 + (center_y - y) ** 2
                    if inside_score < best_inside_score:
                        best_inside_score = inside_score
                        new_spec_index = idx
                    continue

                if new_spec_index is None:
                    distance_sq = (float(dx) - x) ** 2 + (float(dy) - y) ** 2
                    if distance_sq <= best_anchor_distance_sq:
                        best_anchor_distance_sq = distance_sq
                        new_spec_index = idx
            return new_spec_index

        def _move_annotation(spec_index: int, x: float, y: float) -> None:
            entry = spec_entries[spec_index]
            points = entry.get("points") or []
            if not points:
                return
            anchor = tuple(float(value) for value in points[0])
            try:
                _, _, depth = self._world_to_display(renderer, anchor)
                world_point = self._unproject_within_object_bounds(
                    renderer, entry.get("object_bounds"), x, y, depth
                )
            except Exception:
                return
            if world_point is None:
                return
            entry["points"] = [world_point, *points[1:]]
            state = self._annotation_ui_state[entry["ui_state_key"]]
            state["point"] = world_point
            actor = entry.get("actor")
            if actor is not None and not self._set_label_anchor(actor, world_point):
                self._rebuild_label_actor(
                    entry,
                    int(entry.get("hover_size", 12))
                    if active_spec_index == spec_index
                    else int(entry.get("base_size", 8)),
                )
            try:
                self.plotter.render()
            except Exception:
                pass

        drag_state: dict[str, Any] | None = None
        scene_press: tuple[Any, str] | None = None
        right_press: tuple[Any, str] | None = None
        def _drag_threshold() -> float:
            try:
                threshold = float(QtWidgets.QApplication.startDragDistance())
                return threshold if threshold > 0 else 6.0
            except Exception:
                return 6.0

        def _on_mouse_move(caller: Any, event: Any) -> None:
            nonlocal active_spec_index
            try:
                x, y = interactor.GetEventPosition()
            except Exception:
                return

            new_spec_index = _annotation_at_position(float(x), float(y))
            if new_spec_index == active_spec_index:
                return
            if active_spec_index is not None:
                prev_entry = spec_entries[active_spec_index]
                _apply_size(active_spec_index, int(prev_entry.get("base_size", 8)))
            if new_spec_index is not None:
                next_entry = spec_entries[new_spec_index]
                _apply_size(new_spec_index, int(next_entry.get("hover_size", 12)))
            active_spec_index = new_spec_index

        try:
            tag = interactor.AddObserver("MouseMoveEvent", _on_mouse_move)
        except Exception:
            return
        self._hover_interactor = interactor
        self._hover_observer_tag = tag

        if QtWidgets is None or not isinstance(self.plotter, QtWidgets.QWidget):
            return

        runtime = self
        widget = self.plotter
        from sphinxsim.visualization.particle_visibility import widget_display_coords

        def _display_coords(pos: Any) -> tuple[float, float] | None:
            return widget_display_coords(
                widget, getattr(runtime.plotter, "render_window", None), pos
            )

        def _preview_path_at(pos: Any) -> str | None:
            coords = _display_coords(pos)
            if coords is None:
                return None
            picker = vtk.vtkPropPicker()
            if not picker.Pick(*coords, 0, renderer):
                return None
            actor = picker.GetActor()
            get_visibility = getattr(actor, "GetVisibility", None)
            if callable(get_visibility) and not get_visibility():
                return None
            get_address = getattr(actor, "GetAddressAsString", None)
            if not callable(get_address):
                return None
            return pick_paths.get(get_address(""))

        from sphinxsim.visualization.annotations import (
            annotation_settings_rows,
            parse_annotation_settings_target,
        )

        def _annotation_settings_target_at(pos: Any) -> str | None:
            coords = _display_coords(pos)
            if coords is None:
                return None
            x, y = coords
            pv_controller = (
                getattr(visualizer, "particle_visibility", None)
                or getattr(runtime, "_particle_visibility", None)
            )
            if pv_controller is not None:
                if (
                    pv_controller.body_at(x, y) is not None
                    or pv_controller.scalar_bar_at(x, y) is not None
                ):
                    return None
            spec_index = _annotation_at_position(x, y)
            if spec_index is not None:
                config_path = spec_entries[spec_index].get("config_path")
                if parse_annotation_settings_target(config_path) is not None:
                    return str(config_path)
                return None
            scene_path = _preview_path_at(pos)
            if parse_annotation_settings_target(scene_path) is not None:
                return str(scene_path)
            return None

        def _resolve_annotation_config() -> Any:
            cfg = getattr(visualizer, "config", None) or runtime._last_config
            if cfg is not None:
                return cfg
            editor = runtime._json_editor
            payload_fn = editor.get("payload") if isinstance(editor, dict) else None
            if callable(payload_fn):
                try:
                    return runtime.config_type(**payload_fn())
                except Exception:
                    return None
            return None

        def _show_annotation_settings_menu(config_path: str, global_pos: Any) -> None:
            cfg = _resolve_annotation_config()
            details = annotation_settings_rows(cfg, config_path)
            if details is None:
                return
            title, rows = details
            if runtime._annotation_settings_menu is not None:
                runtime._annotation_settings_menu.close()
                runtime._annotation_settings_menu.deleteLater()
            parent = (
                widget.window()
                if callable(getattr(widget, "window", None))
                else widget
            )
            menu = QtWidgets.QMenu(parent)
            menu.setObjectName("sphinxsim-annotation-settings-menu")
            title_action = menu.addAction(title)
            title_action.setObjectName("sphinxsim-annotation-settings-title")
            title_action.setEnabled(False)
            menu.addSeparator()
            for index, (label, value) in enumerate(rows):
                row_action = menu.addAction(f"{label}: {value}")
                row_action.setObjectName(f"sphinxsim-annotation-settings-row-{index}")
                row_action.setEnabled(False)

            editor = runtime._json_editor
            reveal_path = editor.get("reveal_path") if isinstance(editor, dict) else None
            if callable(reveal_path):
                menu.addSeparator()
                edit_action = menu.addAction("Edit in JSON editor")
                edit_action.setObjectName("sphinxsim-annotation-edit-json")
                can_reveal = editor.get("can_reveal")
                if callable(can_reveal):
                    edit_action.setEnabled(bool(can_reveal()))
                else:
                    tree = editor.get("tree")
                    if tree is not None and hasattr(tree, "isEnabled"):
                        edit_action.setEnabled(bool(tree.isEnabled()))

                def _open_in_editor() -> None:
                    dock = editor.get("dock")
                    if dock is not None:
                        if hasattr(dock, "show"):
                            dock.show()
                        if hasattr(dock, "raise_"):
                            dock.raise_()
                    reveal_path(config_path)

                edit_action.triggered.connect(_open_in_editor)

            runtime._annotation_settings_menu = menu
            menu.popup(global_pos)

        class PreviewInteractionFilter(QtCore.QObject):
            def __init__(self) -> None:
                super().__init__(widget)

            def eventFilter(self, watched: Any, event: Any) -> bool:
                nonlocal drag_state, scene_press, right_press
                event_type = event.type()
                if event_type == QtCore.QEvent.Type.MouseButtonPress:
                    if event.button() == QtCore.Qt.MouseButton.RightButton:
                        target_path = _annotation_settings_target_at(event.pos())
                        right_press = (
                            (event.pos(), target_path)
                            if target_path is not None
                            else None
                        )
                        return False
                    if event.button() == QtCore.Qt.MouseButton.LeftButton:
                        scene_press = None
                    coords = _display_coords(event.pos())
                    if coords is None:
                        return False
                    x, y = coords
                    if event.button() == QtCore.Qt.MouseButton.LeftButton:
                        spec_index = _annotation_at_position(x, y)
                        if spec_index is None:
                            scene_path = _preview_path_at(event.pos())
                            scene_press = (
                                (event.pos(), scene_path)
                                if scene_path is not None
                                else None
                            )
                            return False
                        scene_press = None
                        point = tuple(float(value) for value in spec_entries[spec_index]["points"][0])
                        try:
                            anchor_x, anchor_y, _ = runtime._world_to_display(renderer, point)
                        except Exception:
                            return False
                        drag_state = {
                            "index": spec_index,
                            "start_pos": event.pos(),
                            "grab_offset": (anchor_x - x, anchor_y - y),
                            "movable": bool(
                                spec_entries[spec_index].get("movable", True)
                            ),
                            "active": False,
                        }
                        return True
                elif event_type == QtCore.QEvent.Type.MouseMove and drag_state is not None:
                    if not drag_state["active"] and (
                        event.pos() - drag_state["start_pos"]
                    ).manhattanLength() > _drag_threshold():
                        drag_state["active"] = True
                    if drag_state["active"]:
                        coords = _display_coords(event.pos())
                        if coords is not None:
                            x, y = coords
                            offset_x, offset_y = drag_state["grab_offset"]
                            if drag_state["movable"]:
                                _move_annotation(
                                    int(drag_state["index"]),
                                    x + offset_x,
                                    y + offset_y,
                                )
                    return True
                elif event_type == QtCore.QEvent.Type.MouseButtonRelease:
                    if event.button() == QtCore.Qt.MouseButton.LeftButton and drag_state is not None:
                        scene_press = None
                        state = drag_state
                        drag_state = None
                        distance = (
                            event.pos() - state["start_pos"]
                        ).manhattanLength()
                        moved = state["active"] or distance > _drag_threshold()
                        coords = _display_coords(event.pos())
                        if moved and coords is not None and state["movable"]:
                            x, y = coords
                            offset_x, offset_y = state["grab_offset"]
                            _move_annotation(
                                int(state["index"]),
                                x + offset_x,
                                y + offset_y,
                            )
                        elif not moved:
                            entry = spec_entries[int(state["index"])]
                            config_path = entry.get("config_path")
                            editor = runtime._json_editor
                            reveal_path = (
                                editor.get("reveal_path")
                                if isinstance(editor, dict)
                                else None
                            )
                            if config_path and callable(reveal_path):
                                reveal_path(config_path)
                        return True
                    if (
                        event.button() == QtCore.Qt.MouseButton.LeftButton
                        and scene_press is not None
                    ):
                        start_pos, start_path = scene_press
                        scene_press = None
                        if (
                            start_path == _preview_path_at(event.pos())
                            and (event.pos() - start_pos).manhattanLength()
                            <= _drag_threshold()
                        ):
                            editor = runtime._json_editor
                            reveal_path = (
                                editor.get("reveal_path")
                                if isinstance(editor, dict)
                                else None
                            )
                            if callable(reveal_path):
                                reveal_path(start_path)
                    if (
                        event.button() == QtCore.Qt.MouseButton.RightButton
                        and right_press is not None
                    ):
                        start_pos, start_path = right_press
                        right_press = None
                        if (
                            start_path == _annotation_settings_target_at(event.pos())
                            and (event.pos() - start_pos).manhattanLength()
                            <= _drag_threshold()
                        ):
                            global_pos = widget.mapToGlobal(event.pos())
                            QtCore.QTimer.singleShot(
                                0,
                                lambda path=start_path, pos=global_pos: _show_annotation_settings_menu(
                                    path, pos
                                ),
                            )
                return False

        self.plotter._sphinxsim_annotation_context_target_at = (
            _annotation_settings_target_at
        )
        self._annotation_interaction_filter = PreviewInteractionFilter()
        self.plotter.installEventFilter(self._annotation_interaction_filter)

    def _is_unchanged(
        self,
        config: SimulationConfig,
        *,
        resolved_config_path: Path,
        with_particles: bool,
    ) -> bool:
        payload = {
            "config": config.model_dump(exclude_none=True),
            "config_path": str(resolved_config_path.resolve()),
            "with_particles": with_particles,
        }
        signature = json.dumps(payload, sort_keys=True)
        unchanged = not with_particles and signature == self.last_signature
        self.last_signature = signature
        return unchanged

    def _workspace_dialog_dir(self) -> Path:
        if self._project_dir is not None and self._project_dir.is_dir():
            return self._project_dir
        if self._last_config_path is not None and self._last_config_path.parent.is_dir():
            return self._last_config_path.parent
        if self._preview_path is not None and self._preview_path.parent.is_dir():
            return self._preview_path.parent
        return Path.cwd()

    def _parse_config_file(self, path: Path) -> SimulationConfig:
        from sphinxsim.config.migrations import migrate_legacy_configuration

        payload = json.loads(path.read_text(encoding="utf-8"))
        migrated = migrate_legacy_configuration(payload)
        return self.config_type(**migrated)

    def _resolve_project_config_file(self, folder: Path) -> Path | None:
        from qtpy import QtWidgets

        resolved_dir = Path(folder).resolve()
        default_config = resolved_dir / "config.json"
        if default_config.is_file():
            return default_config

        json_files = sorted(p for p in resolved_dir.glob("*.json") if p.is_file())
        parent = getattr(self.plotter, "app_window", None)
        if not json_files:
            QtWidgets.QMessageBox.warning(
                parent,
                "Open Project Folder",
                f"No JSON configuration file was found in:\n{resolved_dir}",
            )
            return None
        if len(json_files) == 1:
            return json_files[0]

        valid_configs: list[Path] = []
        for candidate in json_files:
            try:
                self._parse_config_file(candidate)
            except (OSError, ValueError, TypeError):
                continue
            valid_configs.append(candidate)
        if len(valid_configs) == 1:
            return valid_configs[0]

        chosen_file, _ = QtWidgets.QFileDialog.getOpenFileName(
            parent,
            "Select Simulation Configuration",
            str(resolved_dir),
            "JSON (*.json)",
        )
        return Path(chosen_file).resolve() if chosen_file else None

    def _open_config_file(self, config_path: Path) -> int:
        from qtpy import QtWidgets

        resolved_path = Path(config_path).resolve()
        parent = getattr(self.plotter, "app_window", None)
        try:
            config = self._parse_config_file(resolved_path)
        except (OSError, ValueError, TypeError) as exc:
            message = f"Could not load configuration {resolved_path.name}: {exc}"
            editor = self._json_editor if isinstance(self._json_editor, dict) else None
            status = editor.get("status") if editor is not None else None
            if status is not None:
                status.setText(message)
            QtWidgets.QMessageBox.warning(
                parent,
                "Open Configuration Error",
                f"Could not load {resolved_path}:\n{exc}",
            )
            print(f"❌ {message}", file=sys.stderr)
            return 1

        previous_path = self._preview_path
        rc = self.show_or_update(
            config,
            resolved_config_path=resolved_path,
            with_particles=False,
            force=True,
        )
        if self._preview_refresh_cancelled:
            return 0
        if rc == 0:
            if previous_path is not None and previous_path != resolved_path:
                self.stop_file_watch()
                self._close_replay_toolbar()
                self._remove_time_series_tab()
                self._animation_output_dir = None
                self._animation_particle_body_names = set()
                self._animation_proxy_body_names = set()
                self._animation_particle_colours = {}
                self._animation_config = None
                self._animation_config_path = None
                self._animation_run_completed = False
                self._animation_run_succeeded = False
            if callable(self._on_config_opened):
                self._on_config_opened(resolved_path)
            self._update_workspace_menu_actions()
        return rc

    def _open_project_folder_dialog(self) -> int:
        from qtpy import QtWidgets

        parent = getattr(self.plotter, "app_window", None)
        chosen_dir = QtWidgets.QFileDialog.getExistingDirectory(
            parent,
            "Open Project Folder",
            str(self._workspace_dialog_dir()),
        )
        if not chosen_dir:
            return 0
        resolved_dir = Path(chosen_dir).resolve()
        config_file = self._resolve_project_config_file(resolved_dir)
        if config_file is None:
            return 1
        self._project_dir = resolved_dir
        return self._open_config_file(config_file)

    def _open_config_dialog(self) -> int:
        from qtpy import QtWidgets

        parent = getattr(self.plotter, "app_window", None)
        chosen_file, _ = QtWidgets.QFileDialog.getOpenFileName(
            parent,
            "Open Configuration",
            str(self._workspace_dialog_dir()),
            "JSON (*.json)",
        )
        if not chosen_file:
            return 0
        resolved_file = Path(chosen_file).resolve()
        self._project_dir = resolved_file.parent
        return self._open_config_file(resolved_file)

    def _save_configuration_from_menu(self) -> None:
        editor = self._json_editor if isinstance(self._json_editor, dict) else None
        shortcut = editor.get("shortcut") if editor is not None else None
        if shortcut is not None:
            shortcut.activated.emit()

    def _reload_configuration_from_menu(self) -> None:
        editor = self._json_editor if isinstance(self._json_editor, dict) else None
        settings_actions = editor.get("settings_actions", {}) if editor is not None else {}
        reload_action = settings_actions.get("reload")
        if reload_action is not None:
            reload_action.trigger()

    def _save_screenshot_from_menu(self) -> int:
        from qtpy import QtWidgets

        if self.plotter is None:
            return 1
        parent = getattr(self.plotter, "app_window", None)
        default_name = (
            f"{self._last_config_path.stem}_preview.png"
            if self._last_config_path is not None
            else "preview.png"
        )
        chosen_file, _ = QtWidgets.QFileDialog.getSaveFileName(
            parent,
            "Save Screenshot",
            str(self._workspace_dialog_dir() / default_name),
            "PNG (*.png)",
        )
        if not chosen_file:
            return 0
        try:
            if self._time_series_tabs is not None and self._time_series_tabs.currentIndex() == 1:
                widget = self._time_series_tabs.currentWidget()
                pixmap = widget.grab() if widget is not None else None
                if pixmap is None or pixmap.isNull() or not pixmap.save(chosen_file, "PNG"):
                    raise RuntimeError("Unable to save time-series screenshot.")
            else:
                self.plotter.screenshot(chosen_file)
            return 0
        except Exception as exc:
            QtWidgets.QMessageBox.warning(parent, "Save Screenshot Error", str(exc))
            return 1

    def _toggle_properties_dock(self, visible: bool | None = None) -> None:
        editor = self._json_editor if isinstance(self._json_editor, dict) else None
        dock = editor.get("dock") if editor is not None else None
        if dock is not None:
            target = (not dock.isVisible()) if visible is None else bool(visible)
            dock.setVisible(target)

    def _reset_workspace_layout(self) -> None:
        app_window = getattr(self.plotter, "app_window", None)
        editor = self._json_editor if isinstance(self._json_editor, dict) else None
        dock = editor.get("dock") if editor is not None else None
        if app_window is not None and dock is not None:
            try:
                from qtpy import QtCore

                dock.setFloating(False)
                app_window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
                dock.setVisible(True)
                app_window.resizeDocks([dock], [360], QtCore.Qt.Orientation.Horizontal)
            except Exception:
                pass
        reset_camera = getattr(self.plotter, "reset_camera", None)
        if callable(reset_camera):
            try:
                reset_camera()
            except Exception:
                pass
        self._update_workspace_menu_actions()

    def _reset_workspace_settings(self) -> None:
        from sphinxsim.ui.theme import DEFAULT_THEME, clear_saved_theme_preference

        clear_saved_theme_preference()
        self.apply_theme(DEFAULT_THEME, persist=False)
        self._reset_workspace_layout()

    def set_workspace_status(self, section: str, message: str) -> None:
        """Update one persistent status segment in the shell workspace status bar."""
        if section not in self._workspace_status_parts:
            raise ValueError(f"Unknown workspace status section: {section}")
        self._workspace_status_parts[section] = message
        combined = "   |   ".join(
            message for message in self._workspace_status_parts.values() if message
        )
        if combined == self._last_workspace_status_message:
            return
        self._last_workspace_status_message = combined
        app_window = getattr(self.plotter, "app_window", None)
        if app_window is None:
            return
        status_bar = getattr(app_window, "statusBar", None)
        if callable(status_bar):
            status_bar().showMessage(combined)

    def _sync_workspace_simulation_status(self) -> None:
        self.set_workspace_status("simulation", self._workspace_simulation_state)

    def _update_workspace_menu_actions(self) -> None:
        editor = self._json_editor if isinstance(self._json_editor, dict) else None
        has_editor = editor is not None
        settings_actions = editor.get("settings_actions", {}) if editor is not None else {}
        if "save" in self._workspace_menu_actions:
            self._workspace_menu_actions["save"].setEnabled(has_editor)
        if "reload" in self._workspace_menu_actions:
            self._workspace_menu_actions["reload"].setEnabled("reload" in settings_actions)
        if "screenshot" in self._workspace_menu_actions:
            self._workspace_menu_actions["screenshot"].setEnabled(self.plotter is not None)
        for key in ("preview", "particles", "run", "initialize"):
            action = self._workspace_menu_actions.get(key)
            if action is None:
                continue
            enabled = self._workspace_menu_actions.get(f"{key}_enabled")
            action.setEnabled(bool(enabled()) if callable(enabled) else has_editor)
        for key in ("render", "fluid-render", "vtk-animation", "cycles-animation", "cycles-bundle"):
            action = self._workspace_menu_actions.get(key)
            if action is None:
                continue
            enabled = self._workspace_menu_actions.get(f"{key}_enabled")
            action.setEnabled(bool(enabled()) if callable(enabled) else has_editor)
        properties_action = self._workspace_menu_actions.get("properties")
        if properties_action is not None:
            properties_action.setEnabled(has_editor)
        setting_properties_action = self._workspace_menu_actions.get("setting_properties")
        if setting_properties_action is not None:
            dock = editor.get("dock") if editor is not None else None
            setting_properties_action.setEnabled(dock is not None)
            setting_properties_action.setChecked(bool(dock is not None and dock.isVisible()))
        theme_actions = self._workspace_menu_actions.get("theme_actions") or {}
        if theme_actions:
            from sphinxsim.ui.theme import get_theme_name

            active_theme = get_theme_name()
            for theme_key, action in theme_actions.items():
                action.setChecked(theme_key == active_theme)

    def _install_workspace_menu_bar(self) -> None:
        app_window = getattr(self.plotter, "app_window", None)
        menu_bar_fn = getattr(app_window, "menuBar", None)
        if app_window is None or not callable(menu_bar_fn):
            return
        try:
            from qtpy import QtWidgets
        except ImportError:
            return

        menu_bar = menu_bar_fn()
        if not isinstance(menu_bar, QtWidgets.QMenuBar):
            return
        if (
            menu_bar.findChild(QtWidgets.QMenu, "sphinxsim-menu-simulation") is not None
            and menu_bar.findChild(QtWidgets.QMenu, "sphinxsim-menu-setting") is not None
            and len(menu_bar.actions()) == 4
        ):
            self._update_workspace_menu_actions()
            return

        menu_bar.clear()
        from sphinxsim.ui.theme import install_integrated_title_bar

        install_integrated_title_bar(app_window)
        menu_state: dict[str, Any] = {}
        simulation_menu = menu_bar.addMenu("Simulation")
        simulation_menu.setObjectName("sphinxsim-menu-simulation")
        project_menu = simulation_menu.addMenu("Project")
        project_menu.setObjectName("sphinxsim-menu-project")
        open_project_action = project_menu.addAction("Open Project Folder…")
        open_project_action.setObjectName("sphinxsim-action-open-project")
        open_project_action.triggered.connect(lambda _checked=False: self._open_project_folder_dialog())
        open_config_action = project_menu.addAction("Open Configuration…")
        open_config_action.setObjectName("sphinxsim-action-open-config")
        open_config_action.triggered.connect(lambda _checked=False: self._open_config_dialog())

        preview_menu = simulation_menu.addMenu("Preview")
        preview_menu.setObjectName("sphinxsim-menu-preview")
        preview_actions = {}
        for key, label, callback, enabled in self._preview_menu_actions():
            action = preview_menu.addAction(label)
            action.setObjectName(f"sphinxsim-action-{key}")
            action.triggered.connect(lambda _checked=False, fn=callback: fn())
            preview_actions[key] = action
            menu_state[f"{'preview' if key == 'with-geometry' else 'particles'}_enabled"] = enabled

        run_menu = simulation_menu.addMenu("Run Simulation")
        run_menu.setObjectName("sphinxsim-menu-run")
        run_actions = {}
        for key, label, callback, enabled in self._simulation_properties_actions():
            action = run_menu.addAction(label)
            action.setObjectName(f"sphinxsim-action-{key}")
            action.triggered.connect(lambda _checked=False, fn=callback: fn())
            run_actions[key] = action
            action_key = "run" if key == "run" else "initialize"
            menu_state[f"{action_key}_enabled"] = enabled

        render_menu = simulation_menu.addMenu("Render")
        render_menu.setObjectName("sphinxsim-menu-render")
        render_actions = {}
        render_key_mapping = {
            "cycles-render": "render",
            "cycles-fluid-surface": "fluid-render",
            "vtk-animation": "vtk-animation",
            "cycles-animation": "cycles-animation",
            "cycles-export-bundle": "cycles-bundle",
        }
        for key, label, callback, enabled in self._render_menu_actions():
            action = render_menu.addAction(label)
            action.setObjectName(f"sphinxsim-action-{key}")
            action.triggered.connect(lambda _checked=False, fn=callback: fn())
            render_actions[key] = action
            menu_state[f"{render_key_mapping[key]}_enabled"] = enabled

        configuration_menu = simulation_menu.addMenu("Configuration")
        configuration_menu.setObjectName("sphinxsim-menu-configuration")
        save_action = configuration_menu.addAction("Save Configuration")
        save_action.setObjectName("sphinxsim-action-save")
        save_action.triggered.connect(lambda _checked=False: self._save_configuration_from_menu())
        reload_action = configuration_menu.addAction("Reload Configuration")
        reload_action.setObjectName("sphinxsim-action-reload")
        reload_action.triggered.connect(lambda _checked=False: self._reload_configuration_from_menu())

        view_menu = simulation_menu.addMenu("View")
        view_menu.setObjectName("sphinxsim-menu-view")
        properties_action = view_menu.addAction("Properties")
        properties_action.setObjectName("sphinxsim-action-properties")
        properties_action.triggered.connect(
            lambda _checked=False: self._toggle_properties_dock()
        )
        fit_action = view_menu.addAction("Fit Model")
        fit_action.setObjectName("sphinxsim-action-fit")
        fit_action.triggered.connect(lambda _checked=False: self.plotter.reset_camera())
        screenshot_action = view_menu.addAction("Save Screenshot…")
        screenshot_action.setObjectName("sphinxsim-action-screenshot")
        screenshot_action.triggered.connect(lambda _checked=False: self._save_screenshot_from_menu())
        exit_action = simulation_menu.addAction("Exit")
        exit_action.setObjectName("sphinxsim-action-exit")

        def exit_workspace(_checked: bool = False) -> None:
            if app_window.close():
                self._shell_exit_requested = True

        exit_action.triggered.connect(exit_workspace)

        investigation_menu = menu_bar.addMenu("Investigation")
        investigation_menu.setObjectName("sphinxsim-menu-investigation")
        investigation_labels = (
            ("new", "New investigation…"),
            ("open", "Open investigation…"),
            ("return-to-case", "Return to current configuration"),
            ("add-run", "Add current configuration as run"),
            ("manage-runs", "Manage runs…"),
            ("compare-runs", "Compare runs…"),
            ("animate-run", "Animate run…"),
            ("compare-series", "Compare time series…"),
            ("export", "Export investigation…"),
        )
        investigation_actions = {}
        for key, label in investigation_labels:
            action = investigation_menu.addAction(label)
            action.setObjectName(f"sphinxsim-action-investigation-{key}")
            action.triggered.connect(
                lambda _checked=False, action_key=key: (
                    self._shell_investigation_action_callback(action_key)
                    if self._shell_investigation_action_callback is not None
                    else None
                )
            )
            investigation_actions[key] = action

        setting_menu = menu_bar.addMenu("Setting")
        setting_menu.setObjectName("sphinxsim-menu-setting")
        from sphinxsim.ui.theme import get_theme_name

        theme_menu = setting_menu.addMenu("Theme")
        theme_menu.setObjectName("sphinxsim-menu-theme")
        theme_group = QtWidgets.QActionGroup(theme_menu) if hasattr(QtWidgets, "QActionGroup") else None
        if theme_group is None:
            from qtpy import QtGui

            theme_group = QtGui.QActionGroup(theme_menu)
        theme_group.setExclusive(True)
        current_theme = get_theme_name()
        theme_actions = {}
        for theme_key, label in (("dark", "Dark"), ("light", "Light")):
            theme_action = theme_menu.addAction(label)
            theme_action.setObjectName(f"sphinxsim-action-theme-{theme_key}")
            theme_action.setCheckable(True)
            theme_action.setChecked(theme_key == current_theme)
            theme_action.triggered.connect(
                lambda _checked=False, selected=theme_key: self.apply_theme(
                    selected, persist=True
                )
            )
            theme_group.addAction(theme_action)
            theme_actions[theme_key] = theme_action
        setting_menu.addSeparator()
        setting_properties_action = setting_menu.addAction("Properties Panel")
        setting_properties_action.setObjectName("sphinxsim-action-setting-properties")
        setting_properties_action.setCheckable(True)
        setting_properties_action.triggered.connect(
            lambda checked=False: self._toggle_properties_dock(checked)
        )
        reset_layout_action = setting_menu.addAction("Reset Window Layout")
        reset_layout_action.setObjectName("sphinxsim-action-setting-reset-layout")
        reset_layout_action.triggered.connect(
            lambda _checked=False: self._reset_workspace_layout()
        )
        setting_menu.addSeparator()
        reset_settings_action = setting_menu.addAction("Reset Settings to Defaults")
        reset_settings_action.setObjectName("sphinxsim-action-setting-reset-defaults")
        reset_settings_action.triggered.connect(
            lambda _checked=False: self._reset_workspace_settings()
        )

        help_menu = menu_bar.addMenu("Help")
        help_menu.setObjectName("sphinxsim-menu-help")
        help_action = help_menu.addAction("About SPHinXsim")
        help_action.setObjectName("sphinxsim-action-help")
        help_action.triggered.connect(
            lambda _checked=False: QtWidgets.QMessageBox.about(
                app_window,
                "About SPHinXsim",
                "SPHinXsim interactive simulation workspace.",
            )
        )

        self._workspace_menu_actions = {
            "open_project": open_project_action,
            "open_config": open_config_action,
            "save": save_action,
            "reload": reload_action,
            "screenshot": screenshot_action,
            "exit": exit_action,
            "preview": preview_actions.get("with-geometry"),
            "particles": preview_actions.get("with-particles"),
            "run": run_actions.get("run"),
            "initialize": run_actions.get("initialize-only"),
            "render": render_actions.get("cycles-render"),
            "fluid-render": render_actions.get("cycles-fluid-surface"),
            "vtk-animation": render_actions.get("vtk-animation"),
            "cycles-animation": render_actions.get("cycles-animation"),
            "cycles-bundle": render_actions.get("cycles-export-bundle"),
            "investigation": investigation_actions,
            "properties": properties_action,
            "setting_properties": setting_properties_action,
            "reset_layout": reset_layout_action,
            "reset_settings": reset_settings_action,
            "theme_actions": theme_actions,
            **menu_state,
        }
        for menu in (
            simulation_menu, preview_menu, run_menu, render_menu,
            configuration_menu, view_menu, investigation_menu, setting_menu,
            theme_menu,
        ):
            menu.aboutToShow.connect(self._update_workspace_menu_actions)
        if self._workspace_status_timer is None:
            from qtpy import QtCore

            self._workspace_status_timer = QtCore.QTimer(app_window)
            self._workspace_status_timer.setInterval(500)
            self._workspace_status_timer.timeout.connect(
                self._sync_workspace_simulation_status
            )
            self._workspace_status_timer.start()
        self._update_workspace_menu_actions()
        self._sync_workspace_simulation_status()

    def _create_workspace_plotter(self, background_plotter_cls: Any) -> Any:
        self.plotter = background_plotter_cls(
            title="SPHinXsim - Simulation Workspace",
            show=True,
            shape=(1, 1),
            border=False,
            window_size=(1400, 800),
            menu_bar=False,
            editor=False,
            app_window_class=_shell_preview_window_class(),
            # Avoid loading pyvistaqt's bundled PNG icon, whose invalid ICC
            # metadata causes noisy libpng warnings on some Windows builds.
            update_app_icon=False,
        )
        self._using_background_plotter = True
        self._watch_preview_window_close()
        apply_workspace_window_theme(getattr(self.plotter, "app_window", None))
        self._install_workspace_menu_bar()
        return self.plotter

    def apply_theme(self, theme: str | None = None, *, persist: bool = False) -> None:
        """Apply *theme* across the workspace window, editor, replay toolbar, tabs, and viewport."""
        from sphinxsim.ui.theme import (
            apply_viewport_theme,
            get_theme,
            replay_toolbar_stylesheet,
            save_theme_preference,
            set_theme,
            viewport_label_colors,
        )

        tokens = set_theme(theme) if theme is not None else set_theme("dark")
        if persist:
            save_theme_preference(tokens.name)
        app_window = getattr(self.plotter, "app_window", None)
        apply_workspace_window_theme(app_window, tokens.name)
        if self._json_editor is not None:
            editor_apply = self._json_editor.get("apply_theme")
            if callable(editor_apply):
                editor_apply(tokens.name)
        if self._replay_toolbar is not None:
            self._replay_toolbar.setStyleSheet(replay_toolbar_stylesheet(tokens))
        if app_window is not None:
            central = app_window.centralWidget()
            tabs_apply = getattr(central, "_sphinxsim_apply_theme", None)
            if callable(tabs_apply):
                tabs_apply(tokens.name)
        visualizer = getattr(self, "_preview_visualizer", None)
        if visualizer is not None and self.plotter is not None:
            for entry in getattr(visualizer, "_annotation_label_actors", ()):
                role = entry.get("theme_role")
                if role is None:
                    path = entry.get("config_path") or ""
                    if path == "gravity":
                        role = "gravity"
                    elif path.startswith("observers"):
                        role = "observer"
                    elif "constraints" in path:
                        role = "constraint"
                    elif "oriented_boxes" in path:
                        role = "box"
                    else:
                        role = "body"
                text_color, bg_color = viewport_label_colors(tokens, role)
                entry["text_color"] = text_color
                options = dict(entry.get("label_options") or {})
                options["shape_color"] = bg_color
                options["background_color"] = bg_color
                entry["label_options"] = options
                self._rebuild_label_actor(entry, int(entry.get("font_size", 9)))
            domain_actor = getattr(visualizer, "_domain_actor", None)
            if domain_actor is not None:
                try:
                    domain_actor.GetProperty().SetColor(*tokens.viewport_domain_color)
                except Exception:
                    pass
            renderers = getattr(self.plotter, "renderers", None)
            if renderers is not None and len(renderers) >= 2:
                try:
                    actors_map = getattr(renderers[1], "actors", None) or {}
                    for actor_name in ("preview-sidebar-title", "preview-sidebar-content"):
                        text_actor = actors_map.get(actor_name)
                        if text_actor is not None and hasattr(text_actor, "GetTextProperty"):
                            text_actor.GetTextProperty().SetColor(*tokens.viewport_text_color)
                except Exception:
                    pass
            visibility = getattr(self, "_particle_visibility", None)
            legend_entries = getattr(visualizer, "_legend_entries", None)
            if visibility is not None and getattr(visibility, "bodies", None):
                try:
                    visibility._update_legend()
                    visualizer.legend_actor = visibility.legend
                except Exception:
                    pass
            elif legend_entries:
                try:
                    from sphinxsim.visualization.preview import _draw_legend

                    self.plotter.subplot(0, 0)
                    remove_legend = getattr(self.plotter, "remove_legend", None)
                    if callable(remove_legend):
                        remove_legend()
                    visualizer.legend_actor = _draw_legend(
                        self.plotter, legend_entries, theme=tokens.name
                    )
                except Exception:
                    pass
            elif getattr(visualizer, "legend_actor", None) is not None:
                legend = visualizer.legend_actor
                try:
                    legend.SetBackgroundColor(*tokens.viewport_sidebar_bg)
                except Exception:
                    pass
                try:
                    legend.GetEntryTextProperty().SetColor(*tokens.viewport_text_color)
                except Exception:
                    pass
            try:
                self.plotter.subplot(0, 0)
            except Exception:
                pass
            try:
                show_grid = getattr(visualizer, "_show_grid", None)
                if callable(show_grid):
                    show_grid(self.plotter, tokens.viewport_axis_color)
                else:
                    self.plotter.show_grid(
                        font_size=10, color=tokens.viewport_axis_color, bold=False
                    )
            except Exception:
                pass
        apply_viewport_theme(self.plotter, tokens)
        menu_actions = getattr(self, "_workspace_menu_actions", None) or {}
        for theme_key, action in (menu_actions.get("theme_actions") or {}).items():
            action.setChecked(theme_key == tokens.name)

    def open_workspace(self) -> int:
        """Open the empty Simulation Workspace Qt window ready to load a project."""
        if self.plotter is not None:
            if self._using_background_plotter:
                self._install_workspace_menu_bar()
            return 0

        if sys.platform.startswith("linux"):
            os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
        from sphinxsim.ui.theme import (
            THEME_ENV_VAR,
            get_theme_name,
            load_saved_theme,
            set_theme,
        )

        if not os.environ.get(THEME_ENV_VAR, "").strip():
            set_theme(load_saved_theme(get_theme_name()))
        try:
            import pyvista as _pv  # noqa: F401
            from pyvistaqt import BackgroundPlotter  # type: ignore[import]
        except Exception:
            return 1

        try:
            self._create_workspace_plotter(BackgroundPlotter)
        except Exception:
            self.plotter = None
            self._using_background_plotter = False
            return 1

        from sphinxsim.ui.theme import get_theme

        set_bg = getattr(self.plotter, "set_background", None)
        if callable(set_bg):
            try:
                set_bg(get_theme().viewport_main_bg)
            except Exception:
                pass
        app_window = getattr(self.plotter, "app_window", None)
        status_bar_fn = getattr(app_window, "statusBar", None)
        if callable(status_bar_fn):
            try:
                status_bar_fn().showMessage(
                    "No configuration loaded. Use Simulation → Project to open a project or configuration."
                )
            except Exception:
                pass
        render = getattr(self.plotter, "render", None)
        if callable(render):
            try:
                render()
            except Exception:
                pass
        return 0

    def _preview_menu_actions(
        self,
    ) -> list[tuple[str, str, Callable[[], int], Callable[[], bool]]]:
        return [
            (
                "with-geometry",
                "With geometry",
                self._preview_from_editor,
                self._can_preview_config,
            ),
            (
                "with-particles",
                "With particles",
                self._generate_particles_from_editor,
                self._can_generate_particles,
            ),
        ]

    def _simulation_properties_actions(
        self,
    ) -> list[tuple[str, str, Callable[[], int], Callable[[], bool]]]:
        return [
            (
                "run",
                "Run",
                self._run_simulation_from_editor,
                self._can_run_simulation,
            ),
            (
                "initialize-only",
                "Initialize only",
                self.initialize_simulation,
                lambda: self._pending_simulation is not None
                and not self._pending_initialized
                and self._pending_simulation_matches_editor(),
            ),
        ]

    def _can_run_simulation(self) -> bool:
        if not self._can_preview_config():
            return False
        if self._active_run_simulation is not None:
            return False
        return self._live_run_thread is None or not self._live_run_thread.is_alive()

    def _pending_simulation_matches_editor(self) -> bool:
        editor = self._json_editor
        get_config_path = editor.get("config_path") if isinstance(editor, dict) else None
        if not callable(get_config_path):
            return False
        try:
            config_path = Path(get_config_path()).resolve()
            config = SimulationConfig.model_validate_json(
                config_path.read_text(encoding="utf-8")
            )
        except (OSError, TypeError, ValueError):
            return False
        return (
            self._animation_config_path is not None
            and self._animation_config_path.resolve() == config_path
            and self._animation_config == config
        )

    def _render_menu_actions(
        self,
    ) -> list[tuple[str, str, Callable[[], int], Callable[[], bool]]]:
        return [
            (
                "cycles-render",
                "Render with Cycles…",
                lambda: self._interactive_cycles_action(fluid_surface=False, bundle_only=False),
                lambda: self._last_config is not None and self._last_config_path is not None,
            ),
            (
                "cycles-fluid-surface",
                "Render fluid surface with Cycles…",
                lambda: self._interactive_cycles_action(fluid_surface=True, bundle_only=False),
                lambda: self._last_config is not None
                and self._last_config_path is not None
                and bool(getattr(self._last_config, "fluid_bodies", ())),
            ),
            (
                "vtk-animation",
                "Render animation with VTK…",
                lambda: self._interactive_animation_action(renderer="vtk"),
                lambda: self._last_config is not None
                and self._last_config_path is not None
                and self._cycles_result_output_dir() is not None,
            ),
            (
                "cycles-animation",
                "Render animation with Cycles…",
                lambda: self._interactive_animation_action(renderer="cycles"),
                lambda: self._last_config is not None
                and self._last_config_path is not None
                and self._cycles_result_output_dir() is not None,
            ),
            (
                "cycles-export-bundle",
                "Export Cycles scene bundle…",
                lambda: self._interactive_cycles_action(fluid_surface=False, bundle_only=True),
                lambda: self._last_config is not None and self._last_config_path is not None,
            ),
        ]

    def _active_particle_vtp_map(self) -> dict[str, Path]:
        """Collect the most recent VTP file per body displayed in the active preview."""
        versions = self._live_particle_versions or self._watch_particle_versions
        if versions:
            out: dict[str, Path] = {}
            for body, ver in versions.items():
                if isinstance(ver, tuple) and ver and Path(str(ver[0])).is_file():
                    out[body] = Path(str(ver[0]))
            if out:
                return out
        return {b: p for b, p in self._last_particle_vtps.items() if p.is_file()}

    def export_or_render_cycles(
        self,
        *,
        screenshot_path: str | Path | None = None,
        save_bundle: str | Path | None = None,
        save_blend: str | Path | None = None,
        color_by: str | None = None,
        samples: int = 64,
        resolution: str | tuple[int, int] | None = None,
        fluid_surface: bool = False,
        transparent_bg: bool = False,
        apply_overlay: bool = True,
        blender_executable: str | Path | None = None,
    ) -> dict[str, Any]:
        """Export or render the live interactive preview state via Blender Cycles."""
        from sphinxsim.visualization.cycles_export import CyclesSceneState
        from sphinxsim.visualization.cycles_runner import render_preview_with_cycles

        if self._last_config is None or self._last_config_path is None:
            raise RuntimeError("No active preview scene is loaded to export or render.")

        live_state = CyclesSceneState.from_particle_visibility(
            self._particle_visibility,
            camera_state=self._capture_camera_state(),
        )
        particle_map = self._active_particle_vtp_map()
        vtp_source = self._last_vtp_dir or self._live_output_dir or self._watch_output_dir or self._animation_output_dir
        return render_preview_with_cycles(
            self._last_config,
            self._last_config_path,
            project_root=PROJECT_ROOT,
            screenshot_path=screenshot_path,
            save_bundle=save_bundle,
            save_blend=save_blend,
            with_particles=bool(particle_map),
            vtp_dir=vtp_source,
            particle_vtps=particle_map or None,
            shape_bounds=self._last_shape_bounds,
            scene_state=live_state,
            color_by=color_by,
            samples=samples,
            resolution=resolution,
            fluid_surface=fluid_surface,
            transparent_bg=transparent_bg,
            apply_overlay=apply_overlay,
            blender_executable=blender_executable,
        )

    def _cycles_result_output_dir(self) -> Path | None:
        for candidate in (
            self._live_output_dir,
            self._watch_output_dir,
            self._animation_output_dir,
            self._last_vtp_dir,
        ):
            if candidate is not None and Path(candidate).is_dir():
                return Path(candidate).resolve()
        return None

    def _render_vtk_animation_from_preview(
        self,
        destination: str | Path | None = None,
        *,
        sequence_dir: str | Path | None = None,
        fps: float = 30.0,
        ffmpeg_executable: str | Path | None = None,
    ) -> dict[str, Any]:
        """Render VTK animation by updating and screenshotting the active preview."""
        from sphinxsim.results import _collect_sequence_frames, resolve_run_data_dir
        from sphinxsim.visualization.animation import animation_frame_directory, encode_video
        from sphinxsim.visualization.preview import _body_colour, proxy_observer_names

        if self.plotter is None:
            raise RuntimeError("No active shell preview is available")
        output_dir = self._cycles_result_output_dir()
        if self._last_config is None or output_dir is None:
            raise RuntimeError("No active simulation results are available")
        bodies = (
            self._last_config.fluid_bodies
            + self._last_config.continuum_bodies
            + self._last_config.solid_bodies
        )
        proxy_names = proxy_observer_names(self._last_config)
        body_names = [body.name for body in bodies] + sorted(proxy_names)
        snapshots = _collect_sequence_frames(
            resolve_run_data_dir(output_dir),
            body_names,
            allow_missing_time_names=proxy_names,
        )
        if not snapshots:
            raise RuntimeError("No completed simulation particle frames are available")
        self._live_proxy_body_names = set(proxy_names)
        self._live_particle_colours.update({
            name: _body_colour(name, self._last_config) for name in body_names
        })
        rendered_files: list[str] = []
        with animation_frame_directory(sequence_dir, destination, ffmpeg_executable) as frame_dir:
            for index, (_, body_frames) in enumerate(snapshots):
                frame_file = frame_dir / f"frame_{index:04d}.png"
                print(f"🎨 VTK rendering frame {index + 1}/{len(snapshots)}: {frame_file}", flush=True)
                sequence = max(frame.time for frame in body_frames.values())
                body_snapshots = {body: frame.path for body, frame in body_frames.items()}
                if not self._render_replay_snapshot(sequence, body_snapshots):
                    raise RuntimeError(f"No particles could be loaded for frame {index + 1}")
                self.pump_ui_events()
                self.plotter.screenshot(str(frame_file))
                rendered_files.append(str(frame_file.resolve()))
                print(f"✅ VTK rendered frame {index + 1}/{len(snapshots)}", flush=True)
            result: dict[str, Any] = {
                "frames_rendered": len(rendered_files),
            }
            if sequence_dir is not None:
                result["rendered_files"] = rendered_files
            if destination is not None:
                result["video"] = encode_video(
                    rendered_files,
                    destination,
                    fps=fps,
                    ffmpeg_executable=ffmpeg_executable,
                )
            return result

    def _interactive_animation_action(self, *, renderer: str) -> int:
        from qtpy import QtWidgets
        from sphinxsim.results import render_run_results
        from sphinxsim.visualization.cycles_export import CyclesSceneState
        from sphinxsim.visualization.animation import find_ffmpeg_executable

        output_dir = self._cycles_result_output_dir()
        if self._last_config_path is None or output_dir is None:
            return 1
        parent = getattr(self.plotter, "app_window", None)
        chosen_dir = None
        chosen_file = None
        if find_ffmpeg_executable() is None:
            reply = QtWidgets.QMessageBox.question(
                parent,
                "ffmpeg Not Found",
                "ffmpeg is required to encode MP4 video. Render a PNG frame sequence instead?",
            )
            if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                return 0
            chosen_dir = QtWidgets.QFileDialog.getExistingDirectory(
                parent,
                "Select Destination Directory for Animation Frames",
                str(self._last_config_path.parent if self._last_config_path else Path.cwd()),
            )
            if not chosen_dir:
                return 0
        else:
            default_file = str(self._last_config_path.parent / f"{renderer}_animation.mp4")
            chosen_file, _ = QtWidgets.QFileDialog.getSaveFileName(
                parent, f"Save {renderer.upper()} Animation", default_file, "MP4 Videos (*.mp4)"
            )
            if not chosen_file:
                return 0
            if not chosen_file.lower().endswith(".mp4"):
                chosen_file += ".mp4"
        status = self._json_editor.get("status") if isinstance(self._json_editor, dict) else None
        if status is not None:
            status.setText(f"Rendering {renderer.upper()} animation…")
        self.pump_ui_events()
        try:
            if renderer == "vtk":
                res = self._render_vtk_animation_from_preview(chosen_file, sequence_dir=chosen_dir)
            else:
                state = CyclesSceneState.from_particle_visibility(
                    self._particle_visibility,
                    camera_state=self._capture_camera_state(),
                )
                if self._particle_visibility is None:
                    hidden = {key for key, visible in self._preview_visibility.items() if visible is False}
                    state.hidden_scene_keys.update(hidden)
                    state.hidden_bodies.update(
                        key.removeprefix("shape:") for key in hidden if key.startswith("shape:")
                    )
                res = render_run_results(
                    self._last_config_path,
                    output_dir,
                    video_path=chosen_file,
                    sequence_dir=chosen_dir,
                    frame="all",
                    renderer=renderer,
                    scene_state=state,
                    project_root=PROJECT_ROOT,
                )
            if chosen_dir is not None:
                count = res["frames_rendered"] if renderer == "vtk" else res["frames_exported"]
                msg = f"Saved {count} {renderer.upper()} frames to {chosen_dir}"
            else:
                video = res["video"]
                msg = f"Saved {renderer.upper()} animation ({video['frames']} frames) to {video['file']}"
            if status is not None:
                status.setText(msg)
            print(f"{'🖼 ' if chosen_dir is not None else '🎬'} {msg}")
            return 0
        except Exception as exc:
            if status is not None:
                status.setText(f"{renderer.upper()} animation failed: {exc}")
            QtWidgets.QMessageBox.warning(parent, f"{renderer.upper()} Animation Error", str(exc))
            return 1

    def _interactive_cycles_action(self, *, fluid_surface: bool, bundle_only: bool) -> int:
        from qtpy import QtWidgets
        from sphinxsim.visualization.cycles_runner import find_blender_executable

        parent = getattr(self.plotter, "app_window", None)
        status = self._json_editor.get("status") if isinstance(self._json_editor, dict) else None
        blender_bin = None if bundle_only else find_blender_executable()

        if bundle_only or blender_bin is None:
            if not bundle_only and blender_bin is None:
                reply = QtWidgets.QMessageBox.question(
                    parent,
                    "Blender Not Found Locally",
                    "Blender was not found on PATH (or SPHINXSIM_BLENDER_EXECUTABLE).\n\n"
                    "Would you like to export a portable Cycles Scene Bundle directory instead?",
                )
                if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                    return 0
            chosen_dir = QtWidgets.QFileDialog.getExistingDirectory(
                parent,
                "Select Destination Directory for Cycles Scene Bundle",
                str(self._last_config_path.parent if self._last_config_path else Path.cwd()),
            )
            if not chosen_dir:
                return 0
            try:
                res = self.export_or_render_cycles(
                    save_bundle=chosen_dir,
                    fluid_surface=fluid_surface,
                )
                msg = f"Exported Cycles bundle to {res['bundle_dir']}"
                if status is not None:
                    status.setText(msg)
                print(f"📦 {msg}\n   Render with: {res['render_command']}")
                return 0
            except Exception as exc:
                if status is not None:
                    status.setText(f"Cycles export failed: {exc}")
                QtWidgets.QMessageBox.warning(parent, "Cycles Export Error", str(exc))
                return 1

        default_file = str(
            (self._last_config_path.parent if self._last_config_path else Path.cwd()) / "cycles_render.png"
        )
        chosen_file, _ = QtWidgets.QFileDialog.getSaveFileName(
            parent,
            "Save Blender Cycles Render",
            default_file,
            "PNG Images (*.png)",
        )
        if not chosen_file:
            return 0
        if not chosen_file.lower().endswith(".png"):
            chosen_file += ".png"
        if status is not None:
            status.setText("Rendering with Blender Cycles…")
        self.pump_ui_events()
        try:
            res = self.export_or_render_cycles(
                screenshot_path=chosen_file,
                fluid_surface=fluid_surface,
                blender_executable=blender_bin,
            )
            msg = f"Saved Cycles render ({res.get('backend', 'CPU')}) to {res['file']}"
            if status is not None:
                status.setText(msg)
            print(f"📸 {msg}")
            return 0
        except Exception as exc:
            if status is not None:
                status.setText(f"Cycles render failed: {exc}")
            QtWidgets.QMessageBox.warning(parent, "Cycles Render Error", str(exc))
            return 1

    def _can_preview_config(self) -> bool:
        editor = self._json_editor
        get_config_path = editor.get("config_path") if isinstance(editor, dict) else None
        if not callable(get_config_path):
            return False
        try:
            return Path(get_config_path()).is_file()
        except (OSError, TypeError, ValueError):
            return False

    def _can_generate_particles(self) -> bool:
        return self._can_preview_config()

    def _preview_from_editor(self) -> int:
        editor = self._json_editor
        get_config_path = editor.get("config_path") if isinstance(editor, dict) else None
        if not callable(get_config_path):
            return 1
        try:
            config_path = Path(get_config_path())
            config = SimulationConfig.model_validate_json(
                config_path.read_text(encoding="utf-8")
            )
        except (OSError, TypeError, ValueError) as exc:
            message = f"Could not load configuration for preview: {exc}"
            status = editor.get("status")
            if status is not None:
                status.setText(message)
            print(f"❌ {message}", file=sys.stderr)
            return 1
        return self.show_or_update(
            config,
            resolved_config_path=config_path,
            with_particles=False,
        )

    def _generate_particles_from_editor(self) -> int:
        editor = self._json_editor
        get_config_path = editor.get("config_path") if isinstance(editor, dict) else None
        if not callable(get_config_path):
            return 1
        try:
            config_path = Path(get_config_path())
            config = SimulationConfig.model_validate_json(
                config_path.read_text(encoding="utf-8")
            )
        except (OSError, TypeError, ValueError) as exc:
            message = f"Could not load configuration for particle generation: {exc}"
            status = editor.get("status")
            if status is not None:
                status.setText(message)
            print(f"❌ {message}", file=sys.stderr)
            return 1
        return self.show_or_update(
            config,
            resolved_config_path=config_path,
            with_particles=True,
            force=True,
        )

    def _run_simulation_from_editor(self) -> int:
        if not self._can_run_simulation():
            print(
                "A simulation is already running or no configuration is available.",
                file=sys.stderr,
            )
            return 1
        needs_particle_generation = self._pending_simulation is None
        if (
            self._pending_simulation is not None
            and not self._pending_simulation_matches_editor()
        ):
            print(
                "The configuration changed since particle generation; regenerating particles."
            )
            needs_particle_generation = True
        if needs_particle_generation:
            result = self._generate_particles_from_editor()
            if result != 0:
                return result
            if self._pending_simulation is None:
                print(
                    "Particle generation completed without a retained simulation to run.",
                    file=sys.stderr,
                )
                return 1
        if not self._pending_initialized:
            result = self.initialize_simulation()
            if result != 0:
                return result
        return self.continue_to_run()

    def _capture_camera_state(self) -> dict[str, Any] | None:
        if self.plotter is None:
            return None
        try:
            camera_position = self.plotter.camera_position
            position = tuple(
                tuple(float(coordinate) for coordinate in point)
                for point in camera_position
            )
            if len(position) != 3:
                return None
            camera = self.plotter.camera
            return {
                "position": position,
                "parallel_projection": bool(camera.parallel_projection),
                "parallel_scale": float(camera.parallel_scale),
                "view_angle": float(camera.view_angle),
            }
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None

    def _restore_camera_state(self, state: dict[str, Any] | None) -> None:
        if self.plotter is None or state is None:
            return
        try:
            camera = self.plotter.camera
            camera.parallel_projection = state["parallel_projection"]
            camera.parallel_scale = state["parallel_scale"]
            camera.view_angle = state["view_angle"]
            self.plotter.camera_position = copy.deepcopy(state["position"])
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return

    def show_or_update(
        self,
        config: SimulationConfig,
        *,
        resolved_config_path: Path,
        with_particles: bool,
        force: bool = False,
    ) -> int:
        self._preview_refresh_cancelled = False
        resolved_config_path = Path(resolved_config_path).resolve()
        try:
            import pyvista as pv  # noqa: F401
        except ImportError:
            print(
                "❌ PyVista is not installed.\n"
                "   Install it with:  pip install sphinxsim[visualization]",
                file=sys.stderr,
            )
            return 1

        if self.plotter is not None and self._using_background_plotter:
            editor_refreshed = self._install_json_editor(
                config,
                config_path=resolved_config_path,
                with_particles=with_particles,
                preview_actions=self._preview_menu_actions(),
                simulation_actions=self._simulation_properties_actions(),
                render_actions=self._render_menu_actions(),
            )
            if not editor_refreshed:
                self._preview_refresh_cancelled = True
                print("Preview canceled; unapplied editor changes were preserved.")
                return 0
            self._update_workspace_menu_actions()
        unchanged = self._is_unchanged(
            config,
            resolved_config_path=resolved_config_path,
            with_particles=with_particles,
        )
        if not force and unchanged:
            print("ℹ️ Preview unchanged; keeping existing window.")
            self.set_workspace_status(
                "configuration", f"Configuration: {resolved_config_path.name}"
            )
            return 0

        from sphinxsim.visualization.preview import ConfigVisualizer

        same_preview_path = self._preview_path == resolved_config_path
        if not same_preview_path:
            self._preview_visibility = {}
            self._preview_geometry_clipping = {}
        self._preview_path = resolved_config_path
        trial_store = (
            self._trial_store_factory(resolved_config_path)
            if self._trial_store_factory is not None
            else None
        )
        output_root = None
        if trial_store is not None:
            if with_particles:
                self.discard_pending_simulation()
                try:
                    trial_record = trial_store.begin(
                        resolved_config_path,
                        preserve_restart=getattr(config, "restart", None) is not None,
                    )
                except Exception as exc:
                    print(f"❌ Could not prepare staged trial: {exc}", file=sys.stderr)
                    return 1
                self._trial_store = trial_store
                self._trial_id = trial_record["trial_id"]
            else:
                self._trial_store = trial_store
                record = trial_store.record()
                self._trial_id = record["trial_id"] if record is not None else None
            output_root = trial_store.output_root
        visualizer_kwargs = {
            "config_path": resolved_config_path,
            "off_screen": False,
            "visibility": self._preview_visibility,
        }
        if trial_store is not None:
            visualizer_kwargs.update(
                output_root=output_root,
                keep_existing_output=with_particles,
            )
        visualizer = ConfigVisualizer(config, PROJECT_ROOT, **visualizer_kwargs)

        ndim = visualizer._spatial_dim()
        preserve_camera = (
            self.plotter is not None
            and self._using_background_plotter
            and same_preview_path
            and self._preview_spatial_dim == ndim
        )
        camera_state = self._capture_camera_state() if preserve_camera else None
        vtp_dir: Path | None = None
        latest_particle_vtps: dict[str, Path] = {}

        try:
            # Always rebuild geometry; if VTPs are unavailable the preview
            # falls back to cached bounds and still renders the scene.
            vtp_dir = visualizer._try_build_geometries(ndim, with_particles=with_particles)
            if with_particles:
                latest_particle_vtps = visualizer._discover_latest_particle_vtps(
                    vtp_dir, generation_only=True
                )
            self._last_vtp_dir = vtp_dir
            self._last_particle_vtps = dict(latest_particle_vtps)
            self._last_shape_bounds = getattr(visualizer, "_shape_bounds_cache", None)
            self._last_config = config
            self._last_config_path = resolved_config_path
            ensure_geometry_available = getattr(
                visualizer, "_ensure_shape_geometry_available", None
            )
            if ensure_geometry_available is not None:
                ensure_geometry_available(
                    vtp_dir,
                    allow_missing_geometry=bool(latest_particle_vtps),
                )

            if sys.platform.startswith("linux"):
                os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
            import pyvista as pv
            pyvistaqt_error: Exception | None = None
            created_plotter = False
            try:
                from pyvistaqt import BackgroundPlotter  # type: ignore[import]
            except Exception as exc:
                BackgroundPlotter = None
                pyvistaqt_error = exc

            if self.plotter is None:
                created_plotter = True
                if BackgroundPlotter is not None:
                    self._create_workspace_plotter(BackgroundPlotter)
                else:
                    self.plotter = pv.Plotter(
                        title="SPHinXsim - Simulation Workspace",
                        off_screen=False,
                        shape=(1, 2),
                        border=False,
                        window_size=(1400, 800),
                    )
                    self._using_background_plotter = False
                    detail = f" ({pyvistaqt_error})" if pyvistaqt_error is not None else ""
                    print(
                        "ℹ️ pyvistaqt background mode is unavailable"
                        f"{detail}; persistent preview may become unresponsive while shell waits for input.\n"
                        "   Install dependencies with: pip install pyvistaqt PySide6\n"
                        "   (or use PyQt5 instead of PySide6)",
                        file=sys.stderr,
                    )

            if created_plotter and self._using_background_plotter:
                self._install_json_editor(
                    config,
                    config_path=resolved_config_path,
                    with_particles=with_particles,
                    preview_actions=self._preview_menu_actions(),
                    simulation_actions=self._simulation_properties_actions(),
                    render_actions=self._render_menu_actions(),
                )
                self._update_workspace_menu_actions()
            if self._using_background_plotter and self._particle_visibility is None:
                try:
                    from qtpy import QtWidgets
                except ImportError:
                    QtWidgets = None
                if QtWidgets is not None and isinstance(self.plotter, QtWidgets.QWidget):
                    from sphinxsim.visualization.particle_visibility import (
                        ParticleVisibility, install_particle_menu,
                    )
                    self._particle_visibility = ParticleVisibility(self.plotter)
                    self._particle_menu_filter = install_particle_menu(
                        self.plotter, self._particle_visibility
                    )

            self._stop_live_refresh()
            if self._particle_time_display is not None:
                self._particle_time_display.reset()
            self.plotter.clear()
            configure_layout = getattr(visualizer, "_configure_layout", None)
            if configure_layout is not None:
                configure_layout(self.plotter)
            draw_sidebar = getattr(visualizer, "_draw_preview_sidebar", None)
            if draw_sidebar is not None:
                draw_sidebar(self.plotter)
            visualizer._populate_plotter(self.plotter, vtp_dir, latest_particle_vtps)
            from sphinxsim.visualization.preview import (
                format_body_overlap_diagnostics,
                print_body_overlap_diagnostics,
            )

            overlap_diagnostics = getattr(visualizer, "body_overlap_diagnostics", [])
            print_body_overlap_diagnostics(overlap_diagnostics)
            self.set_workspace_status(
                "geometry",
                format_body_overlap_diagnostics(overlap_diagnostics),
            )
            self._preview_visualizer = visualizer
            visualizer.install_visibility_controls(self.plotter)
            if self._particle_visibility is not None:
                if resolved_config_path != self._particle_scene_path:
                    self._particle_scene_generation += 1
                    self._particle_scene_path = resolved_config_path
                self._particle_visibility.set_scene(
                    ("preview", self._particle_scene_generation), config, visualizer.legend_actor
                )
                self._particle_visibility.shape_visibility = self._preview_visibility
                self._particle_visibility.body_geometry_visibility = (
                    self._preview_visibility
                )
                self._particle_visibility.body_geometry_clipping = (
                    self._preview_geometry_clipping
                )
                self._particle_visibility.body_geometry_available = set(
                    visualizer._body_shape_actors
                )
                self._particle_visibility.body_geometry_visibility_callback = (
                    lambda body_name, visible: visualizer.set_visibility(
                        f"surface:{body_name}", visible
                    )
                )
                self._particle_visibility.body_geometry_clipping_callback = (
                    visualizer.set_body_geometry_clipping
                )
                visualizer.particle_visibility = self._particle_visibility
                for body_name in sorted(latest_particle_vtps):
                    actor = self.plotter.renderer.actors.get(f"particle-preview-{body_name}")
                    if actor is not None:
                        self._particle_visibility.add_actor(body_name, actor)
                        if self._preview_geometry_clipping.get(body_name, False):
                            self._particle_visibility.set_body_geometry_clipping(
                                body_name, True
                            )
            ensure_shapes_rendered = getattr(visualizer, "_ensure_shapes_rendered", None)
            if ensure_shapes_rendered is not None:
                ensure_shapes_rendered()
            self.discard_pending_simulation()
            if with_particles:
                self._animation_run_completed = False
                pending_simulation = visualizer.take_particle_simulation()
                if pending_simulation is not None:
                    from sphinxsim.visualization.preview import _body_colour, proxy_observer_names

                    (
                        self._pending_simulation,
                        self._pending_runtime_config_path,
                    ) = pending_simulation
                    self._pending_initialized = False
                    self._live_output_dir = vtp_dir or (
                        trial_store.output_directory
                        if trial_store is not None
                        else PROJECT_ROOT / ".build-temp" / "test_simulation" / "output"
                    )
                    proxy_names = proxy_observer_names(config)
                    self._live_particle_body_names = (
                        set(visualizer._particle_generation_body_names()) | proxy_names
                    )
                    self._live_proxy_body_names = set(proxy_names)
                    self._live_particle_colours = {
                        body_name: _body_colour(body_name, config)
                        for body_name in self._live_particle_body_names
                    }
                    self._animation_output_dir = self._live_output_dir
                    self._animation_particle_body_names = set(self._live_particle_body_names)
                    self._animation_proxy_body_names = set(proxy_names)
                    self._animation_particle_colours = dict(self._live_particle_colours)
                    self._animation_config = config
                    self._animation_config_path = resolved_config_path
                else:
                    self._animation_output_dir = None
                    self._animation_particle_body_names = set()
                    self._animation_proxy_body_names = set()
                    self._animation_particle_colours = {}
                    self._animation_run_completed = False
            if configure_layout is not None:
                configure_layout(self.plotter)
            visualizer._configure_default_view(self.plotter, ndim)
            if preserve_camera:
                self._restore_camera_state(camera_state)
            from sphinxsim.ui.theme import get_theme

            add_axes = getattr(visualizer, "_add_axes", None)
            if callable(add_axes):
                add_axes(self.plotter)
            else:
                self.plotter.add_axes()
            show_grid = getattr(visualizer, "_show_grid", None)
            if callable(show_grid):
                show_grid(self.plotter, get_theme().viewport_axis_color)
            else:
                self.plotter.show_grid(
                    font_size=10, color=get_theme().viewport_axis_color, bold=False
                )

            self._install_annotation_hover(visualizer)

            if not self._using_background_plotter:
                try:
                    # Non-blocking window path: returns immediately to shell.
                    self.plotter.show(auto_close=False, interactive_update=True)
                except TypeError:
                    # Some mocked plotters do not accept these kwargs.
                    self.plotter.show()
            try:
                self.plotter.render()
            except Exception:
                pass
            self._preview_spatial_dim = ndim
            if with_particles and self._pending_simulation is not None:
                self.replay_animation(relaxation=True, _automatic=True)
            self.set_workspace_status(
                "configuration", f"Configuration: {resolved_config_path.name}"
            )
            self._workspace_simulation_state = (
                "Simulation: particles ready"
                if with_particles and self._pending_simulation is not None
                else "Simulation: preview ready"
            )
            self._sync_workspace_simulation_status()
            return 0
        except ImportError as exc:
            self.last_signature = None
            print(f"❌ {exc}", file=sys.stderr)
            return 1
        except Exception as exc:
            self.last_signature = None
            print(f"❌ Preview failed: {exc}", file=sys.stderr)
            return 1
