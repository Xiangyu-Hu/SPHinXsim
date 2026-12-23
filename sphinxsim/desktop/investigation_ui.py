"""Qt actions for persistent multi-run desktop investigations."""

from __future__ import annotations

from pathlib import Path

from .investigations import InvestigationStore


class InvestigationController:
    def __init__(self, session, store: InvestigationStore, *, locale: str = "en") -> None:
        self.session = session
        self.store = store
        self.locale = "zh" if locale.startswith("zh") else "en"
        self.current_id: str | None = None
        self.status_callback = None

    def _notify_status(self) -> None:
        if self.status_callback is None:
            return
        if self.current_id is None:
            self.status_callback("No investigation selected")
            return
        metadata = self.store.get(self.current_id)
        runs = self.store.runs(self.current_id, refresh=False)
        summary = f"Investigation: {metadata['name']} | {len(runs)} runs"
        if runs:
            latest = runs[-1]
            summary += (
                f" | latest: {self._run_display_name(latest)} {latest['status']}"
            )
        self.status_callback(summary)

    def _text(self, english: str, chinese: str) -> str:
        return chinese if self.locale == "zh" else english

    @staticmethod
    def _run_display_name(run: dict) -> str:
        run_id = run["run_id"]
        label = run.get("label") or run_id
        return f"{label} ({run_id})" if label != run_id else run_id

    def menu_actions(self, *, include_return_to_case: bool = False):
        actions = [
            ("new", "新建调查…", "New investigation…", self._guard("Investigation", self.new_investigation)),
            ("open", "打开调查…", "Open investigation…", self._guard("Investigation", self.open_investigation)),
            ("add-run", "将当前配置添加为运行", "Add current configuration as run", self._guard("Investigation", self.add_run)),
            ("manage-runs", "管理运行…", "Manage runs…", self._guard("Investigation", self.manage_runs)),
            ("compare-runs", "比较运行…", "Compare runs…", self._guard("Investigation", lambda: self.manage_runs("compare"))),
            ("animate-run", "播放运行动画…", "Animate run…", self._guard("Investigation", lambda: self.manage_runs("animate"))),
            ("compare-series", "比较时间序列…", "Compare time series…", self._guard("Investigation", lambda: self.manage_runs("series"))),
            ("export", "导出调查…", "Export investigation…", self._guard("Investigation", self.export_investigation)),
        ]
        if include_return_to_case:
            actions.insert(
                2,
                (
                    "return-to-case",
                    "返回当前配置",
                    "Return to current configuration",
                    self._guard("Investigation", self.return_to_case),
                ),
            )
        return actions

    def return_to_case(self) -> None:
        state = self.session.status()
        if not state["read_only"]:
            return
        self.session.handle({
            "operation": "edit",
            "instance_id": state["instance_id"],
            "version": state["version"],
            "expected_hash": state["saved_hash"],
            "automation_id": "investigation-return-to-case",
        })
        self._notify_status()

    def _guard(self, title: str, callback):
        return lambda: self._run_action(title, callback)

    @staticmethod
    def _qt():
        from qtpy import QtCore, QtWidgets
        return QtCore, QtWidgets

    def _message(self, title: str, message: str, *, error: bool = False) -> None:
        _, QtWidgets = self._qt()
        show = QtWidgets.QMessageBox.critical if error else QtWidgets.QMessageBox.information
        show(self.session.runtime.plotter.app_window, title, message)

    def _run_action(self, title: str, callback) -> None:
        try:
            callback()
        except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            self._message(title, str(exc), error=True)

    def new_investigation(self) -> None:
        _, QtWidgets = self._qt()
        name, accepted = QtWidgets.QInputDialog.getText(
            self.session.runtime.plotter.app_window,
            self._text("New investigation", "新建调查"),
            self._text("Investigation name:", "调查名称："),
        )
        if not accepted:
            return
        record = self.store.create(name)
        self.current_id = record["investigation_id"]
        self._notify_status()

    def _choose_investigation(self, title: str) -> str | None:
        _, QtWidgets = self._qt()
        records = self.store.list()
        if not records:
            return None
        labels = [f"{item['name']}  [{item['investigation_id']}]" for item in records]
        selected, accepted = QtWidgets.QInputDialog.getItem(
            self.session.runtime.plotter.app_window,
            title,
            self._text("Investigation:", "调查："),
            labels,
            0,
            False,
        )
        if not accepted:
            return None
        return records[labels.index(selected)]["investigation_id"]

    def open_investigation(self) -> None:
        selected = self._choose_investigation(self._text("Open investigation", "打开调查"))
        if selected is None:
            if not self.store.list():
                self._message(
                    self._text("Investigation", "调查"),
                    self._text("No investigations have been created yet.", "尚未创建调查。"),
                )
            return
        self.current_id = selected
        self._notify_status()
        self.manage_runs()

    def _ensure_current(self) -> str | None:
        if self.current_id is not None:
            self.store.get(self.current_id)
            return self.current_id
        selected = self._choose_investigation(self._text("Choose investigation", "选择调查"))
        if selected is None:
            if not self.store.list():
                self._message(
                    self._text("Investigation", "调查"),
                    self._text(
                        "Create an investigation before adding runs.",
                        "请先创建调查，再添加运行。",
                    ),
                )
            return None
        self.current_id = selected
        self._notify_status()
        return selected

    def add_run(self) -> None:
        investigation_id = self._ensure_current()
        if investigation_id is None:
            return
        state = self.session.status()
        if state["dirty"]:
            raise ValueError("Save the current configuration before adding it to an investigation.")
        if state["read_only"]:
            raise ValueError("Switch back to an editable configuration before adding a run.")
        self.store.add_run(investigation_id, self.session.entry)
        self._notify_status()

    def manage_runs(self, initial_action: str | None = None) -> None:
        investigation_id = self._ensure_current()
        if investigation_id is None:
            return
        QtCore, QtWidgets = self._qt()
        metadata = self.store.get(investigation_id)
        dialog = QtWidgets.QDialog(self.session.runtime.plotter.app_window)
        dialog.setWindowTitle(
            self._text(
                f"Investigation — {metadata['name']}",
                f"调查 — {metadata['name']}",
            )
        )
        dialog.resize(820, 420)
        layout = QtWidgets.QVBoxLayout(dialog)
        table = QtWidgets.QTableWidget(dialog)
        table.setColumnCount(4)
        table.setHorizontalHeaderLabels([
            self._text("Run", "运行"),
            self._text("Status", "状态"),
            self._text("Configuration SHA-256", "配置 SHA-256"),
            self._text("Created", "创建时间"),
        ])
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        run_actions = QtWidgets.QHBoxLayout()
        rename_button = QtWidgets.QPushButton(
            self._text("Rename / alias", "重命名 / 别名"),
            dialog,
        )
        delete_button = QtWidgets.QPushButton(
            self._text("Delete selected", "删除所选运行"),
            dialog,
        )
        run_actions.addWidget(rename_button)
        run_actions.addWidget(delete_button)
        run_actions.addStretch(1)
        layout.addLayout(run_actions)
        overlay_series = QtWidgets.QCheckBox(
            self._text(
                "Overlay matching variables on shared axes",
                "将相同变量叠加到同一坐标轴",
            ),
            dialog,
        )
        layout.addWidget(overlay_series)

        def refresh():
            runs = self.store.runs(investigation_id)
            self._notify_status()
            table.setRowCount(len(runs))
            for row, run in enumerate(runs):
                values = (
                    self._run_display_name(run),
                    run["status"],
                    run.get("frozen_config_sha256", ""),
                    run["created_at"],
                )
                for column, value in enumerate(values):
                    item = QtWidgets.QTableWidgetItem(str(value))
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, run["run_id"])
                    table.setItem(row, column, item)
            table.resizeColumnsToContents()

        def selected_runs() -> list[str]:
            rows = sorted({index.row() for index in table.selectionModel().selectedRows()})
            return [table.item(row, 0).data(QtCore.Qt.ItemDataRole.UserRole) for row in rows]

        def execute(action: str, value: str | None = None):
            ids = selected_runs()
            try:
                if action in ("show", "animate") and len(ids) != 1:
                    raise ValueError("Select exactly one run.")
                if action in ("compare", "series") and len(ids) < 2:
                    raise ValueError("Select at least two runs.")
                if action == "rename":
                    if len(ids) != 1:
                        raise ValueError("Select exactly one run to rename.")
                    if value is None:
                        raise ValueError("Enter a run alias.")
                    self.store.rename_run(investigation_id, ids[0], value)
                    refresh()
                elif action == "delete":
                    if not ids:
                        raise ValueError("Select at least one run to delete.")
                    self.store.remove_runs(investigation_id, ids)
                    refresh()
                elif action == "show":
                    self.show_run(investigation_id, ids[0])
                elif action == "animate":
                    self.animate_run(investigation_id, ids[0])
                elif action == "compare":
                    self.compare_runs(investigation_id, ids)
                elif action == "series":
                    self.compare_time_series(
                        investigation_id,
                        ids,
                        overlay_by_variable=overlay_series.isChecked(),
                    )
            except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
                self._message("Investigation", str(exc), error=True)

        def rename_selected():
            ids = selected_runs()
            if len(ids) != 1:
                self._message(
                    self._text("Investigation", "调查"),
                    self._text(
                        "Select exactly one run to rename.",
                        "请选择一个运行进行重命名。",
                    ),
                    error=True,
                )
                return
            try:
                run = self.store.get_run(investigation_id, ids[0])
                label, accepted = QtWidgets.QInputDialog.getText(
                    dialog,
                    self._text("Rename run", "重命名运行"),
                    self._text("Run alias:", "运行别名："),
                    text=run.get("label", run["run_id"]),
                )
                if accepted:
                    execute("rename", label)
            except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
                self._message("Investigation", str(exc), error=True)

        def delete_selected():
            ids = selected_runs()
            if not ids:
                self._message(
                    self._text("Investigation", "调查"),
                    self._text(
                        "Select at least one run to delete.",
                        "请至少选择一个运行进行删除。",
                    ),
                    error=True,
                )
                return
            try:
                if self.session.status()["read_only"]:
                    raise ValueError(
                        "Return to the current configuration before deleting runs."
                    )
                names = [
                    self._run_display_name(self.store.get_run(investigation_id, run_id))
                    for run_id in ids
                ]
            except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
                self._message("Investigation", str(exc), error=True)
                return
            message = self._text(
                "Delete the selected run(s) from this investigation?\n\n"
                "Their frozen cases and investigation-local results will be removed. "
                "Shared job data will be kept.",
                "从此调查中删除所选运行？\n\n"
                "将删除冻结案例和调查本地结果，但保留共享作业数据。",
            )
            buttons = (
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No
            )
            answer = QtWidgets.QMessageBox.question(
                dialog,
                self._text("Delete runs", "删除运行"),
                message + "\n\n" + ", ".join(names),
                buttons,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            if answer == QtWidgets.QMessageBox.StandardButton.Yes:
                execute("delete")

        rename_button.clicked.connect(rename_selected)
        delete_button.clicked.connect(delete_selected)
        buttons = QtWidgets.QHBoxLayout()
        for label, callback in (
            (self._text("Refresh", "刷新"), refresh),
            (self._text("Show selected", "显示所选运行"), lambda: execute("show")),
            (self._text("Animate", "播放动画"), lambda: execute("animate")),
            (self._text("Compare", "比较"), lambda: execute("compare")),
            (self._text("Time series", "时间序列"), lambda: execute("series")),
            (self._text("Close", "关闭"), dialog.accept),
        ):
            button = QtWidgets.QPushButton(label, dialog)
            button.clicked.connect(callback)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        refresh()
        if initial_action:
            QtCore.QTimer.singleShot(0, lambda: execute(initial_action))
        dialog.exec()

    def _show_run(self, investigation_id: str, run_id: str) -> dict:
        run = next(
            item for item in self.store.runs(investigation_id)
            if item["run_id"] == run_id
        )
        reference = run.get("reference")
        if not reference:
            return run
        state = self.session.status()
        self.session.handle({
            "operation": "result",
            "instance_id": state["instance_id"],
            "version": state["version"],
            "reference": reference,
            "automation_id": "native-investigation",
        })
        self.session.refresh_result()
        return run

    def show_run(self, investigation_id: str, run_id: str) -> None:
        run = self._show_run(investigation_id, run_id)
        if not run.get("reference") and run.get("result_output"):
            output = self.store.jobs.path(run["result_output"])
            self.session.runtime.show_time_series(output)

    def animate_run(self, investigation_id: str, run_id: str) -> None:
        run = self._show_run(investigation_id, run_id)
        if run["status"] != "succeeded":
            raise ValueError(
                f"Animation requires a succeeded run; "
                f"{self._run_display_name(run)} is {run['status']}."
            )
        config_path = self.store.config_path(investigation_id, run_id)
        if run.get("reference"):
            job_id = self.store.jobs.resolve(run["reference"])
            output = self.store.jobs.job_path(job_id) / "solver" / "output"
        elif run.get("result_output"):
            output = self.store.jobs.path(run["result_output"])
        else:
            raise ValueError(f"{self._run_display_name(run)} has no available output.")
        result = self.session.runtime.replay_saved_run(config_path, output)
        if result != 0:
            raise ValueError("Could not start animation; see the desktop status message.")

    def _summaries(self, investigation_id: str, run_ids: list[str]):
        from ..results import summarize_run_results

        summaries = []
        for run_id in run_ids:
            run = next(
                item for item in self.store.runs(investigation_id)
                if item["run_id"] == run_id
            )
            if run.get("status") != "succeeded":
                raise ValueError(
                    f"Comparison requires succeeded runs; "
                    f"{self._run_display_name(run)} is {run.get('status')}."
                )
            summaries.append((
                run,
                summarize_run_results(
                    self.store.config_path(investigation_id, run_id),
                    self.store.output_directory(investigation_id, run_id),
                ),
            ))
        return summaries

    def compare_runs(self, investigation_id: str, run_ids: list[str]) -> None:
        summaries = self._summaries(investigation_id, run_ids)
        _, QtWidgets = self._qt()
        dialog = QtWidgets.QDialog(self.session.runtime.plotter.app_window)
        dialog.setWindowTitle(self._text("Investigation run comparison", "调查运行比较"))
        dialog.resize(900, 480)
        layout = QtWidgets.QVBoxLayout(dialog)
        rows = []
        for run, summary in summaries:
            for body, values in summary["bodies"].items():
                rows.append((
                    self._run_display_name(run),
                    body,
                    values.get("last_time", ""),
                    values.get("solver_frames", 0),
                    values.get("particle_count", ""),
                    values.get("bounds_min", ""),
                    values.get("bounds_max", ""),
                ))
        table = QtWidgets.QTableWidget(len(rows), 7, dialog)
        table.setHorizontalHeaderLabels([
            self._text("Run", "运行"),
            self._text("Body", "物体"),
            self._text("Final time", "最终时间"),
            self._text("Frames", "帧数"),
            self._text("Particles", "粒子数"),
            self._text("Bounds min", "边界最小值"),
            self._text("Bounds max", "边界最大值"),
        ])
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                table.setItem(row, column, QtWidgets.QTableWidgetItem(str(value)))
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        button = QtWidgets.QPushButton(self._text("Close", "关闭"), dialog)
        button.clicked.connect(dialog.accept)
        layout.addWidget(button)
        dialog.exec()

    def compare_time_series(
        self,
        investigation_id: str,
        run_ids: list[str],
        *,
        overlay_by_variable: bool = False,
    ) -> None:
        from ..results import TimeSeriesFile, read_dat_series, resolve_run_data_dir

        combined = []
        for run_id in run_ids:
            run = next(
                item for item in self.store.runs(investigation_id)
                if item["run_id"] == run_id
            )
            if run.get("status") != "succeeded":
                raise ValueError(
                    f"Time-series comparison requires succeeded runs; "
                    f"{self._run_display_name(run)} is {run.get('status')}."
                )
            data_dir = resolve_run_data_dir(self.store.output_directory(investigation_id, run_id))
            for series in read_dat_series(data_dir):
                combined.append(TimeSeriesFile(
                    name=f"{self._run_display_name(run)} / {series.name}",
                    times=series.times,
                    columns=series.columns,
                ))
        if not combined:
            raise ValueError("Selected runs contain no readable time-series files.")
        self.session.runtime.show_time_series_comparison(
            combined,
            overlay_by_variable=overlay_by_variable,
        )

    def export_investigation(self) -> None:
        investigation_id = self._ensure_current()
        if investigation_id is None:
            return
        _, QtWidgets = self._qt()
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.session.runtime.plotter.app_window,
            self._text("Export investigation", "导出调查"),
            str(Path.home() / "investigation.zip"),
            "ZIP archive (*.zip)",
        )
        if not path:
            return
        destination = self.store.export(investigation_id, path)
        self._message(
            self._text("Investigation exported", "调查已导出"),
            str(destination),
        )
