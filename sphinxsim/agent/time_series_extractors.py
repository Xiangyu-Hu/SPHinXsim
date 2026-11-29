"""Safe declarative extractors over SPHinXsim observer and energy .dat time series."""

from __future__ import annotations

from enum import Enum
import fnmatch
import hashlib
import json
import math
import shlex
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic import BaseModel as _BaseModel

from sphinxsim.results import AnalysisError, referenced_job
from .extractors import ExtractorDefinition, ExtractorRegistry


class TimeSeriesReduction(str, Enum):
    INITIAL = "initial"
    FINAL = "final"
    MINIMUM = "minimum"
    MAXIMUM = "maximum"
    MEAN = "mean"
    ABS_MAXIMUM = "abs_maximum"
    L2 = "l2"


class TimeSeriesOutputSpec(BaseModel):
    """One allow-listed reduction over one column of a solver .dat file."""

    model_config = ConfigDict(extra="forbid")

    output_name: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    file_pattern: str = Field(..., min_length=1, max_length=200)
    column: str | int = Field(default=1)
    reduction: TimeSeriesReduction = TimeSeriesReduction.FINAL

    @model_validator(mode="after")
    def _validate_spec(self) -> "TimeSeriesOutputSpec":
        if "/" in self.file_pattern or "\\" in self.file_pattern or ".." in self.file_pattern:
            raise ValueError("file_pattern must match a basename inside the output directory")
        if isinstance(self.column, bool):
            raise ValueError("column must be a header string or positive 1-based column index")
        if isinstance(self.column, int) and self.column < 1:
            raise ValueError("numeric column index must be >= 1 (column 0 is time)")
        if isinstance(self.column, str) and not self.column.strip():
            raise ValueError("column name must not be empty")
        return self


