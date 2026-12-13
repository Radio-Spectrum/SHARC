"""Radiation-pattern cuts of the antenna being edited, computed by the engine's own antenna classes.

Input is the `antenna` block of the parameter model (pattern, gain and the pattern's own
sub-block). IMT arrays (ARRAY, ARRAY2) are built as the engine does
(`AntennaBeamformingImt(array.get_antenna_parameters(), 0, 0)`) with one beam on boresight;
every other pattern goes through `core.antenna_service.build_antenna_from_block`, the same path
the preview uses. Cuts are in the antenna's own frame: horizontal = azimuth around boresight,
vertical = elevation around boresight.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import numpy as np

from core.antenna_maps import _half_power_width

STEP = 0.5   # deg; fine enough for a ~3 deg beam


def antenna_block(value_of, specs, prefix: Tuple[str, ...]) -> Dict[str, Any]:
    """Nested dict of every model value under `prefix` (e.g. ("imt", "bs", "antenna"))."""
    block: Dict[str, Any] = {}
    n = len(prefix)
    for key, spec in specs.items():
        if spec.path[:n] != prefix or len(spec.path) == n:
            continue
        node = block
        for part in spec.path[n:-1]:
            node = node.setdefault(part, {})
        node[spec.path[-1]] = value_of(key)
    return block


def _numeric(block: Dict[str, Any]) -> Optional[str]:
    for k, v in block.items():
        if isinstance(v, dict):
            bad = _numeric(v)
            if bad:
                return bad
        elif isinstance(v, str) and v.startswith("{"):
            return f"{k} is a sweep variable ({v}); the diagram uses one value"
    return None


def _array_antenna(array: Dict[str, Any]):
    from sharc.antenna.antenna_beamforming_imt import AntennaBeamformingImt
    from sharc.parameters.imt.parameters_antenna_imt import ParametersAntennaImt
    p = ParametersAntennaImt()
    p.load_subparameters("antenna.array", _drop_none(array))
    ant = AntennaBeamformingImt(p.get_antenna_parameters(), 0.0, 0.0)
    ant.add_beam(0.0, 90.0)          # engine theta is measured from +Z: 90 deg = horizon
    return ant


def _drop_none(d: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out[k] = _drop_none(v)
        elif v is not None:
            out[k] = v
    return out


def _array_gain(ant, phi: np.ndarray, theta: np.ndarray) -> np.ndarray:
    return np.asarray(ant.calculate_gain(phi_vec=phi, theta_vec=theta,
                                         beams_l=np.zeros(phi.size, dtype=int)), dtype=float)


def cuts(block: Dict[str, Any]) -> Dict[str, Any]:
    """{"h_deg","h_db","v_deg","v_db","peak","hpbw_h","hpbw_v","symmetric"} or {"error": str}."""
    bad = _numeric(block)
    if bad:
        return {"error": bad}
    pattern = str(block.get("pattern") or "")
    ang = np.arange(-180.0, 180.0 + 1e-9, STEP)
    try:
        if pattern in ("ARRAY", "ARRAY2"):
            ant = _array_antenna(block.get("array") or {})
            h = _array_gain(ant, ang, np.full_like(ang, 90.0))
            el = np.arange(-90.0, 90.0 + 1e-9, STEP)
            v = _array_gain(ant, np.zeros_like(el), 90.0 - el)
            v_deg, symmetric = el, False
        else:
            from core import antenna_service
            ant = antenna_service.build_antenna_from_block(_drop_none(block))
            h = np.asarray(antenna_service.gain_at(ant, np.abs(ang)), dtype=float)
            v, v_deg, symmetric = h, ang, True
    except Exception as exc:  # noqa: BLE001 - shown in the panel instead of a diagram
        return {"error": f"{type(exc).__name__}: {exc}"}
    if not np.isfinite(h).any():
        return {"error": "The antenna returned no finite gain."}
    i_h, i_v = int(np.nanargmax(h)), int(np.nanargmax(v))
    return {
        "h_deg": ang, "h_db": h, "v_deg": v_deg, "v_db": v,
        "peak": float(np.nanmax(h)), "symmetric": symmetric,
        "hpbw_h": _half_power_width(ang, h, i_h),
        "hpbw_v": _half_power_width(v_deg, v, i_v),
    }


def map_data(block: Dict[str, Any]) -> Dict[str, Any]:
    """Gain/directivity maps for the Maps window (`core.antenna_maps.analyse` format)."""
    from core import antenna_maps, gain_lobe
    pattern = str(block.get("pattern") or "")
    if pattern in ("ARRAY", "ARRAY2"):
        ant = _array_antenna(block.get("array") or {})
        dphi = np.arange(-180.0, 180.0 + 1e-6, gain_lobe.D_PHI)
        elev = np.arange(-90.0, 90.0 + 1e-6, gain_lobe.D_ELEV)
        ph, el = np.meshgrid(dphi, elev)
        g = _array_gain(ant, ph.ravel(), (90.0 - el).ravel()).reshape(el.shape)
        data = {"dphi": dphi, "elev": elev, "gain": g, "peak": float(np.nanmax(g)), "az": 0.0, "el": 0.0}
        return antenna_maps.analyse(data, None, symmetric=False)
    from core import antenna_service
    values = antenna_service.block_values(_drop_none(block))
    return antenna_maps.maps_for_pattern(pattern, values)
