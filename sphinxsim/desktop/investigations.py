"""Persistent desktop investigations backed by the shared local job store."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from ..runtime.export_vtp import atomic_json, hash_file
from ..runtime.jobs import TERMINAL, JobStore

_RUN_ID = re.compile(r"run_[0-9]{3,}")
_LOGGER = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _published_assets(manifest: dict) -> set[str]:
    names: set[str] = set()

    def collect(value):
        if isinstance(value, dict):
            source_name = value.get("source")
            if isinstance(source_name, str):
                names.add(source_name)
            file_name = value.get("file")
            if isinstance(file_name, str):
                names.add(file_name)
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(manifest)
    return names


class InvestigationStore:
    """Keep investigation metadata and frozen cases beside the shared job store."""

    def __init__(self, root: str | Path) -> None:
        self.jobs = JobStore(root)
        self.root = self.jobs.root
        self.directory = self.root / ".sphinxsim" / "investigations"
        if self.directory.is_symlink():
            raise ValueError("Investigation store symlinks are forbidden")
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _operation(self, name: str, arguments: dict):
        from ..operations import Operations
        return Operations(self.root).call(name, arguments)

    def _investigation_dir(self, investigation_id: str) -> Path:
        try:
            if str(uuid.UUID(investigation_id)) != investigation_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid investigation ID") from exc
        path = self.directory / investigation_id
        if path.is_symlink() or not path.is_dir():
            raise ValueError("Investigation not found")
        return path

    def _metadata_path(self, investigation_id: str) -> Path:
        return self._investigation_dir(investigation_id) / "investigation.json"

    def _read_json(self, path: Path) -> dict:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise TypeError(f"Invalid investigation record: {path.name}")
        return value

    def create(self, name: str) -> dict:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Investigation name must not be empty")
        identifier = str(uuid.uuid4())
        directory = self.directory / identifier
        directory.mkdir(mode=0o700)
        record = {
            "version": 1,
            "investigation_id": identifier,
            "name": name.strip(),
            "created_at": _now(),
            "updated_at": _now(),
            "run_ids": [],
            "last_run_number": 0,
        }
        atomic_json(directory / "investigation.json", record)
        (directory / "cases").mkdir()
        (directory / "runs").mkdir()
        return record

    def list(self) -> list[dict]:
        records = []
        for directory in sorted(self.directory.iterdir()):
            if directory.is_symlink() or not directory.is_dir():
                continue
            metadata = directory / "investigation.json"
            if metadata.is_file() and not metadata.is_symlink():
                records.append(self._read_json(metadata))
        return sorted(records, key=lambda record: record["updated_at"], reverse=True)

    def get(self, investigation_id: str) -> dict:
        return self._read_json(self._metadata_path(investigation_id))

    def _run_directory(self, investigation_id: str, run_id: str) -> Path:
        if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
            raise ValueError("Invalid run ID")
        path = self._investigation_dir(investigation_id) / "runs" / run_id
        if path.is_symlink() or not path.is_dir():
            raise ValueError("Investigation run not found")
        return path

    def get_run(self, investigation_id: str, run_id: str) -> dict:
        return self._read_json(self._run_directory(investigation_id, run_id) / "run.json")

    @staticmethod
    def _last_run_number(metadata: dict) -> int:
        active_numbers = [
            int(run_id[4:])
            for run_id in metadata["run_ids"]
        ]
        recorded = metadata.get("last_run_number", 0)
        if type(recorded) is not int or recorded < 0:
            raise ValueError("Invalid investigation run sequence")
        return max(recorded, max(active_numbers, default=0))

    def rename_run(self, investigation_id: str, run_id: str, label: str) -> dict:
        if not isinstance(label, str):
            raise ValueError("Run alias must be text.")
        label = label.strip()
        if not label or len(label) > 100 or any(ord(char) < 32 for char in label):
            raise ValueError("Run alias must be 1-100 characters without control characters.")
        run = self.get_run(investigation_id, run_id)
        run["label"] = label
        run["updated_at"] = _now()
        atomic_json(self._run_directory(investigation_id, run_id) / "run.json", run)
        metadata = self.get(investigation_id)
        metadata["updated_at"] = _now()
        atomic_json(self._metadata_path(investigation_id), metadata)
        return run

    def remove_runs(self, investigation_id: str, run_ids: list[str]) -> None:
        if not run_ids:
            raise ValueError("Select at least one run to delete.")
        if len(set(run_ids)) != len(run_ids):
            raise ValueError("A run was selected more than once.")

        metadata = self.get(investigation_id)
        if any(run_id not in metadata["run_ids"] for run_id in run_ids):
            raise ValueError("Investigation run not found.")
        current_runs = {
            run["run_id"]: run
            for run in self.runs(investigation_id)
        }
        active = [
            run_id
            for run_id in run_ids
            if current_runs[run_id].get("status") not in TERMINAL
        ]
        if active:
            raise ValueError(
                "Wait for selected runs to finish before deleting them: "
                + ", ".join(active)
            )

        investigation_dir = self._investigation_dir(investigation_id)
        runs_dir = investigation_dir / "runs"
        cases_dir = investigation_dir / "cases"
        if any(
            directory.is_symlink() or not directory.is_dir()
            for directory in (runs_dir, cases_dir)
        ):
            raise ValueError("Investigation run storage is unsafe.")

        run_directories = [
            self._run_directory(investigation_id, run_id)
            for run_id in run_ids
        ]
        case_directories = [cases_dir / run_id for run_id in run_ids]
        if any(
            path.is_symlink() or (path.exists() and not path.is_dir())
            for path in case_directories
        ):
            raise ValueError("Investigation case storage is unsafe.")

        for directory in run_directories + [
            path for path in case_directories if path.is_dir()
        ]:
            shutil.rmtree(directory)

        metadata["run_ids"] = [
            run_id for run_id in metadata["run_ids"] if run_id not in run_ids
        ]
        metadata["last_run_number"] = max(
            self._last_run_number(metadata),
            max(int(run_id[4:]) for run_id in run_ids),
        )
        metadata["updated_at"] = _now()
        atomic_json(self._metadata_path(investigation_id), metadata)

    def runs(self, investigation_id: str, *, refresh: bool = True) -> list[dict]:
        metadata = self.get(investigation_id)
        output = []
        for run_id in metadata["run_ids"]:
            run = self.get_run(investigation_id, run_id)
            if refresh and run.get("reference"):
                state = self._operation("job_status", {"reference": run["reference"]})
                if run.get("status") != state["state"]:
                    run["status"] = state["state"]
                    run["updated_at"] = _now()
                    atomic_json(
                        self._run_directory(investigation_id, run_id) / "run.json",
                        run,
                    )
            output.append(run)
        return output

    def add_run(self, investigation_id: str, source_config: str | Path) -> dict:
        """Freeze the current saved case and submit it as an isolated job."""
        metadata = self.get(investigation_id)
        candidate = Path(source_config).expanduser()
        if candidate.is_absolute():
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(self.root):
                raise ValueError("Source configuration must be inside the job-store workspace")
            source = self.jobs.path(resolved.relative_to(self.root).as_posix())
        else:
            source = self.jobs.path(str(candidate))
        source_relative = source.relative_to(self.root).as_posix()
        source_project = self._operation(
            "project_inspect", {"config_file": source_relative}
        )
        from ..runtime.trials import TrialStore

        trial_store = TrialStore(self.root)
        trial = trial_store.candidate(source)
        if trial is not None:
            trial_matches = bool(
                trial.get("source_matches")
                and trial.get("config_matches")
                and trial.get("project_matches")
            )
            trial_state = trial.get("state")
            if trial_state == "running" and trial_matches:
                raise ValueError(
                    "The staged trial for the current configuration is still running. "
                    "Wait for it to finish before adding it to an investigation."
                )
            if (
                trial_state == "succeeded"
                and trial_matches
                and trial.get("output_dir") is not None
            ):
                return self._add_staged_run(
                    metadata,
                    source,
                    source_relative,
                    trial_store,
                    trial,
                )
            # Otherwise (preview-only 'prepared', failed, adopted, abandoned, or a
            # staged trial for a different/older configuration), fall through and
            # freeze/submit the current saved configuration as an isolated job.
        run_number = self._last_run_number(metadata) + 1
        run_id = f"run_{run_number:03d}"
        run_directory = self._investigation_dir(investigation_id) / "runs" / run_id
        run_directory.mkdir(mode=0o700)
        case_directory = self._investigation_dir(investigation_id) / "cases" / run_id
        case_path = case_directory / "case.json"
        case_relative = case_path.relative_to(self.root).as_posix()
        self._operation(
            "case_prepare",
            {"config_file": source_relative, "output": case_relative},
        )
        frozen_hash = hash_file(case_path)
        project = self._operation("project_inspect", {"config_file": case_relative})
        reused_reference = self._find_matching_completed_run(
            source_project, project
        )
        submission_id = (
            reused_reference["job_id"]
            if reused_reference is not None
            else str(uuid.uuid4())
        )
        run = {
            "version": 1,
            "investigation_id": investigation_id,
            "run_id": run_id,
            "label": run_id,
            "status": "submitting",
            "created_at": _now(),
            "updated_at": _now(),
            "source_config_sha256": hash_file(source),
            "frozen_config_sha256": frozen_hash,
            "case_file": case_relative,
            "project": project,
            "submission_id": submission_id,
        }
        if reused_reference is not None:
            run.update(
                status="succeeded",
                reference=reused_reference,
                reused_from_job=reused_reference["job_id"],
            )
        atomic_json(run_directory / "run.json", run)
        metadata["run_ids"].append(run_id)
        metadata["last_run_number"] = run_number
        metadata["updated_at"] = _now()
        atomic_json(self._metadata_path(investigation_id), metadata)
        if reused_reference is None:
            try:
                submitted = self._operation("submit", {
                    "config_file": case_relative,
                    "project": project,
                    "submission_id": submission_id,
                    "kind": "run",
                })
            except Exception as exc:
                run.update(status="failed", error=str(exc)[:1000], updated_at=_now())
                atomic_json(run_directory / "run.json", run)
                raise

            run.update(
                status=submitted["state"],
                reference=submitted["reference"],
                updated_at=_now(),
            )
            reference = submitted["reference"]
        else:
            reference = reused_reference
        atomic_json(run_directory / "run.json", run)
        atomic_json(
            run_directory / "job-reference.json",
            {"workspace": str(self.root), "reference": reference},
        )
        return run

    def _add_staged_run(
        self,
        metadata: dict,
        source: Path,
        source_relative: str,
        trial_store,
        trial: dict,
    ) -> dict:
        run_number = self._last_run_number(metadata) + 1
        investigation_dir = self._investigation_dir(metadata["investigation_id"])
        while True:
            run_id = f"run_{run_number:03d}"
            run_directory = investigation_dir / "runs" / run_id
            case_directory = investigation_dir / "cases" / run_id
            if (
                run_id not in metadata["run_ids"]
                and not run_directory.exists()
                and not run_directory.is_symlink()
                and not case_directory.exists()
                and not case_directory.is_symlink()
            ):
                break
            run_number += 1
        run_directory = investigation_dir / "runs" / run_id
        case_directory = investigation_dir / "cases" / run_id
        run_directory.mkdir(mode=0o700)
        committed = False
        try:
            case_path = case_directory / "case.json"
            case_relative = case_path.relative_to(self.root).as_posix()
            self._operation(
                "case_prepare",
                {"config_file": source_relative, "output": case_relative},
            )
            frozen_hash = hash_file(case_path)
            project = self._operation("project_inspect", {"config_file": case_relative})

            target_output = run_directory / "output"
            with trial_store.successful_trial_lock(trial["trial_id"]) as active_trial:
                current = trial_store.candidate(source)
                if (
                    current is None
                    or current.get("trial_id") != trial["trial_id"]
                    or not current.get("source_matches")
                    or not current.get("config_matches")
                    or not current.get("project_matches")
                ):
                    raise ValueError(
                        "The saved configuration or project assets changed during trial adoption."
                    )
                source_output = trial_store.output_directory
                if source_output.is_symlink() or not source_output.is_dir():
                    raise ValueError("The successful staged trial output is unavailable.")
                if any(path.is_symlink() for path in source_output.rglob("*")):
                    raise ValueError("Staged trial output cannot contain symlinks.")
                source_log = trial_store.directory / "sphinxsys.log"
                target_log = run_directory / "sphinxsys.log"
                if source_log.is_symlink() or (
                    source_log.exists() and not source_log.is_file()
                ):
                    raise ValueError("The staged trial log is unsafe.")

                moved_output = False
                moved_log = False
                try:
                    os.replace(source_output, target_output)
                    moved_output = True
                    if source_log.is_file():
                        os.replace(source_log, target_log)
                        moved_log = True
                    result_output = target_output.relative_to(self.root).as_posix()
                    run = {
                        "version": 1,
                        "investigation_id": metadata["investigation_id"],
                        "run_id": run_id,
                        "label": run_id,
                        "status": "succeeded",
                        "created_at": _now(),
                        "updated_at": _now(),
                        "source_config_sha256": hash_file(source),
                        "frozen_config_sha256": frozen_hash,
                        "case_file": case_relative,
                        "project": project,
                        "trial_id": trial["trial_id"],
                        "result_output": result_output,
                        "raw_output": True,
                    }
                    if moved_log:
                        run["log_file"] = target_log.relative_to(self.root).as_posix()
                    atomic_json(run_directory / "run.json", run)
                    metadata["run_ids"].append(run_id)
                    metadata["last_run_number"] = run_number
                    metadata["updated_at"] = _now()
                    atomic_json(
                        self._metadata_path(metadata["investigation_id"]),
                        metadata,
                    )
                    committed = True
                    trial_store._mark_adopted_locked(active_trial, result_output)
                    return run
                except Exception:
                    if moved_output and not committed and target_output.is_dir():
                        os.replace(target_output, source_output)
                    if moved_log and not committed and target_log.is_file():
                        os.replace(target_log, source_log)
                    raise
        except Exception:
            if not committed:
                if (
                    run_directory.is_dir()
                    and not run_directory.is_symlink()
                    and not (run_directory / "output").exists()
                ):
                    shutil.rmtree(run_directory)
                if case_directory.is_dir() and not case_directory.is_symlink():
                    shutil.rmtree(case_directory)
            raise

    def _find_matching_completed_run(
        self, *project_snapshots: dict
    ) -> dict | None:
        candidates = []
        for directory in self.jobs.directory.iterdir():
            if directory.is_symlink() or not directory.is_dir():
                continue
            try:
                job_id = str(uuid.UUID(directory.name))
            except ValueError:
                continue
            if job_id != directory.name:
                continue

            request_path = directory / "request.json"
            state_path = directory / "job.json"
            if (
                request_path.is_symlink()
                or state_path.is_symlink()
                or not request_path.is_file()
                or not state_path.is_file()
            ):
                continue
            request = self._read_json(request_path)
            if (
                request.get("kind") != "run"
                or request.get("project") not in project_snapshots
            ):
                continue
            state = self.jobs.status(job_id)
            if state.get("kind") != "run" or state.get("state") != "succeeded":
                continue
            candidates.append((float(state.get("created_at", 0)), job_id))

        for _, job_id in sorted(candidates, reverse=True):
            try:
                publication = self.jobs.results(job_id)
            except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
                _LOGGER.warning(
                    "Could not verify completed matching job %s for investigation reuse: %s",
                    job_id,
                    exc,
                )
                continue
            published_job = publication.get("job", {})
            if (
                publication.get("available")
                and published_job.get("kind") == "run"
                and published_job.get("state") == "succeeded"
            ):
                return self.jobs.reference(job_id)
        return None

    def config_path(self, investigation_id: str, run_id: str) -> Path:
        run = self.get_run(investigation_id, run_id)
        return self.jobs.path(run["case_file"])

    def output_directory(self, investigation_id: str, run_id: str) -> Path:
        return self._run_directory(investigation_id, run_id)

    def export(self, investigation_id: str, destination: str | Path) -> Path:
        """Write a portable archive of frozen cases and verified published results."""
        investigation = self.get(investigation_id)
        archive = Path(destination).expanduser().resolve()
        if archive.suffix.lower() != ".zip":
            raise ValueError("Investigation archive path must end in .zip")
        base = self._investigation_dir(investigation_id)
        if archive.is_relative_to(base):
            raise ValueError("Investigation archive must be saved outside its store directory")
        archive.parent.mkdir(parents=True, exist_ok=True)
        temporary = archive.with_name(f".{archive.name}.{uuid.uuid4().hex}.tmp")
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
                local_output_runs = {
                    run["run_id"]
                    for run in self.runs(investigation_id, refresh=False)
                    if run.get("result_output")
                }
                for path in sorted(base.rglob("*")):
                    if path.is_symlink():
                        raise ValueError("Investigation archive cannot contain symlinks")
                    if not path.is_file() or path.name == "job-reference.json":
                        continue
                    relative_path = path.relative_to(base)
                    relative = relative_path.as_posix()
                    if (
                        len(relative_path.parts) >= 3
                        and relative_path.parts[0] == "runs"
                        and relative_path.parts[1] in local_output_runs
                        and relative_path.parts[2] == "output"
                    ):
                        continue
                    bundle.write(path, f"{investigation_id}/{relative}")
                archive_index = {
                    "version": 1,
                    "investigation_id": investigation_id,
                    "name": investigation["name"],
                    "runs": [],
                }
                for run in self.runs(investigation_id):
                    archived_run = {
                        "run_id": run["run_id"],
                        "label": run.get("label") or run["run_id"],
                        "status": run["status"],
                    }
                    reference = run.get("reference")
                    if reference:
                        publication = self._operation(
                            "results_inspect", {"reference": reference}
                        )
                        job_id = publication["job"]["id"]
                        archived_run["job_id"] = job_id
                        work = self.jobs.job_path(job_id)
                        output = work / "solver" / "output"
                        if output.is_dir():
                            for path in sorted(output.rglob("*")):
                                if path.is_symlink():
                                    raise ValueError("Solver output archive cannot contain symlinks")
                                if path.is_file():
                                    bundle.write(
                                        path,
                                        f"{investigation_id}/raw/{run['run_id']}/output/"
                                        f"{path.relative_to(output).as_posix()}",
                                    )
                            archived_run["raw_output"] = True
                        if publication.get("available"):
                            directory = work / "result"
                            manifest_name = publication["manifest"]
                            manifest = self._read_json(directory / manifest_name)
                            names = _published_assets(manifest) | {manifest_name}
                            for name in sorted(names):
                                if Path(name).name != name:
                                    raise ValueError("Invalid published result asset name")
                                asset = directory / name
                                if asset.is_symlink() or not asset.is_file():
                                    raise ValueError("Published result asset is missing or unsafe")
                                bundle.write(
                                    asset,
                                    f"{investigation_id}/results/{run['run_id']}/{name}",
                                )
                            archived_run["manifest"] = manifest_name
                    elif run.get("result_output"):
                        output = self.jobs.path(run["result_output"])
                        if output.is_dir():
                            for path in sorted(output.rglob("*")):
                                if path.is_symlink():
                                    raise ValueError(
                                        "Staged trial archive cannot contain symlinks"
                                    )
                                if path.is_file():
                                    bundle.write(
                                        path,
                                        f"{investigation_id}/raw/{run['run_id']}/output/"
                                        f"{path.relative_to(output).as_posix()}",
                                    )
                            archived_run["raw_output"] = True
                    archive_index["runs"].append(archived_run)
                bundle.writestr(
                    f"{investigation_id}/archive.json",
                    json.dumps(archive_index, indent=2),
                )
            os.replace(temporary, archive)
        finally:
            temporary.unlink(missing_ok=True)
        return archive
