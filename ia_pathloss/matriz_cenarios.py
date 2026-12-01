"""Matriz de cenarios do modo IA de path loss (general.ia_path_loss).

Para cada cenario: roda o SHARC com o modo IA ligado, auditoria a cada 2 snapshots de IA
(a IA e o modelo real nos mesmos snapshots e posicoes) e only_if_faster desligado, para medir a
precisao em todos os modelos. Guarda o relatorio de cada modelo de propagacao (IMT e sistema),
se a IA teria sido usada com only_if_faster ligado, e os erros, em saida/matriz/<cenario>.json.

Uso (da raiz):  .venv-ia/bin/python ia_pathloss/matriz_cenarios.py [--procs 4] [nome ...]
                .venv-ia/bin/python ia_pathloss/matriz_cenarios.py --tabela   (so gera o markdown)
"""
import argparse
import json
import os
import random
import sys
import tempfile
import time
import traceback
from multiprocessing import Pool

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
SAIDA = os.path.join(AQUI, "saida", "matriz")
N_SNAP, N_TREINO = 300, 200
# enlaces IMT <-> sistema tem 57 percursos por snapshot (contra ~9 700 do IMT <-> IMT): precisam de
# mais snapshots de treino. Na primeira rodada, com 200, todos os P.452 aleatorios reprovaram.
MAIS_DADOS = (1000, 700)


def _yaml(nome):
    return os.path.join(AQUI, "cenarios", nome)


def _base(arquivo):
    from sharc.parameters.parameters import Parameters
    p = Parameters()
    p.set_file_name(arquivo)
    p.read_params()
    return p


def s1():
    return _base(_yaml("S1_UMa_macro.yaml"))


def s2():
    return _base(_yaml("S2_UMi_hotspot.yaml"))


def s3():
    return _base(_yaml("S3_P452_BS_ES.yaml"))


def s4():
    return _base(_yaml("S4_P452_terreno_real.yaml"))


def _freq(p, mhz, banda=100):
    p.imt.frequency = mhz
    p.imt.bandwidth = banda
    if mhz >= 24250:
        p.imt.spectral_mask = "IMT-2020"
    return p


def _ul(p):
    p.general.imt_link = "UPLINK"
    return p


def _p452(p, **kw):
    for k, v in kw.items():
        setattr(p.single_earth_station.param_p452, k, v)
    return p


def _canal_es(p, canal):
    p.single_earth_station.channel_model = canal
    return p


def _indoor(p):
    p.imt.topology.type = "INDOOR"
    p.imt.channel_model = "INDOOR"
    p.imt.topology.indoor.basic_path_loss = "INH_OFFICE"
    return p


def _interferido(p):
    p.imt.interfered_with = True
    return p


def _abg(p):
    p.imt.channel_model = "ABG"
    return p


def _espacial(canal):
    p = _base(os.path.join(RAIZ, "tests", "parameters", "parameters_for_testing.yaml"))
    p.general.system = "SINGLE_SPACE_STATION"
    p.general.imt_link = "DOWNLINK"
    p.general.enable_cochannel, p.general.enable_adjacent_channel = True, False
    p.imt.interfered_with = False
    p.imt.topology.type = "MACROCELL"
    p.imt.topology.macrocell.num_clusters = 1
    p.imt.topology.macrocell.wrap_around = False
    p.imt.spectral_mask = "IMT-2020"
    p.single_space_station.channel_model = canal
    p.single_space_station.frequency = p.imt.frequency
    p.single_space_station.polarization_loss = 3.0
    return p


