"""Stateless, deterministic multi-parameter and non-monotonic search policies."""

from __future__ import annotations

import itertools
import math

from .calibration import (
    BoundedSearchPolicy,
    CalibrationDecision,
    CalibrationDecisionStatus,
    CalibrationError,
    CalibrationObservation,
    CalibrationSpec,
    SearchPolicy,
    SearchPolicyKind,
)


def _clamp_vector(spec: CalibrationSpec, vec: tuple[float, ...]) -> tuple[float, ...]:
    params = spec.parameter_list
    return tuple(
        min(max(float(val), p.lower_bound), p.upper_bound)
        for val, p in zip(vec, params)
    )


def _vector_key(spec: CalibrationSpec, vec: tuple[float, ...]) -> tuple[float, ...]:
    spans = [p.upper_bound - p.lower_bound for p in spec.parameter_list]
    return tuple(
        round((val - p.lower_bound) / span, 9)
        for val, p, span in zip(vec, spec.parameter_list, spans)
    )


def _to_named_values(spec: CalibrationSpec, vec: tuple[float, ...]) -> dict[str, float]:
    return {
        param.effective_name: float(val)
        for param, val in zip(spec.parameter_list, vec)
    }


def _validate_general_observations(
    spec: CalibrationSpec,
    observations: list[CalibrationObservation],
) -> list[tuple[tuple[float, ...], float]]:
    params = spec.parameter_list
    evaluated: list[tuple[tuple[float, ...], float]] = []
    for obs in observations:
        vec = obs.vector_for(spec)
        for val, p in zip(vec, params):
            tol = 1e-12 * max(1.0, p.upper_bound - p.lower_bound)
            if val < p.lower_bound - tol or val > p.upper_bound + tol:
                raise CalibrationError(
                    f"parameter {p.effective_name!r} observation {val} is outside bounds "
                    f"[{p.lower_bound}, {p.upper_bound}]"
                )
        evaluated.append((_clamp_vector(spec, vec), float(obs.metric_value)))
    return evaluated


def _build_decision(
    spec: CalibrationSpec,
    status: CalibrationDecisionStatus,
    reason: str,
    evaluated: list[tuple[tuple[float, ...], float]],
    candidate: tuple[float, ...] | None = None,
) -> CalibrationDecision:
    best_vec: tuple[float, ...] | None = None
    best_metric: float | None = None
    best_loss: float | None = None
    best_err: float | None = None
    if evaluated:
        best_vec, best_metric = min(
            evaluated,
            key=lambda item: spec.objective.loss(item[1]),
        )
        best_loss = spec.objective.loss(best_metric)
        best_err = spec.objective.error_from_target(best_metric)

    cand_named = _to_named_values(spec, candidate) if candidate is not None else None
    best_named = _to_named_values(spec, best_vec) if best_vec is not None else None
    return CalibrationDecision(
        status=status,
        reason=reason,
        candidate_value=float(candidate[0]) if candidate is not None else None,
        candidate_values=cand_named,
        best_parameter_value=float(best_vec[0]) if best_vec is not None else None,
        best_parameter_values=best_named,
        best_metric_value=best_metric,
        best_absolute_error=best_err,
        best_objective_loss=best_loss,
    )


class GridSweepPolicy:
    """Deterministic Cartesian grid sweep across 1..N bounded parameters."""

    def propose_next(
        self,
        spec: CalibrationSpec,
        observations: list[CalibrationObservation],
    ) -> CalibrationDecision:
        evaluated = _validate_general_observations(spec, observations)
        if evaluated and spec.objective.is_satisfied(
            min(evaluated, key=lambda item: spec.objective.loss(item[1]))[1]
        ):
            return _build_decision(
                spec,
                CalibrationDecisionStatus.CONVERGED,
                "An observation satisfies the objective threshold.",
                evaluated,
            )

        if len(evaluated) >= spec.maximum_iterations:
            return _build_decision(
                spec,
                CalibrationDecisionStatus.EXHAUSTED,
                "The maximum number of sweep iterations was reached.",
                evaluated,
            )

        axes: list[list[float]] = []
        for param in spec.parameter_list:
            n = param.grid_points
            step = (param.upper_bound - param.lower_bound) / float(n - 1)
            axes.append([param.lower_bound + idx * step for idx in range(n)])

        seen = {_vector_key(spec, vec) for vec, _ in evaluated}
        for point in itertools.product(*axes):
            vec = _clamp_vector(spec, tuple(float(v) for v in point))
            if _vector_key(spec, vec) not in seen:
                return _build_decision(
                    spec,
                    CalibrationDecisionStatus.NEXT,
                    "Evaluate the next deterministic grid-sweep point.",
                    evaluated,
                    vec,
                )

        return _build_decision(
            spec,
            CalibrationDecisionStatus.CONVERGED,
            "All configured grid-sweep candidates were evaluated.",
            evaluated,
        )


