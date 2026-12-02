"""Overlay Huawei's published indoor DL reference on existing SHARC CDF HTMLs.

Usage, from sharc/:
    python plot_huawei_comparison.py --campaign HUAWEI

Original HTMLs and simulation CSVs are never rewritten. The reference is the
same Fig. 11(a), ECC PT1(23)205, for every SHARC load factor. The PDF does not
publish separate LF20/LF50/LF90 reference curves. PS and PI can be toggled in the
interactive legend; PS is a wanted signal, not interference.
"""

import argparse
import base64
import csv
import hashlib
import json
from pathlib import Path
import re

import numpy as np


BASE = Path(__file__).resolve().parent
REFERENCE = BASE / "plots/reference_data/huawei_ecc_pt1_23_205_indoor.csv"
START = "<!-- SHARC_HUAWEI_REFERENCE_START -->"
END = "<!-- SHARC_HUAWEI_REFERENCE_END -->"
STYLES = {
    "imt_total_over_air_prx": ("Huawei indoor - IMT total no local RLAN (PRx)", "#111111", "solid"),
    "imt_intercell_pi": ("Huawei indoor - Intercelular no UE (PI)", "#9467bd", "dash"),
    "imt_wanted_ps": ("Huawei indoor - Sinal útil no UE (PS)", "#2ca02c", "dashdot"),
}


def load_reference():
    metadata = json.loads(REFERENCE.with_suffix(".json").read_text(encoding="utf-8"))
    curves = {key: [] for key in STYLES}
    with REFERENCE.open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            curves[row["curve"]].append((float(row["power_dbm"]), float(row["cdf"])))
    for key, points in curves.items():
        array = np.asarray(points)
        if (len(array) < 2 or not np.isfinite(array).all() or
                np.any(np.diff(array[:, 0]) < 0) or np.any(np.diff(array[:, 1]) < 0) or
                np.any((array[:, 1] < 0) | (array[:, 1] > 1))):
            raise ValueError(f"Invalid digitized reference curve: {key}")
        curves[key] = array
    return curves, metadata


def decode_array(value):
    if isinstance(value, dict) and "bdata" in value:
        return np.frombuffer(base64.b64decode(value["bdata"]), dtype=np.dtype(value["dtype"]))
    return np.asarray(value, dtype=float)


def read_plot(html):
    matches = list(re.finditer(r'Plotly\.newPlot\(\s*"([^"\\]+)"\s*,\s*', html))
    if len(matches) != 1:
        raise ValueError("Expected one Plotly chart in the source HTML")
    match = matches[0]
    decoder = json.JSONDecoder()
    traces, end = decoder.raw_decode(html, match.end())
    layout_start = end
    while html[layout_start] in " ,\r\n\t":
        layout_start += 1
    layout, _ = decoder.raw_decode(html, layout_start)
    return match.group(1), traces, layout


def reference_traces(curves, show_ue_reference=False):
    traces = []
    for key, (name, color, dash) in STYLES.items():
        points = curves[key]
        traces.append({
            "type": "scatter", "mode": "lines", "name": name,
            "x": points[:, 0].tolist(), "y": points[:, 1].tolist(),
            "visible": True if key == "imt_total_over_air_prx" or show_ue_reference else "legendonly",
            "line": {"color": color, "dash": dash, "width": 3.5 if key == "imt_total_over_air_prx" else 2},
            "hovertemplate": "Potência: %{x:.2f} dBm/80 MHz<br>CDF: %{y:.4f}<br>Fig. 11(a), p. 28 · digitalização aproximada<extra>%{fullData.name}</extra>",
        })
    return traces