# nome: (descricao, construtor, opcoes extras do modo IA)
CENARIOS = {
    "UMa_DL_3.5GHz": ("UMa, macrocelula, downlink, 3,5 GHz", lambda: s1(), {}),
    "UMa_UL_3.5GHz": ("UMa, macrocelula, uplink, 3,5 GHz", lambda: _ul(s1()), {}),
    "UMa_DL_700MHz": ("UMa, macrocelula, downlink, 700 MHz", lambda: _freq(s1(), 700, 10), {}),
    "UMa_DL_26GHz": ("UMa, macrocelula, downlink, 26 GHz", lambda: _freq(s1(), 26000, 200), {}),
    "UMi_DL_3.5GHz": ("UMi, hotspot, downlink, 3,5 GHz", lambda: s2(), {}),
    "UMi_UL_3.5GHz": ("UMi, hotspot, uplink, 3,5 GHz", lambda: _ul(s2()), {}),
    "ABG_DL_3.5GHz": ("ABG, macrocelula, downlink, 3,5 GHz", lambda: _abg(s1()), {}),
    "INDOOR_DL_3.5GHz": ("INDOOR (InH office), downlink, 3,5 GHz", lambda: _indoor(s1()),
                         {"absolute_position": True, "position_fourier_periods_km": "0.4,0.2,0.1,0.05"}),
    "P452_clutter_DL": ("P.452 p aleatorio + clutter, BS -> estacao terrena, 3,5 GHz",
                        lambda: s3(), {}),
    "P452_clutter_IMT_vitima": ("P.452 p aleatorio + clutter, estacao terrena -> UE (IMT vitima)",
                                lambda: _interferido(s3()), {}),
    "P452_p_fixo_sem_clutter": ("P.452 com p = 2 % e sem clutter (deterministico)",
                                lambda: _p452(s3(), percentage_p=2.0, clutter_loss=False), {}),
    "P452_clutter_26GHz": ("P.452 p aleatorio + clutter, 26 GHz",
                           lambda: _freq(_canal_es(s3(), "P452"), 26000, 200), {}),
    "P452_terreno_por_enlace": ("P.452 sobre o terreno real de cada enlace (ROEN)", lambda: s4(),
                                {"absolute_position": True, "hidden_units": 128,
                                 "validation_fraction": 0.2}),
    "TerrestrialSimple": ("TerrestrialSimple, BS -> estacao terrena",
                          lambda: _canal_es(s3(), "TerrestrialSimple"), {}),
    "TVRO-URBAN": ("TVRO urbano, BS -> estacao terrena", lambda: _canal_es(s3(), "TVRO-URBAN"), {}),
    "P619_espacial": ("P.619, IMT -> estacao espacial", lambda: _espacial("P619"), {}),
}


SISTEMA = {"P452_clutter_DL", "P452_clutter_IMT_vitima", "P452_p_fixo_sem_clutter", "P452_clutter_26GHz",
           "P452_terreno_por_enlace", "TerrestrialSimple", "TVRO-URBAN"}


