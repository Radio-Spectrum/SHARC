# Modo IA de path loss (`general.ia_path_loss`)

Liga em qualquer cenário com um bloco no YAML. O SHARC roda os primeiros snapshots com os
modelos de propagação de verdade, treina um normalizing flow condicional pequeno
`p(path loss | geometria)` para cada modelo (IMT e sistema), confere a qualidade nos últimos
snapshots de treino e, se passar, usa a IA para sortear o path loss do resto da simulação.
Ganhos de antena, agregação de interferência, SINR/INR e arquivos de resultado continuam sendo
calculados normalmente.

```yaml
general:
  num_snapshots: 10000
  # ...
  ia_path_loss:
    enabled: true
    train_snapshots: 3000     # snapshots com o modelo real, usados no treino
    audit_every: 50           # a cada 50 snapshots de IA, roda o modelo real para medir o erro
```

Precisa do PyTorch (só quando `enabled: true`):

```bash
pip install torch --index-url https://download.pytorch.org/whl/cpu
```

Para reaproveitar um modelo já treinado no mesmo cenário (ele fica salvo junto dos resultados):

```yaml
  ia_path_loss:
    enabled: true
    pretrained_dir: '../modelos/S3_P452_BS_ES'   # pasta com ia_path_loss_system.pt
    train_snapshots: 50                          # só conferem o modelo carregado
    apply_to: system
```

Exemplo pronto: `ia_pathloss/cenarios/S3_P452_com_modelo_treinado.yaml`. Se o cenário mudou e o
modelo não serve mais, ele reprova na verificação e a simulação usa o modelo real.

## Como funciona

1. **Coleta** (snapshots 1 a `train_snapshots`): o `get_path_loss` de cada modelo é envolvido.
   O modelo real roda e, para cada percurso válido, guarda as entradas e a perda. As entradas são
   log₁₀ da distância 3D e 2D, a elevação, as alturas, os flags de indoor, os ganhos de antena
   (quando o modelo usa ganhos, como no P.452 e no P.619) e, opcionalmente, x e y absolutos.
   Entradas constantes são descartadas. A coleta é subamostrada até `max_train_samples`.
2. **Treino** (início do snapshot `train_snapshots + 1`): máxima verossimilhança, com parada
   antecipada nos últimos `validation_fraction` dos snapshots de treino.
3. **Verificação**, nesses mesmos snapshots de validação: W₁ ≤ `max_w1_db` e erro dos
   percentis 1/5/50/95/99 ≤ `max_percentile_error_db`. Com `only_if_faster: true` (padrão), a IA
   também precisa ser mais rápida que o modelo real por chamada. Se reprovar, a simulação
   continua com o modelo real, sem erro.
4. **Geração**: o path loss é sorteado pela IA com semente derivada da semente do snapshot, o
   que deixa a execução reproduzível.

Modelos cuja saída não é uma matriz no formato dos percursos (por exemplo o HDFSS, que devolve
três matrizes) ficam com o modelo real automaticamente.

## Saídas (na pasta de resultados)

- `ia_path_loss_report.json`: para cada modelo, o modo final (`ai` ou `real`) e o motivo, as
  entradas usadas, as amostras e o tempo de treino, as medidas de validação, as medidas da
  auditoria, o tempo por chamada (real e IA) e o tempo economizado estimado.
- `ia_path_loss_imt.pt` e `ia_path_loss_system.pt`: modelos treinados (`save_models: true`).

## Quando vale a pena

- Modelo de propagação caro e aleatório (P.452 com p aleatório ou clutter, terreno): é aqui que
  há ganho. No P.452 + clutter, a geração ficou cerca de 800 vezes mais rápida que o modelo real.
- Modelos baratos (FSPL, UMa, UMi): o `only_if_faster` mantém o modelo real.
- Path loss que depende do lugar e não só da distância (terreno real, base de dados): use
  `absolute_position: true`.
- Os enlaces são sorteados de forma independente, como o SHARC já faz. Correlação espacial do
  sombreamento não é modelada.

Estudo de validação (3 cenários, CDFs, nível de confiança): `ia_pathloss/` na raiz do
repositório.

## Parâmetros

| Parâmetro | Padrão | O que faz |
|---|---|---|
| `enabled` | `false` | Liga o modo |
| `train_snapshots` | 1000 | Snapshots com o modelo real (treino + validação) |
| `validation_fraction` | 0.1 | Fração final dos snapshots de treino usada na validação |
| `pretrained_dir` | `""` | Pasta com modelos `.pt` de uma execução anterior: nada é treinado, os `train_snapshots` só conferem o modelo carregado (caminho relativo ao YAML) |
| `apply_to` | `both` | `both`, `imt` ou `system` |
| `max_train_samples` | 500000 | Amostras guardadas por modelo |
| `absolute_position` | `false` | Usa x e y absolutos das duas estações como entrada |
| `max_w1_db` | 0.5 | Limite de W₁ na validação [dB] |
| `max_percentile_error_db` | 1.0 | Limite do erro de percentil na validação [dB] |
| `only_if_faster` | `true` | Só usa a IA se ela for mais rápida que o modelo real |
| `audit_every` | 0 | A cada N snapshots de IA, roda o modelo real para medir o erro (0 desliga) |
| `hidden_units`, `spline_layers`, `spline_bins` | 64, 2, 8 | Tamanho do modelo |
| `max_epochs`, `patience`, `batch_size`, `learning_rate` | 200, 12, 2048, 0.003 | Treino |
| `seed` | 0 | Semente do treino e da subamostragem |
| `save_models` | `true` | Salva os modelos `.pt` |
