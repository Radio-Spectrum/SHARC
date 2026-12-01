# Modo IA de path loss em vários cenários do SHARC

Teste do modo `general.ia_path_loss` (pacote `sharc/ia`) em 16 cenários. Eles variam o modelo de
propagação, a frequência, o enlace (downlink/uplink) e quem interfere em quem. Roteiro:
`ia_pathloss/matriz_cenarios.py`. Resultados por cenário: `ia_pathloss/saida/matriz/*.json`
(fora do git, porque `saida/` é ignorada).

Data: 1º de dezembro de 2026 · branch `sharc_ia` · CPU de 4 núcleos, sem GPU.

## Como foi medido

- Cada cenário roda o SHARC com o modo IA ligado. A IA é treinada com os primeiros snapshots e
  gera o path loss dos restantes.
- **Auditoria:** a cada 2 snapshots de IA, o modelo real também roda, com as mesmas posições, e
  as duas distribuições são comparadas. As colunas de auditoria vêm daí: W₁ (área entre as CDFs,
  em dB), viés da média e erro dos percentis 1 e 99.
- **`only_if_faster` desligado** para medir a precisão em todos os modelos. A última coluna diz se,
  com a opção ligada (o padrão), a IA teria sido usada ou se o SHARC manteria o modelo real.
- **Configuração da IA:** 1 fluxo (`ensemble_size: 1`), até 150 mil amostras de treino,
  calibração do nível médio e verificação com tolerância ao ruído de amostragem (padrões).
- **Tamanho:**
  - Enlaces IMT ↔ IMT: 300 snapshots (200 de treino).
  - Enlaces IMT ↔ sistema: 1 000 snapshots (700 de treino). Esses enlaces têm só 57 percursos por
    snapshot, contra cerca de 9 700 do IMT ↔ IMT (veja a primeira rodada, abaixo).
- **Cenários base:** os YAML de `ia_pathloss/cenarios` (S1 UMa, S2 UMi, S3 P.452, S4 terreno
  real). As variações (frequência, uplink, modelo do sistema...) são aplicadas pelo roteiro. Os de
  satélite partem de `tests/parameters/parameters_for_testing.yaml`.

## Resultado

