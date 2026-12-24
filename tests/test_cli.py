"""Tests for the sphinxsim CLI."""

import json
import importlib.util
import importlib
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import sphinxsim
from sphinxsim.cli import (
    _config_spatial_dim,
    _load_config,
    _new_json_editor_list_item,
    _shell_completion_matches,
    main,
)
from sphinxsim.cli import _build_parser
from sphinxsim.llm.common import LLMRepairWarning


def _has_native_extension() -> bool:
    if importlib.util.find_spec("_sphinxsys_core_2d") is None:
        return False
    try:
        importlib.import_module("_sphinxsys_core_2d")
    except ImportError:
        return False
    return True


def _valid_data() -> dict:
    return {
        "simulation_type": "fluid_dynamics",
        "geometries": {
            "system_domain": {"lower_bound": [0.0, 0.0], "upper_bound": [1.0, 1.0]},
            "global_resolution": {"particle_spacing": 0.025},
            "shapes": [
                {
                    "name": "WaterBody",
                    "type": "bounding_box",
                    "lower_bound": [0.0, 0.0],
                    "upper_bound": [0.4, 0.2],
                },
                {
                    "name": "WallBoundary",
                    "type": "multipolygon",
                    "polygons": [
                        {
                            "operation": "union",
                            "type": "container_box",
                            "inner_box": {
                                "lower_bound": [0.0, 0.0],
                                "upper_bound": [1.0, 1.0],
                            },
                            "thickness": 0.1
                        }
                    ]
                }
            ],
            "oriented_boxes": [
                {
                    "name": "Inlet",
                    "type": "region",
                    "half_size": [0.1, 0.05],
                    "transform": {"translation": [0.05, 0.2], "rotation_angle": 0.0},
                }
            ],
        },
        "particle_generation": {
            "bodies": [
                {"name": "WaterBody"},
                {"name": "WallBoundary", "solid_body": {}},
            ],
            "relaxation_parameters": {"total_iterations": 1},
        },
        "fluid_bodies": [
            {
                "name": "WaterBody",
                "material": {
                    "type": "weakly_compressible_fluid",
                    "density": 1000.0,
                },
                "particle_reserve_factor": 100.0,
            }
        ],
        "solid_bodies": [{"name": "WallBoundary", "material": {"type": "rigid_body"}}],
        "gravity": [0.0, -1.0],
        "observers": [
            {
                "name": "Observer",
                "observed_body": "WaterBody",
                "variable": {"real_type": "Pressure"},
                "positions": [[0.5, 0.2]],
            }
        ],
        "fluid_boundary_conditions": [
            {
                "body_name": "WaterBody",
                "oriented_box": "Inlet",
                "type": "emitter",
                "inflow_speed": 1.0,
            }
        ],
        "solver_parameters": {
            "end_time": 1.0,
            "output_interval": 0.01,
            "screen_interval": 100,
            "fluid_dynamics": {
                "acoustic_cfl": 0.6,
                "advection_cfl": 0.25,
                "particle_sort_frequency": 100,
            },
        },
    }


def _valid_3d_data() -> dict:
    data = json.loads(json.dumps(_valid_data()))
    data["geometries"]["system_domain"] = {
        "lower_bound": [0.0, 0.0, 0.0],
        "upper_bound": [1.0, 1.0, 1.0],
    }
    data["geometries"]["shapes"] = [
        {
            "name": "WaterBody",
            "type": "bounding_box",
            "lower_bound": [0.0, 0.0, 0.0],
            "upper_bound": [0.4, 0.2, 0.2],
        },
        {
            "name": "WallBoundary",
            "type": "bounding_box",
            "lower_bound": [0.0, 0.0, 0.0],
            "upper_bound": [1.0, 1.0, 1.0],
        },
    ]
    data["geometries"]["oriented_boxes"] = []
    data["gravity"] = [0.0, 0.0, -1.0]
    data["observers"][0]["positions"] = [[0.5, 0.2, 0.1]]
    data["fluid_boundary_conditions"] = []
    return data


class _FakeSimulation:
    last_output_dir = None
    last_keep_existing = None

    def __init__(self, config_path, output_root=None, keep_existing=True):
        self.config_path = config_path
        self.keep_existing = keep_existing
        type(self).last_keep_existing = keep_existing
        if output_root is not None:
            self.output_dir = output_root
            type(self).last_output_dir = output_root

    def resetOutputRoot(self, output_dir):
        self.output_dir = output_dir
        type(self).last_output_dir = output_dir

    def buildGeometries(self):
        pass

    def generateParticles(self):
        pass

    def buildSimulation(self):
        pass

    def initializeSimulation(self):
        pass

    def run(self):
        pass


class _FakeNativeModule:
    SPHSimulation = _FakeSimulation


class TestLoadConfigHelper:
    def _write(self, build_temp_path: Path, data: dict) -> Path:
        p = build_temp_path / "cfg.json"
        p.write_text(json.dumps(data))
        return p

    def test_valid_returns_config_and_zero(self, build_temp_path):
        p = self._write(build_temp_path, _valid_data())
        config, rc = _load_config(p)
        assert rc == 0
        assert config is not None
        assert config.fluid_bodies[0].name == "WaterBody"

    def test_missing_file_returns_none_and_nonzero(self, build_temp_path):
        config, rc = _load_config(build_temp_path / "missing.json")
        assert config is None
        assert rc != 0

    def test_bad_json_returns_none_and_nonzero(self, build_temp_path):
        p = build_temp_path / "bad.json"
        p.write_text("{{{{")
        config, rc = _load_config(p)
        assert config is None
        assert rc != 0

    def test_invalid_schema_returns_none_and_nonzero(self, build_temp_path):
        bad = _valid_data()
        bad["fluid_bodies"] = []
        p = self._write(build_temp_path, bad)
        config, rc = _load_config(p)
        assert config is None
        assert rc != 0


class TestSpatialDimension:
    def test_infers_2d_from_domain(self):
        config = sphinxsim.SimulationConfig.model_validate(_valid_data())
        assert _config_spatial_dim(config) == 2

    def test_infers_3d_from_domain(self):
        config = sphinxsim.SimulationConfig.model_validate(_valid_3d_data())
        assert _config_spatial_dim(config) == 3