def overlay_layout(lf, original_layout, threshold, fraction):
    return {
        "title": {"text": f"DL - Interferência - LF {lf}% (CDF) + referência Huawei indoor", "x": .02, "y": .98},
        "xaxis.title.text": "Potência recebida / de interferência (dBm)",
        "yaxis.range": [0, 1], "width": 1250, "height": 880,
        "margin": {"l": 80, "r": 35, "t": 190, "b": 160},
        "legend": {"orientation": "h", "yanchor": "bottom", "y": 1.02,
                   "xanchor": "left", "x": 0, "font": {"size": 11}},
        "shapes": original_layout.get("shapes", []) + [
            {"type": "line", "xref": "x", "x0": threshold, "x1": threshold,
             "yref": "paper", "y0": 0, "y1": 1, "line": {"color": "#555555", "dash": "dash", "width": 1}},
            {"type": "line", "xref": "paper", "x0": 0, "x1": 1,
             "yref": "y", "y0": .75, "y1": .75, "line": {"color": "#999999", "dash": "dot", "width": 1}},
        ],
        "annotations": original_layout.get("annotations", []) + [
            {"x": threshold, "y": fraction, "xref": "x", "yref": "y", "showarrow": True,
             "ax": -135, "ay": -55, "arrowcolor": "#111111", "arrowwidth": 1.5,
             "text": "Huawei indoor: ≈75%<br>abaixo de −60 dBm/80 MHz", "bgcolor": "rgba(255,255,255,0.92)",
             "font": {"color": "#111111", "size": 12}},
            {"x": 0, "y": -.17, "xref": "paper", "yref": "paper", "xanchor": "left", "yanchor": "top",
             "showarrow": False, "align": "left", "font": {"size": 11, "color": "#555555"},
             "text": "Referência: ECC PT1(23)205, Fig. 11(a), p. 28. Curvas digitalizadas da imagem; não são amostras originais.<br>"
                     "A mesma referência publicada é usada nos três LFs. PRx não inclui ganho/body loss do UE; populações e ganhos diferem do SHARC.<br>"
                     "PS (sinal útil) e PI (intercelular no UE) estão disponíveis na legenda; o marco de ≈75% corresponde a PRx."},
        ],
    }


def injection(div_id, traces, updates, threshold, fraction):
    # Wait for the original Plotly.newPlot to finish; retain every original trace.
    marker = {"type": "scatter", "mode": "markers", "name": "Huawei - marco de detecção",
              "x": [threshold], "y": [fraction], "showlegend": False,
              "marker": {"size": 10, "color": "white", "line": {"color": "#111111", "width": 2}},
              "hovertemplate": "Huawei indoor, digitalizado<br>%{x:.1f} dBm/80 MHz<br>CDF: %{y:.3f} (≈75%)<extra></extra>"}
    payload = json.dumps({"id": div_id, "traces": traces+[marker], "updates": updates}, ensure_ascii=False)
    return START + "\n<script>\n" + "const sharcHuaweiReference = " + payload + ";\n" + """
(function () {
  let attempts = 0;
  async function applyReference() {
    const chart = document.getElementById(sharcHuaweiReference.id);
    if (!chart || !chart._fullLayout || !chart.data) {
      if (++attempts < 1000) window.setTimeout(applyReference, 50);
      return;
    }
    if (chart.dataset.huaweiReference) return;
    chart.dataset.huaweiReference = 'pending';
    try {
      await Plotly.addTraces(chart, sharcHuaweiReference.traces);
      await Plotly.relayout(chart, sharcHuaweiReference.updates);
      chart.dataset.huaweiReference = 'ready';
    } catch (error) {
      chart.dataset.huaweiReference = 'error';
      console.error('Unable to add Huawei reference', error);
    }
  }
  if (document.readyState === 'complete') applyReference();
  else window.addEventListener('load', applyReference, {once: true});
})();
""" + "</script>\n" + END + "\n"


