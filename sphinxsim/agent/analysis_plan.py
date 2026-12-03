"""Persistable analysis selection used by the main workflow and standalone tools."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, model_validator
from .analysis import AnalysisSpec
from .declarative_extractors import DeclarativeExtractorSpec, DeclarativeExtractorCompiler
from .extractors import build_builtin_extractor_registry
from .time_series_extractors import TimeSeriesExtractorCompiler, TimeSeriesExtractorSpec


class AnalysisPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["builtin", "declarative", "time_series"] = "builtin"
    metric_name: str = "runout_extension"
    builtin: AnalysisSpec | None = None
    declarative: DeclarativeExtractorSpec | None = None
    time_series: TimeSeriesExtractorSpec | None = None

    @model_validator(mode="after")
    def validate_selection(self):
        provided = [
            name
            for name, value in (
                ("builtin", self.builtin),
                ("declarative", self.declarative),
                ("time_series", self.time_series),
            )
            if value is not None
        ]
        if provided != [self.kind]:
            if self.kind == "builtin":
                raise ValueError("builtin analysis requires only a builtin spec")
            if self.kind == "declarative":
                raise ValueError("declarative analysis requires only a declarative spec")
            raise ValueError("time_series analysis requires only a time_series spec")
        if self.kind == "builtin":
            if self.metric_name not in {"runout_extension", "initial_front", "final_front"}:
                raise ValueError("unknown builtin output metric")
        elif self.kind == "declarative":
            assert self.declarative is not None
            if self.metric_name not in {item.output_name for item in self.declarative.outputs}:
                raise ValueError("objective metric is not an extractor output")
        else:
            assert self.time_series is not None
            if self.metric_name not in {item.output_name for item in self.time_series.outputs}:
                raise ValueError("objective metric is not a time-series extractor output")
        return self

    def _selected_spec(self):
        if self.kind == "builtin":
            return self.builtin
        if self.kind == "declarative":
            return self.declarative
        return self.time_series

    @property
    def body_name(self):
        return self._selected_spec().body_name

    @property
    def unit(self):
        return self._selected_spec().unit

    @property
    def fingerprint(self):
        selected = self._selected_spec()
        return getattr(selected, "fingerprint", None)

    def registry_and_spec(self):
        registry = build_builtin_extractor_registry()
        if self.kind == "builtin":
            assert self.builtin is not None
            return registry, self.builtin.model_dump(mode="json")
        if self.kind == "declarative":
            assert self.declarative is not None
            DeclarativeExtractorCompiler().register(registry, self.declarative)
            return registry, {"metric": self.declarative.extractor_id}
        assert self.time_series is not None
        TimeSeriesExtractorCompiler().register(registry, self.time_series)
        return registry, {"metric": self.time_series.extractor_id}
