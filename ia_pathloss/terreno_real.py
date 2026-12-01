"""Teste em terreno real: P.452 sobre o perfil SRTM de cada enlace, em volta do ROEN (Eusebio, CE).

O SHARC so usa terreno real na base de dados de BSs, com o P.452 calculado uma vez por BS antes
da simulacao. Aqui o mesmo calculo (PropagationClearAir com terrain_d/terrain_h, como em
ParametersDatabase.compute_terrain) e feito por enlace e por snapshot, com BSs em posicoes
aleatorias, p aleatorio e clutter P.2108: e o caso em que o modelo de propagacao depende do lugar.

    gerar   : simula snapshots [ini, fim) e salva (x, y, d, PL, tempos)
    avaliar : treina com os primeiros n_treino snapshots e compara com o resto

Uso (da raiz do repositorio):
    .venv-ia/bin/python ia_pathloss/terreno_real.py gerar 0 1000
    .venv-ia/bin/python ia_pathloss/terreno_real.py avaliar --n-treino 900
"""
import argparse
import copy
import glob
import json
import os
import time

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(AQUI, "saida", "terreno")
RASTER = os.path.join(SAIDA, "roen_srtm_50m.tif")
LAT0, LON0 = -3.87350, -38.42216          # ROEN, estacao terrena (vitima)
N_BS, R_MIN, R_MAX = 57, 1.0, 24.0       # BSs por snapshot, anel em km
F_GHZ, PASSO_M = 3.5, 100.0


def _km_para_geo(x, y):
    return LAT0 + y / 111.32, LON0 + x / (111.32 * np.cos(np.radians(LAT0)))


def gerar(ini, fim):
    from sharc.parameters.parameters_p452 import ParametersP452
    from sharc.propagation.propagation_clear_air_452 import PropagationClearAir
    from sharc.propagation.real_terrain.grade_raster import GridRaster

    g = GridRaster(RASTER)
    p = ParametersP452()
    p.percentage_p, p.clutter_loss, p.clutter_type = "RANDOM", True, "both_ends"
    p.Hte, p.Hre, p.delta_N, p.N0, p.Dct, p.Dcr = 25.0, 15.0, 60, 352.58, 100.0, 101.0
    p.tx_lat, p.rx_lat = LAT0, LAT0
    cols = {k: [] for k in ("snap", "x", "y", "d", "pl", "t_perfil", "t_p452")}
    for s in range(ini, fim):
        rng = np.random.RandomState(1000 + s)       # um gerador por snapshot: reproduzivel
        n = 0
        while n < N_BS:
            r = np.sqrt(rng.uniform(R_MIN ** 2, R_MAX ** 2))
            az = rng.uniform(0, 2 * np.pi)
            x, y = r * np.sin(az), r * np.cos(az)
            lat, lon = _km_para_geo(x, y)
            if np.nan_to_num(g.sample(np.array([lat]), np.array([lon])))[0] < 1.0:
                continue                             # BS no mar: sorteia de novo
            t0 = time.perf_counter()
            m = max(5, int(np.ceil(r * 1000 / PASSO_M)) + 1)
            h = np.maximum(np.nan_to_num(g.sample(np.linspace(lat, LAT0, m), np.linspace(lon, LON0, m))), 0.0)
            t1 = time.perf_counter()
            q = copy.copy(p)
            q.terrain_d, q.terrain_h = np.linspace(0, r, m), h   # indice 0 = BS (transmissor)
            pl = PropagationClearAir(rng, q).get_loss(
                np.array([r]), np.array([F_GHZ]), np.array([False]),
                np.array([0.0]), np.array([0.0]), np.array([0.0]))
            t2 = time.perf_counter()
            for k, v in zip(cols, (s, x, y, r, float(np.ravel(pl)[0]), t1 - t0, t2 - t1)):
                cols[k].append(v)
            n += 1
        if (s - ini + 1) % 100 == 0:
            print(f"snapshots {ini}-{fim}: {s + 1}", flush=True)
    os.makedirs(SAIDA, exist_ok=True)
    np.savez_compressed(os.path.join(SAIDA, f"dados_{ini:05d}_{fim:05d}.npz"),
                        **{k: np.asarray(v) for k, v in cols.items()})


