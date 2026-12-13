"""Victim I/N map computed by the engine (core/engine_maps.py)."""
import math

import numpy as np


def _ses_yaml(win, **overrides):
    from core.yaml_builder import build_yaml_structure
    win.var_system.set("SINGLE_EARTH_STATION")
    for key, raw in {"single_earth_station.frequency": "3500",
                     "single_earth_station.polarization_loss": "3", **overrides}.items():
        win.param_binding.commit(key, raw)
    win.param_binding.sync()
    return build_yaml_structure(win)


def test_map_at_the_victim_equals_the_engine_snapshot(win):
    from core import engine_maps
    res = engine_maps.victim_inr_map(_ses_yaml(win), n=8)
    assert "maps" in res, res
    m = res["maps"]["engine_inr"]
    assert len(m["values"]) == 64 and m["unit"] == "dB"
    v = res["victim"]
    assert math.isfinite(v["inr_db"])
    assert abs(v["inr_map_db"] - v["inr_db"]) < 1e-6         # same engine code, same snapshot
    assert res["model"]["channel"] and res["model"]["victim_antenna"]


def test_map_follows_the_channel_model(win):
    """A change of the victim channel model changes the map (it is not a fixed free-space picture)."""
    from core import engine_maps
    a = engine_maps.victim_inr_map(_ses_yaml(win, **{"single_earth_station.channel_model": "FSPL"}), n=6)
    b = engine_maps.victim_inr_map(_ses_yaml(win, **{"single_earth_station.channel_model": "TerrestrialSimple"}), n=6)
    assert "maps" in a and "maps" in b, (a.get("unavailable"), b.get("unavailable"))
    assert a["model"]["channel"] != b["model"]["channel"]
    assert not np.allclose(a["maps"]["engine_inr"]["values"], b["maps"]["engine_inr"]["values"])


def test_reasons_when_the_map_does_not_apply(win):
    from core import engine_maps
    data = _ses_yaml(win)
    data["imt"]["interfered_with"] = True
    assert "IMT network is the victim" in engine_maps.victim_inr_map(data, n=4)["unavailable"]
    data = _ses_yaml(win)
    data["general"]["system"] = "HAPS"
    assert "only transmits" in engine_maps.victim_inr_map(data, n=4)["unavailable"]
    no_overlap = _ses_yaml(win, **{"single_earth_station.frequency": "3900"})
    no_overlap["general"]["enable_adjacent_channel"] = False
    assert "victim band" in engine_maps.victim_inr_map(no_overlap, n=4)["unavailable"]


def test_satellite_victim_gets_engine_plots_but_no_ground_map(win):
    from core import engine_maps
    from core.yaml_builder import build_yaml_structure
    try:
        win.var_system.set("SINGLE_SPACE_STATION")
        win.param_binding.commit("single_space_station.polarization_loss", "3")
        win.param_binding.sync()
        res = engine_maps.victim_inr_map(build_yaml_structure(win), n=4)
    finally:
        win.var_system.set("SINGLE_EARTH_STATION")
    assert "no ground map" in res["unavailable"] and "maps" not in res
    p = res["plots"]
    assert p["distance"] is None and p["contrib"] and p["spectrum"]["victim"] == "SINGLE_SPACE_STATION"
    assert math.isclose(res["victim"]["inr_db"], p["i_dbm"] - p["noise_dbm"], abs_tol=0.02)


def test_mask_outside_its_band_is_explained(win):
    from core import engine_maps
    data = _ses_yaml(win, **{"single_earth_station.frequency": "3620", "single_earth_station.bandwidth": "20"})
    data["general"].update(enable_adjacent_channel=True, enable_cochannel=False)
    data["imt"].update(adjacent_ch_emissions="SPECTRAL_MASK", spectral_mask="IMT-2020", adjacent_ch_reception="OFF")
    data["single_earth_station"]["adjacent_ch_reception"] = "OFF"
    reason = engine_maps.victim_inr_map(data, n=4)["unavailable"]
    assert "24.25 and 86 GHz" in reason and "3GPP E-UTRA" in reason
