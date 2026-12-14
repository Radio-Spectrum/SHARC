"""Snapshot beams (core/beam_lobes.py): one beam per scheduled UE, checked against a real engine snapshot."""
import json
import struct

import numpy as np
import pytest


def _ses_yaml(win, **overrides):
    from core.yaml_builder import build_yaml_structure
    win.var_system.set("SINGLE_EARTH_STATION")
    for key, raw in {"single_earth_station.frequency": "3500",
                     "single_earth_station.polarization_loss": "3", **overrides}.items():
        win.param_binding.commit(key, raw)
    win.param_binding.sync()
    return build_yaml_structure(win)


def _adjacent_yaml(win):
    """Earth station next to the IMT carrier (no overlap): only the adjacent-channel part interferes."""
    data = _ses_yaml(win, **{"single_earth_station.frequency": "3620", "single_earth_station.bandwidth": "20"})
    data["general"].update(enable_adjacent_channel=True, enable_cochannel=False)
    data["imt"].update(adjacent_ch_emissions="SPECTRAL_MASK", spectral_mask="3GPP E-UTRA", adjacent_ch_reception="OFF")
    data["single_earth_station"]["adjacent_ch_reception"] = "OFF"
    return data


def _pos(geom):
    return np.stack([np.asarray(geom.x_global, float), np.asarray(geom.y_global, float),
                     np.asarray(geom.z_global, float)], axis=1)


