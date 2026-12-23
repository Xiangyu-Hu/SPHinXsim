import hashlib
import json
import shutil
import time
import uuid
import zipfile
from pathlib import Path

import pytest

from sphinxsim.desktop.investigations import InvestigationStore
from sphinxsim.desktop.investigation_ui import InvestigationController
from sphinxsim.operations import Operations
from sphinxsim.runtime.jobs import JobStore
from sphinxsim.runtime.trials import TrialStore

FIXTURES = Path(__file__).parent / "fixtures"


def _write_completed_job(store, project):
    job_id = str(uuid.uuid4())
    directory = store.jobs.directory / job_id
    directory.mkdir()
    (directory / "request.json").write_text(json.dumps({
        "version": 1,
        "kind": "run",
        "attempt": job_id,
        "project": project,
    }))
    (directory / "job.json").write_text(json.dumps({
        "version": 1,
        "id": job_id,
        "kind": "run",
        "state": "succeeded",
        "created_at": time.time(),
        "heartbeat": time.time(),
        "wall_seconds": 3600,
    }))
    return job_id


def test_investigation_run_freezes_case_and_records_job_reference(tmp_path, monkeypatch):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    store = InvestigationStore(tmp_path)
    investigation = store.create("Hull sensitivity")
    submission = {}

    def submit(self, entry, **kwargs):
        submission.update(entry=entry, **kwargs)
        return {
            "state": "queued",
            "reference": {
                "job_id": "00000000-0000-0000-0000-000000000001",
                "request_sha256": "a" * 64,
            },
        }

    monkeypatch.setattr(JobStore, "submit", submit)
    run = store.add_run(investigation["investigation_id"], tmp_path / "config.json")

    frozen_case = store.config_path(investigation["investigation_id"], run["run_id"])
    assert frozen_case.is_file()
    frozen_config = json.loads(frozen_case.read_text())
    mesh_paths = [
        item["file_name"]
        for item in frozen_config["geometries"]["shapes"]
        if item.get("file_name")
    ]
    assert mesh_paths and all(path.startswith("assets/") for path in mesh_paths)
    assert run["frozen_config_sha256"]
    assert submission["entry"] == run["case_file"]
    assert submission["expected_project"] == run["project"]
    assert submission["kind"] == "run"
    assert json.loads(
        (store.output_directory(investigation["investigation_id"], run["run_id"]) / "job-reference.json").read_text()
    )["reference"] == run["reference"]
    assert store.runs(investigation["investigation_id"], refresh=False) == [run]

    original_config = json.loads((tmp_path / "config.json").read_text())
    original_config["solver_parameters"]["end_time"] = 99
    (tmp_path / "config.json").write_text(json.dumps(original_config))
    assert json.loads(frozen_case.read_text())["solver_parameters"]["end_time"] != 99

    job_id = run["reference"]["job_id"]
    job_directory = store.jobs.directory / job_id
    raw_output = job_directory / "solver" / "output"
    raw_output.mkdir(parents=True)
    (raw_output / "observer.dat").write_text("run_time Pressure\n0 1\n")
    original_call = Operations.call

    def operation(self, name, arguments):
        if name == "job_status":
            return {"state": "succeeded"}
        if name == "results_inspect":
            return {"job": {"id": job_id}, "available": False}
        return original_call(self, name, arguments)

    monkeypatch.setattr(Operations, "call", operation)
    archive_path = store.export(
        investigation["investigation_id"], tmp_path / "run-bundle.zip"
    )
    with zipfile.ZipFile(archive_path) as bundle:
        assert (
            f"{investigation['investigation_id']}/raw/{run['run_id']}/output/observer.dat"
            in bundle.namelist()
        )