def rodar(nome):
    import torch
    torch.set_num_threads(1)
    from sharc.simulation_downlink import SimulationDownlink
    from sharc.simulation_uplink import SimulationUplink
    desc, construtor, extras = CENARIOS[nome]
    out = {"cenario": nome, "descricao": desc}
    t0 = time.perf_counter()
    try:
        p = construtor()
        n_snap, n_treino = MAIS_DADOS if nome in SISTEMA else (N_SNAP, N_TREINO)
        out["snapshots"], out["snapshots_treino"] = n_snap, n_treino
        p.general.num_snapshots = n_snap
        p.general.output_dir = tempfile.mkdtemp(prefix=f"ia_{nome}_") + "/"
        p.general.overwrite_output = True
        c = p.general.ia_path_loss
        c.enabled, c.train_snapshots, c.apply_to = True, n_treino, "both"
        c.audit_every, c.only_if_faster = 2, False
        c.ensemble_size, c.max_train_samples = 1, 150000
        for k, v in extras.items():
            setattr(c, k, v)
        Sim = SimulationUplink if p.general.imt_link == "UPLINK" else SimulationDownlink
        sim = Sim(p, p.file_name)
        sim.initialize()
        random.seed(p.general.seed)
        seeds = [random.randint(1, 2 ** 32 - 1) for _ in range(n_snap)]
        for i in range(n_snap):
            sim.snapshot(write_to_file=False, snapshot_number=i + 1, seed=seeds[i])
        rep = sim.ia_path_loss.report()
        out["modelos"] = {}
        for alvo, r in rep["models"].items():
            if r["real_calls"] == 0 and r["mode"] == "real":
                continue  # esse enlace nao e calculado neste cenario
            v, a = r.get("validation") or {}, r.get("audit") or {}
            t_real, t_ia = r["real_time_per_call_s"], r["ai_time_per_call_estimate_s"]
            out["modelos"][alvo] = {
                "modelo": r["propagation_model"], "modo": r["mode"], "motivo": r["reason"],
                "aprovado": v.get("passed"), "W1_validacao_dB": v.get("w1_db"),
                "pior_percentil_validacao_dB": v.get("max_gate_percentile_error_db"),
                "W1_auditoria_dB": a.get("w1_db"), "vies_auditoria_dB": a.get("mean_error_db"),
                "P1_auditoria_dB": a.get("p1_error_db"), "P99_auditoria_dB": a.get("p99_error_db"),
                "KS_auditoria": a.get("ks"), "enlaces_auditados": a.get("n"),
                "ms_real": None if t_real is None else 1e3 * t_real,
                "ms_ia": None if t_ia is None else 1e3 * t_ia,
                "usaria_ia_se_only_if_faster": (None if t_real is None or t_ia is None or not v.get("passed")
                                                else bool(t_ia < t_real)),
                "entradas": r["used_features"],
                "amostras_treino": r["train_samples"], "tempo_treino_s": r["train_time_s"],
            }
    except Exception as exc:
        out["erro"] = f"{type(exc).__name__}: {exc}"
        out["onde"] = traceback.format_exc().splitlines()[-4:]
    except SystemExit as exc:  # partes do SHARC chamam sys.exit em erro de configuracao
        out["erro"] = f"SystemExit({exc.code}) - erro de configuracao do SHARC"
    out["tempo_total_s"] = time.perf_counter() - t0
    os.makedirs(SAIDA, exist_ok=True)
    with open(os.path.join(SAIDA, f"{nome}.json"), "w") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print(f"{nome}: {'ERRO ' + out['erro'] if 'erro' in out else 'ok'} ({out['tempo_total_s']:.0f} s)", flush=True)
    return out


def _f(v, fmt="{:.2f}"):
    return "—" if v is None else fmt.format(v)


def tabela():
    linhas = ["| Cenário | Enlace | Modelo | Resultado | W₁ auditoria [dB] | Viés [dB] | P1 / P99 [dB] | Tempo real / IA [ms] | IA usada com `only_if_faster`? |",
              "|---|---|---|---|---|---|---|---|---|"]
    for nome in CENARIOS:
        arq = os.path.join(SAIDA, f"{nome}.json")
        if not os.path.exists(arq):
            continue
        r = json.load(open(arq))
        if "erro" in r:
            linhas.append(f"| {nome} | — | — | **erro do SHARC**: {r['erro'][:90]} | — | — | — | — | — |")
            continue
        for alvo, m in r["modelos"].items():
            res = ("IA aprovada" if m["modo"] == "ai" else
                   f"modelo real ({m['motivo']})" if m["motivo"] else "modelo real")
            usa = {True: "sim", False: "não (IA mais lenta)", None: "—"}[m["usaria_ia_se_only_if_faster"]]
            linhas.append(
                f"| {nome} | {'IMT ↔ IMT' if alvo == 'imt' else 'IMT ↔ sistema'} | {m['modelo'].replace('Propagation', '')} "
                f"| {res} | {_f(m['W1_auditoria_dB'], '{:.3f}')} | {_f(m['vies_auditoria_dB'], '{:+.2f}')} "
                f"| {_f(m['P1_auditoria_dB'], '{:+.2f}')} / {_f(m['P99_auditoria_dB'], '{:+.2f}')} "
                f"| {_f(m['ms_real'], '{:.1f}')} / {_f(m['ms_ia'], '{:.1f}')} | {usa} |")
    return "\n".join(linhas)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("nomes", nargs="*")
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--tabela", action="store_true")
    args = ap.parse_args()
    if args.tabela:
        print(tabela())
        sys.exit()
    nomes = args.nomes or list(CENARIOS)
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    with Pool(args.procs, maxtasksperchild=1) as pool:
        pool.map(rodar, nomes, chunksize=1)
    print(tabela())
