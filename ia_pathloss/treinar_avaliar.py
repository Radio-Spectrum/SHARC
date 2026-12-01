"""Treina o fluxo com os primeiros N snapshots e compara com o SHARC nos snapshots restantes.

Divisao (por snapshot, nunca por enlace):
    treino = snapshots [0, n_treino)          (90 % treino / 10 % validacao para parada antecipada)
    teste  = snapshots [n_treino, n_total)    -> a IA gera um path loss para cada posicao do teste

Medidas (IA vs SHARC, no conjunto de teste):
  - W1   : distancia de Wasserstein-1 entre as CDFs [dB] = area entre as duas CDFs, ou seja,
           o deslocamento medio (em dB) para transformar uma distribuicao na outra. MEDIDA PRINCIPAL.
  - KS   : maior distancia vertical entre as CDFs (0 = iguais, 1 = disjuntas).
  - dPx  : erro do percentil x [dB] (P0,1, P1, P5, P50, P95, P99, P99,9). As caudas importam: o P1-P5 do
           path loss e o que domina a interferencia agregada.
  - W1 condicional: W1 medio por faixa de distancia (5 faixas de mesma populacao) -> verifica se a
           IA acerta a distribuicao NA posicao certa, e nao so a distribuicao global.
  - PIT  : u = F_IA(PL_SHARC | x, y) deve ser Uniforme(0,1) se a IA estiver calibrada; KS(u, U).
Referencias:
  - "piso Monte Carlo": as mesmas medidas entre SHARC-treino e SHARC-teste. E o erro de se
    comparar duas rodadas independentes do proprio SHARC; a IA nao tem como ficar abaixo disso.
  - "log-distancia + sombreamento gaussiano": modelo classico PL = a + b log10(d) + N(0, s^2),
    ajustado no mesmo treino. Mostra o que o fluxo ganha sobre um modelo parametrico simples.
"""
import argparse
import json
import os
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402
from scipy import stats  # noqa: E402

from fluxo import FluxoCondicional, Normalizador  # noqa: E402

PERCENTIS = [0.1, 1, 5, 50, 95, 99, 99.9]
COR = {"SHARC": "#1f4e79", "IA": "#d1495b", "Gauss": "#8c8c8c", "treino": "#1f4e79"}


def medidas(a, b):
    pa, pb = np.percentile(a, PERCENTIS), np.percentile(b, PERCENTIS)
    return {
        "W1_dB": float(stats.wasserstein_distance(a, b)),
        "KS": float(stats.ks_2samp(a, b).statistic),
        **{f"dP{p}_dB": float(x - y) for p, x, y in zip(PERCENTIS, pa, pb)},
    }


def w1_condicional(dist, ref, gen, bordas):
    vals = []
    for lo, hi in zip(bordas[:-1], bordas[1:]):
        m = (dist >= lo) & (dist < hi)
        vals.append(stats.wasserstein_distance(ref[m], gen[m]))
    return float(np.mean(vals)), vals


def treinar(modelo, cond, y, cond_val, y_val, epocas_max=200, lote=2048, paciencia=12, semente=0):
    torch.manual_seed(semente)
    opt = torch.optim.Adam(modelo.parameters(), lr=3e-3)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, factor=0.5, patience=4)
    melhor, estado, sem_melhora, hist = np.inf, None, 0, []
    n = len(y)
    for ep in range(epocas_max):
        modelo.train()
        perm = torch.randperm(n)
        for i in range(0, n, lote):
            idx = perm[i:i + lote]
            loss = -modelo.log_prob(y[idx], cond[idx]).mean()
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(modelo.parameters(), 5.0)
            opt.step()
        modelo.eval()
        with torch.no_grad():
            nll_val = float(-modelo.log_prob(y_val, cond_val).mean())
        sched.step(nll_val)
        hist.append(nll_val)
        if nll_val < melhor - 1e-4:
            melhor, sem_melhora = nll_val, 0
            estado = {k: v.clone() for k, v in modelo.state_dict().items()}
        else:
            sem_melhora += 1
            if sem_melhora >= paciencia:
                break
    modelo.load_state_dict(estado)
    return hist