class TimeSeriesExtractorSpec(BaseModel):
    """Data-only time-series extractor contract; contains no executable code."""

    model_config = ConfigDict(extra="forbid")

    extractor_id: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    description: str = Field(..., min_length=1, max_length=500)
    body_name: str = Field(default="Observer", min_length=1, max_length=200)
    source: str = Field(default="dat_time_series", pattern=r"^dat_time_series$")
    outputs: list[TimeSeriesOutputSpec] = Field(..., min_length=1, max_length=16)
    unit: str = Field(default="dimensionless", min_length=1, max_length=64)

    @model_validator(mode="after")
    def _validate_outputs(self) -> "TimeSeriesExtractorSpec":
        names = [item.output_name for item in self.outputs]
        if len(names) != len(set(names)):
            raise ValueError("time-series extractor output names must be unique")
        return self

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(
            self.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class TimeSeriesExtractorInvocation(_BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$")


class TimeSeriesExtractorResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: str
    extractor_fingerprint: str = Field(..., min_length=64, max_length=64)
    body_name: str
    data_files: list[str]
    end_time: float
    row_count: int = Field(..., ge=1)
    values: dict[str, float]
    unit: str


def _resolve_dat_directory(output_dir: str | Path) -> Path:
    root = Path(output_dir).resolve()
    job = referenced_job(root)
    if job is not None:
        jobs, job_id = job
        solver_root = jobs.job_path(job_id) / "solver"
        return solver_root / "output" if (solver_root / "output").is_dir() else solver_root
    return root / "output" if (root / "output").is_dir() else root


def parse_dat_file(path: Path) -> tuple[list[str], list[float], list[list[float]]]:
    """Read a SPHinXsim .dat file, returning (data_headers, times, columns)."""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        header_line = ""
        for raw_line in handle:
            stripped = raw_line.strip()
            if stripped:
                header_line = stripped
                break
        if not header_line:
            raise AnalysisError(f"empty .dat file: {path.name}")
        try:
            headers = shlex.split(header_line)
        except ValueError:
            headers = [token.strip('"') for token in header_line.split()]
        if len(headers) < 2 or headers[0].lower() not in {"run_time", "time"}:
            raise AnalysisError(
                f".dat file {path.name!r} does not start with a time column header"
            )
        col_count = len(headers)
        times: list[float] = []
        columns: list[list[float]] = [[] for _ in range(col_count - 1)]
        for raw_line in handle:
            parts = raw_line.split()
            if not parts:
                continue
            if len(parts) < col_count:
                raise AnalysisError(
                    f"incomplete row in .dat file {path.name!r}: expected {col_count} values"
                )
            try:
                row = [float(tok) for tok in parts[:col_count]]
            except ValueError as exc:
                raise AnalysisError(
                    f"non-numeric value in .dat file {path.name!r}"
                ) from exc
            if not all(math.isfinite(val) for val in row):
                raise AnalysisError(f"non-finite value in .dat file {path.name!r}")
            times.append(row[0])
            for idx, val in enumerate(row[1:]):
                columns[idx].append(val)
    if not times:
        raise AnalysisError(f".dat file {path.name!r} contains no data rows")
    return headers[1:], times, columns


def reduce_series(values: list[float], reduction: TimeSeriesReduction) -> float:
    if not values:
        raise AnalysisError("cannot reduce an empty series")
    if reduction == TimeSeriesReduction.INITIAL:
        return float(values[0])
    if reduction == TimeSeriesReduction.FINAL:
        return float(values[-1])
    if reduction == TimeSeriesReduction.MINIMUM:
        return float(min(values))
    if reduction == TimeSeriesReduction.MAXIMUM:
        return float(max(values))
    if reduction == TimeSeriesReduction.MEAN:
        return float(sum(values) / len(values))
    if reduction == TimeSeriesReduction.ABS_MAXIMUM:
        return float(max(abs(v) for v in values))
    if reduction == TimeSeriesReduction.L2:
        return float(math.sqrt(sum(v * v for v in values) / len(values)))
    raise AnalysisError(f"unsupported time-series reduction: {reduction}")


class CompiledTimeSeriesExtractor:
    """Deterministic runtime evaluator for a TimeSeriesExtractorSpec."""

    def __init__(self, spec: TimeSeriesExtractorSpec) -> None:
        self.spec = spec.model_copy(deep=True)

    def analyze(
        self,
        config_path: str | Path,
        output_dir: str | Path,
        invocation: _BaseModel,
    ) -> TimeSeriesExtractorResult:
        del config_path
        if getattr(invocation, "metric", None) != self.spec.extractor_id:
            raise AnalysisError("extractor invocation metric does not match its definition")
        data_dir = _resolve_dat_directory(output_dir)
        if not data_dir.is_dir():
            raise AnalysisError(f"no simulation output directory found: {data_dir}")
        dat_files = sorted(data_dir.glob("*.dat"))
        if not dat_files:
            raise AnalysisError(f"no .dat time-series files found in {data_dir}")

        parsed_cache: dict[Path, tuple[list[str], list[float], list[list[float]]]] = {}
        matched_files: set[str] = set()
        values: dict[str, float] = {}
        max_end_time = -math.inf
        total_rows = 0

        for out_spec in self.spec.outputs:
            pattern = out_spec.file_pattern
            if not pattern.endswith(".dat") and "*" not in pattern and "?" not in pattern:
                candidates = [
                    p for p in dat_files
                    if p.name == f"{pattern}.dat" or p.name.startswith(pattern)
                ]
            else:
                candidates = [p for p in dat_files if fnmatch.fnmatch(p.name, pattern)]
            if len(candidates) != 1:
                raise AnalysisError(
                    f"pattern {pattern!r} matched {len(candidates)} .dat files in {data_dir.name} "
                    f"(expected exactly 1)"
                )
            chosen = candidates[0]
            if chosen not in parsed_cache:
                parsed_cache[chosen] = parse_dat_file(chosen)
            headers, times, columns = parsed_cache[chosen]
            matched_files.add(chosen.name)
            max_end_time = max(max_end_time, times[-1])
            total_rows = max(total_rows, len(times))

            if isinstance(out_spec.column, int):
                col_idx = out_spec.column - 1
                if col_idx < 0 or col_idx >= len(columns):
                    raise AnalysisError(
                        f"column index {out_spec.column} out of range for {chosen.name} "
                        f"({len(columns)} data columns)"
                    )
            else:
                if out_spec.column not in headers:
                    raise AnalysisError(
                        f"column {out_spec.column!r} not found in {chosen.name} "
                        f"(headers: {headers})"
                    )
                col_idx = headers.index(out_spec.column)

            values[out_spec.output_name] = reduce_series(columns[col_idx], out_spec.reduction)

        return TimeSeriesExtractorResult(
            metric=self.spec.extractor_id,
            extractor_fingerprint=self.spec.fingerprint,
            body_name=self.spec.body_name,
            data_files=sorted(matched_files),
            end_time=float(max_end_time),
            row_count=total_rows,
            values=values,
            unit=self.spec.unit,
        )


class TimeSeriesExtractorCompiler:
    """Compile validated TimeSeriesExtractorSpec into an ExtractorRegistry."""

    def compile(self, spec: TimeSeriesExtractorSpec) -> ExtractorDefinition:
        validated = TimeSeriesExtractorSpec.model_validate(spec)
        return ExtractorDefinition(
            name=validated.extractor_id,
            description=validated.description,
            spec_model=TimeSeriesExtractorInvocation,
            result_model=TimeSeriesExtractorResult,
            extractor=CompiledTimeSeriesExtractor(validated),
            deterministic=True,
        )

    def register(
        self,
        registry: ExtractorRegistry,
        spec: TimeSeriesExtractorSpec,
    ) -> ExtractorDefinition:
        definition = self.compile(spec)
        registry.register(definition)
        return definition