class TestJsonEditorListItems:
    def test_shell_editor_refresh_replaces_entries_for_new_config(self, tmp_path, monkeypatch):
        pytest.importorskip("qtpy")
        from qtpy import QtCore, QtWidgets
        from sphinxsim import cli as cli_mod
        from sphinxsim.config.schemas import SimulationConfig

        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        config_a_path = tmp_path / "case-a.json"
        config_b_path = tmp_path / "case-b.json"
        data_a = _valid_data()
        data_b = _valid_3d_data()
        config_a_path.write_text(json.dumps(data_a), encoding="utf-8")
        config_b_path.write_text(json.dumps(data_b), encoding="utf-8")
        window = QtWidgets.QMainWindow()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = type("FakePlotter", (), {"app_window": window})()

        assert runtime._install_json_editor(
            SimulationConfig.model_validate(data_a),
            config_path=config_a_path,
            with_particles=False,
        )
        editor = runtime._json_editor
        assert editor["refresh"](
            SimulationConfig.model_validate(data_b),
            config_b_path,
            False,
        )
        app.processEvents()

        assert editor["config_path"]() == config_b_path
        assert editor["payload"]()["geometries"]["system_domain"]["lower_bound"] == [
            0.0,
            0.0,
            0.0,
        ]
        iterator = QtWidgets.QTreeWidgetItemIterator(editor["tree"])
        while iterator.value() is not None:
            item = iterator.value()
            if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == (
                "geometries.system_domain.lower_bound"
            ):
                widget = editor["tree"].itemWidget(item, 1)
                assert widget.text() == "[0.0, 0.0, 0.0]"
                break
            iterator += 1
        else:
            raise AssertionError("The refreshed editor is missing system_domain.lower_bound")
        QtCore.QCoreApplication.sendPostedEvents(
            None, QtCore.QEvent.Type.DeferredDelete
        )
        active_input_widgets = 0
        iterator = QtWidgets.QTreeWidgetItemIterator(editor["tree"])
        while iterator.value() is not None:
            if isinstance(
                editor["tree"].itemWidget(iterator.value(), 1),
                QtWidgets.QLineEdit,
            ):
                active_input_widgets += 1
            iterator += 1
        assert len(editor["tree"].findChildren(QtWidgets.QLineEdit)) == active_input_widgets

        runtime.close()
        window.close()
        app.processEvents()

    def test_circle_primitive_variant_gets_editable_fields(self):
        from sphinxsim.config.schemas import PrimitiveConfig
        from sphinxsim.json_editor.editor import _schema_list_variants

        assert "circle" in _schema_list_variants(("geometries", "primitives"))
        item = _new_json_editor_list_item(("geometries", "primitives"), spatial_dim=2, variant="circle")
        assert item == {
            "name": "New primitive", "type": "circle",
            "center": [0.0, 0.0], "radius": 1.0, "resolution": 32,
        }
        assert PrimitiveConfig.model_validate(item).type == "circle"

    def test_empty_shapes_list_gets_an_editable_shape(self):
        item = _new_json_editor_list_item(("geometries", "shapes"), spatial_dim=2)

        assert item == {
            "name": "New shape",
            "type": "bounding_box",
            "lower_bound": [0.0, 0.0],
            "upper_bound": [1.0, 1.0],
        }

    def test_empty_nested_list_uses_a_schema_aware_object(self):
        item = _new_json_editor_list_item(
            ("initial_conditions", 0, "assignments"), spatial_dim=3
        )

        assert item == {"variable": {"real_type": "Pressure"}, "value": 0.0}

    @pytest.mark.parametrize("dimension", [2, 3])
    def test_observer_positions_are_editable_vectors(self, tmp_path, monkeypatch, dimension):
        pytest.importorskip("qtpy")
        from qtpy import QtWidgets
        from sphinxsim import cli as cli_mod

        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        data = _valid_data() if dimension == 2 else _valid_3d_data()
        data["observers"][0]["positions"] = []
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(data), encoding="utf-8")
        from sphinxsim.json_editor import JsonPropertyEditor

        workbench = JsonPropertyEditor()
        workbench.set_text(json.dumps(data), config_path=config_path)
        positions = ("observers", 0, "positions")
        workbench.tree.setCurrentItem(workbench._items[positions])
        workbench.buttons["Add"].click()
        position = (*positions, 0)
        assert workbench._fields[position].text() == json.dumps([0.0] * dimension)
        workbench._fields[position].setText(json.dumps([0.2] * dimension))
        assert workbench.validate_config().observers[0].positions == [[0.2] * dimension]
        workbench.revert()
        assert json.loads(workbench.text())["observers"][0]["positions"] == [[0.0] * dimension]
        workbench.close()

        window = QtWidgets.QMainWindow()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = type("FakePlotter", (), {"app_window": window})()
        updates = []
        runtime.show_or_update = lambda config, **kwargs: updates.append(config) or 0
        assert runtime._install_json_editor(
            sphinxsim.SimulationConfig.model_validate(data),
            config_path=config_path,
            with_particles=False,
        )
        editor = runtime._json_editor
        content = editor["widget"]
        editor["tree"].setCurrentItem(content._items[positions])
        editor["context_actions"]["add"].trigger()
        app.processEvents()
        assert editor["payload"]()["observers"][0]["positions"] == [[0.0] * dimension]
        assert isinstance(content._fields[position], QtWidgets.QLineEdit)
        assert content._items[position].childCount() == 0
        editor["tree"].setCurrentItem(content._items[position])
        editor["context_actions"]["duplicate"].trigger()
        app.processEvents()
        editor["tree"].setCurrentItem(content._items[position])
        QtWidgets.QApplication.clipboard().setText("[0.1]")
        editor["value_actions"]["paste"].trigger()
        assert "expected a vector" in editor["status"].text()
        content._fields[position].setText("[0.1]")
        editor["shortcut"].activated.emit()
        assert not updates
        assert json.loads(config_path.read_text(encoding="utf-8"))["observers"][0][
            "positions"
        ] == []
        vector = [0.1] * dimension
        content._fields[position].setText(json.dumps(vector))
        editor["shortcut"].activated.emit()
        assert json.loads(config_path.read_text(encoding="utf-8"))["observers"][0][
            "positions"
        ] == [vector, [0.0] * dimension]
        assert len(updates) == 1
        runtime.close()
        window.close()
        app.processEvents()

    def test_editor_preserves_sparse_dambreak_json_and_hides_nulls(
        self, tmp_path, monkeypatch
    ):
        pytest.importorskip("qtpy")
        from qtpy import QtCore, QtWidgets

        from sphinxsim import cli as cli_mod

        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        source_path = (
            Path(__file__).parent
            / "test_simulation"
            / "test_2d_simulation"
            / "cases"
            / "dambreak"
            / "config.json"
        )
        raw_payload = json.loads(source_path.read_text(encoding="utf-8"))
        raw_payload["startup_acceleration"] = None
        config_path = tmp_path / "dambreak.json"
        config_path.write_text(json.dumps(raw_payload), encoding="utf-8")
        config = sphinxsim.SimulationConfig.model_validate(raw_payload)
        window = QtWidgets.QMainWindow()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = type("FakePlotter", (), {"app_window": window})()

        assert runtime._install_json_editor(
            config,
            config_path=config_path,
            with_particles=False,
        )
        editor = runtime._json_editor
        tree = editor["tree"]

        def find_displayed_paths(item):
            path = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
            paths = {path} if path is not None else set()
            for index in range(item.childCount()):
                paths.update(find_displayed_paths(item.child(index)))
            return paths

        displayed_paths = set()
        for index in range(tree.topLevelItemCount()):
            displayed_paths.update(find_displayed_paths(tree.topLevelItem(index)))

        source_payload = json.loads(source_path.read_text(encoding="utf-8"))
        assert "continuum_bodies" not in source_payload
        assert "body_constraints" not in source_payload
        assert "extra_constraints" not in source_payload
        assert "continuum_bodies" not in displayed_paths
        assert "body_constraints" not in displayed_paths
        assert "extra_constraints" not in displayed_paths
        assert "geometries.system_domain" not in displayed_paths
        assert "startup_acceleration" not in displayed_paths

        runtime.close()
        window.close()
        app.processEvents()

    def test_saving_edit_preserves_sparse_json_and_collapsed_tree_state(
        self, tmp_path, monkeypatch
    ):
        pytest.importorskip("qtpy")
        from qtpy import QtCore, QtWidgets

        from sphinxsim import cli as cli_mod

        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        config = sphinxsim.SimulationConfig.model_validate(_valid_data())
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(_valid_data()), encoding="utf-8")
        window = QtWidgets.QMainWindow()
        runtime = cli_mod._ShellPreviewRuntime()
        runtime.plotter = type("FakePlotter", (), {"app_window": window})()

        assert runtime._install_json_editor(
            config,
            config_path=config_path,
            with_particles=False,
        )
        editor = runtime._json_editor
        tree = editor["tree"]
        tree.collapseAll()

        iterator = QtWidgets.QTreeWidgetItemIterator(tree)
        end_time = None
        while iterator.value() is not None:
            item = iterator.value()
            if (
                item.data(0, QtCore.Qt.ItemDataRole.UserRole)
                == "solver_parameters.end_time"
            ):
                end_time = tree.itemWidget(item, 1)
                break
            iterator += 1
        assert end_time is not None
        end_time.setText("2.0")

        def refresh_after_save(updated_config, *, resolved_config_path, with_particles, force):
            assert force is True
            assert editor["refresh"](
                updated_config, resolved_config_path, with_particles
            )
            return 0

        runtime.show_or_update = refresh_after_save
        editor["shortcut"].activated.emit()
        app.processEvents()

        saved_payload = json.loads(config_path.read_text(encoding="utf-8"))
        assert "body_constraints" not in saved_payload
        assert "extra_constraints" not in saved_payload
        assert "continuum_bodies" not in saved_payload
        assert "primitives" not in saved_payload["geometries"]
        assert saved_payload["solver_parameters"]["end_time"] == pytest.approx(2.0)
        top_level_labels = {
            tree.topLevelItem(index).text(0)
            for index in range(tree.topLevelItemCount())
        }
        assert "Body constraints" not in top_level_labels
        assert "Continuum bodies" not in top_level_labels
        assert "Primitives" not in {
            tree.topLevelItem(index).child(child_index).text(0)
            for index in range(tree.topLevelItemCount())
            for child_index in range(tree.topLevelItem(index).childCount())
        }
        assert not any(
            tree.topLevelItem(index).isExpanded()
            for index in range(tree.topLevelItemCount())
        )

        runtime.close()
        window.close()


