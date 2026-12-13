"""Parameter catalog: it must cover the whole engine, follow the engine's visibility rules, and
produce YAML the engine accepts. Pure Python (no Qt window)."""
import copy
import os
import sys

import pytest
import yaml

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.params.catalog import by_key, catalog, nodes  # noqa: E402
from core.params.engine_schema import engine_fields  # noqa: E402
from core.params.model import ScenarioModel, ValueError_  # noqa: E402

_REF_YAML = os.path.join(_REPO, "tests", "parameters", "parameters_for_testing.yaml")


def test_catalog_covers_every_engine_field():
    assert {f.key for f in engine_fields()} == {s.key for s in catalog()}
    assert not [s.key for s in catalog() if s.node == "Other"]


def test_plain_class_attributes_are_included():
    keys = by_key()
    assert "imt.bs.conducted_power" in keys and "imt.bs.load_probability" in keys


def test_engine_choices_are_offered():
    keys = by_key()
    assert "ITU-R S.465" in keys["imt.bs.antenna.pattern"].choices
    assert "MACRO_COUNTRIES" in keys["imt.topology.type"].choices


def test_nodes_follow_the_workflow():
    roots = []
    for n in nodes():
        r = n.split("/")[0]
        if r not in roots:
            roots.append(r)
    assert roots == ["Simulation", "IMT network", "Other system", "Propagation", "Data"]


def test_antenna_sub_parameters_only_for_their_pattern():
    m = ScenarioModel()
    m.set("imt.bs.antenna.pattern", "ARRAY")
    assert m.visible("imt.bs.antenna.array.n_rows")
    assert not m.visible("imt.bs.antenna.itu_r_s_465.diameter")
    assert not m.visible("imt.bs.antenna.gain")
    m.set("imt.bs.antenna.pattern", "ITU-R S.465")
    assert m.visible("imt.bs.antenna.itu_r_s_465.diameter")
    assert m.visible("imt.bs.antenna.gain")
    assert not m.visible("imt.bs.antenna.array.n_rows")


def test_topology_blocks_only_for_their_type():
    m = ScenarioModel()
    m.set("imt.topology.type", "HOTSPOT")
    assert m.visible("imt.topology.hotspot.num_hotspots_per_cell")
    assert not m.visible("imt.topology.macrocell.intersite_distance")


def test_range_and_type_are_enforced():
    m = ScenarioModel()
    with pytest.raises(ValueError_):
        m.set("imt.ue.k", "2.5")
    with pytest.raises(ValueError_):
        m.set("imt.frequency", "abc")
    assert m.get("imt.ue.k") == 3


def test_only_edited_visible_values_are_written():
    m = ScenarioModel()
    assert m.yaml_overrides() == {}
    m.set("imt.frequency", "3500")
    m.set("imt.topology.type", "MACROCELL")
    m.set("imt.topology.hotspot.max_dist_hotspot_ue", "77")  # hidden for MACROCELL
    out = m.yaml_overrides()
    assert out["imt"]["frequency"] == 3500.0
    assert "hotspot" not in out["imt"].get("topology", {})
    m.set("imt.frequency", m.specs["imt.frequency"].default)
    assert "frequency" not in m.yaml_overrides().get("imt", {})


def _deep_merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def test_overrides_are_accepted_by_the_engine(tmp_path):
    from sharc.parameters.parameters import Parameters
    base = yaml.safe_load(open(_REF_YAML, encoding="utf-8"))
    m = ScenarioModel()
    m.load_yaml(base)
    m.set("imt.frequency", "7125")
    m.set("imt.bs.conducted_power", "16")
    m.set("imt.ue.k", "4")
    doc = _deep_merge(copy.deepcopy(base), m.yaml_overrides())
    f = tmp_path / "p.yaml"
    f.write_text(yaml.safe_dump(doc), encoding="utf-8")
    p = Parameters()
    p.set_file_name(str(f))
    p.read_params()
    assert p.imt.frequency == 7125.0 and p.imt.bs.conducted_power == 16.0 and p.imt.ue.k == 4


def test_blocks_named_after_a_type_option_follow_that_option():
    m = ScenarioModel()
    m.set("general.system", "SINGLE_EARTH_STATION")
    m.set("single_earth_station.geometry.azimuth.type", "FIXED")
    assert m.visible("single_earth_station.geometry.azimuth.fixed")
    assert not m.visible("single_earth_station.geometry.azimuth.uniform_dist.min")
    m.set("single_earth_station.geometry.azimuth.type", "UNIFORM_DIST")
    assert not m.visible("single_earth_station.geometry.azimuth.fixed")
    assert m.visible("single_earth_station.geometry.azimuth.uniform_dist.min")


def test_engine_code_choices_for_free_text_fields():
    keys = by_key()
    assert keys["imt.adjacent_ch_emissions"].choices == ("OFF", "SPECTRAL_MASK", "ACLR")
    assert keys["imt.bs.antenna.array.element_pattern"].kind == "enum"
    assert keys["imt.ue.antenna.array.element_pattern"].kind == "enum"