def rodar(nome, dados, n_treino, saida, inicio_teste=None, graficos=True, semente=0):
    snap, dx, dy, pl = dados["snap"], dados["dx"], dados["dy"], dados["pl"]
    n_total = int(dados["n_snapshots"])
    dist = np.hypot(dx, dy)

    inicio_teste = n_treino if inicio_teste is None else inicio_teste
    tr = snap < n_treino
    te = snap >= inicio_teste  # teste fixo, mesmo quando o treino e menor
    val = tr & (snap >= int(0.9 * n_treino))
    fit = tr & ~val

    norm = Normalizador(dx[tr], dy[tr], pl[tr])
    modelo = FluxoCondicional()
    n_par = sum(p.numel() for p in modelo.parameters())

    t0 = time.perf_counter()
    hist = treinar(modelo, norm.cond(dx[fit], dy[fit]), norm.y(pl[fit]),
                   norm.cond(dx[val], dy[val]), norm.y(pl[val]), semente=semente)
    t_treino = time.perf_counter() - t0

    # geracao: um path loss para cada posicao dos snapshots de teste
    c_te = norm.cond(dx[te], dy[te])
    g = torch.Generator().manual_seed(1234 + semente)
    t0 = time.perf_counter()
    pl_ia = norm.pl(modelo.amostrar(c_te, g))
    t_ger = time.perf_counter() - t0
    with torch.no_grad():
        pit = modelo.cdf(norm.y(pl[te]), c_te).numpy()
        nll_te = float(-modelo.log_prob(norm.y(pl[te]), c_te).mean()) + np.log(norm.pl_sd)

    # baseline classico: log-distancia + sombreamento gaussiano
    b, a = np.polyfit(np.log10(dist[tr]), pl[tr], 1)
    s = float(np.std(pl[tr] - (a + b * np.log10(dist[tr]))))
    rng = np.random.default_rng(1234 + semente)
    pl_gauss = a + b * np.log10(dist[te]) + rng.normal(0, s, te.sum())
    nll_gauss = float(np.mean(-stats.norm.logpdf(pl[te], a + b * np.log10(dist[te]), s)))

    bordas = np.percentile(dist[te], np.linspace(0, 100, 6))
    bordas[-1] += 1e-3
    ref = pl[te]
    # piso Monte Carlo condicional: SHARC-treino vs SHARC-teste por faixa
    piso_cond = []
    for lo, hi in zip(bordas[:-1], bordas[1:]):
        piso_cond.append(stats.wasserstein_distance(
            pl[tr & (dist >= lo) & (dist < hi)], ref[(dist[te] >= lo) & (dist[te] < hi)]))

    res = {
        "cenario": nome,
        "n_snapshots_treino": n_treino,
        "n_snapshots_teste": n_total - inicio_teste,
        "n_enlaces_treino": int(tr.sum()),
        "n_enlaces_teste": int(te.sum()),
        "parametros_modelo": n_par,
        "epocas": len(hist),
        "tempo_treino_s": t_treino,
        "IA": medidas(pl_ia, ref),
        "Gauss": medidas(pl_gauss, ref),
        "piso_MC": medidas(pl[tr], ref),
        "W1_condicional_dB": {
            "IA": w1_condicional(dist[te], ref, pl_ia, bordas)[0],
            "Gauss": w1_condicional(dist[te], ref, pl_gauss, bordas)[0],
            "piso_MC": float(np.mean(piso_cond)),
        },
        "PIT_KS": float(stats.kstest(pit, "uniform").statistic),
        "NLL_teste_dB": {"IA": nll_te, "Gauss": nll_gauss},
        "tempo": {
            "SHARC_path_loss_s": float(dados["t_path_loss"]) * (n_total - inicio_teste) / n_total,
            "SHARC_snapshot_completo_s": float(dados["t_total"]) * (n_total - inicio_teste) / n_total,
            "IA_geracao_s": t_ger,
        },
    }

    if graficos:
        # guarda o que a analise de confianca (confianca.py) precisa, sem retreinar
        np.savez_compressed(os.path.join(saida, f"{nome}_amostras.npz"),
                            te=te, pl_ia=pl_ia.astype(np.float32),
                            pl_gauss=pl_gauss.astype(np.float32), pit=pit.astype(np.float32),
                            n_treino=n_treino, inicio_teste=inicio_teste)
        torch.save(modelo.state_dict(), os.path.join(saida, f"{nome}_fluxo.pt"))
        _graficos(nome, saida, dist, pl, tr, te, pl_ia, pl_gauss, pit, bordas, res)
    return res


def _cdf(ax, x, **kw):
    x = np.sort(x)
    ax.plot(x, np.arange(1, len(x) + 1) / len(x), **kw)