def test_investigation_run_alias_is_preserved_in_export(tmp_path):
    store = InvestigationStore(tmp_path)
    investigation = store.create("Aliases")
    investigation_id = investigation["investigation_id"]
    run_id = "run_001"
    run_directory = store._investigation_dir(investigation_id) / "runs" / run_id
    run_directory.mkdir()
    (run_directory / "run.json").write_text(json.dumps({
        "run_id": run_id,
        "label": run_id,
        "status": "succeeded",
    }))
    metadata = store.get(investigation_id)
    metadata["run_ids"].append(run_id)
    metadata["last_run_number"] = 1
    store._metadata_path(investigation_id).write_text(json.dumps(metadata))

    renamed = store.rename_run(investigation_id, run_id, "  Baseline  ")

    assert renamed["run_id"] == run_id
    assert renamed["label"] == "Baseline"
    with pytest.raises(ValueError, match="Run alias"):
        store.rename_run(investigation_id, run_id, " ")

    archive_path = store.export(investigation_id, tmp_path / "aliases.zip")
    with zipfile.ZipFile(archive_path) as bundle:
        archive = json.loads(
            bundle.read(f"{investigation_id}/archive.json").decode("utf-8")
        )
    assert archive["runs"] == [
        {"run_id": run_id, "label": "Baseline", "status": "succeeded"}
    ]


def test_investigation_deleting_run_keeps_shared_job_and_does_not_reuse_id(
    tmp_path, monkeypatch
):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    store = InvestigationStore(tmp_path)
    investigation = store.create("Delete run")
    investigation_id = investigation["investigation_id"]
    job_id = str(uuid.uuid4())
    job_directory = store.jobs.directory / job_id
    job_directory.mkdir()
    shared_output = job_directory / "solver" / "output"
    shared_output.mkdir(parents=True)
    (shared_output / "result.dat").write_text("shared result")

    def submit(self, _entry, **_kwargs):
        return {
            "state": "queued",
            "reference": {
                "job_id": job_id,
                "request_sha256": "a" * 64,
            },
        }

    monkeypatch.setattr(JobStore, "submit", submit)
    run = store.add_run(investigation_id, tmp_path / "config.json")
    original_operation = store._operation

    def operation(name, arguments):
        if name == "job_status":
            return {"state": "succeeded"}
        return original_operation(name, arguments)

    monkeypatch.setattr(store, "_operation", operation)

    store.remove_runs(investigation_id, [run["run_id"]])

    assert store.get(investigation_id)["run_ids"] == []
    assert store.get(investigation_id)["last_run_number"] == 1
    investigation_dir = store._investigation_dir(investigation_id)
    assert not (investigation_dir / "runs" / run["run_id"]).exists()
    assert not (investigation_dir / "cases" / run["run_id"]).exists()
    assert (shared_output / "result.dat").read_text() == "shared result"

    next_run = store.add_run(investigation_id, tmp_path / "config.json")
    assert next_run["run_id"] == "run_002"


def test_investigation_cannot_delete_active_run(tmp_path):
    store = InvestigationStore(tmp_path)
    investigation = store.create("Active run")
    investigation_id = investigation["investigation_id"]
    runs_dir = store._investigation_dir(investigation_id) / "runs"
    for run_id, status in (("run_001", "preparing"), ("run_002", "succeeded")):
        run_directory = runs_dir / run_id
        run_directory.mkdir()
        (run_directory / "run.json").write_text(json.dumps({
            "run_id": run_id,
            "status": status,
        }))
    metadata = store.get(investigation_id)
    metadata["run_ids"].extend(("run_001", "run_002"))
    metadata["last_run_number"] = 2
    store._metadata_path(investigation_id).write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="Wait for selected runs to finish"):
        store.remove_runs(investigation_id, ["run_002", "run_001"])

    assert store.get(investigation_id)["run_ids"] == ["run_001", "run_002"]
    assert (runs_dir / "run_001").is_dir()
    assert (runs_dir / "run_002").is_dir()


