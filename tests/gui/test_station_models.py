"""3D station models sized and pointed from the engine (core/station_models.py) and the lobe frame (core/gain_lobe.py).

The axis convention is checked against the CesiumJS build the preview ships (vendor/cesium/index.cjs, run with Node):
a glTF model's +Z axis must end up on the engine pointing (azimuth counter-clockwise from East, elevation up) when the
3D view orients it with heading = -azimuth and pitch = elevation.
"""
import json
import math
import os
import shutil
import struct
import subprocess
import sys

import numpy as np
import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core import gain_lobe, model_factory, station_models as sm  # noqa: E402

CESIUM_CJS = os.path.join(_REPO, "sharc", "gui", "web", "cesium_preview", "vendor", "cesium", "index.cjs")


def _glb_positions(data: bytes):
    """POSITION arrays of every primitive of a GLB written by model_factory.to_glb."""
    jlen = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:20 + jlen])
    bin0 = 20 + jlen + 8
    out = []
    for prim in doc["meshes"][0]["primitives"]:
        acc = doc["accessors"][prim["attributes"]["POSITION"]]
        view = doc["bufferViews"][acc["bufferView"]]
        arr = np.frombuffer(data, "<f4", acc["count"] * 3, bin0 + view["byteOffset"]).reshape(-1, 3)
        out.append(arr)
    return out


def _uri_bytes(uri):
    return model_factory.glb(uri.rsplit("/", 1)[-1].replace(".glb", ""))


# ----------------------------------------------------------------------------------------------- axes
@pytest.mark.skipif(shutil.which("node") is None or not os.path.exists(CESIUM_CJS), reason="needs Node and Cesium")
def test_gltf_axes_follow_the_engine_pointing_in_cesium():
    script = f"""
const C = require({json.dumps(CESIUM_CJS)});
const M4 = C.Matrix4, C3 = C.Cartesian3;
const corr = M4.multiplyTransformation(C.Axis.Y_UP_TO_Z_UP, C.Axis.Z_UP_TO_X_UP, new M4());   // glTF -> model frame
const o = C3.fromDegrees(-47.9, -15.8, 0), inv = M4.inverse(C.Transforms.eastNorthUpToFixedFrame(o), new M4());
const out = [];
for (const [az, el] of [[0, 0], [30, 0], [120, -10], [250, 35]]) {{
  const q = C.Transforms.headingPitchRollQuaternion(o, new C.HeadingPitchRoll(C.Math.toRadians(-az), C.Math.toRadians(el), 0));
  const R = C.Matrix3.fromQuaternion(q);
  const enu = v => {{ const w = C.Matrix3.multiplyByVector(R, M4.multiplyByPointAsVector(corr, new C3(...v), new C3()), new C3());
                      const e = M4.multiplyByPointAsVector(inv, w, new C3()); return [e.x, e.y, e.z]; }};
  out.push({{az, el, z: enu([0, 0, 1]), x: enu([1, 0, 0])}});
}}
console.log(JSON.stringify(out));
"""
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stderr[-800:]
    for row in json.loads(res.stdout.strip().splitlines()[-1]):
        a, e = math.radians(row["az"]), math.radians(row["el"])
        assert np.allclose(row["z"], [math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)], atol=1e-6)
        assert np.allclose(row["x"], [-math.sin(a), math.cos(a), 0.0], atol=1e-6)        # +X = left of boresight


# ----------------------------------------------------------------------------------------------- base station
def test_array_aperture_is_elements_times_pitch_in_wavelengths():
    class A:
        n_rows, n_columns, element_vert_spacing, element_horiz_spacing = 8, 4, 0.7, 0.5
    w, h = sm.array_aperture_m(A, 3500.0)
    lam = 299792458.0 / 3.5e9
    assert w == pytest.approx(4 * 0.5 * lam) and h == pytest.approx(8 * 0.7 * lam)
    assert h == pytest.approx(0.4797, abs=1e-4)


def test_panel_glb_has_the_aperture_plus_border_and_faces_plus_z():
    parts = _glb_positions(model_factory.to_glb(sm.panel_model(0.40, 0.70)))
    radome, face = parts[0], parts[1]
    ext = radome.max(axis=0) - radome.min(axis=0)
    assert ext[0] == pytest.approx(0.40 + 2 * sm.PANEL_BORDER_M, abs=1e-5)
    assert ext[1] == pytest.approx(0.70 + 2 * sm.PANEL_BORDER_M, abs=1e-5)
    assert face[:, 2].min() > radome[:, 2].max() - 1e-3                 # aperture face on the +Z side
    arms = np.concatenate(parts[2:])
    assert arms[:, 2].min() == pytest.approx(-sm.PANEL_DEPTH_M / 2 - sm.ARM_M, abs=1e-5)   # reaches the mast axis