class TestCLIGenerate:
    def test_generate_stdout(self, capsys):
        rc = main(["generate", "water flowing through a pipe"])
        assert rc == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "simulation_type" in data
        assert "geometries" in data
        assert "solver_parameters" in data

    def test_generate_to_file(self, build_temp_path):
        out_file = build_temp_path / "cfg.json"
        rc = main(["generate", "elastic beam bending", "-o", str(out_file)])
        assert rc == 0
        assert out_file.exists()
        data = json.loads(out_file.read_text())
        assert data["simulation_type"] == "continuum_dynamics"

    def test_generate_creates_parent_dirs(self, build_temp_path):
        out_file = build_temp_path / "nested" / "dir" / "cfg.json"
        rc = main(["generate", "water flow", "-o", str(out_file)])
        assert rc == 0
        assert out_file.exists()

    def test_generate_oserror_returns_nonzero(self, build_temp_path, capsys):
        out_file = build_temp_path / "cfg.json"
        with patch("sphinxsim.cli.Path.write_text", side_effect=OSError("disk full")):
            rc = main(["generate", "water flow", "-o", str(out_file)])
        assert rc != 0
        assert "disk full" in capsys.readouterr().err

    def test_generate_empty_description_returns_nonzero(self):
        rc = main(["generate", ""])
        assert rc != 0

    def test_generate_preserves_post_llm_pi_angle_expression(self, capsys):
        payload = json.loads(
            Path("tests/test_simulation/test_3d_simulation/cases/repose_angle/config.json").read_text()
        )
        payload["continuum_bodies"][0]["material"]["friction_angle"] = "pi/6"

        class PiAngleLLM:
            def generate(self, description):
                return sphinxsim.SimulationConfig.model_validate(payload)

        with patch("sphinxsim.cli.get_llm", return_value=PiAngleLLM()):
            rc = main(["generate", "landslide with friction angle pi/6"])

        captured = capsys.readouterr()
        assert rc == 0
        assert "Physical correction applied" not in captured.err
        generated = json.loads(captured.out)
        assert generated["continuum_bodies"][0]["material"]["friction_angle"] == "pi/6"

    def test_generate_reports_llm_repair_changes(self, capsys):
        config = sphinxsim.SimulationConfig.model_validate(_valid_data())

        class RepairingLLM:
            def generate(self, description):
                import warnings

                warnings.warn(
                    "LLM repaired the generated config after validation failed: "
                    "continuum_bodies[0].material.poisson_ratio: 0.6 -> 0.3",
                    LLMRepairWarning,
                )
                return config

        with patch("sphinxsim.cli.get_llm", return_value=RepairingLLM()):
            rc = main(["generate", "landslide"])

        captured = capsys.readouterr()
        assert rc == 0
        assert "LLM repair applied" in captured.err
        assert "poisson_ratio: 0.6 -> 0.3" in captured.err


