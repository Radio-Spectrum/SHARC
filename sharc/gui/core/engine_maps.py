"""Interference maps computed by the engine itself.

One engine snapshot is run (same parameters, same seed as the first snapshot of a run). The victim station is then
moved over a ground grid and, at every grid point, the engine's own code gives the interference it would receive:

* coupling loss: ``Simulation.calculate_coupling_loss_system_imt`` (the victim's propagation channel model, both
  antenna patterns as configured, polarization and ohmic losses);
* aggregation: ``calculate_external_interference`` of the downlink or uplink simulation (transmit power after power
  control, bandwidth overlap, adjacent-channel emissions and selectivity, I/N against the victim's thermal noise).

So the map follows the channel model, the emitted power and the radiating elements of the scenario, and its value
at the victim's real position is the I/N the engine reports for that snapshot (checked in the tests). It is one
snapshot: UE positions, scheduling and any random part of the channel are those of that draw.

The map is only drawn for a victim on the ground (an earth station, a fixed or radio-astronomy site): moving a
satellite over a ground grid has no meaning. For a satellite victim the same snapshot still gives its I/N, the
spectrum and the contribution of each base station (the Plots panel).
"""
from __future__ import annotations

import contextlib
import copy
import io
import math
import os
import tempfile
import time
from typing import Any, Dict, Optional

import numpy as np
import yaml

GRID_N = 56
M_PER_DEG = 111_320.0
GROUND_SYSTEMS = {"SINGLE_EARTH_STATION"}
RECEIVER_SYSTEMS = GROUND_SYSTEMS | {"SINGLE_SPACE_STATION"}     # system types the engine can make a victim


class _MaskOnly:
    """Stand-in for PropagationPath when only `.mask` is read (the aggregation loop)."""

    def __init__(self, mask):
        self.mask = mask


