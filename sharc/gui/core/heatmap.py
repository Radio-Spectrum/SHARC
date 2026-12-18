"""Ground heat maps for the preview: IMT downlink PSD, strongest-BS power and I/N, computed from the engine scene.

Each cell of an ENU grid around the network is a receiver at UE height. For every base station the nominal
full-power downlink level is

    PSD  = conducted_power - ohmic_loss - 10 log10(bandwidth) + G_sector(azimuth offset, elevation) - FSPL(d, f)

with G_sector the engine's own array gain toward that direction (`core.gain_lobe`) and free-space loss at the IMT
frequency. Aggregating all base stations in linear power gives the PSD map; the strongest one gives the received
power map; subtracting the victim's noise PSD (kT at its noise temperature) gives I/N. These are coverage /
interference *footprints* for planning, not a Monte Carlo result (no power control, no clutter).
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

import numpy as np

QUANTITIES = {
    "psd": ("Aggregate IMT PSD", "dBm/MHz"),
    "power": ("Strongest BS received power", "dBm"),
    "inr": ("Aggregate I/N", "dB"),
}
GRID_N = 120
M_PER_DEG = 111_320.0


def _noise_temperature_k(es) -> float:
    try:
        system = str(es.params.general.system).lower()
        t = getattr(getattr(es.params, system), "noise_temperature", None)
        return float(t) if t else 290.0
    except Exception:                                        # noqa: BLE001
        return 290.0


def _interp(data: Dict[str, Any]):
    from scipy.interpolate import RegularGridInterpolator
    return RegularGridInterpolator((data["elev"], data["dphi"]), data["gain"], bounds_error=False,
                                   fill_value=float(np.nanmin(data["gain"])))


MAP_CHANNEL_DRAWS = 16


class _StratifiedRNG(np.random.RandomState):
    """RandomState whose uniform draws are one fixed quantile u for every point.

    Channel models decide LoS as `random_sample() < p_los`. Running K maps with u = (k + 1/2) / K and averaging
    gives every pixel a LoS fraction within 1/K of its p_los, with no spatial speckle (a random draw per pixel
    would leave several dB of noise that the iso-lines then trace)."""

    def __init__(self, u: float, seed: int):
        super().__init__(seed)
        self._u = float(u)

    def random_sample(self, size=None):  # noqa: D102 - same contract as RandomState.random_sample
        return np.full(size, self._u) if size is not None else self._u


def _channel_loss(es, px: np.ndarray, py: np.ndarray, rx_z: float, gain: np.ndarray,
                  fspl: np.ndarray) -> tuple[np.ndarray, str]:
    """Path loss [dB] from the engine's configured IMT propagation model (`params.imt.channel_model`),
    falling back to free-space loss only when the chosen channel cannot evaluate a ground probe grid."""
    p = es.params.imt
    cm = str(getattr(p, "channel_model", "FSPL") or "FSPL").strip()
    if cm.upper() == "FSPL":
        return fspl, "FSPL"
    try:
        from sharc.propagation.propagation_factory import PropagationFactory
        from sharc.propagation.propagation_path import PropagationPath
        from sharc.station_manager import StationManager
        from sharc.support.enumerations import StationType

        n_pts = int(len(px))
        probe = StationManager(n_pts)
        probe.station_type = StationType.IMT_UE
        probe.active = np.ones(n_pts, dtype=bool)
        probe.is_space_station = False
        is_ind = cm.upper() == "INDOOR" or str(getattr(p.topology, "type", "")).upper() == "INDOOR"
        probe.indoor = np.full(n_pts, is_ind, dtype=bool)
        probe.height = np.full(n_pts, float(rx_z), dtype=float)
        probe.geom.set_global_coords(
            x=np.asarray(px, float), y=np.asarray(py, float),
            z=np.full(n_pts, float(rx_z), dtype=float),
            azim=np.zeros(n_pts, dtype=float), elev=np.zeros(n_pts, dtype=float),
        )
        raw_seed = getattr(es.params.general, "seed", 42)
        seed = int(raw_seed) if str(raw_seed).lstrip("-").isdigit() else 42
        paths = PropagationPath.create_default(probe, es.bs)
        g_ue = np.zeros((n_pts, es.bs.num_stations), dtype=float)
        mc_w = getattr(getattr(p.topology, "macrocell", None), "wrap_around", False)
        hs_w = getattr(getattr(p.topology, "hotspot", None), "wrap_around", False)
        shadow = getattr(p, "shadowing", None)
        draws = []
        try:
            if getattr(p.topology, "macrocell", None) is not None:
                p.topology.macrocell.wrap_around = False
            if getattr(p.topology, "hotspot", None) is not None:
                p.topology.hotspot.wrap_around = False
            if shadow is not None:
                p.shadowing = False      # a map shows the median: no log-normal shadowing draw per pixel
            # The channel draws LoS/NLoS per point; average stratified draws (in dB) so the map shows the
            # LoS-probability-weighted mean instead of a speckled single realisation.
            for k in range(MAP_CHANNEL_DRAWS):
                rng = _StratifiedRNG((k + 0.5) / MAP_CHANNEL_DRAWS, seed + k)
                prop = PropagationFactory.create_propagation(cm, es.params, p, rng)
                raw = paths.get_path_loss(prop, es.params, float(p.frequency), sta_a_gains=g_ue, sta_b_gains=gain.T)
                if isinstance(raw, tuple):
                    raw = raw[0]
                draws.append(np.asarray(raw, dtype=float))
        finally:
            if getattr(p.topology, "macrocell", None) is not None:
                p.topology.macrocell.wrap_around = mc_w
            if getattr(p.topology, "hotspot", None) is not None:
                p.topology.hotspot.wrap_around = hs_w
            if shadow is not None:
                p.shadowing = shadow
        loss = np.mean(np.stack(draws), axis=0)
        if loss.shape == (es.bs.num_stations, n_pts) and loss.shape != fspl.shape:
            loss = loss.T
        if loss.shape == fspl.shape and np.isfinite(loss).any():
            return np.where(np.isfinite(loss), loss, fspl), cm
    except Exception:                                        # noqa: BLE001 - space-only channel on ground grid -> FSPL
        pass
    return fspl, "FSPL"


def levels(es, data: Dict[str, Any], px: np.ndarray, py: np.ndarray, rx_z: float,
           use_channel: bool = False):
    """Nominal downlink at receivers (px, py, rx_z): per-base-station arrays of shape (n_points, n_bs).

    When `use_channel=True`, path loss comes from the engine's configured IMT propagation model
    (`params.imt.channel_model`); otherwise free-space path loss is returned for link-budget reference.
    Returns (psd_dbm_mhz, power_dbm, gain_dbi, loss_db, dist_m)."""
    geom = es.bs.geom
    bx, by, bz = np.asarray(geom.x_global, float), np.asarray(geom.y_global, float), np.asarray(geom.z_global, float)
    az = np.asarray(geom.pointn_azim_global, float)
    p = es.params.imt
    f_mhz, bw_mhz = float(p.frequency), float(p.bandwidth)
    eirp_total = float(p.bs.conducted_power) - float(p.bs.ohmic_loss)
    eirp_psd = eirp_total - 10.0 * math.log10(bw_mhz)
    interp = _interp(data)
    dx, dy = px[:, None] - bx[None, :], py[:, None] - by[None, :]
    hd = np.hypot(dx, dy)
    dz = rx_z - bz[None, :]
    dist = np.maximum(np.hypot(hd, dz), 1.0)
    dphi = (np.degrees(np.arctan2(dy, dx)) - az[None, :] + 180.0) % 360.0 - 180.0
    elev = np.degrees(np.arctan2(dz, np.maximum(hd, 1e-3)))
    gain = interp(np.stack([elev.ravel(), dphi.ravel()], axis=-1)).reshape(dist.shape)
    fspl = 32.44 + 20.0 * np.log10(dist / 1000.0) + 20.0 * math.log10(f_mhz)
    loss, _ = _channel_loss(es, np.asarray(px, float), np.asarray(py, float), rx_z, gain, fspl) if use_channel else (fspl, "FSPL")
    return eirp_psd + gain - loss, eirp_total + gain - loss, gain, loss, dist


def compute(es, n: int = GRID_N) -> Optional[Dict[str, Any]]:
    """Grids for every quantity: {"bounds", "n", "maps": {name: {"values", "vmin", "vmax", "unit", "title"}}}."""
    from core import gain_lobe

    cached = getattr(es, "_heatmaps", "unset")
    if cached != "unset":
        return cached
    result = None
    try:
        data = gain_lobe.sample_bs_gain(es)
        p = es.params.imt
        f_mhz, bw_mhz = float(p.frequency), float(p.bandwidth)
        rx_z = float(np.mean(es.ue.geom.z_global)) if es.ue.geom.num_geometries else 1.5

        gx, gy = np.asarray(es.bs.geom.x_global, float), np.asarray(es.bs.geom.y_global, float)
        reach = float(max(np.abs(gx).max(), np.abs(gy).max())) + 600.0
        xs = np.linspace(-reach, reach, n)
        ys = np.linspace(-reach, reach, n)
        X, Y = np.meshgrid(xs, ys)                                          # row 0 = south
        px_f, py_f = X.ravel(), Y.ravel()
        _, _, gain_m, fspl_m, _ = levels(es, data, px_f, py_f, rx_z, use_channel=False)
        loss_m, used_cm = _channel_loss(es, px_f, py_f, rx_z, gain_m, fspl_m)
        eirp_total = float(p.bs.conducted_power) - float(p.bs.ohmic_loss)
        eirp_psd = eirp_total - 10.0 * math.log10(bw_mhz)
        psd_m = eirp_psd + gain_m - loss_m
        power_m = eirp_total + gain_m - loss_m
        agg_lin = (10.0 ** (psd_m / 10.0)).sum(axis=1).reshape(X.shape)
        best = power_m.max(axis=1).reshape(X.shape)
        agg_psd = 10.0 * np.log10(np.maximum(agg_lin, 1e-30))
        noise_psd = -114.0 + 10.0 * math.log10(_noise_temperature_k(es) / 290.0)
        grids = {"psd": agg_psd, "power": best, "inr": agg_psd - noise_psd}

        ref = es.reference
        lat0, lon0 = float(ref["lat_deg"]), float(ref["lon_deg"])
        dlat = reach / M_PER_DEG
        dlon = reach / (M_PER_DEG * max(math.cos(math.radians(lat0)), 0.05))
        maps = {}
        for name, g in grids.items():
            lo, hi = np.percentile(g, [2, 99.5])
            title, unit = QUANTITIES[name]
            maps[name] = {"values": np.round(g, 1).ravel().tolist(), "vmin": round(float(lo), 1),
                          "vmax": round(float(max(hi, lo + 1.0)), 1), "unit": unit, "title": title}
        result = {"n": n, "west": lon0 - dlon, "east": lon0 + dlon, "south": lat0 - dlat, "north": lat0 + dlat,
                  "freq_mhz": f_mhz, "bandwidth_mhz": bw_mhz, "channel_model": used_cm,
                  "model": {"channel": used_cm, "link": str(getattr(es.params.general, "imt_link", "DOWNLINK")),
                            "victim_antenna": "isotropic UE probe"},
                  "maps": maps,
                  "bs_km": [[round(float(x) / 1000.0, 3), round(float(y) / 1000.0, 3)] for x, y in zip(gx, gy)]}
    except Exception:                                        # noqa: BLE001 - a map must never break the preview
        result = None
    try:
        es._heatmaps = result
    except Exception:                                        # noqa: BLE001
        pass
    return result