def test_engine_scene_base_station_models_match_the_engine(win):
    from core.engine_scene import build_engine_scene
    st = win.tab_imt.state
    st.get("topo_type").set("MACROCELL")
    es = build_engine_scene(win.tab_preview._current_yaml())
    m = sm.bs_models(es)
    arr = es.params.imt.bs.antenna.array
    lam = 299792458.0 / (float(es.params.imt.frequency) * 1e6)
    assert m["panel"]["aperture_w_m"] == pytest.approx(arr.n_columns * arr.element_horiz_spacing * lam, abs=1e-4)
    assert m["panel"]["aperture_h_m"] == pytest.approx(arr.n_rows * arr.element_vert_spacing * lam, abs=1e-4)
    z = np.round(np.asarray(es.bs.geom.z_global, float), 1)
    assert sorted({mm["antenna_height_m"] for mm in m["masts"]}) == sorted(set(z.tolist()))
    assert len(m["mast_of"]) == len(z)
    for k, mm in enumerate(m["masts"]):
        pos = np.concatenate(_glb_positions(_uri_bytes(mm["uri"])))
        assert pos[:, 1].min() == pytest.approx(0.0, abs=1e-4)                    # stands on the ground
        top_panel = mm["antenna_height_m"] + m["panel"]["height_m"] / 2
        assert top_panel < mm["height_m"] <= pos[:, 1].max() + 1e-4               # taller than the top panel
    scene = json.loads(win.tab_preview._cesium_scene_provider("MACROCELL"))
    assert scene["models"]["bs"]["panel"]["uri"] == m["panel"]["uri"]


# ----------------------------------------------------------------------------------------------- earth station
def test_reflector_has_the_engine_diameter_and_its_feed_at_the_focus():
    d = 2.4
    parts = _glb_positions(model_factory.to_glb(sm.reflector_model(d)))
    dish = parts[0]
    rho = np.hypot(dish[:, 0], dish[:, 1])
    assert rho.max() == pytest.approx(d / 2, abs=1e-4)
    f = sm.FOCAL_RATIO * d
    assert np.allclose(dish[:, 2], rho ** 2 / (4 * f), atol=1e-5)                 # paraboloid z = rho^2 / 4f
    feed = parts[2]
    assert feed[:, 2].mean() == pytest.approx(f, abs=1e-4)


def test_diameter_from_pattern_or_from_peak_gain():
    class Sub:
        diameter = 3.7

    class P:
        pattern, gain, itu_r_s_465 = "ITU-R S.465", 45.0, Sub()
    assert sm.dish_diameter_m(P, 12000.0) == (3.7, "engine ITU-R S.465 diameter")

    class Q:
        pattern, gain = "ITU-R S.672", 40.0
    d, how = sm.dish_diameter_m(Q, 12000.0)
    lam = 299792458.0 / 12e9
    assert d == pytest.approx(lam * 10 ** ((40.0 - 7.7) / 20), rel=1e-9) and "F.699" in how
    assert d == pytest.approx(1.0298, abs=1e-3)


def test_engine_scene_earth_station_models_match_the_engine(win):
    from core.engine_scene import build_engine_scene
    try:
        win.var_system.set("SINGLE_EARTH_STATION")
        win.param_binding.commit("single_earth_station.antenna.pattern", "ITU-R S.465")
        win.param_binding.commit("single_earth_station.antenna.itu_r_s_465.diameter", "2.4")
        win.param_binding.commit("single_earth_station.polarization_loss", "3")
        win.param_binding.sync()
        es = build_engine_scene(win.tab_preview._current_yaml())
        m = sm.es_models(es)
        assert m["reflector"]["diameter_m"] == pytest.approx(2.4)
        assert m["hinge_m"] == pytest.approx(float(es.system.geom.z_global[0]), abs=1e-3)
        ped = np.concatenate(_glb_positions(_uri_bytes(m["pedestal"]["uri"])))
        assert ped[:, 1].min() == pytest.approx(0.0, abs=1e-4) and ped[:, 1].max() < m["hinge_m"] + 0.3 * 2.4
    finally:
        win.param_binding.reset("single_earth_station.antenna.pattern")
        win.param_binding.reset("single_earth_station.antenna.itu_r_s_465.diameter")
        win.param_binding.sync()


# ----------------------------------------------------------------------------------------------- lobe frame
def test_lobe_of_a_beam_steered_left_bulges_to_plus_x(win):
    """Engine beam steered +20 deg in azimuth (counter-clockwise = left) must give the lobe peak on glTF +X."""
    from core.engine_scene import build_engine_scene
    win.tab_imt.state.get("topo_type").set("MACROCELL")
    es = build_engine_scene(win.tab_preview._current_yaml())
    data = gain_lobe.sample_bs_gain(es, steer=(20.0, 0.0))
    k = np.unravel_index(np.nanargmax(data["gain"]), data["gain"].shape)
    assert data["dphi"][k[1]] == pytest.approx(20.0, abs=gain_lobe.D_PHI)          # the engine peak moved left
    pos = gain_lobe.build_lobe_model(data).parts[0].positions
    tip = pos[np.argmax(np.linalg.norm(pos, axis=1))]
    assert tip[0] > 0 and math.degrees(math.atan2(tip[0], tip[2])) == pytest.approx(20.0, abs=gain_lobe.D_PHI)


def test_victim_follows_the_imt_reference_onto_the_ground():
    """Terrain puts the IMT reference on the DEM; the victim in the same local frame must use the same altitude."""
    from core.cesium_bridge import _share_ground
    imt = {"reference": {"lat_deg": -15.79, "lon_deg": -47.88, "alt_m": 1097.15}}
    same = {"reference": {"lat_deg": -15.79, "lon_deg": -47.88, "alt_m": 1000.0}}
    other = {"reference": {"lat_deg": -10.0, "lon_deg": -47.88, "alt_m": 1000.0}}
    _share_ground(imt, same)
    _share_ground(imt, other)
    assert same["reference"]["alt_m"] == 1097.15 and other["reference"]["alt_m"] == 1000.0