| Cenário | Enlace | Modelo | Resultado | W₁ auditoria [dB] | Viés [dB] | P1 / P99 [dB] | Tempo real / IA [ms] | IA usada com `only_if_faster`? |
|---|---|---|---|---|---|---|---|---|
| UMa_DL_3.5GHz | IMT ↔ IMT | UMa | IA aprovada | 0.148 | -0.11 | -0.02 / +0.22 | 3.6 / 13.2 | não (IA mais lenta) |
| UMa_DL_3.5GHz | IMT ↔ sistema | FreeSpace | IA aprovada | 0.001 | +0.00 | -0.00 / -0.00 | 0.0 / 3.7 | não (IA mais lenta) |
| UMa_UL_3.5GHz | IMT ↔ IMT | UMa | IA aprovada | 0.148 | -0.11 | -0.02 / +0.22 | 9.6 / 24.2 | não (IA mais lenta) |
| UMa_UL_3.5GHz | IMT ↔ sistema | FreeSpace | IA aprovada | 0.000 | +0.00 | -0.00 / +0.00 | 0.2 / 6.2 | não (IA mais lenta) |
| UMa_DL_700MHz | IMT ↔ IMT | UMa | IA aprovada | 0.180 | -0.09 | -0.01 / +0.46 | 3.7 / 15.0 | não (IA mais lenta) |
| UMa_DL_700MHz | IMT ↔ sistema | FreeSpace | IA aprovada | 0.001 | +0.00 | -0.00 / -0.00 | 0.0 / 2.0 | não (IA mais lenta) |
| UMa_DL_26GHz | IMT ↔ IMT | UMa | IA aprovada | 0.167 | -0.12 | -0.83 / +0.23 | 3.4 / 11.2 | não (IA mais lenta) |
| UMa_DL_26GHz | IMT ↔ sistema | FreeSpace | IA aprovada | 0.001 | +0.00 | -0.00 / -0.00 | 0.0 / 1.7 | não (IA mais lenta) |
| UMi_DL_3.5GHz | IMT ↔ IMT | UMi | IA aprovada | 0.117 | -0.11 | -0.36 / +0.06 | 3.8 / 13.5 | não (IA mais lenta) |
| UMi_DL_3.5GHz | IMT ↔ sistema | FreeSpace | IA aprovada | 0.000 | +0.00 | +0.00 / -0.00 | 0.0 / 1.8 | não (IA mais lenta) |
| UMi_UL_3.5GHz | IMT ↔ IMT | UMi | IA aprovada | 0.117 | -0.11 | -0.36 / +0.06 | 9.0 / 19.2 | não (IA mais lenta) |
| UMi_UL_3.5GHz | IMT ↔ sistema | FreeSpace | IA aprovada | 0.000 | +0.00 | -0.00 / -0.00 | 0.1 / 6.4 | não (IA mais lenta) |
| ABG_DL_3.5GHz | IMT ↔ IMT | ABG | IA aprovada | 0.045 | +0.04 | +0.11 / +0.17 | 0.8 / 12.5 | não (IA mais lenta) |
| ABG_DL_3.5GHz | IMT ↔ sistema | FreeSpace | IA aprovada | 0.001 | +0.00 | -0.00 / -0.00 | 0.1 / 2.1 | não (IA mais lenta) |
| INDOOR_DL_3.5GHz | IMT ↔ IMT | Indoor | modelo real (reprovou na verificação) | — | — | — / — | 9.1 / 5.1 | — |
| INDOOR_DL_3.5GHz | IMT ↔ sistema | FreeSpace | IA aprovada | 0.001 | -0.00 | -0.00 / +0.00 | 0.1 / 1.7 | não (IA mais lenta) |
| P452_clutter_DL | IMT ↔ sistema | P.452 | IA aprovada | 0.176 | +0.01 | +0.00 / +0.25 | 87.5 / 4.7 | **sim** |
| P452_clutter_IMT_vitima | IMT ↔ IMT | UMa | IA aprovada | 0.098 | +0.04 | -0.68 / +0.00 | 8.5 / 19.3 | não (IA mais lenta) |
| P452_clutter_IMT_vitima | IMT ↔ sistema | P.452 | IA aprovada | 0.079 | -0.07 | -0.01 / -0.16 | 408.4 / 5.0 | **sim** |
| P452_p_fixo_sem_clutter | IMT ↔ sistema | P.452 | IA aprovada | 0.002 | +0.00 | +0.01 / -0.00 | 157.9 / 3.2 | **sim** |
| P452_clutter_26GHz | IMT ↔ sistema | P.452 | IA aprovada | 0.157 | +0.03 | +0.16 / +0.22 | 85.9 / 3.9 | **sim** |
| P452_terreno_por_enlace | IMT ↔ sistema | P.452 | IA aprovada | 0.333 | -0.11 | **-2.30** / -0.50 | 212.2 / 3.9 | **sim** |
| TerrestrialSimple | IMT ↔ sistema | TerrestrialSimple | IA aprovada | 0.147 | -0.04 | +0.02 / +0.12 | 0.7 / 2.9 | não (IA mais lenta) |
| TVRO-URBAN | IMT ↔ sistema | TVRO | IA aprovada (*) | 0.117 | +0.00 | +0.29 / -0.54 | 0.5 / 3.2 | não (IA mais lenta) |
| P619_espacial | — | — | **erro do SHARC** (P.619, `freq_set.item()`) | — | — | — | — | — |

(*) O TVRO e o uplink só rodaram com as correções de dois bugs do SHARC que as tarefas paralelas
deixaram nesta pasta (`propagation_tvro.py` e `simulation_uplink.py`), ainda **sem commit**. Sem
elas, os dois cenários de uplink e o TVRO falham, com ou sem IA.

Descrição dos cenários:

| Cenário | O que é |
|---|---|
| UMa_DL / UMa_UL | UMa (3GPP TR 38.900), macrocélula de ISD 500 m, a 700 MHz, 3,5 GHz e 26 GHz |
| UMi_DL / UMi_UL | UMi, hotspots de raio 100 m, 3,5 GHz |
| ABG_DL | Modelo ABG, macrocélula, 3,5 GHz |
| INDOOR_DL | Topologia INDOOR com InH office |
| P452_clutter_DL | BS → estação terrena, P.452 com p aleatório e clutter P.2108 nas duas pontas |
| P452_clutter_IMT_vitima | Igual, mas a estação terrena interfere nos UEs (IMT vítima) |
| P452_p_fixo_sem_clutter | P.452 com p = 2 % e sem clutter (determinístico) |
| P452_clutter_26GHz | P.452 + clutter a 26 GHz |
| P452_terreno_por_enlace | P.452 sobre o relevo SRTM de cada enlace, em volta do ROEN (`per_link_terrain`) |
| TerrestrialSimple, TVRO-URBAN | Outros modelos do enlace BS → estação terrena |
| P619_espacial | IMT → estação espacial com P.619 |

