"""3D models of the stations, sized and pointed from the engine scene (no fixed-size props).

* Base station: a mast as tall as the engine antenna height plus half the panel, and one radome panel per sector whose
  aperture is the engine array: ``n_columns * element_horiz_spacing * lambda`` wide and
  ``n_rows * element_vert_spacing * lambda`` tall (spacings are in wavelengths in the engine,
  ``AntennaBeamformingImt.dh/dv``), lambda at ``imt.frequency``. Each panel is placed by the 3D view on the sector
  azimuth and tilted by the sector's mechanical downtilt (engine ``pointn_elev``); the electrical (sub-array) tilt is
  not a physical tilt and is not drawn.
* Earth station: a pedestal up to the engine antenna height and a paraboloid reflector of the engine diameter
  (``antenna.<pattern>.diameter``). Patterns without a diameter get the equivalent one from the peak gain,
  20 log10(D / lambda) ~ G_max - 7.7 dB (ITU-R F.699 / S.465), and are reported as such.

glTF frame used by every model (checked against CesiumJS 1.119, see tests/gui/test_station_models.py): +Z forward
(boresight), +Y up, +X to the LEFT of the boresight. The 3D view orients a model with heading = -azimuth (engine
azimuth is counter-clockwise from East) and pitch = elevation.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any, Dict, Optional, Tuple

import numpy as np

from core import model_factory as mf

SPEED_OF_LIGHT = 299792458.0        # m/s, same value as sharc.parameters.constants
PANEL_BORDER_M = 0.04               # radome edge around the array aperture
PANEL_DEPTH_M = 0.12
ARM_M = 0.6                         # panel centre to mast axis
MAST_CAP_M = 0.8                    # mast above the top of the panels
FOCAL_RATIO = 0.35                  # f/D of the drawn reflector (prime focus)
DIAMETER_KEYS = {                   # engine pattern -> sub-parameter block that holds `diameter`
    "ITU-R F.699": "itu_r_f_699", "ITU-R S.465": "itu_r_s_465", "ITU-R S.1855": "itu_r_s_1855",
    "ITU-R S.580": "itu_r_s_580", "ITU-R Reg. RR. Appendice 7 Annex 3": "itu_reg_rr_a7_3",
    "ITU-R F.1245_fs": "itu_r_f_1245_fs", "ITU-R SA.509": "itu_r_sa_509",
}


def wavelength_m(freq_mhz: float) -> float:
    return SPEED_OF_LIGHT / (float(freq_mhz) * 1e6)


# ----------------------------------------------------------------------------------------------- base station
def array_aperture_m(array, freq_mhz: float) -> Tuple[float, float]:
    """(width, height) [m] of the engine IMT array: elements times pitch (pitch in wavelengths)."""
    lam = wavelength_m(freq_mhz)
    return (int(array.n_columns) * float(array.element_horiz_spacing) * lam,
            int(array.n_rows) * float(array.element_vert_spacing) * lam)


def panel_model(aperture_w: float, aperture_h: float) -> mf.Model:
    """Radome panel centred on the origin, front face (+Z) = boresight, with the bracket arm behind it."""
    m = mf.Model()
    radome = m.material((0.90, 0.91, 0.92, 1), metallic=0.05, roughness=0.55)
    face = m.material((0.80, 0.82, 0.85, 1), metallic=0.05, roughness=0.45)
    steel = m.material((0.55, 0.57, 0.60, 1), metallic=0.75, roughness=0.4)
    w, h = aperture_w + 2 * PANEL_BORDER_M, aperture_h + 2 * PANEL_BORDER_M
    m.add(mf.box((w, h, PANEL_DEPTH_M)), radome)
    m.add(mf.transform(mf.box((aperture_w, aperture_h, 0.004)), move=(0, 0, PANEL_DEPTH_M / 2 + 0.002)), face)
    for y in (-0.3 * h, 0.3 * h):                                  # two clamps on the arm, behind the panel
        m.add(mf.transform(mf.box((0.06, 0.06, ARM_M)), move=(0, y, -ARM_M / 2 - PANEL_DEPTH_M / 2)), steel)
    return m


def mast_model(height: float, top_platform: float) -> mf.Model:
    """Tapered steel pole from the ground (origin) to `height`, platform at `top_platform`, beacon on top."""
    m = mf.Model()
    steel = m.material((0.62, 0.64, 0.67, 1), metallic=0.7, roughness=0.45)
    red = m.material((0.9, 0.15, 0.12, 1), metallic=0.1, roughness=0.5, emissive=(0.5, 0.0, 0.0))
    r0 = max(0.18, min(0.6, 0.012 * height + 0.12))
    m.add(mf.transform(mf.cylinder(r0, height, 20, r0 * 0.55), move=(0, height / 2, 0)), steel)
    m.add(mf.transform(mf.cylinder(ARM_M + 0.15, 0.08, 24), move=(0, top_platform, 0)), steel)
    m.add(mf.transform(mf.cylinder(0.08, 0.3, 12), move=(0, height + 0.15, 0)), red)
    return m


def bs_models(es) -> Optional[Dict[str, Any]]:
    """Model URIs and sizes of the base stations of engine scene `es`, or None (no array, or no base station)."""
    try:
        p = es.params.imt
        g = es.bs.geom
        z = np.asarray(g.z_global, float)
        if not z.size:
            return None
        array = p.bs.antenna.array
        pattern = str(getattr(p.bs.antenna, "pattern", "ARRAY")).upper()
        if pattern.startswith("ARRAY"):
            aw, ah = array_aperture_m(array, p.frequency)
            source = (f"engine array {int(array.n_rows)} x {int(array.n_columns)}, spacing "
                      f"{float(array.element_vert_spacing):g} x {float(array.element_horiz_spacing):g} lambda at "
                      f"{float(p.frequency):g} MHz")
        else:
            aw, ah, source = 0.35, 1.2, f"nominal panel (pattern {pattern} has no array size)"
        panel_uri = _register("panel", panel_model(aw, ah), aw, ah)
        h_panel = ah + 2 * PANEL_BORDER_M
        heights = np.round(z, 1)
        uniq = sorted(set(heights.tolist()))[:24]                  # one mast model per antenna height
        mast_uris = [_register("mast", mast_model(hz + h_panel / 2 + MAST_CAP_M, hz - h_panel / 2 - 0.1), hz)
                     for hz in uniq]
        mast_of = [int(np.argmin(np.abs(np.asarray(uniq) - v))) for v in heights]
        return {"panel": {"uri": panel_uri, "aperture_w_m": round(aw, 4), "aperture_h_m": round(ah, 4),
                          "width_m": round(aw + 2 * PANEL_BORDER_M, 4), "height_m": round(h_panel, 4),
                          "depth_m": PANEL_DEPTH_M, "arm_m": ARM_M},
                "masts": [{"uri": u, "antenna_height_m": h, "height_m": round(h + h_panel / 2 + MAST_CAP_M, 3)}
                          for u, h in zip(mast_uris, uniq)],
                "mast_of": mast_of, "source": source}
    except Exception:                                              # noqa: BLE001 - models are decoration
        return None


# ----------------------------------------------------------------------------------------------- earth station
def dish_diameter_m(antenna_params, freq_mhz: float) -> Tuple[Optional[float], str]:
    """(diameter [m], how it was obtained) of the engine antenna parameters `antenna_params`."""
    pattern = str(getattr(antenna_params, "pattern", ""))
    key = DIAMETER_KEYS.get(pattern)
    if key:
        d = getattr(getattr(antenna_params, key, None), "diameter", None)
        if d:
            return float(d), f"engine {pattern} diameter"
    gain = getattr(antenna_params, "gain", None)
    if gain is not None and math.isfinite(float(gain)) and float(gain) > 7.7:
        lam = wavelength_m(freq_mhz)
        return lam * 10 ** ((float(gain) - 7.7) / 20.0), (
            f"equivalent diameter from the {float(gain):g} dBi peak gain (20 log D/lambda = G - 7.7, ITU-R F.699)")
    return None, f"no diameter for pattern {pattern or '?'}"


def reflector_model(diameter: float) -> mf.Model:
    """Paraboloid of `diameter`, f/D = FOCAL_RATIO, apex at the origin opening to +Z, feed at the focus."""
    m = mf.Model()
    white = m.material((0.93, 0.94, 0.95, 1), metallic=0.25, roughness=0.35, double_sided=True)
    grey = m.material((0.45, 0.47, 0.5, 1), metallic=0.7, roughness=0.45)
    r = diameter / 2.0
    f = FOCAL_RATIO * diameter
    depth = r * r / (4.0 * f)                                      # z = rho^2 / (4 f)
    m.add(mf.dish(r, depth, rings=16, segments=48), white)
    hub = max(0.06, 0.08 * r)
    m.add(mf.transform(mf.cylinder(hub, 0.25 * r, 16), rot=mf._rot("x", 90), move=(0, 0, -0.12 * r)), grey)
    m.add(mf.transform(mf.box((0.12 * r, 0.12 * r, 0.16 * r)), move=(0, 0, f)), grey)       # feed horn at the focus
    for k in range(4):                                              # struts from the rim to the feed
        a = math.radians(45 + 90 * k)
        rim = np.array([0.92 * r * math.cos(a), 0.92 * r * math.sin(a), depth * 0.92 ** 2])
        feed = np.array([0.0, 0.0, f])
        mid, vec = (rim + feed) / 2.0, feed - rim
        length = float(np.linalg.norm(vec))
        rot = _align_y(vec / length)
        m.add(mf.transform(mf.cylinder(0.012 * diameter + 0.01, length, 8), rot=rot, move=tuple(mid)), grey)
    return m


def pedestal_model(hinge: float, diameter: float) -> mf.Model:
    """Column from the ground (origin) to just under the elevation axis at `hinge`, with the azimuth head."""
    m = mf.Model()
    grey = m.material((0.5, 0.52, 0.55, 1), metallic=0.7, roughness=0.45)
    rc = max(0.12, 0.07 * diameter)
    col = max(0.2, hinge - 0.25 * diameter / 2 - 0.1)
    m.add(mf.transform(mf.cylinder(rc, col, 20), move=(0, col / 2, 0)), grey)
    head = max(0.2, 0.22 * diameter)
    m.add(mf.transform(mf.box((head * 1.6, head, head)), move=(0, col + head / 2, 0)), grey)
    return m


def es_models(es) -> Optional[Dict[str, Any]]:
    """Pedestal and reflector of the single earth station of engine scene `es`, or None."""
    try:
        sysp = es.params.single_earth_station
        z = float(np.asarray(es.system.geom.z_global, float)[0])
        d, source = dish_diameter_m(sysp.antenna, sysp.frequency)
        if not d:
            return None
        return {"reflector": {"uri": _register("reflector", reflector_model(d), d), "diameter_m": round(d, 3),
                              "focal_m": round(FOCAL_RATIO * d, 3)},
                "pedestal": {"uri": _register("pedestal", pedestal_model(z, d), z, d)},
                "hinge_m": round(z, 3), "source": source}
    except Exception:                                              # noqa: BLE001
        return None


# ----------------------------------------------------------------------------------------------- helpers
def _align_y(u: np.ndarray) -> np.ndarray:
    """Rotation that takes +Y onto unit vector `u` (cylinders are built along Y)."""
    y = np.array([0.0, 1.0, 0.0])
    v = np.cross(y, u)
    c = float(np.dot(y, u))
    if np.linalg.norm(v) < 1e-9:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx * (1.0 / (1.0 + c))


def _register(prefix: str, model: mf.Model, *dims: float) -> str:
    key = hashlib.sha1(repr([round(float(v), 4) for v in dims]).encode()).hexdigest()[:10]
    name = f"{prefix}_{key}"
    mf.register(name, mf.to_glb(model))
    return f"/models/{name}.glb"
