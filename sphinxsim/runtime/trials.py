"""Mutable workspace staging for foreground simulation trials."""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .export_vtp import atomic_json, hash_file
from .jobs import JobStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TrialStore:
    """Track one mutable preview/foreground run under a workspace."""

    def __init__(self, root: str | Path) -> None:
        self.jobs = JobStore(root)
        self.root = self.jobs.root
        self.directory = self.root / ".sphinxsim" / "staging"
        if self.directory.is_symlink():
            raise ValueError("Trial staging symlinks are forbidden")
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    @property
    def output_root(self) -> Path:
        return self.directory

    @property
    def output_directory(self) -> Path:
        path = self.directory / "output"
        if path.is_symlink():
            raise ValueError("Trial output symlinks are forbidden")
        return path

    @property
    def _record_path(self) -> Path:
        path = self.directory / "trial.json"
        if path.is_symlink():
            raise ValueError("Trial record symlinks are forbidden")
        return path

    def _source(self, config_file: str | Path) -> tuple[Path, str]:
        candidate = Path(config_file).expanduser()
        if candidate.is_absolute():
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(self.root):
                raise ValueError("Trial configuration must be inside the workspace")
            relative = resolved.relative_to(self.root).as_posix()
        else:
            relative = str(candidate)
        source = self.jobs.path(relative)
        return source, source.relative_to(self.root).as_posix()

    def begin(
        self,
        config_file: str | Path,
        *,
        preserve_restart: bool = False,
    ) -> dict[str, Any]:
        """Start a new trial and clear only mutable output from the prior one."""
        source, relative = self._source(config_file)
        project = self.jobs.inspect_project(relative)
        clear_names = ["output"]
        if not preserve_restart:
            clear_names.extend(("restart", "reload"))

        with self.jobs.lock():
            active = self.record()
            if active is not None and active.get("state") == "running":
                raise ValueError("Cannot replace a trial while its solver is running")
            clear_paths = [self.directory / name for name in clear_names]
            for path in clear_paths:
                if path.is_symlink():
                    raise ValueError(f"Trial {path.name} symlinks are forbidden")
                if path.exists() and not path.is_dir():
                    raise ValueError(f"Trial {path.name} is not a directory")
            log_path = self.directory / "sphinxsys.log"
            if log_path.is_symlink():
                raise ValueError("Trial log symlinks are forbidden")
            if log_path.exists() and not log_path.is_file():
                raise ValueError("Trial log is not a file")
            for path in clear_paths:
                if path.exists():
                    shutil.rmtree(path)
            if log_path.exists():
                log_path.unlink()
            record = {
                "version": 1,
                "trial_id": str(uuid.uuid4()),
                "source_config": relative,
                "source_config_sha256": hash_file(source),
                "project": project,
                "state": "prepared",
                "preserve_restart": preserve_restart,
                "created_at": _now(),
                "updated_at": _now(),
            }
            atomic_json(self._record_path, record)
        return record

    def record(self) -> dict[str, Any] | None:
        path = self._record_path
        if not path.is_file():
            return None
        record = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(record, dict)
            or record.get("version") != 1
            or not isinstance(record.get("trial_id"), str)
        ):
            raise ValueError("Invalid trial staging record")
        return record

    def transition(
        self,
        trial_id: str,
        state: str,
        **details: Any,
    ) -> dict[str, Any]:
        if state not in {"running", "succeeded", "failed", "adopted", "abandoned"}:
            raise ValueError("Invalid trial state")
        with self.jobs.lock():
            record = self.record()
            if record is None or record["trial_id"] != trial_id:
                raise ValueError("The active trial changed before its state was updated")
            allowed = {
                "prepared": {"running", "failed", "abandoned"},
                "running": {"succeeded", "failed"},
                "succeeded": {"adopted", "abandoned"},
                "failed": {"abandoned"},
                "adopted": set(),
                "abandoned": set(),
            }
            if state not in allowed.get(record.get("state"), set()):
                raise ValueError(
                    f"Invalid staged trial transition: {record.get('state')} -> {state}"
                )
            record.update(details)
            record["state"] = state
            record["updated_at"] = _now()
            atomic_json(self._record_path, record)
        return record

    def candidate(self, config_file: str | Path) -> dict[str, Any] | None:
        """Describe the active trial and whether it still matches this project."""
        record = self.record()
        if record is None:
            return None
        source, relative = self._source(config_file)
        project = self.jobs.inspect_project(relative)
        output = self.output_directory
        return {
            **record,
            "source_matches": relative == record.get("source_config"),
            "config_matches": hash_file(source) == record.get("source_config_sha256"),
            "project_matches": project == record.get("project"),
            "output_dir": output if output.is_dir() else None,
        }

    @contextmanager
    def successful_trial_lock(self, trial_id: str) -> Iterator[dict[str, Any]]:
        """Lock staging while a completed trial is transferred to an investigation."""
        with self.jobs.lock():
            record = self.record()
            if (
                record is None
                or record.get("trial_id") != trial_id
                or record.get("state") != "succeeded"
            ):
                raise ValueError("The successful staged trial is no longer available")
            yield record

    def _mark_adopted_locked(
        self,
        record: dict[str, Any],
        result_output: str,
    ) -> dict[str, Any]:
        current = self.record()
        if (
            current is None
            or current.get("trial_id") != record.get("trial_id")
            or current.get("state") != "succeeded"
        ):
            raise ValueError("The staged trial changed during adoption")
        record["state"] = "adopted"
        record["result_output"] = result_output
        record["updated_at"] = _now()
        atomic_json(self._record_path, record)
        return record

    def invalidate(self, reason: str) -> None:
        record = self.record()
        if record is None or record.get("state") in {"adopted", "abandoned"}:
            return
        if record.get("state") == "running":
            raise ValueError("Cannot replace a trial while its solver is running")
        self.transition(
            record["trial_id"],
            "abandoned",
            invalidation_reason=str(reason)[:500],
        )
