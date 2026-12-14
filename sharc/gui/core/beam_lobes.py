"""Beams of one engine snapshot: one beam per scheduled UE, created by the engine's own code.

The preview scene is the first snapshot of a run (core/engine_scene.build_engine_scene draws the base stations, the
victim and the UEs in the same order and from the same seed). This module continues that snapshot exactly as
`Simulation*.snapshot` does: `Simulation.connect_ue_to_bs` and `Simulation.select_ue` run on copies of the preview's
stations, so every active base station gets one beam per scheduled UE, steered toward it and clipped to the array's
beam-steering range, with the engine's random choice of the K scheduled UEs.

Every gain comes from the engine antenna of that base station (`calculate_gain` with the beam's index):

* `g_ue_dbi`: toward its own UE (the serving link);
* `g_victim_co_dbi` / `g_victim_adj_dbi`: toward the victim station, co-channel and adjacent-channel (the adjacent
  gain follows the array's `adjacent_antenna_model`: a single element has no beamforming gain);
* `g_victim_dbi`: the one of the two the engine aggregates for this scenario (`victim_channel`).

A 3D lobe (same grid convention and colours as core/gain_lobe) is built for up to MAX_LOBES beams, those that put
the most gain toward the victim first, all on one colour and radius scale so that lobes compare; every beam is also
described by its axis, so none is left out.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import numpy as np

MAX_LOBES = 24                       # the engine array evaluation dominates: about 20 ms per lobe
D_PHI = 5.0                          # lobe grid steps [deg]; coarser than the sector lobe, there are many beams
D_ELEV = 4.0


def _wrap_around(params) -> bool:
    """Same rule as Simulation.__init__."""
    topo = params.imt.topology
    kind = str(topo.type).upper()
    if kind == "MACROCELL":
        return bool(topo.macrocell.wrap_around and topo.macrocell.num_clusters == 1)
    if kind == "HOTSPOT":
        return bool(topo.hotspot.wrap_around and topo.hotspot.num_clusters == 1)
    return False


def victim_channel(params) -> Optional[str]:
    """"co-channel" or "adjacent channel": the victim gain the engine aggregates (rules of Simulation.__init__);
    co-channel wins when both apply (partial overlap), None when neither does."""
    system = getattr(params, str(params.general.system).lower(), None)
    if system is None:
        return None
    imt = params.imt
    lo = max(imt.frequency - imt.bandwidth / 2, system.frequency - system.bandwidth / 2)
    hi = min(imt.frequency + imt.bandwidth / 2, system.frequency + system.bandwidth / 2)
    overlap = max(hi - lo, 0.0)
    full = overlap == (imt.bandwidth if imt.interfered_with else system.bandwidth)
    if params.general.enable_cochannel and overlap > 0:
        return "co-channel"
    if params.general.enable_adjacent_channel and not full:
        return "adjacent channel"
    return None


def select(es):
    """Run the engine's UE association and scheduling on copies of the scene stations.

    Returns a namespace with the attributes `Simulation.select_ue` sets (`bs`, `ue`, `link`, `bs_to_ue_phi`,
    `bs_to_ue_theta`, `bs_to_ue_beam_rbs`, ...), or None when the scene has no RNG state to continue from."""
    from sharc.simulation import Simulation

    if es.rng_state is None:
        return None
    p = es.params
    num_bs = int(es.topology.num_base_stations)
    num_ue = num_bs * int(p.imt.ue.k) * int(p.imt.ue.k_m)
    sim = SimpleNamespace(
        parameters=p, bs=copy.deepcopy(es.bs), ue=copy.deepcopy(es.ue), wrap_around_enabled=_wrap_around(p),
        link={b: [] for b in range(num_bs)}, bs_to_ue_beam_rbs=-1.0 * np.ones(num_ue, dtype=int))
    rng = np.random.RandomState()
    rng.set_state(es.rng_state)
    Simulation.connect_ue_to_bs(sim)
    Simulation.select_ue(sim, rng)
    return sim


def _gain(ant, phi, theta, beam: int, co_channel: bool = True) -> np.ndarray:
    phi = np.atleast_1d(np.asarray(phi, dtype=float))
    theta = np.atleast_1d(np.asarray(theta, dtype=float))
    try:
        g = ant.calculate_gain(phi_vec=phi, theta_vec=theta, beams_l=np.full(phi.size, beam, dtype=int),
                               co_channel=co_channel)
    except TypeError:                                         # antennas without beams (constant pattern)
        g = ant.calculate_gain(phi_vec=phi, theta_vec=theta)
    return np.asarray(g, dtype=float).ravel()


def sample_beam(ant, az_deg: float, beam: int) -> Dict[str, Any]:
    """Gain [dBi] of beam `beam` of the engine antenna `ant` on the core/gain_lobe grid: azimuth offset from the
    sector azimuth `az_deg`, absolute elevation (so the GLB is placed with heading = -azimuth and no pitch)."""
    dphi = np.arange(-180.0, 180.0 + 1e-6, D_PHI)
    elev = np.arange(-90.0, 90.0 + 1e-6, D_ELEV)
    PH, EL = np.meshgrid(dphi, elev)
    gain = _gain(ant, (az_deg + PH).ravel(), (90.0 - EL).ravel(), beam).reshape(PH.shape)
    gain = np.where(np.isfinite(gain), gain, np.nanmin(gain))
    return {"dphi": dphi, "elev": elev, "gain": gain, "peak": float(gain.max()), "az": az_deg, "el": 0.0}


def _beam_direction(sim, b: int, u: int):
    """Steering direction (azimuth, elevation) [deg] of the beam of BS `b` toward UE `u`, clipped as in select_ue."""
    from sharc.support.sharc_utils import clip_angle, wrap2_180

    arr = sim.parameters.imt.bs.antenna.array
    lo, hi = wrap2_180(np.asarray(arr.horizontal_beamsteering_range, dtype=float) + sim.bs.geom.pointn_azim_local[b])
    phi = float(clip_angle(sim.bs_to_ue_phi[b, u], lo, hi))
    theta = float(np.clip(sim.bs_to_ue_theta[b, u], *arr.vertical_beamsteering_range))
    return phi, 90.0 - theta


def snapshot_beams(es, max_lobes: int = MAX_LOBES) -> Optional[Dict[str, Any]]:
    """Every beam of the snapshot with its engine gains, and lobe GLBs for the most relevant ones (see module doc)."""
    from core import gain_lobe

    sim = select(es)
    if sim is None:
        return None
    g_bs, g_ue = sim.bs.geom, sim.ue.geom
    system = getattr(es, "system", None)
    victim = system is not None and int(getattr(getattr(system, "geom", None), "num_geometries", 0) or 0) > 0
    channel = victim_channel(es.params) if victim else None
    if victim:
        v_phi, v_theta = g_bs.get_local_pointing_vector_to(system.geom)
    beams: List[Dict[str, Any]] = []
    for b in np.where(sim.bs.active)[0]:
        ant = sim.bs.antenna[b]
        for u in sim.link[b]:
            beam = int(sim.bs_to_ue_beam_rbs[u])
            d_az, d_el = _beam_direction(sim, b, u)
            to_az, to_el = float(sim.bs_to_ue_phi[b, u]), 90.0 - float(sim.bs_to_ue_theta[b, u])
            co = adj = None
            if victim:
                co = round(float(_gain(ant, v_phi[b, 0], v_theta[b, 0], beam, True)[0]), 2)
                adj = round(float(_gain(ant, v_phi[b, 0], v_theta[b, 0], beam, False)[0]), 2)
            beams.append({
                "bs": int(b), "ue": int(u), "beam": beam,
                "bs_xyz": [float(g_bs.x_global[b]), float(g_bs.y_global[b]), float(g_bs.z_global[b])],
                "ue_xyz": [float(g_ue.x_global[u]), float(g_ue.y_global[u]), float(g_ue.z_global[u])],
                "sector_az_deg": round(float(g_bs.pointn_azim_global[b]), 3),
                "beam_az_deg": round(d_az, 3), "beam_el_deg": round(d_el, 3),
                "ue_az_deg": round(to_az, 3), "ue_el_deg": round(to_el, 3),
                "clipped": bool(abs(((d_az - to_az + 180.0) % 360.0) - 180.0) > 1e-6 or abs(d_el - to_el) > 1e-6),
                "dist_m": round(float(sim.bs_to_ue_d_3D[b, u]), 1),
                "g_ue_dbi": round(float(_gain(ant, sim.bs_to_ue_phi[b, u], sim.bs_to_ue_theta[b, u], beam)[0]), 2),
                "g_victim_co_dbi": co, "g_victim_adj_dbi": adj,
                "g_victim_dbi": adj if channel == "adjacent channel" else co,
                "lobe": None,
            })
    if not beams:
        return None
    order = sorted(range(len(beams)), key=lambda i: -(beams[i]["g_victim_dbi"] if victim else -beams[i]["bs"]))
    picked = order[:max(0, int(max_lobes))]
    sampled = {i: sample_beam(sim.bs.antenna[beams[i]["bs"]], float(g_bs.pointn_azim_global[beams[i]["bs"]]),
                              beams[i]["beam"]) for i in picked}
    scale = None
    if sampled:                                               # one scale for all lobes, so their sizes compare
        peak = max(d["peak"] for d in sampled.values())
        lo = max(peak - gain_lobe.RANGE_DB, min(float(np.nanmin(d["gain"])) for d in sampled.values()))
        scale = (lo, max(peak - lo, 6.0))
        for i, data in sampled.items():
            data["range"] = scale
            beams[i]["lobe"] = gain_lobe._register(data, "beam")
            beams[i]["lobe"]["beam_peak_dbi"] = round(data["peak"], 1)          # this beam's own maximum
            beams[i]["lobe"]["peak_dbi"] = round(scale[0] + scale[1], 1)        # top of the shared scale
    return {
        "source": "engine snapshot 1 (Simulation.connect_ue_to_bs + select_ue)",
        "k": int(es.params.imt.ue.k), "n_beams": len(beams), "n_lobes": len(sampled),
        "n_active_bs": int(np.count_nonzero(sim.bs.active)),
        "lobes_by": "gain toward the victim" if victim else "base station",
        "victim_channel": channel,
        "lobe_floor_dbi": round(scale[0], 1) if scale else None,
        "lobe_peak_dbi": round(scale[0] + scale[1], 1) if scale else None,
        "beams": beams,
    }
