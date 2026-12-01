"""Item 4: o modo IA com outros modelos de propagacao do SHARC.

Para cada modelo monta um cenario (a partir dos YAML de ia_pathloss/cenarios ou do arquivo de
teste do SHARC), liga general.ia_path_loss com auditoria em todo snapshot de IA e le o relatorio:
modo final, W1 e erros de percentil na validacao e na auditoria (IA x modelo real nos mesmos
snapshots e posicoes).

Uso (da raiz):  .venv-ia/bin/python ia_pathloss/testar_modelos.py [nome ...]
"""
import json
import os
import random
import sys
import tempfile
import time
import traceback

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
N_SNAP, N_TREINO = 80, 50
POR_CASO = {"TerrestrialSimple": (300, 250), "INDOOR": (300, 250)}


def _base(arquivo):
    from sharc.parameters.parameters import Parameters
    p = Parameters()
    p.set_file_name(arquivo)
    p.read_params()
    return p


def _s1():
    return _base(os.path.join(AQUI, "cenarios", "S1_UMa_macro.yaml"))


def _s3():
    return _base(os.path.join(AQUI, "cenarios", "S3_P452_BS_ES.yaml"))


def caso_abg():
    p = _s1()
    p.imt.channel_model = "ABG"
    return p, "imt"


def caso_umi_indoor():
    p = _s1()
    p.imt.topology.type = "INDOOR"
    p.imt.channel_model = "INDOOR"
    p.imt.topology.indoor.basic_path_loss = "INH_OFFICE"
    # a perda depende de estar no mesmo predio: a IA precisa da posicao
    p.general.ia_path_loss.absolute_position = True
    p.general.ia_path_loss.position_fourier_periods_km = "0.4,0.2,0.1,0.05"
    return p, "imt"


def caso_tvro():
    p = _s3()
    p.single_earth_station.channel_model = "TVRO-URBAN"
    return p, "system"


def caso_terrestrial_simple():
    p = _s3()
    p.single_earth_station.channel_model = "TerrestrialSimple"
    return p, "system"


def _espacial(canal):
    p = _base(os.path.join(RAIZ, "tests", "parameters", "parameters_for_testing.yaml"))
    p.general.system = "SINGLE_SPACE_STATION"
    p.general.imt_link = "DOWNLINK"
    p.general.enable_cochannel, p.general.enable_adjacent_channel = True, False
    p.imt.interfered_with = False
    p.imt.topology.type = "MACROCELL"
    p.imt.topology.macrocell.num_clusters = 1
    p.imt.topology.macrocell.wrap_around = False
    p.single_space_station.channel_model = canal
    p.single_space_station.frequency = p.imt.frequency
    p.single_space_station.polarization_loss = 3.0
    p.imt.spectral_mask = "IMT-2020"   # o arquivo de teste usa 24 GHz e 200,5 MHz
    return p, "system"


def caso_p619():
    return _espacial("P619")


def caso_satellite_simple():
    return _espacial("SatelliteSimple")


CASOS = {
    "ABG": caso_abg,
    "INDOOR": caso_umi_indoor,
    "TVRO-URBAN": caso_tvro,
    "TerrestrialSimple": caso_terrestrial_simple,
    "P619": caso_p619,
    "SatelliteSimple": caso_satellite_simple,
}


def rodar(nome):
    from sharc.simulation_downlink import SimulationDownlink
    p, alvo = CASOS[nome]()
    tmp = tempfile.mkdtemp(prefix=f"ia_{nome}_")
    n_snap, n_treino = POR_CASO.get(nome, (N_SNAP, N_TREINO))
    p.general.num_snapshots = n_snap
    p.general.output_dir, p.general.output_dir_prefix, p.general.overwrite_output = tmp + "/", nome, True
    c = p.general.ia_path_loss
    c.enabled, c.train_snapshots, c.apply_to = True, n_treino, alvo
    c.audit_every, c.only_if_faster, c.max_epochs = 1, False, 60
    c.max_w1_db, c.max_percentile_error_db = 0.5, 1.0
    sim = SimulationDownlink(p, os.path.join(AQUI, "cenarios", "S1_UMa_macro.yaml"))
    sim.initialize()
    random.seed(p.general.seed)
    seeds = [random.randint(1, 2 ** 32 - 1) for _ in range(n_snap)]
    t0 = time.perf_counter()
    for i in range(n_snap):
        sim.snapshot(write_to_file=False, snapshot_number=i + 1, seed=seeds[i])
    sim.ia_path_loss.write_report()
    rep = sim.ia_path_loss.report()["models"][alvo]
    rep["tempo_total_s"] = time.perf_counter() - t0
    return rep


def main(nomes):
    arq = os.path.join(AQUI, "saida", "testar_modelos.json")
    resumo = json.load(open(arq)) if os.path.exists(arq) else {}
    for nome in nomes:
        try:
            r = rodar(nome)
            v, a = r.get("validation") or {}, r.get("audit") or {}
            resumo[nome] = {
                "modelo": r["propagation_model"], "modo": r["mode"], "motivo": r["reason"],
                "W1_validacao": v.get("w1_db"), "pior_percentil_validacao": v.get("max_gate_percentile_error_db"),
                "W1_auditoria": a.get("w1_db"), "vies_auditoria": a.get("mean_error_db"),
                "P1_auditoria": a.get("p1_error_db"), "P99_auditoria": a.get("p99_error_db"),
                "ms_real": 1e3 * r["real_time_per_call_s"] if r["real_time_per_call_s"] else None,
                "ms_ia": 1e3 * r["ai_time_per_call_s"] if r["ai_time_per_call_s"] else None,
                "entradas": r["used_features"],
            }
        except Exception as exc:
            resumo[nome] = {"erro": f"{type(exc).__name__}: {exc}", "onde": traceback.format_exc().splitlines()[-3:]}
        print(nome, json.dumps(resumo[nome], ensure_ascii=False), flush=True)
        os.makedirs(os.path.join(AQUI, "saida"), exist_ok=True)
        with open(arq, "w") as f:  # a cada caso
            json.dump(resumo, f, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main(sys.argv[1:] or list(CASOS))