class CoordinateSearchPolicy:
    """Stateless pattern/coordinate search supporting non-monotonic 1D and N-D goals."""

    def __init__(self, *, step_tolerance_fraction: float = 1e-3) -> None:
        self.step_tolerance_fraction = step_tolerance_fraction

    def propose_next(
        self,
        spec: CalibrationSpec,
        observations: list[CalibrationObservation],
    ) -> CalibrationDecision:
        evaluated = _validate_general_observations(spec, observations)
        if evaluated:
            best_vec, best_metric = min(
                evaluated, key=lambda item: spec.objective.loss(item[1])
            )
            if spec.objective.is_satisfied(best_metric):
                return _build_decision(
                    spec,
                    CalibrationDecisionStatus.CONVERGED,
                    "An observation satisfies the objective tolerance.",
                    evaluated,
                )

        if len(evaluated) >= spec.maximum_iterations:
            return _build_decision(
                spec,
                CalibrationDecisionStatus.EXHAUSTED,
                "The maximum number of optimization iterations was reached.",
                evaluated,
            )

        params = spec.parameter_list
        spans = tuple(p.upper_bound - p.lower_bound for p in params)
        center = tuple((p.lower_bound + p.upper_bound) * 0.5 for p in params)
        if not evaluated:
            return _build_decision(
                spec,
                CalibrationDecisionStatus.NEXT,
                "Sample the domain center to initialize coordinate search.",
                evaluated,
                center,
            )

        lookup = {_vector_key(spec, vec): metric for vec, metric in evaluated}
        incumbent = center
        incumbent_loss = spec.objective.loss(lookup.get(_vector_key(spec, center), evaluated[0][1]))
        if _vector_key(spec, center) not in lookup:
            incumbent, m0 = evaluated[0]
            incumbent_loss = spec.objective.loss(m0)

        fraction = 0.5
        while fraction >= self.step_tolerance_fraction:
            improved = False
            pending_probe: tuple[float, ...] | None = None
            best_neighbor: tuple[tuple[float, ...], float] | None = None
            for dim in range(len(params)):
                for sign in (-1.0, 1.0):
                    trial_list = list(incumbent)
                    trial_list[dim] = incumbent[dim] + sign * fraction * spans[dim]
                    trial = _clamp_vector(spec, tuple(trial_list))
                    key = _vector_key(spec, trial)
                    if key == _vector_key(spec, incumbent):
                        continue
                    if key not in lookup:
                        if pending_probe is None:
                            pending_probe = trial
                    else:
                        loss = spec.objective.loss(lookup[key])
                        if best_neighbor is None or loss < best_neighbor[1]:
                            best_neighbor = (trial, loss)

            if pending_probe is not None:
                return _build_decision(
                    spec,
                    CalibrationDecisionStatus.NEXT,
                    f"Probe coordinate neighbor at step fraction {fraction:.4g}.",
                    evaluated,
                    pending_probe,
                )

            if best_neighbor is not None and best_neighbor[1] + 1e-12 < incumbent_loss:
                incumbent, incumbent_loss = best_neighbor
                improved = True

            if not improved:
                fraction *= 0.5

        return _build_decision(
            spec,
            CalibrationDecisionStatus.CONVERGED,
            "Coordinate search step size converged below tolerance.",
            evaluated,
        )


