"""Native configuration admission through the public CLI and shared operation."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from sphinxsim.cli import main
from sphinxsim.operations import Operations
from sphinxsim.runtime.physics import check_config, compile_config

SIMULATION_CONFIG_ROOT = Path(__file__).parents[1] / "test_simulation"
SIMULATION_CONFIG_FILES = sorted(SIMULATION_CONFIG_ROOT.rglob("*.json"))


def j2_configuration():
    source = Path(__file__).parents[1] / "test_simulation/test_2d_simulation/cases/column_collapse/config.json"
    config = json.loads(source.read_text())
    config["continuum_bodies"][0]["material"] = {
        "type": "j2_plasticity", "density": 1000, "sound_speed": 100,
        "youngs_modulus": 1e6, "poisson_ratio": .3, "yield_stress": 100,
        "hardening_modulus": 10, "ductile_damage": {"enabled": True,
            "threshold_equivalent_plastic_strain": .1,
            "critical_equivalent_plastic_strain": .2, "critical_damage": .9}}
    return config


def test_j2_damage_is_accepted_by_the_same_cli_and_mcp_admission_without_writes(tmp_path, capsys):
    path = tmp_path / "config.json"
    config = j2_configuration()
    path.write_text(json.dumps(config))
    raw = path.read_bytes()
    assert main(["validate", str(path), "--root", str(tmp_path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)["data"]
    damage = result["configuration"]["continuum_bodies"][0]["material"]["ductile_damage"]
    assert damage == config["continuum_bodies"][0]["material"]["ductile_damage"]
    assert Operations(tmp_path).call("validate", {"config_file": "config.json"}) == result
    assert path.read_bytes() == raw
    assert main(["validate", str(path)]) == 0


@pytest.mark.parametrize("damage", [
    {"enabled": True},
    {"enabled": True, "threshold_equivalent_plastic_strain": .2, "critical_equivalent_plastic_strain": .1, "critical_damage": .9},
])
def test_invalid_j2_damage_is_rejected_before_native_submission(tmp_path, capsys, damage):
    config = j2_configuration()
    config["continuum_bodies"][0]["material"]["ductile_damage"] = damage
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    assert main(["validate", str(path), "--root", str(tmp_path), "--json"]) == 1
    assert "ductile_damage" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert not (tmp_path / ".sphinxsim/jobs").exists() or not list((tmp_path / ".sphinxsim/jobs").iterdir())


def test_compilation_is_explicit_preserves_source_and_rejects_incompatible_units(tmp_path, capsys):
    config = j2_configuration()
    config["geometries"]["global_resolution"]["particle_spacing"] = {"value": 25, "unit": "mm"}
    spec = {"version": 1, "configuration": config}
    source = tmp_path / "spec.json"
    source.write_text(json.dumps(spec))
    original = source.read_bytes()
    output = tmp_path / "compiled.json"
    assert main(["compile", str(source), "-o", str(output), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert not report["applied"]
    assert json.loads(output.read_text())["geometries"]["global_resolution"]["particle_spacing"] == .025
    assert source.read_bytes() == original
    wrong = deepcopy(spec)
    wrong["configuration"]["geometries"]["global_resolution"]["particle_spacing"]["unit"] = "s"
    with pytest.raises(ValueError, match="incompatible unit"):
        compile_config(wrong)
    config["geometries"]["global_resolution"]["particle_spacing"] = .025
    config["continuum_bodies"][0]["material"]["invented_model"] = True
    with pytest.raises(ValueError, match="Unknown fields"):
        check_config(config)


def test_declared_but_inactive_material_fields_do_not_silently_pass():
    config = j2_configuration()
    config["solid_bodies"][0]["material"]["youngs_modulus"] = 1000
    with pytest.raises(ValueError, match="Fields not consumed"):
        check_config(config)


def test_saint_venant_kirchhoff_solid_is_accepted_by_shared_admission():
    source = SIMULATION_CONFIG_ROOT / "test_3d_simulation/data/dambreak.json"
    config = json.loads(source.read_text())
    config["solid_bodies"][0]["material"] = {
        "type": "saint_venant_kirchhoff_solid",
        "density": 2700.0,
        "youngs_modulus": 70.0e9,
        "poisson_ratio": 0.33,
    }

    normalized, _ = check_config(config)
    material = normalized["solid_bodies"][0]["material"]
    assert material["type"] == "saint_venant_kirchhoff_solid"
    assert material["density"] == 2700.0


def test_thermal_emitter_temperature_is_accepted_by_shared_admission():
    source = (
        Path(__file__).parents[1]
        / "test_simulation"
        / "test_2d_simulation"
        / "cases"
        / "multi_phase_mixing"
        / "config.json"
    )
    config = json.loads(source.read_text())
    normalized, _ = check_config(config)
    assert normalized["fluid_boundary_conditions"][0]["temperature"] == 20.0

    non_thermal_config = deepcopy(config)
    del non_thermal_config["fluid_bodies"][0]["material"]["thermal_properties"]
    with pytest.raises(ValueError, match="Fields not consumed"):
        check_config(non_thermal_config)


def test_open_ended_relaxation_level_set_is_accepted_by_shared_admission():
    source = (
        Path(__file__).parents[1]
        / "test_simulation"
        / "test_2d_simulation"
        / "cases"
        / "submerged_cylinder"
        / "config.json"
    )
    config = json.loads(source.read_text())
    config["particle_generation"]["bodies"][0]["relaxation"]["level_set"] = {"shape": "Cylinder"}
    normalized, _ = check_config(config)
    assert normalized["particle_generation"]["bodies"][0]["relaxation"]["level_set"] == {
        "shape": "Cylinder"
    }


@pytest.mark.parametrize("factor", [0.0, 0.4])
def test_relaxation_randomization_is_accepted_by_cli_operations_and_compile(tmp_path, capsys, factor):
    source = SIMULATION_CONFIG_ROOT / "test_2d_simulation/cases/submerged_cylinder/config.json"
    config = json.loads(source.read_text())
    config["particle_generation"]["bodies"][0]["relaxation"]["randomization"] = factor
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))

    assert main(["validate", str(path), "--root", str(tmp_path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)["data"]
    assert result["configuration"]["particle_generation"]["bodies"][0]["relaxation"]["randomization"] == factor
    assert Operations(tmp_path).call("validate", {"config_file": "config.json"}) == result
    compiled, _ = compile_config({"version": 1, "configuration": config})
    assert compiled["particle_generation"]["bodies"][0]["relaxation"]["randomization"] == factor
    assert not any("unknown keys" in note["message"] for note in result["report"]["diagnostics"])


def test_circle_primitive_survives_cli_operations_and_unit_compilation(tmp_path, capsys):
    source = SIMULATION_CONFIG_ROOT / "test_2d_simulation/cases/submerged_cylinder/config.json"
    config = json.loads(source.read_text())
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))

    assert main(["validate", str(path), "--root", str(tmp_path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)["data"]
    assert Operations(tmp_path).call("validate", {"config_file": "config.json"}) == result
    geometry = result["configuration"]["geometries"]
    assert geometry["primitives"][1] == config["geometries"]["primitives"][1]
    assert geometry["shapes"][0]["polygons"][1]["primitive"] == geometry["primitives"][1]["name"]

    del config["characteristic_dimensions"]
    circle = config["geometries"]["primitives"][1]
    circle["center"] = {"value": [100, 80], "unit": "cm"}
    circle["radius"] = {"value": 30, "unit": "cm"}
    compiled, _ = compile_config({"version": 1, "configuration": config})
    assert compiled["geometries"]["primitives"][1]["center"] == [1, .8]
    assert compiled["geometries"]["primitives"][1]["radius"] == .3


@pytest.mark.parametrize(
    "config_path",
    SIMULATION_CONFIG_FILES,
    ids=lambda path: path.relative_to(SIMULATION_CONFIG_ROOT).as_posix(),
)
def test_simulation_json_fixtures_pass_shared_admission(config_path):
    check_config(json.loads(config_path.read_text()))


@pytest.mark.parametrize("shape_type", ["box", "bounding_box"])
def test_primitive_references_survive_cli_mcp_and_compilation(tmp_path, capsys, shape_type):
    config = j2_configuration()
    shape = config["geometries"]["shapes"][0]
    primitive = {"name": "InitialBounds", "type": shape_type}
    if shape_type == "bounding_box":
        primitive.update(lower_bound=[0, 0], upper_bound=[.2, .001])
    else:
        primitive.update(half_size=[.1, .1], transform={"translation": [.1, .1], "rotation_angle": 0})
    config["geometries"]["primitives"] = [primitive]
    config["geometries"]["shapes"][0] = {
        "name": shape["name"], "type": shape_type, "primitive": "InitialBounds"
    }
    path = tmp_path / "case.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    original = path.read_bytes()

    assert main(["validate", str(path), "--root", str(tmp_path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)["data"]
    assert Operations(tmp_path).call("validate", {"config_file": "case.json"}) == result
    compiled, _ = compile_config({"version": 1, "configuration": config})
    assert compiled["geometries"]["shapes"][0]["primitive"] == "InitialBounds"
    if shape_type == "bounding_box":
        assert any(note["code"] == "thin_geometry" for note in result["report"]["diagnostics"])
    assert main(["validate", str(path)]) == 0
    assert path.read_bytes() == original


def test_particle_generation_dictionaries_accept_native_refinement_and_level_set():
    config = j2_configuration()
    bodies = config["particle_generation"]["bodies"]
    bodies[0]["relaxation"] = {"level_set": {"shape": bodies[0]["name"]}}
    bodies[1]["solid_body"] = {"refinement_to_global": 2.0}

    normalized, _ = check_config(config)

    normalized_bodies = normalized["particle_generation"]["bodies"]
    assert normalized_bodies[0]["relaxation"]["level_set"] == bodies[0]["relaxation"]["level_set"]
    assert normalized_bodies[1]["solid_body"]["refinement_to_global"] == 2.0


@pytest.mark.parametrize("location", ["particle_generation", "solid_bodies"])
def test_unused_adaptation_ratios_report_the_native_configuration_path(location):
    config = j2_configuration()
    if location == "particle_generation":
        body = config["particle_generation"]["bodies"][1]
    else:
        body = config["solid_bodies"][0]
    body["adaptation_ratios"] = [1.15, 2.0]

    with pytest.raises(ValueError, match="solid_body.refinement_to_global"):
        check_config(config)


def test_unknown_model_fields_are_rejected_with_dictionary_support():
    config = j2_configuration()
    config["geometries"]["shapes"][0]["invented_geometry"] = True

    with pytest.raises(ValueError, match="Unknown fields"):
        check_config(config)


def test_unknown_particle_generation_model_fields_remain_rejected():
    config = j2_configuration()
    config["particle_generation"]["bodies"][0]["invented_option"] = True

    with pytest.raises(ValueError, match="Unknown.*fields"):
        check_config(config)
