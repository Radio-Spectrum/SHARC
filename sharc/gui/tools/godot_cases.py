"""Writes one scene.json per topology kind (satellite, constellation, indoor, NTN, D2D, country) for godot_selftest.ps1."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from core import godot_view  # noqa: E402

REF = {"lat_deg": -15.79, "lon_deg": -47.88, "alt_m": 1000.0}
CASES = {
    "sat": {"topology_type": "SINGLE_SPACE_STATION",
            "satellite": {"lat_deg": -15.0, "lon_deg": -47.5, "alt_m": 600_000.0},
            "earth_station": {"lat_deg": -15.79, "lon_deg": -47.88, "alt_m": 1000.0},
            "footprint": {"pointing": {"target_lat_deg": -15.79, "target_lon_deg": -47.88},
                          "rings": {"-3": [{"lat_deg": -15.9, "lon_deg": -47.9}, {"lat_deg": -15.7, "lon_deg": -47.9},
                                           {"lat_deg": -15.8, "lon_deg": -47.7}]},
                          "n": 4, "west": -48.5, "east": -47.0, "south": -16.5, "north": -15.0,
                          "maps": {"sat_gain": {"values": [20.0] * 16, "vmin": 0.0, "vmax": 30.0, "unit": "dBi", "title": "Sat gain"}}},
            "show_heat": "sat_gain",
            "borders": [{"lat_deg": [-16.0, -15.5], "lon_deg": [-48.0, -47.5], "selected": True}]},
    "dc": {"topology_type": "MSS_DC", "reference": REF,
           "constellation": {"beam_radius_m": 20_000.0,
                             "satellites": [{"lat_deg": -15.5, "lon_deg": -47.8, "alt_m": 550_000.0, "beams": 7}],
                             "beams": [{"sat": 0, "lat_deg": -15.79, "lon_deg": -47.88}],
                             "ues": [{"lat_deg": -15.80, "lon_deg": -47.87}],
                             "links": [{"sat": 0, "ue_lat_deg": -15.80, "ue_lon_deg": -47.87}]}},
    "indoor": {"topology_type": "INDOOR", "reference": REF,
               "buildings": [{"x0": 0.0, "y0": 0.0, "width": 120.0, "depth": 50.0, "floor_height": 3.0, "num_floors": 3}],
               "base_stations": [{"x": 30.0, "y": 25.0, "z": 3.0}], "ue_positions": [{"x": 20.0, "y": 15.0, "z": 1.5}]},
    "ntn": {"topology_type": "NTN", "reference": REF, "hex_radius_m": 15_000.0,
            "anchor_points": [{"x": 0.0, "y": 0.0}, {"x": 25_000.0, "y": 0.0}],
            "satellite": {"x": 10_000.0, "y": -50_000.0, "z": 600_000.0}, "elevation_deg": 65.0,
            "slant_range_m": 602_000.0, "ue_positions": [{"x": 1000.0, "y": 500.0}]},
    "d2d": {"topology_type": "MSS_D2D", "reference": REF, "ue_height_m": 1.5,
            "devices": [{"x": -50.0, "y": 0.0}, {"x": 50.0, "y": 0.0}]},
    "country": {"topology_type": "Macro_countries", "bs_centroid": {"lat_deg": -15.79, "lon_deg": -47.88},
                "country": {"cell_radius_m": 2000.0,
                            "sites": [{"lat_deg": -15.79, "lon_deg": -47.88, "height_m": 30.0, "azimuth_deg": 60.0, "downtilt_deg": 6.0}],
                            "ues": [{"lat_deg": -15.795, "lon_deg": -47.885}], "links": []}},
}
out = pathlib.Path(sys.argv[1])
for name, payload in CASES.items():
    godot_view.godot_scene(payload, out / name)
    print((out / name / "scene.json").as_posix())