## O que os resultados mostram

1. **Precisão:** em todos os cenários em que o SHARC rodou, a IA foi aprovada, exceto o INDOOR.
   O W₁ ficou de 0,002 a 0,33 dB e o viés da média, no máximo 0,12 dB. A diferença entre downlink
   e uplink é nenhuma no path loss, como esperado, porque o enlace UE ↔ BS é o mesmo.
2. **Quando a IA acelera:** só no P.452, onde ela é de 18 a 80 vezes mais rápida por chamada
   (85 a 408 ms do modelo real contra 3 a 5 ms). Nos modelos baratos (FSPL, UMa, UMi, ABG,
   TerrestrialSimple, TVRO), a IA é mais lenta que o próprio modelo, e o `only_if_faster`
   (ligado por padrão) mantém o modelo real. É o comportamento certo.
3. **Terreno real:** aprovado, mas é o caso mais difícil. A cauda inferior (P1) ficou 2,3 dB
   abaixo, ou seja, a IA prevê algumas perdas menores que o real, o que superestima a
   interferência (erro conservador). Com 1 fluxo e 700 snapshots, falta resolução espacial. No
   teste dedicado (`terreno_real.py`, 900 snapshots, rede de 128 neurônios), o erro por lugar
   chegou a 0,86 dB. Para uso real com terreno: mais snapshots de treino, `hidden_units: 128` e
   `ensemble_size: 3`.
4. **INDOOR:** a IA reprova na verificação mesmo com a posição como entrada. A perda depende de
   estar no mesmo prédio e de paredes, que a geometria (distâncias e posições) não descreve bem.
   O SHARC volta para o modelo real automaticamente.
5. **Bugs do SHARC encontrados** (independentes da IA):
   - P.619 falha em `propagation_p619.py`, em `freq_set.item()`, nesse arranjo;
   - uplink com todas as BSs ativas falhava em `calculate_sinr` (correção em andamento numa tarefa
     paralela);
   - TVRO falhava em `get_loss_macrocell` (correção em andamento numa tarefa paralela).

## Primeira rodada: quantos snapshots de treino são necessários

Na primeira rodada, todos os cenários usaram 200 snapshots de treino. Para os enlaces IMT ↔
sistema (57 percursos por snapshot, cerca de 11 mil amostras), a maioria reprovou na verificação:

| Cenário (IMT ↔ sistema) | 200 snapshots de treino | 700 snapshots de treino |
|---|---|---|
| P452_clutter_DL | reprovou (W₁ validação 0,69 dB) | aprovada (W₁ auditoria 0,18 dB) |
| P452_clutter_26GHz | reprovou (W₁ 0,55 dB) | aprovada (0,16 dB) |
| P452_terreno_por_enlace | reprovou (W₁ 1,37 dB) | aprovada (0,33 dB) |
| TerrestrialSimple | reprovou (W₁ 0,79 dB) | aprovada (0,15 dB) |
| P452_clutter_IMT_vitima (171 percursos) | aprovada (0,27 dB) | aprovada (0,08 dB) |
| P452_p_fixo_sem_clutter | aprovada (0,01 dB) | aprovada (0,002 dB) |

**Regra prática:** a IA precisa de algumas dezenas de milhares de percursos de treino para um
modelo aleatório (P.452 com clutter: cerca de 40 mil), e mais com terreno. Com 57 BSs, isso dá de
600 a 1 000 snapshots de treino. Quando não há dados suficientes, a verificação reprova e o SHARC
continua com o modelo real, sem errar o resultado.

## Como reproduzir

```bash
# da raiz do repositório, com o ambiente que tem PyTorch
.venv-ia/bin/python ia_pathloss/matriz_cenarios.py --procs 4            # todos os cenários
.venv-ia/bin/python ia_pathloss/matriz_cenarios.py P452_clutter_DL      # um cenário
.venv-ia/bin/python ia_pathloss/matriz_cenarios.py --tabela             # só a tabela
```

O cenário de terreno precisa do relevo em `ia_pathloss/saida/terreno/roen_srtm_50m.tif`, gerado
por `ia_pathloss/terreno_real.py` (baixa o SRTM público da AWS).
