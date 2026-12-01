"""Figuras em formato de slide (16:9, fontes grandes) a partir dos resultados salvos."""
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

SHARC, IA, GAUSS, TXT, GRADE = "#1F4E79", "#D1495B", "#8A8F98", "#2B3340", "#D9D4C7"
FUNDO = "#F7F5F0"
plt.rcParams.update({
    "font.size": 17, "axes.titlesize": 19, "axes.labelsize": 18, "legend.fontsize": 15,
    "axes.edgecolor": TXT, "axes.labelcolor": TXT, "xtick.color": TXT, "ytick.color": TXT,
    "text.color": TXT, "figure.facecolor": FUNDO, "axes.facecolor": FUNDO,
    "font.family": "DejaVu Sans",
})
NOMES = {"S1_UMa_macro": "S1 · UMa, macrocélula", "S2_UMi_hotspot": "S2 · UMi, hotspot",
         "S3_P452_BS_ES": "S3 · P.452 + clutter, BS → estação terrena"}


def cdf(ax, x, **kw):
    x = np.sort(x)
    ax.plot(x, np.arange(1, len(x) + 1) / len(x), **kw)


def fig_cenario(nome, dados, res, saida):
    d = np.load(os.path.join(dados, f"{nome}.npz"))
    am = np.load(os.path.join(res, f"{nome}_amostras.npz"))
    te = am["te"]
    ref, ia, ga = d["pl"][te], am["pl_ia"], am["pl_gauss"]
    fig, axs = plt.subplots(1, 2, figsize=(16.64, 6.6), dpi=100)
    for ax, log in zip(axs, [False, True]):
        cdf(ax, ref, color=SHARC, lw=3.2, label="SHARC (7 mil snapshots)")
        cdf(ax, ia, color=IA, lw=2.4, ls="--", label="IA (fluxo, treino 3 mil)")
        cdf(ax, ga, color=GAUSS, lw=2, ls=":", label="log-dist. + gaussiano")
        ax.grid(color=GRADE, lw=1)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.set_xlabel("Path loss [dB]")
        if log:
            ax.set_yscale("log")
            ax.set_ylim(1e-4, 1)
            ax.set_xlim(np.percentile(ref, 0.005) - 8, np.percentile(ref, 50))
            ax.set_title("Cauda inferior (perda baixa = interferência alta)", loc="left")
            ax.set_ylabel("CDF (escala log)")
        else:
            ax.set_title("CDF completa", loc="left")
            ax.set_ylabel("CDF")
            ax.legend(loc="lower right", frameon=False)
    fig.tight_layout()
    fig.savefig(os.path.join(saida, f"slide_{nome}.png"), facecolor=FUNDO)
    plt.close(fig)


def fig_varredura(res_json, saida):
    todos = json.load(open(res_json))
    fig, ax = plt.subplots(figsize=(9.6, 6.6), dpi=100)
    cores = {"S1_UMa_macro": SHARC, "S2_UMi_hotspot": IA, "S3_P452_BS_ES": "#C98A1B"}
    for nome, r in todos.items():
        v = r["varredura"]
        ns = sorted(int(k) for k in v)
        w = [v[str(n)]["W1_condicional_dB"]["IA"] for n in ns]
        piso = r["principal"]["W1_condicional_dB"]["piso_MC"]
        ax.plot(ns, w, "o-", color=cores[nome], lw=2.6, ms=9, label=NOMES[nome])
        ax.axhline(piso, color=cores[nome], lw=1.4, ls=":")
    ax.set_xscale("log")
    ax.set_xticks([300, 1000, 3000])
    ax.set_xticklabels(["300", "1 000", "3 000"])
    ax.set_xlabel("Snapshots usados no treino")
    ax.set_ylabel("W1 condicional [dB]")
    ax.set_ylim(0, None)
    ax.grid(color=GRADE, lw=1)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.legend(frameon=False, loc="upper right")
    fig.tight_layout()
    fig.savefig(os.path.join(saida, "slide_varredura.png"), facecolor=FUNDO)
    plt.close(fig)


if __name__ == "__main__":
    dados, res = "saida/dados", "saida/resultados"
    saida = os.path.join(res, "slides")
    os.makedirs(saida, exist_ok=True)
    for nome in NOMES:
        if os.path.exists(os.path.join(res, f"{nome}_amostras.npz")):
            fig_cenario(nome, dados, res, saida)
    fig_varredura(os.path.join(res, "resultados.json"), saida)
    print("ok", os.listdir(saida))