def test_investigation_adopts_matching_successful_staged_trial(tmp_path):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    store = InvestigationStore(tmp_path)
    investigation = store.create("Hull sensitivity")
    trials = TrialStore(tmp_path)
    trial = trials.begin(tmp_path / "config.json")
    trials.output_directory.mkdir()
    (trials.output_directory / "observer.dat").write_text(
        "run_time Pressure\n0 1\n",
        encoding="utf-8",
    )
    (trials.output_root / "sphinxsys.log").write_text("completed trial log")
    trials.transition(trial["trial_id"], "running")
    trials.transition(trial["trial_id"], "succeeded")

    run = store.add_run(investigation["investigation_id"], tmp_path / "config.json")

    assert run["status"] == "succeeded"
    assert run["trial_id"] == trial["trial_id"]
    assert "reference" not in run
    assert (store.output_directory(investigation["investigation_id"], run["run_id"])
            / "output" / "observer.dat").is_file()
    assert (store.jobs.path(run["log_file"])).read_text() == "completed trial log"
    assert not trials.output_directory.exists()
    assert trials.record()["state"] == "adopted"
    assert store.runs(investigation["investigation_id"], refresh=False) == [run]
    archive_path = store.export(
        investigation["investigation_id"],
        tmp_path / "adopted-run.zip",
    )
    with zipfile.ZipFile(archive_path) as bundle:
        names = bundle.namelist()
    assert (
        f"{investigation['investigation_id']}/raw/{run['run_id']}/output/observer.dat"
        in names
    )
    assert not any(
        f"/runs/{run['run_id']}/output/observer.dat" in name
        for name in names
    )


def test_investigation_submits_new_job_when_staged_trial_differs_from_project(
    tmp_path, monkeypatch
):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    store = InvestigationStore(tmp_path)
    investigation = store.create("Hull sensitivity")
    trials = TrialStore(tmp_path)
    trial = trials.begin(tmp_path / "config.json")
    trials.output_directory.mkdir()
    (trials.output_directory / "observer.dat").write_text("run_time Pressure\n0 1\n")
    trials.transition(trial["trial_id"], "running")
    trials.transition(trial["trial_id"], "succeeded")

    config = json.loads((tmp_path / "config.json").read_text())
    config["solver_parameters"]["end_time"] = 99
    (tmp_path / "config.json").write_text(json.dumps(config))

    submitted = []

    def fake_submit(self, entry, **_kwargs):
        submitted.append(entry)
        return {
            "state": "queued",
            "reference": {
                "job_id": str(uuid.uuid4()),
                "request_sha256": "b" * 64,
            },
        }

    monkeypatch.setattr(JobStore, "submit", fake_submit)

    run = store.add_run(investigation["investigation_id"], tmp_path / "config.json")
    assert run["status"] == "queued"
    assert "trial_id" not in run
    assert len(submitted) == 1
    assert trials.output_directory.is_dir()
    assert trials.record()["state"] == "succeeded"


def test_investigation_submits_prepared_or_terminal_staged_trial_as_new_job(
    tmp_path, monkeypatch
):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    store = InvestigationStore(tmp_path)
    investigation = store.create("Hull sensitivity")
    trials = TrialStore(tmp_path)
    trial = trials.begin(tmp_path / "config.json")

    submitted = []

    def fake_submit(self, entry, **_kwargs):
        submitted.append(entry)
        return {
            "state": "queued",
            "reference": {
                "job_id": str(uuid.uuid4()),
                "request_sha256": "c" * 64,
            },
        }

    monkeypatch.setattr(JobStore, "submit", fake_submit)

    # Preview-only ('prepared') trial should freeze and queue immediately.
    run = store.add_run(investigation["investigation_id"], tmp_path / "config.json")
    assert run["status"] == "queued"
    assert len(submitted) == 1

    # Running trial matching the current config must still wait instead of double-running.
    trials.transition(trial["trial_id"], "running")
    with pytest.raises(ValueError, match="still running"):
        store.add_run(investigation["investigation_id"], tmp_path / "config.json")
    assert len(submitted) == 1

    # Failed trial should also allow freezing and queueing a new isolated run.
    trials.transition(trial["trial_id"], "failed")
    next_run = store.add_run(investigation["investigation_id"], tmp_path / "config.json")
    assert next_run["status"] == "queued"
    assert len(submitted) == 2


