# IA para path loss: normalizing flow condicional treinado no SHARC

Ideia: rodar o SHARC tradicional com poucos snapshots, treinar um modelo pequeno que aprende a
distribuicao `p(path loss | x, y)` e usar esse modelo para gerar o path loss dos snapshots
restantes. A qualidade e medida comparando com o SHARC rodado com todos os snapshots.

## Cenarios (`cenarios/`)

| Cenario | Enlace | Modelo de propagacao | Fonte de aleatoriedade | Enlaces/snapshot |
|---|---|---|---|---|
| S1_UMa_macro | UE -> BS servidora | UMa (3GPP TR 38.900), macrocelula ISD 500 m, 3,5 GHz | LOS/NLOS + sombreamento 4/6 dB, posicao do UE | 171 |
| S2_UMi_hotspot | UE -> BS servidora | UMi, hotspots (raio 100 m), 3,5 GHz | LOS/NLOS + sombreamento, posicao do hotspot e do UE | 171 |
| S3_P452_BS_ES | BS IMT -> estacao terrena | P.452 (p aleatorio 0-50 %) + clutter P.2108 nas duas pontas | p, clutter, posicao dos hotspots | 57 |

Todos usam a mesma BS (antena M.2101 8x8, 3,5 GHz) da campanha IMT_TO_SES_Database. A entrada
do modelo e a posicao relativa `(dx, dy)` do UE em relacao a BS (S1, S2) ou da BS em relacao a
estacao terrena (S3), mais `log10(distancia)`, que e calculado a partir de `dx, dy`.

## Modelo (`fluxo.py`)

Fluxo 1-D condicional: afim condicional seguida de 2 splines racionais-quadraticas monotonas
(Neural Spline Flow), com os parametros vindos de uma MLP 3 -> 64 -> 64 -> 48 (cerca de 7,5 mil
pesos). A densidade e exata, o treino e por maxima verossimilhanca e a amostragem e analitica.

## Medidas (`treinar_avaliar.py`)

- **W1 (dB)**, a medida principal: distancia de Wasserstein-1 entre as CDFs da IA e do SHARC, ou
  seja, a area entre as duas curvas. Le-se como "em media, a IA erra a distribuicao em W1 dB".
- **KS**: maior distancia vertical entre as CDFs.
- **Erro de percentil** (P0,1 a P99,9) em dB. A cauda inferior (perda baixa) e a que mais pesa
  na interferencia.
- **W1 condicional**: W1 medio em 5 faixas de distancia. Mostra se a IA acerta a distribuicao na
  posicao certa, e nao so no agregado.
- **PIT KS**: calibracao; `F_IA(PL_SHARC | x, y)` deve ser uniforme.
- Referencias: **piso Monte Carlo** (as mesmas medidas entre SHARC-treino e SHARC-teste, o erro
  entre duas rodadas do proprio SHARC) e **log-distancia + sombreamento gaussiano** (modelo
  classico ajustado no mesmo treino).

## Resultados (treino: snapshots 1-3000; teste: 3001-10000)

| Medida | S1 UMa | S2 UMi | S3 P.452 |
|---|---|---|---|
| W1 IA x SHARC [dB] | 0,067 | 0,242 | 0,059 |
| W1 entre rodadas do SHARC [dB] | 0,031 | 0,015 | 0,027 |
| W1 log-dist. + gaussiano [dB] | 3,35 | 2,26 | 2,51 |
| Erro P1 / P0,1 da IA [dB] | +0,13 / +0,11 | +0,17 / +0,11 | 0,00 / -0,05 |
| Delta W1 (IA - SHARC), IC 95 % [dB] | 0,02 [-0,05; 0,07] | 0,23 [0,15; 0,26] | 0,02 [-0,02; 0,05] |
| Confianca | alta | media | alta |
| Path loss SHARC / geracao IA / treino [s] | 63 / 2,1 / 164 | 58 / 2,4 / 62 | 873 / 1,1 / 67 |

S2 tem um vies de cerca de -0,23 dB no nivel medio, que cresce com a distancia. Treinar mais nao
muda a verossimilhanca de validacao e um polimento com taxa menor troca o sinal do vies, entao
esse vies vem do ruido do treino. Um ensemble ou a media dos pesos deve reduzi-lo.

## Como rodar (da raiz do repositorio)

```bash
# ambiente (uma vez): numpy/scipy/matplotlib + dependencias do SHARC + torch CPU
uv venv .venv-ia --python 3.12
uv pip install --python .venv-ia/bin/python numpy==1.26.4 scipy==1.16.1 matplotlib==3.8.3 pandas==2.3.1 pyyaml==6.0.1 dotmap==1.3.30 multipledispatch==1.0.0 shapely==2.1.1 pyproj==3.6.1 geopandas==1.0.1 pyogrio==0.9.0 cartopy==0.24.1 rasterio==1.4.4 overloading==0.5.0 area==1.1.1 psutil==5.9.8 cycler==0.12.1
uv pip install --python .venv-ia/bin/python torch --index-url https://download.pytorch.org/whl/cpu
uv pip install --python .venv-ia/bin/python -e . --no-deps

# 1) SHARC tradicional: 10 mil snapshots por cenario
.venv-ia/bin/python ia_pathloss/gerar_dados.py ia_pathloss/cenarios/S1_UMa_macro.yaml --n 10000

# 2) treina com os 3 mil primeiros, testa nos 7 mil restantes (e varre 300/1000/3000)
cd ia_pathloss && ../.venv-ia/bin/python treinar_avaliar.py --dados saida/dados --saida saida/resultados
```

Saidas: `saida/dados/*.npz` (dados do SHARC), `saida/resultados/*_cdf.png` (graficos) e
`saida/resultados/resultados.json` (todas as medidas).
