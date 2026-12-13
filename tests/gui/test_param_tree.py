"""Parameter tree in the real window: nodes follow the engine, edits reach the YAML and the
legacy variables, and the engine accepts the result."""
import os
import sys

import pytest
import yaml

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SHARC_GUI_NO_RESTORE", "1")


def _tree_labels(win):
    out = []

    def walk(item, depth):
        out.append(("  " * depth) + item.text(0))
        for i in range(item.childCount()):
            walk(item.child(i), depth + 1)
    for i in range(win.scenario_tree.topLevelItemCount()):
        walk(win.scenario_tree.topLevelItem(i), 0)
    return out


def _settle(win):
    from PySide6.QtWidgets import QApplication
    for _ in range(3):
        QApplication.processEvents()


def test_tree_shows_workflow_roots_and_no_legacy_pages(win):
    labels = [t.strip() for t in _tree_labels(win)]
    for root in ("Simulation", "IMT network", "Other system", "Propagation", "Data"):
        assert root in labels
    for legacy in ("General Settings", "IMT System", "Space Station", "Earth Station", "System Parameters"):
        assert legacy not in labels


def test_victim_nodes_follow_selected_system(win):
    win.var_system.set("SINGLE_EARTH_STATION")
    _settle(win)
    items = win._param_items
    assert not items["Other system/Earth station"].isHidden()
    assert items["Other system/Space station"].isHidden()
    win.var_system.set("HAPS")
    _settle(win)
    assert items["Other system/Earth station"].isHidden()
    assert not items["Other system/HAPS"].isHidden()


def test_edit_with_legacy_variable_updates_it_and_yaml(win):
    from core.yaml_builder import build_yaml_structure
    b = win.param_binding
    b.commit("imt.frequency", "7125")
    _settle(win)
    assert float(win.tab_imt.state.get("imt_freq").get()) == 7125.0
    assert not b.model.is_pinned("imt.frequency")
    assert build_yaml_structure(win)["imt"]["frequency"] == 7125.0


def test_edit_without_legacy_variable_is_pinned_and_written(win):
    from core.yaml_builder import build_yaml_structure
    b = win.param_binding
    key = "imt.ue.antenna.array.subarray.is_enabled"
    if key in b._map:
        pytest.skip("mapped key")
    b.model.set("imt.ue.antenna.pattern", "ARRAY")
    b.commit(key, True)
    doc = build_yaml_structure(win)
    assert b.model.is_pinned(key)
    node = doc
    for part in key.split("."):
        node = node[part]
    assert node is True
    b.reset(key)


def test_legacy_change_reaches_the_tree(win):
    win.tab_imt.state.get("imt_bw").set("40")
    _settle(win)
    assert win.param_binding.model.get("imt.bandwidth") == 40.0


def test_every_system_yaml_is_accepted_by_engine(win, tmp_path):
    from core.yaml_builder import build_yaml_structure
    from sharc.parameters.parameters import Parameters
    systems = [win.tab_general.cb_sys.itemText(i) for i in range(win.tab_general.cb_sys.count())]
    win.param_binding.commit("imt.bs.conducted_power", "13")
    for system in systems:
        win.var_system.set(system)
        _settle(win)
        f = tmp_path / f"{system}.yaml"
        f.write_text(yaml.safe_dump(build_yaml_structure(win)), encoding="utf-8")
        p = Parameters()
        p.set_file_name(str(f))
        p.read_params()
        assert p.imt.bs.conducted_power == 13.0
    win.param_binding.reset("imt.bs.conducted_power")