def _glb_radius(uri):
    """Largest vertex distance from the origin in a GLB served by core/model_factory."""
    from core import model_factory
    data = model_factory.glb(uri.rsplit("/", 1)[-1][:-4])
    jlen = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:20 + jlen])
    acc = doc["accessors"][doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    view = doc["bufferViews"][acc["bufferView"]]
    pts = np.frombuffer(data, "<f4", acc["count"] * 3, 20 + jlen + 8 + view["byteOffset"]).reshape(-1, 3)
    return float(np.linalg.norm(pts, axis=1).max())


@pytest.mark.parametrize("topology", ["MACROCELL", "HOTSPOT"])
def test_preview_scene_is_the_first_snapshot_of_a_run(win, topology):
    """Base stations, victim and UEs of the preview are those of snapshot 1 of a run (same seed, same draw order)."""
    from core import engine_maps
    from core.engine_scene import build_engine_scene
    data = _ses_yaml(win)
    data["imt"]["topology"]["type"] = topology
    if topology == "HOTSPOT":                  # the GUI leaves the block of an unselected topology empty
        data["imt"]["topology"]["hotspot"] = {**(data["imt"]["topology"].get("hotspot") or {}),
                                              "intersite_distance": 1740, "num_clusters": 1, "num_hotspots_per_cell": 1,
                                              "max_dist_hotspot_ue": 100, "min_dist_bs_hotspot": 0, "wrap_around": False}
        data["imt"]["ue"]["distribution_type"] = "ANGLE_AND_DISTANCE"   # UNIFORM is MACROCELL-only in the engine
    es = build_engine_scene(data)
    sim = engine_maps._run_snapshot(data)
    assert np.allclose(_pos(es.bs.geom), _pos(sim.bs.geom))
    assert np.array_equal(np.asarray(es.bs.active), np.asarray(sim.bs.active))
    assert np.allclose(_pos(es.ue.geom), _pos(sim.ue.geom))
    assert np.allclose(_pos(es.system.geom), _pos(sim.system.geom))


def test_beams_are_the_engine_beams(win):
    """Same scheduled UEs, same beam index per UE, and per-beam gains equal to what the engine computes."""
    from core import beam_lobes, engine_maps
    from core.engine_scene import build_engine_scene
    data = _ses_yaml(win)
    es = build_engine_scene(data)
    sim = engine_maps._run_snapshot(data)
    res = beam_lobes.snapshot_beams(es, max_lobes=0)
    K = int(sim.parameters.imt.ue.k)
    active = np.where(sim.bs.active)[0]
    assert res["n_beams"] == K * len(active) and res["k"] == K
    assert res["victim_channel"] == "co-channel"
    for b in active:
        mine = sorted((it["ue"], it["beam"]) for it in res["beams"] if it["bs"] == b)
        engine = sorted((int(u), int(sim.bs_to_ue_beam_rbs[u])) for u in sim.link[b])
        assert mine == engine
    victim_gain = np.asarray(sim.imt_system_antenna_gain, float)            # (n_sys, num_bs * K), co-channel
    assert victim_gain.shape == (1, sim.bs.num_stations * K)
    for it in res["beams"]:
        b, u, j = it["bs"], it["ue"], it["beam"]
        assert it["g_victim_dbi"] == it["g_victim_co_dbi"]
        assert abs(it["g_victim_dbi"] - victim_gain[0, b * K + j]) < 0.006   # rounded to 0.01 dB
        g = sim.bs.antenna[b].calculate_gain(phi_vec=np.array([sim.bs_to_ue_phi[b, u]]),
                                             theta_vec=np.array([sim.bs_to_ue_theta[b, u]]),
                                             beams_l=np.array([j]))
        assert abs(it["g_ue_dbi"] - float(np.ravel(g)[0])) < 0.006


def test_adjacent_channel_beams_use_the_engine_adjacent_gain(win):
    from core import beam_lobes, engine_maps
    from core.engine_scene import build_engine_scene
    data = _adjacent_yaml(win)
    es = build_engine_scene(data)
    sim = engine_maps._run_snapshot(data)
    res = beam_lobes.snapshot_beams(es, max_lobes=0)
    assert res["victim_channel"] == "adjacent channel"
    K = int(sim.parameters.imt.ue.k)
    adj = np.asarray(sim.imt_system_antenna_gain_adjacent, float)
    assert adj.shape == (1, sim.bs.num_stations * K)
    for it in res["beams"]:
        assert it["g_victim_dbi"] == it["g_victim_adj_dbi"]
        assert abs(it["g_victim_dbi"] - adj[0, it["bs"] * K + it["beam"]]) < 0.006


def test_beam_lobe_peaks_toward_its_ue(win):
    """The lobe drawn for a beam has its maximum where the engine pattern has it (within one grid cell), and an
    unclipped beam serves its UE within 1.5 dB of that maximum. The maximum is not exactly on the steering direction:
    the element pattern pulls it toward the sector axis (up to about 6 degrees for a beam steered near 60 degrees)."""
    from core import beam_lobes
    from core.engine_scene import build_engine_scene
    es = build_engine_scene(_ses_yaml(win))
    sim = beam_lobes.select(es)
    res = beam_lobes.snapshot_beams(es, max_lobes=0)
    for it in res["beams"][:20]:
        ant = sim.bs.antenna[it["bs"]]
        d = beam_lobes.sample_beam(ant, it["sector_az_deg"], it["beam"])
        i, k = np.unravel_index(np.argmax(d["gain"]), d["gain"].shape)
        coarse_az, coarse_el = it["sector_az_deg"] + d["dphi"][k], d["elev"][i]
        A, E = np.meshgrid(np.arange(-20, 20.01, 0.25) + it["beam_az_deg"],
                           np.clip(np.arange(-20, 20.01, 0.25) + it["beam_el_deg"], -90, 90))
        g = beam_lobes._gain(ant, A.ravel(), 90 - E.ravel(), it["beam"]).reshape(A.shape)
        fi, fk = np.unravel_index(np.argmax(g), g.shape)
        assert abs((coarse_az - A[fi, fk] + 180.0) % 360.0 - 180.0) <= beam_lobes.D_PHI
        assert abs(coarse_el - E[fi, fk]) <= beam_lobes.D_ELEV
        assert d["peak"] <= g.max() + 1e-9                     # the coarse grid never overshoots the true maximum
        if not it["clipped"]:
            assert abs(it["beam_az_deg"] - it["ue_az_deg"]) < 1e-6 and abs(it["beam_el_deg"] - it["ue_el_deg"]) < 1e-6
            assert g.max() - it["g_ue_dbi"] < 1.5


def test_lobes_go_to_the_beams_that_hit_the_victim_hardest_on_one_scale(win):
    from core import beam_lobes
    from core.engine_scene import build_engine_scene
    es = build_engine_scene(_ses_yaml(win))
    res = beam_lobes.snapshot_beams(es, max_lobes=5)
    with_lobe = [it for it in res["beams"] if it["lobe"]]
    without = [it["g_victim_dbi"] for it in res["beams"] if not it["lobe"]]
    assert res["n_lobes"] == len(with_lobe) == 5
    assert min(it["g_victim_dbi"] for it in with_lobe) >= max(without)
    lo, hi = res["lobe_floor_dbi"], res["lobe_peak_dbi"]
    for it in with_lobe:
        lobe = it["lobe"]
        assert lobe["uri"].startswith("/models/beam_")
        assert (lobe["floor_dbi"], lobe["peak_dbi"]) == (lo, hi)                    # one scale for every lobe
        # radius 1 = the strongest beam's peak; a weaker beam is drawn smaller, in proportion to its peak in dB
        expected = (lobe["beam_peak_dbi"] - lo) / (hi - lo)
        assert abs(_glb_radius(lobe["uri"]) - expected) < 0.01
    assert max(_glb_radius(it["lobe"]["uri"]) for it in with_lobe) == pytest.approx(1.0, abs=0.01)
