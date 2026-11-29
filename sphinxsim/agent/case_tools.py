"""Deterministic, filesystem-safe case preparation tools for Agent plans."""

from __future__ import annotations

from copy import deepcopy
import json
import math
import os
from pathlib import Path
import shutil
from typing import Any


class CaseToolError(ValueError):
    """Raised when a case cannot be copied or patched safely."""


def _traverse_dict(root: dict[str, Any], dot_path: str) -> tuple[dict[str, Any], str]:
    parts = [part for part in dot_path.split(".") if part]
    if not parts:
        raise CaseToolError("parameter patch path must not be empty")
    current: Any = root
    for segment in parts[:-1]:
        if not isinstance(current, dict) or segment not in current:
            raise CaseToolError(f"parameter patch path segment {segment!r} does not exist in {dot_path!r}")
        current = current[segment]
    if not isinstance(current, dict):
        raise CaseToolError(f"parameter patch parent at {dot_path!r} is not a JSON object")
    return current, parts[-1]


def apply_parameter_patches_to_payload(
    payload: dict[str, Any],
    patches: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, float]]:
    """Apply validated parameter patches to a deep copy of *payload*."""
    if not isinstance(payload, dict):
        raise CaseToolError("configuration root must be a JSON object")
    if not isinstance(patches, list) or not patches:
        raise CaseToolError("parameter_patches must be a non-empty list")

    updated = deepcopy(payload)
    applied: dict[str, float] = {}

    for entry in patches:
        if not isinstance(entry, dict):
            raise CaseToolError("each parameter patch entry must be an object")
        name = str(entry.get("name") or entry.get("path") or "parameter")
        raw_val = entry.get("value")
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
            raise CaseToolError(f"parameter {name!r} value must be a finite number")

        target = entry.get("patch_target") if isinstance(entry.get("patch_target"), dict) else entry
        path = target.get("path")
        if not isinstance(path, str) or not path.strip():
            raise CaseToolError(f"parameter {name!r} requires a non-empty path")
        scale = float(target.get("scale", 1.0))
        offset = float(target.get("offset", 0.0))
        if not math.isfinite(scale) or scale == 0.0 or not math.isfinite(offset):
            raise CaseToolError(f"parameter {name!r} scale/offset must be finite and non-zero")
        stored_value = float(offset + scale * float(raw_val))

        match = target.get("match")
        field_path = target.get("field_path")
        index = target.get("index")

        if match is not None:
            if not isinstance(match, dict) or not match:
                raise CaseToolError(f"parameter {name!r} match must be a non-empty object")
            if not isinstance(field_path, str) or not field_path.strip():
                raise CaseToolError(f"parameter {name!r} with array match requires field_path")
            parent_obj, array_key = _traverse_dict(updated, path)
            items = parent_obj.get(array_key)
            if not isinstance(items, list):
                raise CaseToolError(f"parameter {name!r} target {path!r} is not a JSON array")
            matched_items = [
                item for item in items
                if isinstance(item, dict) and all(item.get(k) == v for k, v in match.items())
            ]
            if len(matched_items) != 1:
                raise CaseToolError(
                    f"expected exactly one element in {path!r} matching {match!r}, found {len(matched_items)}"
                )
            leaf_parent, leaf_key = _traverse_dict(matched_items[0], field_path)
        else:
            leaf_parent, leaf_key = _traverse_dict(updated, path)

        if index is not None:
            if isinstance(index, bool) or not isinstance(index, int) or index < 0:
                raise CaseToolError(f"parameter {name!r} vector index must be a non-negative integer")
            vec = leaf_parent.get(leaf_key)
            if not isinstance(vec, list) or index >= len(vec):
                raise CaseToolError(
                    f"parameter {name!r} vector index {index} out of range at {leaf_key!r}"
                )
            vec[index] = stored_value
        else:
            leaf_parent[leaf_key] = stored_value

        applied[name] = stored_value

    return updated, applied