def _graficos(nome, saida, dist, pl, tr, te, pl_ia, pl_gauss, pit, bordas, res):
    ref = pl[te]
    fig, axs = plt.subplots(2, 2, figsize=(12, 9))
    fig.suptitle(
        f"{nome}: SHARC ({res['n_snapshots_teste']} snapshots de teste) vs IA "
        f"(treinada com {res['n_snapshots_treino']})", fontsize=12)

    ax = axs[0, 0]
    _cdf(ax, ref, color=COR["SHARC"], lw=2.2, label="SHARC (teste)")
    _cdf(ax, pl_ia, color=COR["IA"], lw=1.6, ls="--", label="IA (fluxo) nas mesmas posicoes")
    _cdf(ax, pl_gauss, color=COR["Gauss"], lw=1.2, ls=":", label="log-dist. + sombreamento gaussiano")
    m = res["IA"]
    ax.set_title(f"CDF do path loss — IA: W1 = {m['W1_dB']:.2f} dB, KS = {m['KS']:.3f}")
    ax.set_xlabel("Path loss [dB]")
    ax.set_ylabel("CDF")
    ax.grid(alpha=.3)
    ax.legend(fontsize=8, loc="lower right")

    ax = axs[0, 1]
    _cdf(ax, ref, color=COR["SHARC"], lw=2.2, label="SHARC (teste)")
    _cdf(ax, pl_ia, color=COR["IA"], lw=1.6, ls="--", label="IA (fluxo)")
    _cdf(ax, pl_gauss, color=COR["Gauss"], lw=1.2, ls=":", label="log-dist. + gaussiano")
    ax.set_yscale("log")
    ax.set_ylim(1e-4, 1)
    ax.set_xlim(None, np.percentile(ref, 50))
    ax.set_title(f"Cauda inferior (maior interferencia): erro P1 = {m['dP1_dB']:+.2f} dB, "
                 f"P0,1 = {m['dP0.1_dB']:+.2f} dB")
    ax.set_xlabel("Path loss [dB]")
    ax.set_ylabel("CDF (escala log)")
    ax.grid(alpha=.3, which="both")
    ax.legend(fontsize=8, loc="lower right")

    ax = axs[1, 0]
    cores = plt.cm.viridis(np.linspace(0, .9, len(bordas) - 1))
    for i, (lo, hi) in enumerate(zip(bordas[:-1], bordas[1:])):
        if i % 2:
            continue
        mm = (dist[te] >= lo) & (dist[te] < hi)
        _cdf(ax, ref[mm], color=cores[i], lw=2.2, label=f"SHARC {lo:.0f}-{hi:.0f} m")
        _cdf(ax, pl_ia[mm], color=cores[i], lw=1.4, ls="--", label=f"IA {lo:.0f}-{hi:.0f} m")
    ax.set_title(f"CDF por faixa de distancia — W1 condicional IA = "
                 f"{res['W1_condicional_dB']['IA']:.2f} dB")
    ax.set_xlabel("Path loss [dB]")
    ax.set_ylabel("CDF")
    ax.grid(alpha=.3)
    ax.legend(fontsize=7, loc="lower right")

    ax = axs[1, 1]
    sub = np.random.default_rng(0).choice(te.sum(), min(4000, te.sum()), replace=False)
    ax.scatter(dist[te][sub], ref[sub], s=3, alpha=.35, color=COR["SHARC"], label="SHARC")
    ax.scatter(dist[te][sub], pl_ia[sub], s=3, alpha=.35, color=COR["IA"], label="IA")
    ax.set_xscale("log")
    ax.set_title(f"Path loss x distancia (amostra) — calibracao PIT KS = {res['PIT_KS']:.3f}")
    ax.set_xlabel("Distancia 2D [m]")
    ax.set_ylabel("Path loss [dB]")
    ax.grid(alpha=.3, which="both")
    ax.legend(fontsize=8, markerscale=4)

    fig.tight_layout()
    fig.savefig(os.path.join(saida, f"{nome}_cdf.png"), dpi=130)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dados", default="ia_pathloss/saida/dados")
    ap.add_argument("--saida", default="ia_pathloss/saida/resultados")
    ap.add_argument("--n-treino", type=int, default=3000)
    ap.add_argument("--varredura", default="300,1000,3000",
                    help="numeros de snapshots de treino para a curva de aprendizado ('' desliga)")
    ap.add_argument("--cenarios", default="S1_UMa_macro,S2_UMi_hotspot,S3_P452_BS_ES")
    args = ap.parse_args()
    torch.set_num_threads(max(1, os.cpu_count() // 2))
    os.makedirs(args.saida, exist_ok=True)

    todos = {}
    for nome in args.cenarios.split(","):
        dados = dict(np.load(os.path.join(args.dados, f"{nome}.npz")))
        print(f"== {nome}", flush=True)
        r = rodar(nome, dados, args.n_treino, args.saida)
        todos[nome] = {"principal": r, "varredura": {}}
        print(json.dumps(r, indent=1), flush=True)
        for n in [int(v) for v in args.varredura.split(",") if v]:
            if n == args.n_treino:
                todos[nome]["varredura"][n] = r
                continue
            rv = rodar(nome, dados, n, args.saida, inicio_teste=args.n_treino, graficos=False)
            todos[nome]["varredura"][n] = rv
            print(f"   varredura n_treino={n}: W1 IA {rv['IA']['W1_dB']:.3f} dB, "
                  f"W1 cond {rv['W1_condicional_dB']['IA']:.3f} dB", flush=True)
    arq = os.path.join(args.saida, "resultados.json")
    anteriores = json.load(open(arq)) if os.path.exists(arq) else {}
    anteriores.update(todos)  # acumula cenarios rodados em chamadas separadas
    with open(arq, "w") as f:
        json.dump(anteriores, f, indent=1)


if __name__ == "__main__":
    main()
