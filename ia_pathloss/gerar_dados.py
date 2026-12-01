"""Roda a simulacao tradicional do SHARC e guarda, por snapshot, as posicoes e o path loss.

Para cada snapshot chama o proprio SimulationDownlink.snapshot() (mesmo codigo e mesmas
sementes do Model) e, ao final dele, le:
  - cenarios intra-IMT (S1, S2): cada UE e sua BS servidora -> dx, dy = UE - BS, path loss
  - cenario BS -> estacao terrena (S3): cada BS -> dx, dy = BS - ES, path loss

O tempo gasto so no calculo de path loss (get_path_loss) e medido a parte, para comparar
com o tempo de geracao do modelo de IA.

Uso (rodar da raiz do repositorio):
    .venv-ia/bin/python ia_pathloss/gerar_dados.py ia_pathloss/cenarios/S1_UMa_macro.yaml --n 10000
"""
import argparse
import os
import random
import sys
import time

import numpy as np

from sharc.parameters.parameters import Parameters
from sharc.simulation_downlink import SimulationDownlink


def _cronometrar(prop, acumulador):
    original = prop.get_path_loss

    def envoltorio(*a, **k):
        t0 = time.perf_counter()
        r = original(*a, **k)
        acumulador[0] += time.perf_counter() - t0
        return r
    prop.get_path_loss = envoltorio


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cenario")
    ap.add_argument("--n", type=int, default=10000, help="numero de snapshots")
    ap.add_argument("--saida", default="ia_pathloss/saida/dados")
    args = ap.parse_args()

    nome = os.path.splitext(os.path.basename(args.cenario))[0]
    params = Parameters()
    params.set_file_name(os.path.abspath(args.cenario))
    params.read_params()
    params.general.num_snapshots = args.n

    sim = SimulationDownlink(params, os.path.abspath(args.cenario))
    sim.initialize()

    # mesmas sementes secundarias que sharc.model.Model gera
    random.seed(params.general.seed)
    seeds = [random.randint(1, 2**32 - 1) for _ in range(args.n)]

    sistema = params.imt.imt_dl_intra_sinr_calculation_disabled  # S3: so o enlace BS -> ES interessa
    t_pl = [0.0]
    _cronometrar(sim.propagation_system if sistema else sim.propagation_imt, t_pl)

    snaps, dxs, dys, pls = [], [], [], []
    t0 = time.perf_counter()
    for i in range(args.n):
        sim.snapshot(write_to_file=False, snapshot_number=i + 1, seed=seeds[i])
        if sistema:
            es, bs = sim.system.geom, sim.bs.geom
            pl_bs = sim.imt_system_path_loss[0, :: params.imt.ue.k]  # repetido por feixe (k)
            dx = bs.x_global - es.x_global[0]
            dy = bs.y_global - es.y_global[0]
            pl = pl_bs
        else:
            bs, ue = sim.bs.geom, sim.ue.geom
            b_idx, u_idx = [], []
            for b, ues in sim.link.items():
                b_idx += [b] * len(ues)
                u_idx += ues
            b_idx, u_idx = np.array(b_idx), np.array(u_idx)
            dx = ue.x_global[u_idx] - bs.x_global[b_idx]
            dy = ue.y_global[u_idx] - bs.y_global[b_idx]
            pl = sim.path_loss_imt[b_idx, u_idx]
        snaps.append(np.full(len(pl), i, np.int32))
        dxs.append(dx)
        dys.append(dy)
        pls.append(pl)
        if (i + 1) % 500 == 0:
            el = time.perf_counter() - t0
            print(f"{nome}: {i + 1}/{args.n} snapshots, {el:.0f} s", flush=True)

    t_total = time.perf_counter() - t0
    os.makedirs(args.saida, exist_ok=True)
    arq = os.path.join(args.saida, f"{nome}.npz")
    np.savez_compressed(
        arq,
        snap=np.concatenate(snaps),
        dx=np.concatenate(dxs).astype(np.float32),
        dy=np.concatenate(dys).astype(np.float32),
        pl=np.concatenate(pls).astype(np.float32),
        t_total=t_total,
        t_path_loss=t_pl[0],
        n_snapshots=args.n,
    )
    print(f"{nome}: salvo {arq}; {sum(map(len, pls))} enlaces; "
          f"tempo total {t_total:.1f} s, so path loss {t_pl[0]:.1f} s", flush=True)


if __name__ == "__main__":
    sys.exit(main())
