"""Nivel de confianca da IA: a IA e distinguivel de uma nova rodada do SHARC?

Teste de indistinguibilidade (mesmo tamanho de amostra dos dois lados):
    divide os 7 mil snapshots de teste em A = [3000, 6500) e B = [6500, 10000)
    D_IA    = W1( IA nas posicoes de A , SHARC em B )
    D_SHARC = W1( SHARC em A           , SHARC em B )   <- duas rodadas independentes do SHARC
    Delta   = D_IA - D_SHARC
Se Delta ~ 0, a IA esta tao perto do SHARC quanto o proprio SHARC com outra semente.
Intervalo de confianca de 95 % por bootstrap em blocos (reamostra snapshots inteiros, nao
enlaces), B = 300 reamostragens. Idem para o erro de percentil P1 e P0,1.

Tambem: banda DKW (Dvoretzky-Kiefer-Wolfowitz) para o PIT,
    P( sup |F_n - F| > eps ) <= 2 exp(-2 n eps^2)  =>  eps_95 = sqrt( ln(2/0,05) / (2 n) ),
com n = numero de snapshots (conservador) e n = numero de enlaces (otimista).
"""
import json
import os
import sys

import numpy as np

NB = 300


def w1_igual(a, b):
    """W1 entre amostras do mesmo tamanho = media |a_(i) - b_(i)| das estatisticas de ordem."""
    return float(np.mean(np.abs(np.sort(a) - np.sort(b))))


def pct(a, q):
    return np.percentile(a, q)


def main(dados="saida/dados", res="saida/resultados", cenarios=None):
    cenarios = cenarios or ["S1_UMa_macro", "S2_UMi_hotspot", "S3_P452_BS_ES"]
    saida = {}
    for nome in cenarios:
        arq_am = os.path.join(res, f"{nome}_amostras.npz")
        if not os.path.exists(arq_am):
            print(f"{nome}: sem amostras, pulando")
            continue
        d = np.load(os.path.join(dados, f"{nome}.npz"))
        am = np.load(arq_am)
        snap, pl = d["snap"], d["pl"]
        n_total = int(d["n_snapshots"])
        L = int(np.sum(snap == 0))  # enlaces por snapshot (constante nestes cenarios)
        assert len(pl) == n_total * L
        PL = pl.reshape(n_total, L)
        ini = int(am["inicio_teste"])
        IA = np.full_like(PL, np.nan)
        IA[ini:] = am["pl_ia"].reshape(-1, L)

        meio = ini + (n_total - ini) // 2
        A = np.arange(ini, meio)
        Bs = np.arange(meio, meio + len(A))
        rng = np.random.default_rng(7)

        def estat(ia, sa, sb):
            return {
                "W1_IA": w1_igual(ia, sb), "W1_SHARC": w1_igual(sa, sb),
                "dP1_IA": pct(ia, 1) - pct(sb, 1), "dP1_SHARC": pct(sa, 1) - pct(sb, 1),
                "dP01_IA": pct(ia, .1) - pct(sb, .1), "dP01_SHARC": pct(sa, .1) - pct(sb, .1),
            }

        base = estat(IA[A].ravel(), PL[A].ravel(), PL[Bs].ravel())
        boot = {k: [] for k in base}
        for _ in range(NB):
            ia_idx = rng.choice(A, len(A))   # mesmo reamostrador para IA-A e SHARC-A (pareado)
            b_idx = rng.choice(Bs, len(Bs))
            e = estat(IA[ia_idx].ravel(), PL[ia_idx].ravel(), PL[b_idx].ravel())
            for k in e:
                boot[k].append(e[k])
        boot = {k: np.array(v) for k, v in boot.items()}

        def ic(v):
            return [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]

        delta = boot["W1_IA"] - boot["W1_SHARC"]
        n_snap_te = n_total - ini
        n_enl_te = n_snap_te * L
        eps = lambda n: float(np.sqrt(np.log(2 / 0.05) / (2 * n)))  # noqa: E731
        pit = am["pit"]
        u = np.sort(pit)
        ks_pit = float(np.max(np.abs(u - (np.arange(1, len(u) + 1) - 0.5) / len(u))))

        r = {
            "enlaces_por_snapshot": L,
            "snapshots_A_B": [len(A), len(Bs)],
            "W1_IA_dB": base["W1_IA"], "W1_IA_IC95": ic(boot["W1_IA"]),
            "W1_SHARC_dB": base["W1_SHARC"], "W1_SHARC_IC95": ic(boot["W1_SHARC"]),
            "Delta_W1_dB": base["W1_IA"] - base["W1_SHARC"], "Delta_W1_IC95": ic(delta),
            "dP1_IA_dB": float(base["dP1_IA"]), "dP1_IA_IC95": ic(boot["dP1_IA"]),
            "dP1_SHARC_dB": float(base["dP1_SHARC"]), "dP1_SHARC_IC95": ic(boot["dP1_SHARC"]),
            "dP01_IA_dB": float(base["dP01_IA"]), "dP01_IA_IC95": ic(boot["dP01_IA"]),
            "dP01_SHARC_dB": float(base["dP01_SHARC"]), "dP01_SHARC_IC95": ic(boot["dP01_SHARC"]),
            "PIT_KS": ks_pit,
            "DKW_eps95_snapshots": eps(n_snap_te),
            "DKW_eps95_enlaces": eps(n_enl_te),
        }
        saida[nome] = r
        print(nome, json.dumps(r, indent=1), flush=True)
    with open(os.path.join(res, "confianca.json"), "w") as f:
        json.dump(saida, f, indent=1)


if __name__ == "__main__":
    main(cenarios=sys.argv[1].split(",") if len(sys.argv) > 1 else None)