class NelderMeadSearchPolicy:
    """Stateless, replayable bounded Nelder-Mead simplex optimizer for 1D..N-D."""

    def __init__(
        self,
        *,
        alpha: float = 1.0,
        gamma: float = 2.0,
        rho: float = 0.5,
        sigma: float = 0.5,
        simplex_tolerance_fraction: float = 1e-3,
    ) -> None:
        self.alpha = alpha
        self.gamma = gamma
        self.rho = rho
        self.sigma = sigma
        self.simplex_tolerance_fraction = simplex_tolerance_fraction

    def propose_next(
        self,
        spec: CalibrationSpec,
        observations: list[CalibrationObservation],
    ) -> CalibrationDecision:
        evaluated = _validate_general_observations(spec, observations)
        if evaluated:
            _, best_metric = min(
                evaluated, key=lambda item: spec.objective.loss(item[1])
            )
            if spec.objective.is_satisfied(best_metric):
                return _build_decision(
                    spec,
                    CalibrationDecisionStatus.CONVERGED,
                    "An observation satisfies the objective tolerance.",
                    evaluated,
                )

        if len(evaluated) >= spec.maximum_iterations:
            return _build_decision(
                spec,
                CalibrationDecisionStatus.EXHAUSTED,
                "The maximum number of optimization iterations was reached.",
                evaluated,
            )

        params = spec.parameter_list
        ndim = len(params)
        spans = [p.upper_bound - p.lower_bound for p in params]
        lookup = {_vector_key(spec, vec): spec.objective.loss(metric) for vec, metric in evaluated}

        def eval_or_request(vec: tuple[float, ...], reason: str) -> tuple[float | None, CalibrationDecision | None]:
            clamped = _clamp_vector(spec, vec)
            key = _vector_key(spec, clamped)
            if key in lookup:
                return lookup[key], None
            return None, _build_decision(
                spec,
                CalibrationDecisionStatus.NEXT,
                reason,
                evaluated,
                clamped,
            )

        base = tuple(p.lower_bound + 0.25 * span for p, span in zip(params, spans))
        initial_vertices = [base]
        for idx in range(ndim):
            vertex = list(base)
            vertex[idx] = params[idx].lower_bound + 0.75 * spans[idx]
            initial_vertices.append(tuple(vertex))

        simplex: list[tuple[tuple[float, ...], float]] = []
        for idx, vertex in enumerate(initial_vertices):
            loss, req = eval_or_request(vertex, f"Initialize Nelder-Mead simplex vertex {idx + 1}/{ndim + 1}.")
            if req is not None:
                return req
            assert loss is not None
            simplex.append((_clamp_vector(spec, vertex), loss))

        for _ in range(spec.maximum_iterations * 4):
            simplex.sort(key=lambda item: item[1])
            best_v, best_f = simplex[0]
            worst_v, worst_f = simplex[-1]
            second_worst_f = simplex[-2][1]

            diameter = max(
                max(abs(v[d] - best_v[d]) / spans[d] for d in range(ndim))
                for v, _ in simplex[1:]
            )
            if diameter <= self.simplex_tolerance_fraction:
                return _build_decision(
                    spec,
                    CalibrationDecisionStatus.CONVERGED,
                    "Nelder-Mead simplex diameter converged below tolerance.",
                    evaluated,
                )

            centroid = tuple(
                sum(simplex[i][0][d] for i in range(ndim)) / float(ndim)
                for d in range(ndim)
            )
            reflected = _clamp_vector(
                spec,
                tuple(centroid[d] + self.alpha * (centroid[d] - worst_v[d]) for d in range(ndim)),
            )
            if _vector_key(spec, reflected) == _vector_key(spec, worst_v):
                reflected = _clamp_vector(
                    spec,
                    tuple(0.5 * (best_v[d] + worst_v[d]) for d in range(ndim)),
                )
            f_r, req = eval_or_request(reflected, "Evaluate Nelder-Mead reflection candidate.")
            if req is not None:
                return req
            assert f_r is not None

            if best_f <= f_r < second_worst_f:
                simplex[-1] = (reflected, f_r)
                continue

            if f_r < best_f:
                expanded = _clamp_vector(
                    spec,
                    tuple(centroid[d] + self.gamma * (reflected[d] - centroid[d]) for d in range(ndim)),
                )
                if _vector_key(spec, expanded) != _vector_key(spec, reflected):
                    f_e, req = eval_or_request(expanded, "Evaluate Nelder-Mead expansion candidate.")
                    if req is not None:
                        return req
                    assert f_e is not None
                    simplex[-1] = (expanded, f_e) if f_e < f_r else (reflected, f_r)
                else:
                    simplex[-1] = (reflected, f_r)
                continue

            if f_r < worst_f:
                contracted = _clamp_vector(
                    spec,
                    tuple(centroid[d] + self.rho * (reflected[d] - centroid[d]) for d in range(ndim)),
                )
                f_c, req = eval_or_request(contracted, "Evaluate Nelder-Mead outside contraction candidate.")
                if req is not None:
                    return req
                assert f_c is not None
                if f_c <= f_r:
                    simplex[-1] = (contracted, f_c)
                    continue
            else:
                contracted = _clamp_vector(
                    spec,
                    tuple(centroid[d] - self.rho * (centroid[d] - worst_v[d]) for d in range(ndim)),
                )
                f_c, req = eval_or_request(contracted, "Evaluate Nelder-Mead inside contraction candidate.")
                if req is not None:
                    return req
                assert f_c is not None
                if f_c < worst_f:
                    simplex[-1] = (contracted, f_c)
                    continue

            new_simplex = [simplex[0]]
            shrunk_any = False
            for idx in range(1, ndim + 1):
                shrunk = _clamp_vector(
                    spec,
                    tuple(best_v[d] + self.sigma * (simplex[idx][0][d] - best_v[d]) for d in range(ndim)),
                )
                if _vector_key(spec, shrunk) != _vector_key(spec, simplex[idx][0]):
                    shrunk_any = True
                f_s, req = eval_or_request(shrunk, "Evaluate Nelder-Mead shrink candidate.")
                if req is not None:
                    return req
                assert f_s is not None
                new_simplex.append((shrunk, f_s))
            simplex = new_simplex
            if not shrunk_any:
                break

        return CoordinateSearchPolicy().propose_next(spec, observations)


def resolve_search_policy(spec: CalibrationSpec) -> SearchPolicy:
    """Return the deterministic SearchPolicy implementation selected by *spec*."""
    kind = spec.search_policy or SearchPolicyKind.MONOTONIC_BRACKET
    if kind == SearchPolicyKind.MONOTONIC_BRACKET:
        return BoundedSearchPolicy()
    if kind == SearchPolicyKind.GRID_SWEEP:
        return GridSweepPolicy()
    if kind == SearchPolicyKind.NELDER_MEAD:
        return NelderMeadSearchPolicy()
    return CoordinateSearchPolicy()