def test_trial_store_clears_mutable_outputs_and_preserves_requested_restart_data(tmp_path):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    trials = TrialStore(tmp_path)
    for name in ("output", "restart", "reload"):
        directory = trials.output_root / name
        directory.mkdir(parents=True)
        (directory / "state.dat").write_text("old")
    (trials.output_root / "sphinxsys.log").write_text("old log")

    trials.begin(tmp_path / "config.json")

    assert not (trials.output_root / "output").exists()
    assert not (trials.output_root / "restart").exists()
    assert not (trials.output_root / "reload").exists()
    assert not (trials.output_root / "sphinxsys.log").exists()

    for name in ("output", "restart", "reload"):
        directory = trials.output_root / name
        directory.mkdir(parents=True)
        (directory / "state.dat").write_text("old")
    trials.begin(tmp_path / "config.json", preserve_restart=True)

    assert not (trials.output_root / "output").exists()
    assert (trials.output_root / "restart" / "state.dat").is_file()
    assert (trials.output_root / "reload" / "state.dat").is_file()


def test_investigation_controller_uses_adopted_local_output(tmp_path):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    store = InvestigationStore(tmp_path)
    investigation = store.create("Local trial")
    trials = TrialStore(tmp_path)
    trial = trials.begin(tmp_path / "config.json")
    trials.output_directory.mkdir()
    (trials.output_directory / "observer.dat").write_text("run_time Pressure\n0 1\n")
    trials.transition(trial["trial_id"], "running")
    trials.transition(trial["trial_id"], "succeeded")
    run = store.add_run(investigation["investigation_id"], tmp_path / "config.json")

    class _Runtime:
        def __init__(self):
            self.series_output = None
            self.replay = None

        def show_time_series(self, output):
            self.series_output = output

        def replay_saved_run(self, config_path, output):
            self.replay = (config_path, output)
            return 0

    class _Session:
        runtime = _Runtime()

    controller = InvestigationController(_Session(), store)
    controller.show_run(investigation["investigation_id"], run["run_id"])
    controller.animate_run(investigation["investigation_id"], run["run_id"])

    expected_output = store.jobs.path(run["result_output"])
    assert _Session.runtime.series_output == expected_output
    assert _Session.runtime.replay == (
        store.config_path(investigation["investigation_id"], run["run_id"]),
        expected_output,
    )


def test_investigation_time_series_comparison_passes_overlay_option(tmp_path):
    run_ids = ["run-1", "run-2"]
    for run_id, pressure_values in zip(run_ids, ((1.0, 2.0), (3.0, 4.0))):
        output = tmp_path / run_id / "output"
        output.mkdir(parents=True)
        (output / "Observer.dat").write_text(
            '"run_time" "Pressure"\n'
            f"0.0 {pressure_values[0]}\n"
            f"0.5 {pressure_values[1]}\n",
            encoding="utf-8",
        )

    class _Store:
        def runs(self, _investigation_id):
            return [
                {
                    "run_id": run_id,
                    "label": f"case-{index}",
                    "status": "succeeded",
                }
                for index, run_id in enumerate(run_ids, start=1)
            ]

        def output_directory(self, _investigation_id, run_id):
            return tmp_path / run_id

    class _Runtime:
        def show_time_series_comparison(self, series_files, *, overlay_by_variable):
            self.series_files = series_files
            self.overlay_by_variable = overlay_by_variable

    class _Session:
        runtime = _Runtime()

    controller = InvestigationController(_Session(), _Store())
    controller.compare_time_series(
        "investigation",
        run_ids,
        overlay_by_variable=True,
    )

    assert _Session.runtime.overlay_by_variable is True
    assert [series.name for series in _Session.runtime.series_files] == [
        "case-1 (run-1) / Observer.dat",
        "case-2 (run-2) / Observer.dat",
    ]