class TestCLIValidate:
    def _write_config(self, build_temp_path: Path, data: dict) -> Path:
        p = build_temp_path / "config.json"
        p.write_text(json.dumps(data))
        return p

    def test_valid_config(self, build_temp_path, capsys):
        p = self._write_config(build_temp_path, _valid_data())
        rc = main(["validate", str(p)])
        assert rc == 0
        output = capsys.readouterr().out
        assert "Generated configuration" in output
        assert "Simulation type" in output
        assert "Fluid bodies" in output

    def test_invalid_config(self, build_temp_path):
        bad = _valid_data()
        bad["solver_parameters"] = {"end_time": 1.0}
        p = self._write_config(build_temp_path, bad)
        rc = main(["validate", str(p)])
        assert rc != 0

    def test_missing_file(self, build_temp_path):
        rc = main(["validate", str(build_temp_path / "nonexistent.json")])
        assert rc != 0

    def test_bad_json(self, build_temp_path):
        p = build_temp_path / "bad.json"
        p.write_text("not json {{{")
        rc = main(["validate", str(p)])
        assert rc != 0


class TestCLIRun:
    def _write_valid(self, build_temp_path: Path) -> Path:
        p = build_temp_path / "config.json"
        p.write_text(json.dumps(_valid_data()))
        return p

    def _write_valid_3d(self, build_temp_path: Path) -> Path:
        p = build_temp_path / "config_3d.json"
        p.write_text(json.dumps(_valid_3d_data()))
        return p

    def test_run_completes(self, build_temp_path, capsys):
        if not _has_native_extension():
            pytest.skip("_sphinxsys_core_2d is not available in this environment")
        p = self._write_valid(build_temp_path)
        rc = main(["run", str(p), "--trial-root", str(build_temp_path)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "complete" in out.lower()

    def test_run_missing_file(self, build_temp_path):
        if not _has_native_extension():
            pytest.skip("_sphinxsys_core_2d is not available in this environment")
        rc = main(["run", str(build_temp_path / "nope.json")])
        assert rc != 0

    def test_run_selects_3d_native_module(self, build_temp_path):
        p = self._write_valid_3d(build_temp_path)
        with patch("sphinxsim.cli.load_sphinxsys_core_nd", return_value=_FakeNativeModule) as load_native:
            rc = main(
                ["run", str(p), "--trial-root", str(build_temp_path)]
            )

        assert rc == 0
        load_native.assert_called_once_with(3)
        assert list(build_temp_path.glob("sphinxsim_run_*.json")) == []

    def test_run_uses_workspace_staging_and_records_success(self, build_temp_path):
        from sphinxsim.runtime.trials import TrialStore

        p = self._write_valid_3d(build_temp_path)
        with patch("sphinxsim.cli.load_sphinxsys_core_nd", return_value=_FakeNativeModule):
            assert main(["run", str(p), "--trial-root", str(build_temp_path)]) == 0

        trials = TrialStore(build_temp_path)
        record = trials.record()
        assert Path(_FakeSimulation.last_output_dir) == trials.output_root
        assert _FakeSimulation.last_keep_existing is True
        assert record is not None
        assert record["state"] == "succeeded"
        assert all(
            not item["path"].startswith(".sphinxsim_run_")
            for item in record["project"]["files"]
        )
        trials.output_directory.mkdir()
        candidate = trials.candidate(p)
        assert candidate is not None
        assert candidate["config_matches"] is True
        assert candidate["project_matches"] is True

    def test_run_write_failure_cleans_temp_config(
        self, build_temp_path, monkeypatch, capsys
    ):
        import sphinxsim.cli as cli_mod

        config_path = self._write_valid_3d(build_temp_path)
        real_named_temporary_file = cli_mod.tempfile.NamedTemporaryFile
        temporary_paths = []

        class FailingTemporaryFile:
            def __init__(self, *args, **kwargs):
                self.handle = real_named_temporary_file(*args, **kwargs)
                self.name = self.handle.name
                temporary_paths.append(Path(self.name))

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                self.handle.close()

            def write(self, _content):
                raise OSError("write failed")

        monkeypatch.setattr(
            cli_mod.tempfile, "NamedTemporaryFile", FailingTemporaryFile
        )
        with patch("sphinxsim.cli.load_sphinxsys_core_nd", return_value=_FakeNativeModule):
            assert main(["run", str(config_path)]) == 1

        assert len(temporary_paths) == 1
        assert not temporary_paths[0].exists()
        assert "write failed" in capsys.readouterr().err

    def test_run_accepts_isolated_output_directory(self, build_temp_path, capsys):
        p = self._write_valid_3d(build_temp_path)
        output_dir = build_temp_path / "isolated_run"
        with patch("sphinxsim.cli.load_sphinxsys_core_nd", return_value=_FakeNativeModule):
            rc = main(["run", str(p), "--output-dir", str(output_dir)])

        assert rc == 0
        assert Path(_FakeSimulation.last_output_dir) == output_dir.resolve()
        assert output_dir.exists()
        assert str(output_dir.resolve()) in capsys.readouterr().out


class TestCLIUpdate:
    def _write_valid(self, build_temp_path: Path) -> Path:
        p = build_temp_path / "config.json"
        p.write_text(json.dumps(_valid_data()))
        return p

    def test_update_in_place(self, build_temp_path):
        p = self._write_valid(build_temp_path)
        rc = main(["update", str(p), "simulate for 2 s"])
        assert rc == 0
        data = json.loads(p.read_text())
        assert data["solver_parameters"]["end_time"] == pytest.approx(2.0)

    def test_update_to_output_file(self, build_temp_path):
        p = self._write_valid(build_temp_path)
        out = build_temp_path / "updated.json"
        rc = main(["update", str(p), "water flow with 5 mm resolution", "-o", str(out)])
        assert rc == 0
        assert out.exists()
        data = json.loads(out.read_text())
        assert data["geometries"]["global_resolution"]["particle_spacing"] == pytest.approx(0.005)

    def test_update_missing_file(self, build_temp_path):
        rc = main(["update", str(build_temp_path / "missing.json"), "simulate for 1 s"])
        assert rc != 0

    def test_top_level_cli_rejects_slash_style_commands(self):
        with pytest.raises(SystemExit):
            main(["/generate", "water flow"])

    def test_update_patch_mode_in_place(self, build_temp_path):
        p = self._write_valid(build_temp_path)
        rc = main(["update", str(p), "simulate for 2 s", "--patch-mode"])
        assert rc == 0
        data = json.loads(p.read_text())
        assert data["solver_parameters"]["end_time"] == pytest.approx(2.0)

    def test_update_patch_mode_dry_run_does_not_write(self, build_temp_path, capsys):
        p = self._write_valid(build_temp_path)
        before = p.read_text()
        rc = main(["update", str(p), "simulate for 3 s", "--patch-mode", "--dry-run"])
        assert rc == 0
        after = p.read_text()
        assert after == before
        out = capsys.readouterr().out
        assert "Dry run" in out

    def test_update_patch_mode_strict_failure(self, build_temp_path):
        class _BadPatchLLM:
            def update(self, existing, description):
                return existing

            def update_patch(self, existing, description, strict=True):
                return {
                    "schema_version": "1.0",
                    "strict": True,
                    "operations": [
                        {
                            "op": "append_item",
                            "path": "solver_parameters.end_time",
                            "value": 1,
                        }
                    ],
                }

        p = self._write_valid(build_temp_path)
        with patch("sphinxsim.cli.get_llm", return_value=_BadPatchLLM()):
            rc = main(["update", str(p), "simulate for 1 s", "--patch-mode", "--strict", "true"])
        assert rc != 0

    def test_update_unexpected_provider_exception_returns_nonzero(self, build_temp_path):
        class _BoomLLM:
            def update(self, existing, description):
                raise TypeError("boom")

        p = self._write_valid(build_temp_path)
        with patch("sphinxsim.cli.get_llm", return_value=_BoomLLM()):
            rc = main(["update", str(p), "simulate for 1 s"])
        assert rc != 0


class TestCLIShell:
    def test_shell_generate_then_update_auto_validates(self, build_temp_path, capsys):
        cfg = build_temp_path / "shell_config.json"
        shell_rel_cfg = f"pytest-temp/{build_temp_path.name}/shell_config.json"
        inputs = [
            f'generate "water dam break simulation" {shell_rel_cfg}',
            'update "simulate for 2 s"',
            "exit",
        ]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])

        assert rc == 0
        assert cfg.exists()
        data = json.loads(cfg.read_text())
        assert data["fluid_bodies"][0]["name"] == "WaterBody"
        assert data["solver_parameters"]["end_time"] == pytest.approx(2.0)

        out = capsys.readouterr().out
        assert "Auto-validation passed" in out

    def test_shell_accepts_slash_style_commands(self, build_temp_path):
        cfg = build_temp_path / "shell_slash_config.json"
        shell_rel_cfg = f"pytest-temp/{build_temp_path.name}/shell_slash_config.json"
        inputs = [
            f"/generate water dam break simulation {shell_rel_cfg}",
            "/update simulate for 2 s",
            "exit",
        ]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])

        assert rc == 0
        assert cfg.exists()
        data = json.loads(cfg.read_text())
        assert data["solver_parameters"]["end_time"] == pytest.approx(2.0)

    def test_shell_run_selects_3d_native_module(self, build_temp_path):
        from sphinxsim import cli as cli_mod

        cfg = build_temp_path / "shell_3d_config.json"
        cfg.write_text(json.dumps(_valid_3d_data()))
        shell_rel_cfg = f"pytest-temp/{build_temp_path.name}/shell_3d_config.json"
        inputs = [f"load {shell_rel_cfg}", "run", "exit"]
        preview_runtime = cli_mod._ShellPreviewRuntime()

        with (
            patch("builtins.input", side_effect=inputs),
            patch("sphinxsim.cli.load_sphinxsys_core_nd", return_value=_FakeNativeModule) as load_native,
            patch("sphinxsim.cli._ShellPreviewRuntime", return_value=preview_runtime),
            patch.object(preview_runtime, "show_or_update", return_value=0),
        ):
            rc = main(["shell"])

        assert rc == 0
        load_native.assert_called_once_with(3)
        assert preview_runtime._animation_run_completed is False
        assert preview_runtime._animation_output_dir is None

    def test_shell_update_before_load_errors(self, build_temp_path, capsys):
        inputs = ['update "simulate for 2 s"', "exit"]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])

        assert rc == 0
        err = capsys.readouterr().err
        assert "No config loaded" in err

    def test_shell_explore_returns_answer(self, build_temp_path, capsys):
        inputs = ['explore "what are top-level schema fields?"', "exit"]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])

        assert rc == 0
        out = capsys.readouterr().out
        assert "Top-level SimulationConfig fields" in out

    def test_shell_update_patch_mode_applies(self, build_temp_path):
        cfg = build_temp_path / "shell_patch_apply.json"
        shell_rel_cfg = f"pytest-temp/{build_temp_path.name}/shell_patch_apply.json"
        inputs = [
            f'generate "water dam break simulation" {shell_rel_cfg}',
            'update --patch-mode "simulate for 2 s"',
            "exit",
        ]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])

        assert rc == 0
        data = json.loads(cfg.read_text())
        assert data["solver_parameters"]["end_time"] == pytest.approx(2.0)

    def test_shell_update_patch_mode_dry_run_does_not_write(self, build_temp_path):
        cfg = build_temp_path / "shell_patch_dry_run.json"
        shell_rel_cfg = f"pytest-temp/{build_temp_path.name}/shell_patch_dry_run.json"
        inputs = [
            f'generate "water flow for 1 s" {shell_rel_cfg}',
            'update --patch-mode --dry-run "simulate for 2 s"',
            "exit",
        ]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])

        assert rc == 0
        data = json.loads(cfg.read_text())
        assert data["solver_parameters"]["end_time"] == pytest.approx(1.0)

    def test_shell_geometry_update_after_generate_is_allowed(self, build_temp_path):
        cfg = build_temp_path / "shell_geometry_update.json"
        shell_rel_cfg = f"pytest-temp/{build_temp_path.name}/shell_geometry_update.json"
        inputs = [
            f'generate "water dam break simulation" {shell_rel_cfg}',
            'update "water flow with 5 mm resolution"',
            "exit",
        ]
        with patch("builtins.input", side_effect=inputs):
            rc = main(["shell"])

        assert rc == 0
        data = json.loads(cfg.read_text())
        assert data["geometries"]["global_resolution"]["particle_spacing"] == pytest.approx(0.005)


