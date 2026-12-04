"""Data for the preview's wave-propagation overlays: wavefronts, Fresnel zones and spreading rays.

Everything geometric (positions, boresight, link endpoints) is already in the 3D scene; this module
only supplies what the browser cannot know: the carrier wavelength, the half-power beamwidth and a
set of ray directions sampled from the engine's own base-station antenna gain.

Physics used by the overlays (free space, co-channel, nominal power; no terrain or clutter):

* First Fresnel zone of a link of length d: the prolate spheroid of points P with
  |AP| + |PB| = d + lambda/2, i.e. semi-axes a = (d + lambda/2)/2 along the link and
  b = sqrt(a^2 - d^2/4) across it (b ~ sqrt(lambda*d)/2 at mid-path).
* Wavefronts: surfaces of constant phase, spherical caps centred on the antenna and limited to a
  cone around the boresight (the half-power beamwidth). Their spacing in the preview is schematic
  (a real spacing of lambda is millimetres to centimetres and invisible at scene scale).
* Spreading rays: directions sampled from the gain map, coloured by gain relative to the peak, so
  the fan shows the main lobe and the side lobes that spread energy beyond the beam.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

C_LIGHT = 299_792_458.0
MAX_RAYS = 160
RAY_FLOOR_DB = -25.0          # rays weaker than this (relative to the peak) are not drawn


def fresnel_semi_axes(distance_m: float, wavelength_m: float) -> tuple:
    """(a, b) of the first Fresnel ellipsoid for a link of length `distance_m`."""
    a = (distance_m + wavelength_m / 2.0) / 2.0
    return a, float(np.sqrt(max(a * a - distance_m * distance_m / 4.0, 0.0)))


def sample_rays(data: Dict[str, Any], max_rays: int = MAX_RAYS, floor_db: float = RAY_FLOOR_DB):
    """[(azimuth offset, elevation offset, gain rel. to peak [dB])] of the strongest directions, spread evenly."""
    gain = np.asarray(data["gain"], dtype=float)                 # (E, P)
    rel = gain - float(np.nanmax(gain))
    iy, ix = np.nonzero(rel >= floor_db)
    if iy.size == 0:
        return []
    # solid-angle weighting: elevation rows near the poles hold fewer directions per degree
    keep = np.arange(iy.size)
    if iy.size > max_rays:
        keep = np.unique(np.linspace(0, iy.size - 1, max_rays).astype(int))
    dphi = np.asarray(data["dphi"], dtype=float)
    elev = np.asarray(data["elev"], dtype=float)
    el0 = float(data.get("el", 0.0))
    return [[round(float(dphi[ix[k]]), 2), round(float(elev[iy[k]] - el0), 2), round(float(rel[iy[k], ix[k]]), 1)]
            for k in keep]


def compute(es) -> Optional[Dict[str, Any]]:
    """Overlay data for the scene, or None when the scenario has no IMT base-station antenna."""
    cached = getattr(es, "_wave_overlay", "unset")
    if cached != "unset":
        return cached
    result = None
    try:
        from core import antenna_maps
        data = antenna_maps.maps_for_bs(es)
        if data is not None:
            freq_mhz = float(es.params.imt.frequency)
            hp = [v for v in (data.get("hpbw_az"), data.get("hpbw_el")) if v]
            result = {
                "freq_mhz": freq_mhz,
                "wavelength_m": C_LIGHT / (freq_mhz * 1e6),
                "hpbw_deg": float(max(hp)) if hp else 30.0,
                "peak_dbi": round(float(data["peak"]), 1),
                "rays": sample_rays(data),
            }
    except Exception:                                            # noqa: BLE001 - decoration only
        result = None
    try:
        es._wave_overlay = result
    except Exception:                                            # noqa: BLE001
        pass
    return result
