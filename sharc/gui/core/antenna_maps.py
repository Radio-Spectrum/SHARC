"""Gain and directivity maps of an antenna, from the engine's own antenna objects.

Gain G(az, el) comes from `calculate_gain` (see `core/gain_lobe.py` samplers). Directivity is the
pattern normalised by its radiated power:

    D(az, el) = 4*pi * G_lin(az, el) / integral(G_lin dOmega)         [dBi = 10*log10(D)]

which assumes G and D share the same shape (G = eta * D, eta = radiation efficiency). The
"efficiency" reported is therefore peak gain minus peak directivity, in dB: 0 dB for a lossless
pattern, negative when the model's peak gain is below what its shape could give.

Rotationally symmetric antennas (dishes, satellite beams) are integrated exactly over the off-axis
angle, I = 2*pi * integral(G_lin(psi) sin(psi) dpsi), on a 0.01 deg grid, because a 3 deg map grid
would badly undersample a 0.5 deg beam. Non-symmetric antennas (IMT arrays) are integrated on the
map grid with a cos(el) area weight, so very narrow array beams are only approximate.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from core import antenna_service


def _lin(db: np.ndarray) -> np.ndarray:
    return 10.0 ** (np.asarray(db, dtype=float) / 10.0)


def _symmetric_integral(antenna, psi_max: float = 180.0, step: float = 0.01) -> float:
    """integral(G_lin dOmega) for a rotationally symmetric antenna [sr * linear gain]."""
    psi = np.arange(0.0, psi_max + step, step)
    g = _lin(antenna_service.gain_at(antenna, psi, np.zeros_like(psi)))
    return float(2.0 * np.pi * np.trapezoid(g * np.sin(np.radians(psi)), np.radians(psi)))


def _grid_integral(data: Dict[str, Any]) -> float:
    dphi = np.radians(np.asarray(data["dphi"], dtype=float))
    elev = np.radians(np.asarray(data["elev"], dtype=float))
    g = _lin(data["gain"])                                       # (E, P)
    inner = np.trapezoid(g, dphi, axis=1)                        # integrate azimuth
    return float(np.trapezoid(inner * np.cos(elev), elev))       # then elevation, weight cos(el)


def _half_power_width(axis_deg: np.ndarray, cut_db: np.ndarray, i_peak: int) -> Optional[float]:
    """Full width [deg] where the cut is within 3 dB of its peak, around index `i_peak`."""
    peak = cut_db[i_peak]
    lo = hi = i_peak
    while lo > 0 and cut_db[lo - 1] >= peak - 3.0:
        lo -= 1
    while hi < len(cut_db) - 1 and cut_db[hi + 1] >= peak - 3.0:
        hi += 1
    if lo == 0 or hi == len(cut_db) - 1:
        return None                                             # the beam does not close inside the grid
    # linear interpolation of the -3 dB crossings

    def cross(i0, i1):
        y0, y1 = cut_db[i0], cut_db[i1]
        return axis_deg[i0] + (peak - 3.0 - y0) * (axis_deg[i1] - axis_deg[i0]) / (y1 - y0)
    return float(cross(hi, hi + 1) - cross(lo, lo - 1))


def analyse(data: Dict[str, Any], antenna=None, symmetric: bool = False) -> Dict[str, Any]:
    """Add directivity map and summary numbers to a gain sample (`sample_*_gain` result).

    Returns the same dict extended with: `directivity` (E, P), `peak_directivity`, `efficiency_db`,
    `hpbw_az`, `hpbw_el` [deg or None], `peak_az`, `peak_el`, `integral_method`.
    """
    gain = np.asarray(data["gain"], dtype=float)
    if symmetric and antenna is not None:
        integral, method = _symmetric_integral(antenna), "exact, over off-axis angle"
    else:
        integral, method = _grid_integral({**data, "gain": gain}), "numerical, on the map grid"
    k = 10.0 * np.log10(4.0 * np.pi / integral)                  # D_dBi = G_dBi + k
    directivity = gain + k
    iy, ix = np.unravel_index(int(np.nanargmax(gain)), gain.shape)
    peak_d = float(np.nanmax(directivity))
    eff = float(np.nanmax(gain) - peak_d)
    if symmetric and antenna is not None:
        # exact beamwidth from the off-axis curve (a 3 deg map grid cannot resolve a sub-degree beam)
        psi = np.arange(0.0, 90.0, 0.005)
        curve = antenna_service.gain_at(antenna, psi, np.zeros_like(psi))
        below = np.nonzero(curve < curve[0] - 3.0)[0]
        hp = float(2.0 * psi[below[0]]) if below.size else None
        hpbw_az = hpbw_el = hp
    else:
        hpbw_az = _half_power_width(np.asarray(data["dphi"], float), gain[iy, :], ix)
        hpbw_el = _half_power_width(np.asarray(data["elev"], float), gain[:, ix], iy)
    out = dict(data)
    out.update(
        directivity=directivity,
        peak_directivity=peak_d,
        efficiency_db=eff,
        # peak gain above the directivity of the same shape cannot be a lossless antenna
        envelope_warning=("Peak gain is %.1f dB above the directivity implied by this pattern's shape. "
                          "Typical causes: an ITU reference/envelope pattern (not a physical antenna), a gain "
                          "floor in the model (IMT arrays use minimum_array_gain), or a coarse map grid. "
                          "Treat the directivity as indicative." % eff) if eff > 0.5 else None,
        hpbw_az=hpbw_az,
        hpbw_el=hpbw_el,
        peak_az=float(data["dphi"][ix]),
        peak_el=float(data["elev"][iy]),
        integral_method=method,
    )
    return out


def maps_for_pattern(pattern: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Maps of a rotationally symmetric engine pattern (what the Antenna editor edits)."""
    from core import gain_lobe
    ant = antenna_service.build_antenna(pattern, values)
    data = gain_lobe.sample_axisymmetric_gain(ant)
    if data is None:
        raise ValueError("The antenna returned no finite gain.")
    return analyse(data, ant, symmetric=True)


def maps_for_bs(es) -> Optional[Dict[str, Any]]:
    """Maps of the first IMT base-station sector of an engine scene (array: not symmetric)."""
    from core import gain_lobe
    data = gain_lobe.sample_bs_gain(es)
    return None if data is None else analyse(data, None, symmetric=False)