class TestCLIExplore:
    def test_explore_outputs_schema_guidance(self, capsys):
        rc = main(["explore", "what can I configure in SimulationConfig?"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Top-level SimulationConfig fields" in out

    def test_explore_empty_question_returns_nonzero(self, capsys):
        rc = main(["explore", ""])
        assert rc != 0
        err = capsys.readouterr().err
        assert "question must not be empty" in err


class TestCLIVersion:
    def test_version_matches_package(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            main(["--version"])
        assert exc_info.value.code == 0
        out = capsys.readouterr().out
        assert sphinxsim.__version__ in out

class TestCLIGenerateCompletion:
    def test_generate_completion_bash(self, capsys):
        """Test bash shell completion generation."""
        parser = _build_parser()
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(["--generate-completion", "bash"])
        assert exc_info.value.code == 0

        captured = capsys.readouterr()
        assert "_sphinxsim_completion" in captured.out
        assert "generate" in captured.out

    def test_generate_completion_zsh(self, capsys):
        """Test zsh shell completion generation."""
        parser = _build_parser()
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(["--generate-completion", "zsh"])
        assert exc_info.value.code == 0

        captured = capsys.readouterr()
        assert "#compdef sphinxsim" in captured.out
        assert "generate" in captured.out

    def test_generate_completion_fish(self, capsys):
        """Test fish shell completion generation."""
        parser = _build_parser()
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(["--generate-completion", "fish"])
        assert exc_info.value.code == 0

        captured = capsys.readouterr()
        assert "complete -c sphinxsim" in captured.out
        assert "generate" in captured.out


class TestShellCompletion:
    def test_completes_shell_commands(self):
        assert _shell_completion_matches("", "val") == ["validate"]
        assert _shell_completion_matches("", "pl") == ["plot"]

    def test_completes_file_arguments(self, tmp_path, monkeypatch):
        (tmp_path / "config.json").touch()
        (tmp_path / "configs").mkdir()
        monkeypatch.chdir(tmp_path)

        assert _shell_completion_matches("load ", "con") == [
            "config.json",
            "configs/",
        ]
        assert _shell_completion_matches("generate ", "con") == [
            "config.json",
            "configs/",
        ]
        assert _shell_completion_matches("plot --output-dir ", "con") == [
            "config.json",
            "configs/",
        ]
        assert _shell_completion_matches("update ", "con") == []

    def test_completes_nested_path_arguments(self, tmp_path, monkeypatch):
        nested_dir = tmp_path / "configs" / "nested"
        nested_dir.mkdir(parents=True)
        (nested_dir / "config.json").touch()
        monkeypatch.chdir(tmp_path)

        assert _shell_completion_matches("load ", "configs/ne") == [
            "configs/nested/"
        ]
        assert _shell_completion_matches("load ", "configs/nested/con") == [
            "configs/nested/config.json"
        ]

    @pytest.mark.skipif(sys.platform == "win32", reason="GNU readline integration")
    def test_readline_completes_nested_paths(self, tmp_path, monkeypatch):
        from sphinxsim import cli as cli_mod

        nested_dir = tmp_path / "configs" / "nested"
        nested_dir.mkdir(parents=True)
        (nested_dir / "config.json").touch()
        monkeypatch.chdir(tmp_path)
        readline = cli_mod.readline
        assert readline is not None
        old_completer = readline.get_completer()
        old_delimiters = readline.get_completer_delims()
        try:
            cli_mod._configure_shell_readline()
            assert "/" not in readline.get_completer_delims()
            monkeypatch.setattr(readline, "get_line_buffer", lambda: "load configs/ne")
            monkeypatch.setattr(readline, "get_begidx", lambda: len("load "))

            assert cli_mod._shell_readline_completer("configs/ne", 0) == (
                "configs/nested/"
            )
        finally:
            readline.set_completer(old_completer)
            readline.set_completer_delims(old_delimiters)

    def test_completes_home_relative_path(self, tmp_path, monkeypatch):
        monkeypatch.setenv("USERPROFILE" if sys.platform == "win32" else "HOME", str(tmp_path))
        (tmp_path / "config.json").touch()
        assert _shell_completion_matches("load ", "~/con") == [
            "~/config.json"
        ]

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path separators")
    def test_completes_windows_absolute_and_backslash_paths(self, tmp_path, monkeypatch):
        nested_dir = tmp_path / "configs" / "nested"
        nested_dir.mkdir(parents=True)
        (nested_dir / "config.json").touch()
        monkeypatch.chdir(tmp_path)

        assert _shell_completion_matches("load ", "configs\\ne") == [
            "configs\\nested/"
        ]
        assert _shell_completion_matches("load ", "configs\\nested\\con") == [
            "configs\\nested\\config.json"
        ]
        forward_path = nested_dir.as_posix()
        assert _shell_completion_matches("load ", f"{forward_path}/con") == [
            f"{forward_path}/config.json"
        ]

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows readline integration")
    def test_windows_readline_completes_commands_and_paths(self, tmp_path, monkeypatch):
        from sphinxsim import cli as cli_mod

        directory = tmp_path / "folder with spaces"
        directory.mkdir()
        config = directory / "config file.json"
        config.touch()
        plain_config = tmp_path / "plain.json"
        plain_config.touch()
        monkeypatch.chdir(tmp_path)
        readline = cli_mod.readline
        assert readline is not None
        mode = readline.rl.mode
        old_completer = readline.get_completer()
        old_delimiters = readline.get_completer_delims()
        old_line = mode.l_buffer.get_line_text()
        old_point = mode.l_buffer.point
        try:
            cli_mod._configure_shell_readline()
            for typed, expected in [
                ("val", "validate"),
                ("/pre", "/preview"),
                ("load folder", 'load "folder with spaces/'),
                ('load "folder with spaces/con', 'load "folder with spaces/config file.json"'),
                ('load "folder with spaces\\con', 'load "folder with spaces\\config file.json"'),
                (f'load "{str(config)[:-5]}', f'load "{config}"'),
                (f"load {str(plain_config)[:-5]}", f"load {plain_config}"),
                ('/generate water "folder with spaces\\con', '/generate water "folder with spaces\\config file.json"'),
                ('preview --screenshot "folder with spaces\\con', 'preview --screenshot "folder with spaces\\config file.json"'),
            ]:
                mode.l_buffer.set_line(typed)
                matches = mode._get_completions()
                assert matches == [expected]
                assert typed[:mode.begidx] + matches[0] + typed[mode.endidx:] == expected
                with patch.object(mode, "finalize"):
                    mode.complete(None)
                assert mode.l_buffer.get_line_text() == expected

            (tmp_path / "folder-simple").mkdir()
            mode.l_buffer.set_line("load fol")
            matches = mode._get_completions()
            assert matches == ['load "folder with spaces/', 'load "folder-simple/']
            with patch.object(mode, "finalize"), patch.object(mode, "_display_completions"):
                mode.complete(None)
            assert mode.l_buffer.get_line_text() == 'load "folder'
        finally:
            readline.set_completer(old_completer)
            readline.set_completer_delims(old_delimiters)
            mode.l_buffer.set_line(old_line, old_point)

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path parsing")
    @pytest.mark.parametrize("command", ["load", "/load"])
    @pytest.mark.parametrize("filename", ["config file.json", "config.json"])
    def test_windows_shell_loads_backslash_path(self, tmp_path, command, filename, capsys):
        config = tmp_path / filename
        config.write_text(json.dumps(_valid_data()))
        path = f'"{config}"' if " " in str(config) else str(config)
        with (
            patch("builtins.input", side_effect=[f"{command} {path}", "exit"]),
            patch("sphinxsim.cli._ShellPreviewRuntime.show_or_update", return_value=0),
        ):
            assert main(["shell"]) == 0
        assert f"Loaded config: {config}" in capsys.readouterr().out

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path parsing")
    def test_windows_shell_preserves_backslashes(self):
        from sphinxsim import cli as cli_mod

        path = r"C:\Users\me\config.json"
        assert cli_mod._split_shell_command(f"load {path}") == ["load", path]
        assert cli_mod._parse_shell_ai_cli_style(f"/generate water {path}") == [
            "generate", "water", path
        ]

    def test_missing_readline_reports_unavailable(self, capsys, monkeypatch):
        from sphinxsim import cli as cli_mod

        monkeypatch.setattr(cli_mod, "readline", None)
        cli_mod._configure_shell_readline()
        assert "completion and history are unavailable" in capsys.readouterr().err


class TestShellResilienceAndNativeIsolation:
    def test_shell_load_errors_stay_in_shell_and_preserve_active_config(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)
        valid_cfg = tmp_path / "good_case.json"
        valid_cfg.write_text(json.dumps(_valid_data()), encoding="utf-8")

        nested_dir = tmp_path / "cases_dir"
        nested_dir.mkdir()
        (nested_dir / "candidate_a.json").write_text("{}", encoding="utf-8")

        bad_json = tmp_path / "broken.json"
        bad_json.write_text("{not valid json", encoding="utf-8")

        foreign_json = tmp_path / "foreign.json"
        foreign_json.write_text(json.dumps([1, 2, 3]), encoding="utf-8")

        inputs = [
            "load",
            "load missing_case.json",
            f"load {nested_dir}",
            f"load {valid_cfg.name}",
            "load",
            "load typo_missing.json",
            f"load {nested_dir}",
            f"load {bad_json.name}",
            f"load {foreign_json.name}",
            "validate",
            "exit",
        ]
        with (
            patch("builtins.input", side_effect=inputs),
            patch("sphinxsim.cli._ShellPreviewRuntime.show_or_update", return_value=0),
        ):
            assert main(["shell"]) == 0

        captured = capsys.readouterr()
        # Missing file reports path in cwd rather than .build-temp
        assert f"File not found: {tmp_path / 'missing_case.json'}" in captured.err
        # Directory path does not crash with PermissionError/IsADirectoryError and suggests .json files
        assert "Path is a directory, expected a JSON config file:" in captured.err
        assert "candidate_a.json" in captured.err
        # Previously loaded config remained active after failed loads
        assert "Keeping current config:" in captured.err
        assert f"Reloaded and validated config: {valid_cfg}" in captured.out

    def test_shell_startup_with_missing_or_directory_arg_stays_interactive(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)
        valid_cfg = tmp_path / "recovered.json"
        valid_cfg.write_text(json.dumps(_valid_data()), encoding="utf-8")

        with (
            patch("builtins.input", side_effect=[f"load {valid_cfg.name}", "exit"]),
            patch("sphinxsim.cli._ShellPreviewRuntime.show_or_update", return_value=0),
        ):
            assert main(["shell", "nonexistent_startup.json"]) == 0

        captured = capsys.readouterr()
        assert "Starting shell without an active config" in captured.err
        assert f"Loaded config: {valid_cfg}" in captured.out

    def test_interactive_stdin_replaces_read_only_stream(self, monkeypatch, request):
        class ReadOnlyStdin:
            __slots__ = ()

            def isatty(self):
                return False

        original_stream = ReadOnlyStdin()
        monkeypatch.setattr(sys, "stdin", original_stream)
        with pytest.raises(AttributeError):
            original_stream.isatty = lambda: True

        stream = request.getfixturevalue("interactive_stdin")
        assert sys.stdin is stream
        assert stream.isatty()
        assert not original_stream.isatty()

    def test_shell_startup_config_immediately_previews(
        self, build_temp_path, interactive_stdin
    ):
        config = build_temp_path / "startup.json"
        config.write_text(json.dumps(_valid_data()), encoding="utf-8")

        with (
            patch("builtins.input", side_effect=["exit"]),
            patch(
                "sphinxsim.cli._ShellPreviewRuntime.show_or_update",
                return_value=0,
            ) as show_or_update,
        ):
            assert main(["shell", str(config)]) == 0

        show_or_update.assert_called_once()
        assert show_or_update.call_args.kwargs["resolved_config_path"] == config
        assert show_or_update.call_args.kwargs["with_particles"] is False

    def test_shell_load_keeps_active_config_when_editor_refresh_is_canceled(
        self, tmp_path, monkeypatch, capsys, interactive_stdin
    ):
        monkeypatch.chdir(tmp_path)
        first = tmp_path / "first.json"
        second = tmp_path / "second.json"
        first.write_text(json.dumps(_valid_data()), encoding="utf-8")
        second_data = _valid_data()
        second_data["gravity"] = [0.0, -8.0]
        second.write_text(json.dumps(second_data), encoding="utf-8")

        def cancel_second_preview(runtime, config, *, resolved_config_path, **_kwargs):
            runtime._preview_refresh_cancelled = Path(resolved_config_path) == second
            return 0

        with (
            patch("builtins.input", side_effect=["load first.json", "load second.json", "validate", "exit"]),
            patch(
                "sphinxsim.cli._ShellPreviewRuntime.show_or_update",
                autospec=True,
                side_effect=cancel_second_preview,
            ),
        ):
            assert main(["shell"]) == 0

        captured = capsys.readouterr()
        assert "Load canceled; keeping the current config." in captured.err
        assert f"Reloaded and validated config: {first}" in captured.out

    def test_shell_load_expands_tilde_home(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv(
            "USERPROFILE" if sys.platform == "win32" else "HOME",
            str(tmp_path),
        )
        home_cfg = tmp_path / "home_config.json"
        home_cfg.write_text(json.dumps(_valid_data()), encoding="utf-8")

        with (
            patch("builtins.input", side_effect=["load ~/home_config.json", "exit"]),
            patch("sphinxsim.cli._ShellPreviewRuntime.show_or_update", return_value=0),
        ):
            assert main(["shell"]) == 0

        assert f"Loaded config: {home_cfg}" in capsys.readouterr().out

    def test_shell_survives_hard_cpp_exit_during_run_and_preview_worker(
        self, tmp_path, monkeypatch, capsys
    ):
        from types import ModuleType
        from sphinxsim.visualization.native_worker import (
            SubprocessSPHSimulation,
            is_native_binding_module,
            run_geometry_builder_isolated,
        )

        monkeypatch.chdir(tmp_path)
        valid_cfg = tmp_path / "crash_case.json"
        valid_cfg.write_text(json.dumps(_valid_data()), encoding="utf-8")

        # 1. Verify is_native_binding_module distinguishes real .pyd/.so modules from test mocks
        fake_native = ModuleType("_sphinxsys_core_2d")
        fake_native.__file__ = str(tmp_path / "_sphinxsys_core_2d.pyd")
        assert is_native_binding_module(fake_native) is True
        assert is_native_binding_module(_FakeNativeModule) is False

        # 2. Simulate C++ calling exit(1) inside `sphinxsim shell` -> `run`
        crash_cmd = [
            sys.executable,
            "-c",
            "import os, sys; sys.stdout.write('Fatal C++ solver error\\n'); sys.stdout.flush(); os._exit(1)",
        ]
        real_popen = __import__("subprocess").Popen

        def crashing_run_popen(cmd, *args, **kwargs):
            if len(cmd) >= 4 and cmd[1:4] == ["-m", "sphinxsim", "run"]:
                return real_popen(crash_cmd, *args, **kwargs)
            return real_popen(cmd, *args, **kwargs)

        with (
            patch("sphinxsim.cli.load_sphinxsys_core_nd", return_value=fake_native),
            patch("sphinxsim.cli.subprocess.Popen", side_effect=crashing_run_popen),
            patch("builtins.input", side_effect=[f"load {valid_cfg.name}", "run", "validate", "exit"]),
            patch("sphinxsim.cli._ShellPreviewRuntime.show_or_update", return_value=0),
        ):
            assert main(["shell"]) == 0

        captured = capsys.readouterr()
        assert "Run failed with exit code 1" in captured.err
        assert f"Reloaded and validated config: {valid_cfg}" in captured.out

        # 3. Simulate C++ calling exit(1) inside native_worker for GeometryBuilder and SubprocessSPHSimulation
        worker_crash_script = (
            "import json, os, sys\n"
            "line = sys.stdin.readline()\n"
            "sys.stdout.write('Error: particle spacing is too small!\\n')\n"
            "sys.stdout.flush()\n"
            "os._exit(1)\n"
        )

        def crashing_worker_popen(cmd, *args, **kwargs):
            return real_popen([sys.executable, "-c", worker_crash_script], *args, **kwargs)

        with patch("sphinxsim.visualization.native_worker.subprocess.Popen", side_effect=crashing_worker_popen):
            with pytest.raises(RuntimeError, match="particle spacing is too small"):
                run_geometry_builder_isolated(2, valid_cfg, tmp_path / "out", tmp_path)

            sim_proxy = SubprocessSPHSimulation(2, valid_cfg, tmp_path / "out", tmp_path)
            with pytest.raises(RuntimeError, match="exit code 1"):
                sim_proxy.build_and_generate_particles()