def render_preview(traces, curves, output, lf, metadata, show_ue_reference=False):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(12.5, 7.4))
    cdf_at_threshold = {}
    for trace in traces:
        x, y = decode_array(trace["x"]), decode_array(trace["y"])
        if len(x) != len(y) or not len(x) or np.any(np.diff(x) < 0):
            raise ValueError("Source CDF must have sorted x and equally sized x/y")
        n = min(5000, len(x))
        indices = np.unique(np.linspace(0, len(x)-1, n, dtype=int))
        line = trace.get("line", {})
        dash = {"solid": "-", "dash": "--", "dot": ":", "dashdot": "-."}.get(line.get("dash"), "-")
        ax.plot(x[indices], y[indices], color=line.get("color"), linestyle=dash,
                linewidth=1.4, label=trace["name"])
        i = int(np.searchsorted(x, -60, side="right"))
        cdf_at_threshold[trace["name"]] = float(y[i-1]) if i else 0.
    for key, (name, color, dash) in STYLES.items():
        if key != "imt_total_over_air_prx" and not show_ue_reference:
            continue
        points = curves[key]
        ax.plot(points[:, 0], points[:, 1], color=color,
                linestyle={"solid": "-", "dash": "--", "dashdot": "-."}[dash],
                linewidth=2.6, label=name)
    threshold = metadata["threshold_dbm"]
    fraction = float(np.interp(threshold, curves["imt_total_over_air_prx"][:, 0], curves["imt_total_over_air_prx"][:, 1]))
    ax.axvline(threshold, color="#666666", linestyle="--", linewidth=1)
    ax.axhline(.75, color="#AAAAAA", linestyle=":", linewidth=1)
    ax.plot(threshold, fraction, "o", markerfacecolor="white", markeredgecolor="black", markersize=7)
    ax.annotate("Huawei indoor: ≈75%\nabaixo de −60 dBm/80 MHz", (threshold, fraction),
                xytext=(-145, 23), textcoords="offset points", fontsize=10,
                arrowprops={"arrowstyle": "->"}, bbox={"facecolor": "white", "edgecolor": "none", "alpha": .95})
    ax.set(xlabel="Potência recebida / de interferência (dBm)", ylabel="CDF", ylim=(0, 1), xlim=(-160, 0))
    ax.set_xticks(np.arange(-160, 1, 20))
    ax.grid(color="#E2E7ED")
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    fig.suptitle(f"DL - Interferência - LF {lf}% + referência Huawei indoor", x=.055, ha="left", fontsize=14)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=3, fontsize=8.7, frameon=False)
    fig.text(.055, .035,
             "ECC PT1(23)205, Fig. 11(a), p. 28 · digitalização aproximada · mesma referência nos três LFs.\n"
             "PRx: potência total IMT no local do RLAN, sem ganho/body loss do UE. Populações e ganhos diferem do SHARC.\n"
             "As seis séries SHARC foram mantidas. PS e PI publicados podem ser ativados na legenda do HTML.",
             fontsize=9, color="#555555", linespacing=1.5)
    fig.subplots_adjust(left=.085, right=.98, bottom=.20, top=.79)
    fig.savefig(output, dpi=150, facecolor="white")
    plt.close(fig)
    return cdf_at_threshold


def add_reference(campaign, lf, *, preview=True, show_ue_reference=False):
    output = BASE / "campaigns" / campaign / "output"
    source = output / f"DL_interf_LF{lf}_cdf.html"
    original = source.read_bytes()
    html = original.decode("utf-8")
    if START in html or "</body>" not in html:
        raise ValueError("Source must be an original standalone CDF HTML")
    div_id, traces, layout = read_plot(html)
    curves, metadata = load_reference()
    fraction = float(np.interp(-60, curves["imt_total_over_air_prx"][:, 0], curves["imt_total_over_air_prx"][:, 1]))
    extra = injection(div_id, reference_traces(curves, show_ue_reference),
                      overlay_layout(lf, layout, -60, fraction), -60, fraction)
    combined = html.replace("</body>", extra+"</body>", 1)
    destination = source.with_name(source.stem+"_huawei.html")
    destination.write_text(combined, encoding="utf-8", newline="")
    # Removing the inserted block must recover the original HTML byte for byte.
    assert combined.replace(extra, "", 1).encode("utf-8") == original
    assert source.read_bytes() == original
    report = {"campaign": campaign, "load_factor_pct": lf, "original_html": str(source),
              "comparison_html": str(destination), "original_sha256": hashlib.sha256(original).hexdigest(),
              "original_traces_preserved": [trace["name"] for trace in traces],
              "reference": metadata, "reference_cdf_at_minus60_dbm": fraction,
              "ue_reference_visible_by_default": show_ue_reference}
    if preview:
        png = destination.with_suffix(".png")
        report["source_cdf_at_minus60_dbm"] = render_preview(traces, curves, png, lf, metadata, show_ue_reference)
        report["preview_png"] = str(png)
    destination.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"html": str(destination), "source_traces_preserved": len(traces),
                      "huawei_cdf_at_minus60_dbm": fraction}, ensure_ascii=False), flush=True)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", default="HUAWEI")
    parser.add_argument("--lf", nargs="+", type=int, choices=(20, 50, 90), default=(20, 50, 90))
    parser.add_argument("--no-preview", action="store_true")
    parser.add_argument("--show-ue-reference", action="store_true", help="Show published wanted PS and intercell PI curves initially")
    args = parser.parse_args()
    for lf in args.lf:
        add_reference(args.campaign, lf, preview=not args.no_preview, show_ue_reference=args.show_ue_reference)