@pytest.mark.parametrize("already_frozen", [False, True])
def test_investigation_reuses_matching_verified_completed_job(
    tmp_path, monkeypatch, already_frozen
):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    store = InvestigationStore(tmp_path)
    investigation = store.create("Hull sensitivity")
    if already_frozen:
        store._operation(
            "case_prepare",
            {"config_file": "config.json", "output": "candidate/case.json"},
        )
        matching_project = store.jobs.inspect_project("candidate/case.json")
    else:
        matching_project = store.jobs.inspect_project("config.json")
    job_id = _write_completed_job(store, matching_project)
    reused_reference = store.jobs.reference(job_id)
    inspected = []

    def results(self, candidate_id):
        inspected.append(candidate_id)
        return {
            "available": True,
            "job": {"id": candidate_id, "kind": "run", "state": "succeeded"},
        }

    def unexpected_submit(*_args, **_kwargs):
        raise AssertionError("A matching completed job should be reused")

    monkeypatch.setattr(JobStore, "results", results)
    monkeypatch.setattr(JobStore, "submit", unexpected_submit)

    run = store.add_run(investigation["investigation_id"], tmp_path / "config.json")

    assert run["status"] == "succeeded"
    assert run["reference"] == reused_reference
    assert run["reused_from_job"] == job_id
    assert inspected == [job_id]
    assert json.loads(
        (store.output_directory(investigation["investigation_id"], run["run_id"]) / "job-reference.json").read_text()
    )["reference"] == reused_reference


@pytest.mark.parametrize(
    ("project_matches", "results_available"),
    [(False, True), (True, False)],
)
def test_investigation_submits_when_no_matching_verified_result_exists(
    tmp_path, monkeypatch, project_matches, results_available
):
    shutil.copyfile(FIXTURES / "fixed-ship.json", tmp_path / "config.json")
    shutil.copyfile(FIXTURES / "fixed-hull.stl", tmp_path / "fixed-hull.stl")
    store = InvestigationStore(tmp_path)
    investigation = store.create("Hull sensitivity")
    source_project = store.jobs.inspect_project("config.json")
    candidate_project = (
        source_project
        if project_matches
        else {**source_project, "entry_file": "different.json"}
    )
    job_id = _write_completed_job(store, candidate_project)
    inspected = []
    submitted = []
    new_reference = {
        "job_id": str(uuid.uuid4()),
        "request_sha256": "b" * 64,
    }

    def results(self, candidate_id):
        inspected.append(candidate_id)
        return {
            "available": results_available,
            "job": {"id": candidate_id, "kind": "run", "state": "succeeded"},
        }

    def submit(self, entry, **kwargs):
        submitted.append((entry, kwargs))
        return {"state": "queued", "reference": new_reference}

    monkeypatch.setattr(JobStore, "results", results)
    monkeypatch.setattr(JobStore, "submit", submit)

    run = store.add_run(investigation["investigation_id"], tmp_path / "config.json")

    assert run["status"] == "queued"
    assert run["reference"] == new_reference
    assert len(submitted) == 1
    assert inspected == ([job_id] if project_matches else [])


def test_investigation_export_contains_cases_and_run_metadata(tmp_path, monkeypatch):
    store = InvestigationStore(tmp_path)
    investigation = store.create("Empty study")
    archive_path = store.export(
        investigation["investigation_id"], tmp_path / "portable.zip"
    )
    with zipfile.ZipFile(archive_path) as bundle:
        names = set(bundle.namelist())
    prefix = investigation["investigation_id"]
    assert f"{prefix}/investigation.json" in names
    assert f"{prefix}/archive.json" in names
    assert not list((tmp_path / ".sphinxsim" / "investigations" / prefix).glob("*.tmp"))
    with pytest.raises(ValueError, match="outside its store"):
        store.export(
            investigation["investigation_id"],
            store._investigation_dir(investigation["investigation_id"]) / "nested.zip",
        )