def _carregar():
    partes = [dict(np.load(f)) for f in sorted(glob.glob(os.path.join(SAIDA, "dados_*.npz")))]
    return {k: np.concatenate([q[k] for q in partes]) for k in partes[0]}


def avaliar(n_treino):
    import torch
    from scipy import stats
    from sharc.ia.flow import ConditionalFlow, Standardizer, train_flow
    from sharc.ia.path_loss_surrogate import compare

    torch.set_num_threads(max(1, os.cpu_count() // 2))
    D = _carregar()
    snap, x, y, d, pl = D["snap"], D["x"], D["y"], D["d"], D["pl"]
    n_total = int(snap.max()) + 1
    tr, te = snap < n_treino, snap >= n_treino
    val = tr & (snap >= int(0.9 * n_treino))
    fit = tr & ~val
    base = [x, y, np.log10(d), np.sin(np.arctan2(x, y)), np.cos(np.arctan2(x, y))]
    fourier = []
    for periodo in (48, 24, 12, 6):           # escolhidos pela NLL de validacao
        for a in (x, y, (x + y) / np.sqrt(2), (x - y) / np.sqrt(2)):
            fourier += [np.sin(2 * np.pi * a / periodo), np.cos(2 * np.pi * a / periodo)]
    entradas = {   # nome: (entradas, neuronios ocultos)
        "distancia": (np.log10(d)[:, None], 64),
        "posicao": (np.stack(base, 1), 64),
        "posicao_fourier": (np.stack(base + fourier, 1), 128),
    }
    res = {"n_snapshots": n_total, "n_treino": n_treino, "enlaces_teste": int(te.sum()),
           "tempo_tradicional_por_enlace_ms": 1e3 * float(np.mean(D["t_perfil"] + D["t_p452"])),
           "tempo_p452_por_enlace_ms": 1e3 * float(np.mean(D["t_p452"]))}
    amostras = {}
    for nome, (X, oculta) in entradas.items():
        std = Standardizer(X[fit], pl[fit])
        torch.manual_seed(0)
        flow = ConditionalFlow(std.n_features, hidden=oculta)
        t0 = time.perf_counter()
        hist = train_flow(flow, std.cond(X[fit]), std.y(pl[fit]), std.cond(X[val]), std.y(pl[val]),
                          max_epochs=300, patience=15, batch_size=2048, learning_rate=3e-3, seed=0)
        t_treino = time.perf_counter() - t0
        t0 = time.perf_counter()
        gen = std.target(flow.sample(std.cond(X[te]), torch.Generator().manual_seed(1)))
        t_ger = time.perf_counter() - t0
        amostras[nome] = gen
        r = compare(gen, pl[te])
        r.update(treino_s=t_treino, epocas=len(hist), geracao_por_enlace_ms=1e3 * t_ger / te.sum(),
                 nll_validacao=float(min(hist)), pesos=sum(q.numel() for q in flow.parameters()))
        res[f"IA_{nome}"] = r
    # mesma regiao? erro medio por celula de 3 km (so celulas com >= 200 enlaces de teste)
    cel = (np.floor(x / 3).astype(int) * 1000 + np.floor(y / 3).astype(int))
    for nome, gen in amostras.items():
        erros, w1s = [], []
        for c in np.unique(cel[te]):
            m = cel[te] == c
            if m.sum() >= 200:
                erros.append(gen[m].mean() - pl[te][m].mean())
                w1s.append(stats.wasserstein_distance(gen[m], pl[te][m]))
        res[f"IA_{nome}"]["erro_medio_por_celula_rms_dB"] = float(np.sqrt(np.mean(np.square(erros))))
        res[f"IA_{nome}"]["W1_medio_por_celula_dB"] = float(np.mean(w1s))
    # piso: SHARC (treino) x SHARC (teste) por celula
    w1s = []
    for c in np.unique(cel[te]):
        a, b = pl[tr & (cel == c)], pl[te & (cel == c)]
        if len(b) >= 200 and len(a) >= 50:
            w1s.append(stats.wasserstein_distance(a, b))
    res["piso_W1_medio_por_celula_dB"] = float(np.mean(w1s))
    res["piso_global"] = compare(np.random.default_rng(0).choice(pl[tr], te.sum()), pl[te])
    with open(os.path.join(SAIDA, "resultado_terreno.json"), "w") as f:
        json.dump(res, f, indent=1)
    np.savez_compressed(os.path.join(SAIDA, "amostras_ia.npz"), te=te, **amostras)
    print(json.dumps(res, indent=1))
    _figura(x, y, pl, te, amostras, cel)


def _figura(x, y, pl, te, amostras, cel):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from sharc.propagation.real_terrain.grade_raster import GridRaster

    plt.rcParams.update({"font.size": 15, "axes.titlesize": 16, "figure.facecolor": "#F7F5F0",
                         "axes.facecolor": "#F7F5F0"})
    fig, axs = plt.subplots(1, 3, figsize=(19.2, 6.4), dpi=100)
    ax = axs[0]
    for v, kw in [(pl[te], dict(color="#1F4E79", lw=3, label="SHARC P.452 + terreno")),
                  (amostras["posicao_fourier"], dict(color="#D1495B", lw=2.2, ls="--", label="IA com posição")),
                  (amostras["distancia"], dict(color="#8A8F98", lw=2, ls=":", label="IA só com distância"))]:
        s = np.sort(v)
        ax.plot(s, np.arange(1, len(s) + 1) / len(s), **kw)
    ax.set_xlabel("Path loss [dB]"); ax.set_ylabel("CDF"); ax.grid(alpha=.3); ax.legend(frameon=False, loc="lower right")
    ax.set_title("CDF global (teste)", loc="left")

    g = GridRaster(RASTER)
    xs = np.linspace(-24, 24, 200)
    X, Y = np.meshgrid(xs, xs)
    lat, lon = _km_para_geo(X.ravel(), Y.ravel())
    H = np.maximum(np.nan_to_num(g.sample(lat, lon)), 0).reshape(X.shape)
    for ax, nome, tit in [(axs[1], "distancia", "Só distância"), (axs[2], "posicao_fourier", "Com posição")]:
        ax.contourf(X, Y, H, levels=[0, 1, 50, 100, 200, 400, 800], cmap="Greys", alpha=.55)
        cx, cy, ce = [], [], []
        for c in np.unique(cel[te]):
            m = cel[te] == c
            if m.sum() >= 200:
                cx.append(x[te][m].mean()); cy.append(y[te][m].mean())
                ce.append(amostras[nome][m].mean() - pl[te][m].mean())
        sc = ax.scatter(cx, cy, c=ce, cmap="RdBu_r", vmin=-6, vmax=6, s=150, marker="s", edgecolors="none")
        ax.plot(0, 0, "k*", ms=18)
        ax.set_aspect("equal"); ax.set_xlim(-25, 25); ax.set_ylim(-25, 25)
        ax.set_xlabel("x [km] (leste)"); ax.set_ylabel("y [km] (norte)")
        ax.set_title(f"{tit} · erro médio por célula", loc="left")
    fig.colorbar(sc, ax=axs[1:], shrink=.85, label="IA − SHARC [dB]")
    fig.savefig(os.path.join(SAIDA, "terreno_real.png"), facecolor="#F7F5F0", bbox_inches="tight")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("gerar"); a.add_argument("ini", type=int); a.add_argument("fim", type=int)
    b = sub.add_parser("avaliar"); b.add_argument("--n-treino", type=int, default=900)
    args = ap.parse_args()
    gerar(args.ini, args.fim) if args.cmd == "gerar" else avaliar(args.n_treino)