class CaseWorkspace:
    """Create and edit JSON case copies below one Agent task-store root."""

    def __init__(self, root: str | Path, *, source_root: str | Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.source_root = Path(source_root or Path.cwd()).resolve()

    def prepare_case(
        self,
        source_config_path: str | Path,
        output_config_path: str | Path,
    ) -> Path:
        """Copy an existing JSON case without modifying the source file."""
        source = self._source_path(source_config_path)
        destination = self._workspace_path(output_config_path)
        if not source.is_file():
            raise CaseToolError(f"source configuration does not exist: {source}")
        if source.suffix.lower() != ".json" or destination.suffix.lower() != ".json":
            raise CaseToolError("case preparation requires JSON source and output paths")
        if source == destination:
            raise CaseToolError("source and output configuration paths must be different")

        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(destination.suffix + ".tmp")
        try:
            shutil.copyfile(source, temporary)
            os.replace(temporary, destination)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise CaseToolError(f"unable to prepare case copy {destination}: {exc}") from exc
        return destination

    def update_friction_angle(
        self,
        config_path: str | Path,
        friction_angle_degrees: float,
        *,
        body_name: str,
    ) -> tuple[Path, float]:
        """Set one plastic-continuum body's friction angle, storing radians."""
        path = self._workspace_path(config_path)
        if not path.is_file():
            raise CaseToolError(f"working configuration does not exist: {path}")
        if isinstance(friction_angle_degrees, bool) or not isinstance(
            friction_angle_degrees, (int, float)
        ):
            raise CaseToolError("friction_angle_degrees must be a number")
        angle = float(friction_angle_degrees)
        if not math.isfinite(angle) or not 0.0 <= angle < 90.0:
            raise CaseToolError("friction_angle_degrees must satisfy 0 <= angle < 90")
        if not isinstance(body_name, str) or not body_name.strip():
            raise CaseToolError("body_name must be a non-empty string")

        payload = self._read_json_object(path)
        bodies = payload.get("continuum_bodies")
        if not isinstance(bodies, list):
            raise CaseToolError("configuration must contain a continuum_bodies list")

        matches: list[dict[str, Any]] = []
        for body in bodies:
            if isinstance(body, dict) and body.get("name") == body_name:
                matches.append(body)
        if len(matches) != 1:
            raise CaseToolError(
                f"expected exactly one continuum body named {body_name!r}, found {len(matches)}"
            )

        material = matches[0].get("material")
        if not isinstance(material, dict):
            raise CaseToolError(f"continuum body {body_name!r} has no material object")
        if material.get("type") != "plastic_continuum":
            raise CaseToolError(
                f"continuum body {body_name!r} must use plastic_continuum material"
            )

        angle_radians = math.radians(angle)
        material["friction_angle"] = angle_radians
        self._atomic_write_json(path, payload)
        return path, angle_radians

    def apply_parameter_patches(
        self,
        config_path: str | Path,
        patches: list[dict[str, Any]],
    ) -> tuple[Path, dict[str, float]]:
        """Apply one or more deterministic parameter patches inside the workspace."""
        path = self._workspace_path(config_path)
        if not path.is_file():
            raise CaseToolError(f"working configuration does not exist: {path}")
        payload = self._read_json_object(path)
        updated, applied = apply_parameter_patches_to_payload(payload, patches)
        self._atomic_write_json(path, updated)
        return path, applied

    def _source_path(self, value: str | Path) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = self.source_root / path
        return path.resolve()

    def _workspace_path(self, value: str | Path) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = self.root / path
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise CaseToolError(f"case output must remain inside Agent workspace: {self.root}")
        return resolved

    @staticmethod
    def _read_json_object(path: Path) -> dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CaseToolError(f"unable to read valid JSON configuration {path}: {exc}") from exc
        if not isinstance(payload, dict):
            raise CaseToolError("configuration root must be a JSON object")
        return payload

    @staticmethod
    def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
        from .store import AgentTaskStore, StoreError
        try:
            AgentTaskStore._atomic_write(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        except (OSError, StoreError) as exc:
            raise CaseToolError(f"unable to write configuration {path}: {exc}") from exc