def test_investigation_controller_publishes_current_status(tmp_path):
    store = InvestigationStore(tmp_path)
    investigation = store.create("Hull sensitivity")
    controller = InvestigationController(
        session=None,
        store=store,
    )
    messages = []
    controller.status_callback = messages.append

    controller.current_id = investigation["investigation_id"]
    controller._notify_status()

    assert messages == ["Investigation: Hull sensitivity | 0 runs"]


def test_investigation_menu_returns_to_editable_current_case(tmp_path):
    class _Session:
        def __init__(self):
            self.command = None

        def status(self):
            return {
                "read_only": True,
                "instance_id": "desktop-instance",
                "version": 4,
                "saved_hash": "config-hash",
            }

        def handle(self, command):
            self.command = command

    session = _Session()
    controller = InvestigationController(session, InvestigationStore(tmp_path))
    actions = controller.menu_actions(include_return_to_case=True)
    restore = next(action[3] for action in actions if action[0] == "return-to-case")

    restore()

    assert session.command == {
        "operation": "edit",
        "instance_id": "desktop-instance",
        "version": 4,
        "expected_hash": "config-hash",
        "automation_id": "investigation-return-to-case",
    }


def test_investigation_export_includes_verified_published_assets(tmp_path):
    store = InvestigationStore(tmp_path)
    investigation = store.create("Published results")
    investigation_id = investigation["investigation_id"]
    run_id = "run_001"
    job_id = str(uuid.uuid4())
    job_directory = store.jobs.directory / job_id
    result_directory = job_directory / "result"
    result_directory.mkdir(parents=True)

    request_path = job_directory / "request.json"
    request_path.write_text("{}")
    (job_directory / "job.json").write_text(json.dumps({
        "id": job_id,
        "kind": "run",
        "state": "succeeded",
        "heartbeat": time.time(),
    }))
    source = b"verified particle frame"
    source_hash = hashlib.sha256(source).hexdigest()
    source_name = f"source-{source_hash}.vtp"
    (result_directory / source_name).write_bytes(source)
    positions = b"verified positions"
    positions_hash = hashlib.sha256(positions).hexdigest()
    (result_directory / "positions.bin").write_bytes(positions)
    manifest_name = "manifest-r00000001.json"
    manifest = {
        "geometry": [{
            "source": source_name,
            "positions": {
                "file": "positions.bin",
                "bytes": len(positions),
                "sha256": positions_hash,
            },
        }],
        "bodies": {},
    }
    (result_directory / manifest_name).write_text(json.dumps(manifest))
    (job_directory / "published.json").write_text(
        json.dumps({"snapshot": manifest_name})
    )
    reference = store.jobs.reference(job_id)

    run_directory = (
        store._investigation_dir(investigation_id) / "runs" / run_id
    )
    run_directory.mkdir()
    (run_directory / "run.json").write_text(json.dumps({
        "run_id": run_id,
        "status": "succeeded",
        "reference": reference,
    }))
    metadata = store.get(investigation_id)
    metadata["run_ids"].append(run_id)
    (store._metadata_path(investigation_id)).write_text(json.dumps(metadata))

    archive_path = store.export(investigation_id, tmp_path / "published.zip")
    with zipfile.ZipFile(archive_path) as bundle:
        names = set(bundle.namelist())
        prefix = f"{investigation_id}/results/{run_id}/"
        assert prefix + manifest_name in names
        assert prefix + source_name in names
        assert prefix + "positions.bin" in names
        assert bundle.read(prefix + source_name) == source


def test_investigation_identifiers_are_validated(tmp_path):
    store = InvestigationStore(tmp_path)
    with pytest.raises(ValueError, match="Invalid investigation ID"):
        store.get("../outside")
