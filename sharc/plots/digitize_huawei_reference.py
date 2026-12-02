"""Digitize the indoor panel of Fig. 11, ECC PT1(23)205, page 28.

Run with a PDF-capable Python (pypdf, Pillow, numpy). This extraction is specific
to the supplied document, not a general plot digitizer. The comparison plotter
uses the resulting CSV/JSON and does not need PDF dependencies.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
from pypdf import PdfReader


def first_cluster_center(indices):
    end = np.flatnonzero(np.diff(indices) > 1)
    cluster = indices[:end[0]+1] if len(end) else indices
    return float(np.median(cluster))


def digitize(source, output_directory):
    source, output_directory = Path(source), Path(output_directory)
    reader = PdfReader(source)
    page = reader.pages[27]
    if "Figure 11" not in page.extract_text() or len(page.images) != 1:
        raise ValueError("Expected Fig. 11 on page 28 of ECC PT1(23)205")
    embedded = page.images[0]
    image = np.asarray(embedded.image.convert("RGB"))
    if image.shape != (764, 1610, 3):
        raise ValueError("Unexpected raster dimensions; recalibrate plot coordinates")
    red = (image[:, :, 0] > 150) & (image[:, :, 1] < 100) & (image[:, :, 2] < 100)
    blue = (image[:, :, 2] > 150) & (image[:, :, 0] < 100) & (image[:, :, 1] < 100)
    black = np.max(image, axis=2) < 100
    # Calibrated on the original embedded image, not a rescaled page rendering.
    left, right, top, bottom = 210, 748, 57, 680
    rows = np.arange(bottom - 1, top, -1)
    probability = (bottom - rows) / (bottom - top)
    pixels = {"imt_intercell_pi": [], "imt_wanted_ps": [], "imt_total_over_air_prx": []}
    for y in rows:
        found = {}
        for name, mask in (("imt_intercell_pi", red), ("imt_total_over_air_prx", blue)):
            xs = np.flatnonzero(mask[y, left:right+1]) + left
            if y >= 590:
                xs = xs[xs < 448]  # Exclude legend strokes.
            if name == "imt_total_over_air_prx" and 198 <= y <= 223:
                xs = np.array([])  # Exclude the white/blue detection marker.
            found[name] = first_cluster_center(xs) if len(xs) else np.nan
        if np.isfinite(found["imt_intercell_pi"]) and np.isfinite(found["imt_total_over_air_prx"]):
            xs = np.flatnonzero(black[y, left:right+1]) + left
            xs = xs[(xs > found["imt_intercell_pi"] + 2) &
                    (xs < found["imt_total_over_air_prx"] - 2)]
            found["imt_wanted_ps"] = first_cluster_center(xs) if len(xs) else np.nan
        else:
            found["imt_wanted_ps"] = np.nan
        for name in pixels:
            pixels[name].append(found[name])
    q = np.linspace(0, 1, 201)
    extracted, repairs = {}, {}
    for name, values in pixels.items():
        values = np.asarray(values)
        known = np.isfinite(values)
        if np.count_nonzero(known) < 500:
            raise ValueError(f"Insufficient curve pixels for {name}")
        interpolated = np.interp(q, probability[known], values[known])
        monotone = np.maximum.accumulate(interpolated)
        repairs[name] = float(np.max(monotone - interpolated) * 150 / (right - left))
        extracted[name] = -150 + (monotone - left) * 150 / (right - left)
    # The blue curve must remain to the right of the red curve at each quantile.
    if np.any(extracted["imt_total_over_air_prx"] < extracted["imt_intercell_pi"]):
        raise ValueError("Extracted curves are inconsistent with the source panel")
    output_directory.mkdir(parents=True, exist_ok=True)
    csv_path = output_directory / "huawei_ecc_pt1_23_205_indoor.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("curve", "power_dbm", "cdf"))
        for name, power in extracted.items():
            writer.writerows((name, round(float(x), 4), round(float(y), 4)) for x, y in zip(power, q))
    threshold_cdf = float(np.interp(-60, extracted["imt_total_over_air_prx"], q))
    if not .73 <= threshold_cdf <= .77:
        raise ValueError("Digitized PRx curve does not reproduce the reported ~75% at -60 dBm")
    metadata = {
        "document": "ECC PT1(23)205, Huawei, 1 September 2023",
        "source_pdf": str(source.resolve()),
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "figure": "11(a)", "page": 28, "duplicate_figure": "4(a), page 19",
        "scenario": "RLAN indoor, IMT downlink", "bandwidth_mhz": 80,
        "method": "Approximate color-curve digitization from original embedded raster; not original simulation samples",
        "raster_size_px": [1610, 764],
        "axes_px": {"left": left, "right": right, "top": top, "bottom": bottom},
        "axes_values": {"x_min_dbm": -150, "x_max_dbm": 0, "cdf_min": 0, "cdf_max": 1},
        "db_per_horizontal_pixel": 150/(right-left), "cdf_per_vertical_pixel": 1/(bottom-top),
        "marker_rows_excluded": [198, 223],
        "monotonic_repair_max_db": repairs,
        "threshold_dbm": -60, "reported_fraction_below_threshold": .75,
        "digitized_fraction_below_threshold": threshold_cdf,
        "load_factor": "Not separately specified for LF20/LF50/LF90; identical published reference in all overlays",
        "power_definitions": {
            "imt_total_over_air_prx": "All IMT BS beam powers at the location, over 80 MHz, without UE antenna gain or body loss; relevant to RLAN sensing",
            "imt_wanted_ps": "Wanted IMT downlink at UE, including UE antenna gain and body loss; not interference",
            "imt_intercell_pi": "IMT inter-cell interference at UE, including UE antenna gain and body loss",
        },
        "reference_conditions": {"frequency_ghz": 7, "sites": 19, "sectors_per_site": 3,
                                 "beams_per_bs": 3, "intersite_distance_m": 450,
                                 "bs_height_m": 18, "total_bs_conducted_dbm": 45},
    }
    csv_path.with_suffix(".json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"csv": str(csv_path), "cdf_at_minus60_dbm": threshold_cdf,
                      "monotonic_repair_max_db": repairs}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parent / "reference_data")
    args = parser.parse_args()
    digitize(args.pdf, args.out_dir)
