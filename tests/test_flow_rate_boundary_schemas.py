"""Schema tests for flow rate boundaries."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.runtime.physics import reject_inactive_fields


def _t_pipe_payload(**flow_rate_fields):
    path = Path(__file__).parent / "test_simulation/test_3d_simulation/cases/t_pipe/config.json"
    payload = json.loads(path.read_text())
    inlet = payload["fluid_boundary_conditions"][0]
    del inlet["pressure"]
    inlet.update({"flow_rate": 4.0e-6, "cross_section_area": 2.0e-5, **flow_rate_fields})
    return payload


def _inlet(payload):
    return payload["fluid_boundary_conditions"][0]


def test_flow_rate_boundary_round_trip():
    payload = _t_pipe_payload(startup_time=0.1)
    config = SimulationConfig.model_validate(payload)
    inlet = config.fluid_boundary_conditions[0]
    assert (inlet.flow_rate, inlet.cross_section_area, inlet.startup_time) == (4.0e-6, 2.0e-5, 0.1)
    dumped = config.model_dump(mode="json", exclude_none=True)
    assert dumped["fluid_boundary_conditions"][0] == _inlet(payload)
    reject_inactive_fields(dumped)


def test_flow_rate_startup_time_is_optional():
    config = SimulationConfig.model_validate(_t_pipe_payload())
    assert config.fluid_boundary_conditions[0].startup_time is None


def test_flow_rate_requires_cross_section_area():
    payload = _t_pipe_payload()
    del _inlet(payload)["cross_section_area"]
    with pytest.raises(ValidationError, match="flow_rate requires cross_section_area"):
        SimulationConfig.model_validate(payload)


@pytest.mark.parametrize("field,value", [
    ("cross_section_area", 0), ("cross_section_area", -1.0),
    ("startup_time", 0), ("startup_time", -1.0), ("flow_rate", "fast"),
])
def test_flow_rate_rejects_invalid_parameters(field, value):
    with pytest.raises(ValidationError):
        SimulationConfig.model_validate(_t_pipe_payload(**{field: value}))


@pytest.mark.parametrize("other", [
    {"pressure": 133.0},
    {"velocity": {"profile": "parabolic", "max_speed": 1.0, "channel_height": 0.4,
                  "startup": {"type": "exponential", "time_constant": 0.1}}},
])
def test_bidirectional_rejects_flow_rate_with_another_condition(other):
    with pytest.raises(ValidationError, match="exactly one of pressure, velocity or flow_rate"):
        SimulationConfig.model_validate(_t_pipe_payload(**other))


@pytest.mark.parametrize("field", ["cross_section_area", "startup_time"])
def test_flow_rate_companions_need_flow_rate(field):
    payload = _t_pipe_payload()
    inlet = _inlet(payload)
    del inlet["flow_rate"], inlet["cross_section_area"]
    inlet.update({"pressure": 133.0, field: 1.0})
    with pytest.raises(ValidationError, match="only supported together with flow_rate"):
        SimulationConfig.model_validate(payload)


def test_flow_rate_rejects_emitter_boundary():
    payload = _t_pipe_payload(type="emitter", inflow_speed=1.0)
    with pytest.raises(ValidationError, match="flow_rate is only supported for bi_directional"):
        SimulationConfig.model_validate(payload)


def test_t_junction_fixture_accepts_flow_rate_with_mixture_material():
    path = Path(__file__).parent / "test_simulation/test_2d_simulation/cases/t_junction/config.json"
    payload = json.loads(path.read_text())
    config = SimulationConfig.model_validate(payload)
    reject_inactive_fields(payload)
    assert config.fluid_bodies[0].material.type.value == "weakly_compressible_multi_species"
    inlet = config.fluid_boundary_conditions[0]
    assert (inlet.flow_rate, inlet.cross_section_area, inlet.startup_time) == (0.05, 0.05, 0.2)
    assert inlet.mass_fractions == pytest.approx([0.5, 0.3, 0.2])
