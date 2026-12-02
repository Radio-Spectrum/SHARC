"""Plot individual interfering Wi-Fi Tx/Rx powers against physical distance.

Example, from sharc/:
    python plot_interference_distance.py <run>/interference_by_distance.csv.gz

The CSV contains every positive undesired Wi-Fi contribution at the actual
receivers used for SINR. Large files are read in chunks. A reproducible random
sample per environment limits the displayed points; the original CSV is intact.
"""

import argparse
import json
from pathlib import Path
import textwrap

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


ENVIRONMENT_STYLE = {
    "same_building_same_floor": ("Mesmo prédio e andar", "#B23C39", "o"),
    "same_building_different_floor": ("Mesmo prédio, outro andar", "#227A54", "^"),
    "different_buildings": ("Prédios diferentes", "#2874A6", "s"),
    "indoor_to_outdoor": ("Interior → exterior", "#9B6A15", "v"),
    "outdoor_to_indoor": ("Exterior → interior", "#8056A2", "D"),
    "outdoor_to_outdoor": ("Exterior → exterior", "#487D83", "P"),
    "unclassified": ("Ambiente não identificado", "#777777", "x"),
}


def load_samples(path, max_points=5000, distance="3d", seed=101):
    """Uniform priority sample within each environment, with exact row totals."""
    if max_points <= 0 or distance not in ("2d", "3d"):
        raise ValueError("max_points must be positive and distance must be 2d or 3d")
    column = f"distance_{distance}_m"
    columns = [column, "interference_mw", "interference_dbm", "environment"]
    samples, statistics = {}, {}
    rng = np.random.default_rng(seed)
    for chunk in pd.read_csv(path, usecols=columns, chunksize=100000):
        for environment, frame in chunk.groupby("environment", sort=True):
            if environment not in ENVIRONMENT_STYLE:
                raise ValueError(f"Unknown environment: {environment}")
            x = frame[column].to_numpy(dtype=float)
            power = frame["interference_mw"].to_numpy(dtype=float)
            dbm = frame["interference_dbm"].to_numpy(dtype=float)
            if (not np.isfinite(x).all() or np.any(x < 0) or
                    not np.isfinite(power).all() or np.any(power <= 0) or
                    not np.isfinite(dbm).all() or
                    not np.allclose(dbm, 10 * np.log10(power), atol=1e-9, rtol=1e-9)):
                raise ValueError("Distance CSV contains invalid distances or powers")
            stat = statistics.setdefault(environment, {
                "pair_samples": 0, "sum_interference_mw": 0.,
                "zero_distance_samples": 0,
            })
            stat["pair_samples"] += len(x)
            stat["sum_interference_mw"] += float(power.sum())
            stat["zero_distance_samples"] += int(np.count_nonzero(x == 0))
            positive = x > 0
            candidates = np.column_stack((rng.random(np.count_nonzero(positive)),
                                          x[positive], dbm[positive]))
            if environment in samples:
                candidates = np.concatenate((samples[environment], candidates))
            if len(candidates) > max_points:
                selected = np.argpartition(candidates[:, 0], max_points - 1)[:max_points]
                candidates = candidates[selected]
            samples[environment] = candidates
    for environment, stat in statistics.items():
        stat["plotted_samples"] = len(samples[environment])
        stat["mean_pair_interference_dbm"] = float(
            10 * np.log10(stat["sum_interference_mw"] / stat["pair_samples"]))
    return samples, statistics


def create_plot(paths, output_directory, *, labels=None, max_points=5000, distance="3d"):
    if labels is not None and len(labels) != len(paths):
        raise ValueError("Provide one label per input CSV")
    datasets = [load_samples(path, max_points, distance) for path in paths]
    if not any(len(points) for samples, _ in datasets for points in samples.values()):
        raise ValueError("No positive-distance Wi-Fi contributions to plot")
    labels = labels or [Path(path).parent.parent.name for path in paths]
    fig, axes = plt.subplots(1, len(paths), squeeze=False, sharex=True, sharey=True,
                             figsize=(7 * len(paths), 6.2))
    present, report = set(), []
    for ax, path, label, (samples, statistics) in zip(axes[0], paths, labels, datasets):
        # Draw the dense inter-building cloud first so rare indoor cases remain visible.
        for environment in reversed(ENVIRONMENT_STYLE):
            points = samples.get(environment)
            if points is None or not len(points):
                continue
            name, color, marker = ENVIRONMENT_STYLE[environment]
            ax.scatter(points[:, 1], points[:, 2], s=9, alpha=.3,
                       color=color, marker=marker, linewidths=.6 if marker == "x" else 0,
                       rasterized=True, label=name)
            present.add(environment)
        n = sum(stat["pair_samples"] for stat in statistics.values())
        shown = sum(stat["plotted_samples"] for stat in statistics.values())
        ax.set_title(f"{label}\n{n:,} pares observados · {shown:,} pontos exibidos".replace(",", "."),
                     fontsize=11, pad=12)
        ax.set_xscale("log")
        ax.set_xlabel(f"Distância {distance.upper()} entre transmissor e receptor (m) · escala log")
        ax.grid(color="#DBE2E7", alpha=.7)
        ax.set_axisbelow(True)
        ax.spines[["top", "right"]].set_visible(False)
        report.append({"source": str(Path(path).resolve()), "label": label,
                       "distance": distance, "environments": statistics})
    axes[0, 0].set_ylabel("Potência interferente recebida de um transmissor (dBm)")
    handles = [plt.Line2D([], [], color=ENVIRONMENT_STYLE[e][1],
                         marker=ENVIRONMENT_STYLE[e][2], linestyle="", markersize=6)
               for e in ENVIRONMENT_STYLE if e in present]
    names = [ENVIRONMENT_STYLE[e][0] for e in ENVIRONMENT_STYLE if e in present]
    fig.suptitle("Interferência intra-Wi-Fi × distância", x=.02, ha="left", fontsize=16)
    fig.legend(handles, names, loc="lower center", bbox_to_anchor=(.5, .12),
               ncol=min(3, len(names)), frameon=False, fontsize=10)
    note = ("Cada ponto é um par interferente em um snapshot; sinal útil e ruído excluídos. "
            "CSV preserva todos os pares positivos. Amostragem por ambiente para exibição: "
            "a densidade de pontos não representa frequência. Distância zero não é exibida na escala log.")
    fig.text(.02, .025, textwrap.fill(note, width=90 * len(paths)),
             fontsize=9, color="#48525B", linespacing=1.5)
    fig.subplots_adjust(left=.09, right=.98, bottom=.25, top=.82, wspace=.09)
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    stem = output_directory / f"interference_vs_distance_{distance}"
    for suffix in (".png", ".pdf"):
        fig.savefig(stem.with_suffix(suffix), dpi=180, facecolor="white")
    plt.close(fig)
    stem.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return stem.with_suffix(".png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="+", type=Path, help="interference_by_distance.csv.gz files")
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--labels", nargs="+")
    parser.add_argument("--max-points", type=int, default=5000, help="Maximum plotted points per environment and file")
    parser.add_argument("--distance", choices=("2d", "3d"), default="3d")
    args = parser.parse_args()
    output = args.out_dir or args.csv[0].parent / "distance_plots"
    print(create_plot(args.csv, output, labels=args.labels, max_points=args.max_points, distance=args.distance))


if __name__ == "__main__":
    main()