def _run_snapshot(data: Dict[str, Any]):
    """Engine simulation object after its first snapshot (no files written)."""
    from sharc.parameters.parameters import Parameters
    from sharc.simulation_downlink import SimulationDownlink
    from sharc.simulation_uplink import SimulationUplink

    data = copy.deepcopy(data)
    gen = data.setdefault("general", {})
    if str(gen.get("seed", "")).upper() == "RANDOM":
        gen["seed"] = 42
    folder = tempfile.mkdtemp(prefix="sharc_map_")
    gen["output_dir"] = folder
    gen["overwrite_output"] = True
    path = os.path.join(folder, "map.yaml")
    with open(path, "w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        params = Parameters()
        params.set_file_name(path)
        params.read_params()
        cls = SimulationUplink if str(params.general.imt_link).upper() == "UPLINK" else SimulationDownlink
        sim = cls(params, path)
        sim.initialize()
        import random
        random.seed(params.general.seed)
        sim.snapshot(write_to_file=False, snapshot_number=1, seed=random.randint(1, 2**32 - 1))
    return sim


def _probe_stations(system, xs: np.ndarray, ys: np.ndarray):
    """Copies of the victim station at (xs, ys): same height, antenna, pointing and receiver."""
    from sharc.station_manager import StationManager
    from sharc.support.geometry import SimulatorGeometry

    n = xs.size
    probe = StationManager(n)
    for name, value in vars(system).items():
        if name in ("num_stations", "geom"):
            continue
        if isinstance(value, np.ndarray) and value.ndim >= 1 and value.shape[0] == 1:
            setattr(probe, name, np.repeat(value, n, axis=0))
        else:
            setattr(probe, name, value)
    g = system.geom
    probe.geom = SimulatorGeometry(n)                     # global frame only: pointing kept as the victim's global one
    probe.geom.set_global_coords(
        x=np.asarray(xs, float), y=np.asarray(ys, float),
        z=np.full(n, float(np.asarray(g.z_global)[0])),
        azim=np.full(n, float(np.asarray(g.pointn_azim_global)[0])),
        elev=np.full(n, float(np.asarray(g.pointn_elev_global)[0])))
    return probe


def _contributions(sim, interferers, victim) -> list:
    """Interference [dBm] each base station delivers to the victim: the engine aggregation run with only that
    base station's paths open (uplink: the UEs it serves)."""
    from sharc.propagation.propagation_path import PropagationPath

    co = sim.co_channel or (sim.adjacent_channel and sim.param_system.adjacent_ch_reception != "OFF")
    paths = PropagationPath.create_default(victim, interferers)
    sim.paths_between_imt_and_sys = paths                # read by the engine coupling-loss code
    cl_co = sim.calculate_coupling_loss_system_imt(victim, interferers, is_co_channel=True) if co else None
    cl_adj = (sim.calculate_coupling_loss_system_imt(victim, interferers, is_co_channel=False)
              if sim.adjacent_channel else None)
    mask = np.asarray(paths.mask)
    uplink = interferers is not sim.bs
    owner = (np.asarray([b for b in range(sim.bs.num_stations) for _ in sim.link.get(b, [])])
             if uplink else np.arange(interferers.num_stations))
    order = [u for b in range(sim.bs.num_stations) for u in sim.link.get(b, [])] if uplink else None
    real_cl = sim.calculate_coupling_loss_system_imt
    sim.calculate_coupling_loss_system_imt = (lambda _s, _i, is_co_channel=True: cl_co if is_co_channel else cl_adj)
    out = []
    try:
        bx, by = np.asarray(sim.bs.geom.x_global, float), np.asarray(sim.bs.geom.y_global, float)
        vx, vy = float(np.asarray(victim.geom.x_global)[0]), float(np.asarray(victim.geom.y_global)[0])
        for b in np.where(sim.bs.active)[0]:
            m = np.zeros_like(mask)
            if uplink:
                ues = [order[i] for i in np.where(owner == b)[0]]
                m[:, ues] = mask[:, ues]
            else:
                m[:, b] = mask[:, b]
            if not m.any():
                continue
            sim.paths_between_imt_and_sys = _MaskOnly(m)
            with contextlib.redirect_stderr(io.StringIO()), np.errstate(divide="ignore"):
                sim.calculate_external_interference()
            # engine powers are dBm (conducted power in dBm minus coupling loss)
            i_dbm = float(np.asarray(sim.system.rx_interference).ravel()[0])
            if math.isfinite(i_dbm):
                out.append({"bs": int(b), "i_dbm": round(i_dbm, 2),
                            "dist_km": round(math.hypot(bx[b] - vx, by[b] - vy) / 1000.0, 3)})
    finally:
        sim.calculate_coupling_loss_system_imt = real_cl
        sim.paths_between_imt_and_sys = paths
    return sorted(out, key=lambda r: -r["i_dbm"])


def _spectrum(sim) -> Dict[str, Any]:
    """IMT emission and victim band, from the engine: in-band PSD of the transmitted beams after power control and,
    when the engine has one, the spectral mask out of band."""
    p = sim.parameters.imt
    uplink = str(sim.parameters.general.imt_link).upper() == "UPLINK"
    if uplink:
        tx = np.asarray([v for v in np.asarray(sim.ue.tx_power).ravel() if np.isfinite(v)], float)
        bw = float(np.median(np.asarray(sim.ue.bandwidth, float))) if sim.ue.num_stations else float(p.bandwidth)
        psd = tx - 10.0 * np.log10(bw) if tx.size else np.array([])
    else:                                  # each beam: its power over the bandwidth the scheduler gave its UE
        vals = []
        for bs, ues in sim.link.items():
            pw = np.atleast_1d(sim.bs.tx_power.get(bs, [])) if isinstance(sim.bs.tx_power, dict) else []
            for i, u in enumerate(ues):
                if i < len(pw) and np.isfinite(pw[i]) and sim.ue.bandwidth[u] > 0:
                    vals.append(float(pw[i]) - 10.0 * math.log10(float(sim.ue.bandwidth[u])))
        psd = np.asarray(vals, float)
    out = {"imt_freq_mhz": float(p.frequency), "imt_bw_mhz": float(p.bandwidth),
           "psd_dbm_mhz": {"min": round(float(psd.min()), 2), "median": round(float(np.median(psd)), 2),
                           "max": round(float(psd.max()), 2)} if psd.size else None,
           "victim_freq_mhz": float(sim.param_system.frequency), "victim_bw_mhz": float(sim.param_system.bandwidth),
           "victim": str(sim.parameters.general.system), "link": "uplink" if uplink else "downlink", "mask": None}
    try:
        mask = (sim.ue if uplink else sim.bs).spectral_mask
        if mask is not None and sim.adjacent_channel:
            f0, b0 = float(p.frequency), float(p.bandwidth)
            fs = np.linspace(f0 - 2.5 * b0, f0 + 2.5 * b0, 241)
            vals = [mask.power_calc(float(f), 1.0) for f in fs]          # dBm in 1 MHz around each frequency
            keep = [(round(float(f), 2), round(float(v), 2)) for f, v in zip(fs, vals)
                    if np.isfinite(v) and abs(f - f0) > b0 / 2]
            out["mask"] = {"f_mhz": [k[0] for k in keep], "dbm_mhz": [k[1] for k in keep]}
    except Exception:                                        # noqa: BLE001 - the mask is optional
        out["mask"] = None
    return out


def _distance_curve(sim, interferers, sx, sy, reach_m, n=90) -> Dict[str, Any]:
    """I/N of the victim moved away from the network centre along the line through its position."""
    ang = math.atan2(sy, sx) if math.hypot(sx, sy) > 1.0 else 0.0
    r = np.linspace(0.0, max(reach_m * 3.0, 5000.0), n)
    probe = _probe_stations(sim.system, r * math.cos(ang), r * math.sin(ang))
    inr = _inr_at(sim, interferers, probe)
    return {"r_km": [round(float(v) / 1000.0, 3) for v in r],
            "inr_db": [round(float(v), 2) if math.isfinite(v) else None for v in inr],
            "azimuth_deg": round(math.degrees(ang), 1)}


def _inr_at(sim, interferers, probe) -> np.ndarray:
    """I/N [dB] of the victim if it were at each probe position, from the engine's own aggregation."""
    from sharc.propagation.propagation_path import PropagationPath

    co = sim.co_channel or (sim.adjacent_channel and sim.param_system.adjacent_ch_reception != "OFF")
    paths = PropagationPath.create_default(probe, interferers)
    sim.paths_between_imt_and_sys = paths
    cl_co = sim.calculate_coupling_loss_system_imt(probe, interferers, is_co_channel=True) if co else None
    cl_adj = (sim.calculate_coupling_loss_system_imt(probe, interferers, is_co_channel=False)
              if sim.adjacent_channel else None)
    mask = np.asarray(paths.mask)

    real_system, real_cl = sim.system, sim.calculate_coupling_loss_system_imt
    out = np.full(probe.num_stations, np.nan)
    try:
        for p in range(probe.num_stations):
            col = slice(p, p + 1)
            sim.paths_between_imt_and_sys = _MaskOnly(mask[col])
            sim.calculate_coupling_loss_system_imt = (
                lambda _s, _i, is_co_channel=True, _c=col:
                (cl_co if is_co_channel else cl_adj)[:, _c])
            with contextlib.redirect_stderr(io.StringIO()), np.errstate(divide="ignore"):
                sim.calculate_external_interference()
            out[p] = float(np.asarray(sim.system.inr).ravel()[0])
    finally:
        sim.system = real_system
        sim.calculate_coupling_loss_system_imt = real_cl
        sim.paths_between_imt_and_sys = paths
    return out


def victim_inr_map(data: Dict[str, Any], n: int = GRID_N, reach_m: Optional[float] = None) -> Dict[str, Any]:
    """I/N map of the ground victim in the preview heat-map format, or {"unavailable": reason}."""
    system = str(data.get("general", {}).get("system", "")).upper()
    if system not in RECEIVER_SYSTEMS:
        return {"unavailable": "the victim is not a ground station (this system type only transmits in the engine)"}
    if data.get("imt", {}).get("interfered_with"):
        return {"unavailable": "the IMT network is the victim in this scenario"}
    try:
        if system not in GROUND_SYSTEMS:
            return _space_victim(data)
        return _victim_inr_map(data, n, reach_m)
    except SystemExit as exc:
        return {"unavailable": f"the engine stopped ({exc.code})"}
    except Exception as exc:                                 # noqa: BLE001 - the reason is shown to the user
        return {"unavailable": _reason(exc, data)}


def _reason(exc: Exception, data: Dict[str, Any]) -> str:
    """Engine error in words the user can act on."""
    text = " ".join(str(exc).split()) or type(exc).__name__
    if "mask_dbm" in text:                    # SpectralMaskImt.set_mask found no table for this band
        imt = data.get("imt", {})
        return (f"the {imt.get('spectral_mask', 'IMT-2020')} spectral mask has no limits for this carrier "
                f"({imt.get('frequency', '?')} MHz): in the engine it covers only outdoor base stations between "
                "24.25 and 86 GHz. Choose the 3GPP E-UTRA mask, or ACLR, for adjacent-channel emissions")
    return text


def _totals(sim) -> Dict[str, Any]:
    """I, N and I/N of the victim in the engine snapshot (read before any probe run overwrites them)."""
    def first(v):
        a = np.asarray(v, float).ravel()
        return round(float(a[0]), 2) if a.size and np.isfinite(a[0]) else None
    return {"inr_db": first(sim.system.inr), "i_dbm": first(sim.system.rx_interference),
            "noise_dbm": first(sim.system.thermal_noise)}


def _model(sim, interferers, t0) -> Dict[str, Any]:
    p_sys = sim.param_system
    return {"channel": str(getattr(p_sys, "channel_model", "")), "link": str(sim.parameters.general.imt_link),
            "system": str(sim.parameters.general.system),
            "victim_antenna": str(getattr(getattr(p_sys, "antenna", None), "pattern", "")),
            "imt_antenna": "array" if interferers is sim.bs else "UE array",
            "seed": int(sim.parameters.general.seed) if str(sim.parameters.general.seed).lstrip("-").isdigit()
            else None, "seconds": round(time.perf_counter() - t0, 2)}


def _space_victim(data) -> Dict[str, Any]:
    """A satellite victim: no ground map (moving it over the ground has no meaning), but the engine's I/N, its
    spectrum and the contribution of each base station for the same snapshot."""
    t0 = time.perf_counter()
    sim = _run_snapshot(data)
    interferers = sim.ue if str(sim.parameters.general.imt_link).upper() == "UPLINK" else sim.bs
    totals = _totals(sim)
    plots = {"spectrum": _spectrum(sim), "contrib": _contributions(sim, interferers, sim.system)[:20],
             "distance": None, "noise_dbm": totals["noise_dbm"], "i_dbm": totals["i_dbm"],
             "n_active_bs": int(np.count_nonzero(sim.bs.active))}
    return {"unavailable": "a satellite victim has no ground map: its engine I/N and plots are in the Plots panel",
            "victim": {"inr_db": totals["inr_db"]}, "plots": plots, "model": _model(sim, interferers, t0)}


def _victim_inr_map(data, n, reach_m):
    t0 = time.perf_counter()
    sim = _run_snapshot(data)
    interferers = sim.ue if str(sim.parameters.general.imt_link).upper() == "UPLINK" else sim.bs
    real_inr = float(np.asarray(sim.system.inr).ravel()[0])
    totals = _totals(sim)

    sx = float(np.asarray(sim.system.geom.x_global)[0])
    sy = float(np.asarray(sim.system.geom.y_global)[0])
    bx = np.asarray(sim.bs.geom.x_global, float)
    by = np.asarray(sim.bs.geom.y_global, float)
    if reach_m is None:
        reach_m = float(max(np.abs(np.r_[bx, sx]).max(), np.abs(np.r_[by, sy]).max())) * 1.15 + 500.0
    xs = np.linspace(-reach_m, reach_m, n)
    X, Y = np.meshgrid(xs, xs)                                       # row 0 = south
    probe = _probe_stations(sim.system, X.ravel(), Y.ravel())
    grid = _inr_at(sim, interferers, probe).reshape(X.shape)
    victim_probe = _probe_stations(sim.system, np.array([sx]), np.array([sy]))
    at_victim = float(_inr_at(sim, interferers, victim_probe)[0])
    plots = {"spectrum": _spectrum(sim), "contrib": _contributions(sim, interferers, victim_probe)[:20],
             "distance": _distance_curve(sim, interferers, sx, sy, reach_m),
             "noise_dbm": totals["noise_dbm"], "i_dbm": totals["i_dbm"],
             "n_active_bs": int(np.count_nonzero(sim.bs.active))}

    finite = grid[np.isfinite(grid)]
    if not finite.size:
        return {"unavailable": "no IMT power falls in the victim band (no overlap and no adjacent-channel model)"}
    lo, hi = np.percentile(finite, [2, 99.5])
    ref = sim.parameters.imt.topology
    lat0 = float(ref.central_latitude or 0.0)
    lon0 = float(ref.central_longitude or 0.0)
    dlat = reach_m / M_PER_DEG
    dlon = reach_m / (M_PER_DEG * max(math.cos(math.radians(lat0)), 0.05))
    p_sys = sim.param_system
    return {
        "n": n, "west": lon0 - dlon, "east": lon0 + dlon, "south": lat0 - dlat, "north": lat0 + dlat,
        "freq_mhz": float(p_sys.frequency), "bandwidth_mhz": float(p_sys.bandwidth),
        "maps": {"engine_inr": {
            "values": np.where(np.isfinite(grid), np.round(grid, 2), lo - 20.0).ravel().tolist(),
            "vmin": round(float(lo), 1), "vmax": round(float(max(hi, lo + 1.0)), 1), "unit": "dB",
            "title": "Victim I/N (engine, one snapshot)"}},
        "victim": {"x_m": sx, "y_m": sy, "inr_db": real_inr, "inr_map_db": at_victim},
        "plots": plots,
        "model": _model(sim, interferers, t0),
    }
