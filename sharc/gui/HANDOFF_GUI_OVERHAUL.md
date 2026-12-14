# Handoff: refatoração da GUI do SHARC (estado em 2026-12-12)

Para a próxima sessão do Claude. Leia este arquivo inteiro antes de mexer em qualquer coisa. Nada foi commitado.

## Regras permanentes do usuário

- Conversa em português, terse. **Todo texto da GUI em inglês.** Sem emoji na GUI (ícones de linha/texto).
- **Não citar outros simuladores na interface** (HFSS, Feko, CST, STK, Ansys...). Já limpo; não reintroduzir.
- Commit/push **só quando o usuário pedir**; confirmar antes de push/merge.
- Todo número afirmado precisa ser medido; validar com testes e evidência antes de dizer "pronto".
- Usar o hydra (`python D:/my_projects/hydra_sentry/hydra.py ask -t bulk "<prompt>"`) para trabalho em lote barato (rodar de uma pasta neutra, ex. `%TEMP%`: dentro do repo o agy devolve saída vazia com rc 0).
- Branch: `sharc_database`. Leia `CLAUDE.md` do repo e a memória `sharc-gui-param-tree.md`.

## O que o usuário pediu (todas as mensagens, em ordem)

1. Revisar todas as abas, nomes de parâmetros, caixas de entrada (melhores, mais intuitivas), nomes e organização das seções. A GUI não cobre 100% do simulador e não é ergonômica.
2. Faltam os diagramas de radiação e o mapa de diretividade das antenas (já pedidos antes; existiam mas escondidos).
3. Decisões tomadas pelo usuário: **catálogo central** gerado das dataclasses do motor + textos curados; seções por **fluxo de engenharia** (Simulation, IMT network, Victim system, Propagation, Data; raros em Advanced); **cobertura de 100%, sensível ao contexto** (campo aparece só quando o motor o lê).
4. "A parte de propagação no preview está toda errada"; "repaginar e consertar toda a interface, está muito quebrada"; "quase um refactor"; "fazer um refactor na interface mesmo, está muita bagunça".
5. Preview: representações gráficas ruins, "só linhas" é ruim, precisa de **mapa de calor e representações que façam sentido**. Preview é "super importante". "Atenção à ergonomia e ao preview."
6. **Getting Started interativo para cada tipo de sistema** que o SHARC simula (FSS, EESS, FS, METSAT, RAS, RNS, HAPS, MSS_SS, MSS_D2D, MSS_DC...), aberto pela Start page numa aba, guiando passo a passo. São **estruturações de cenário sobre os presets SINGLE_EARTH_STATION / SINGLE_SPACE_STATION** (o motor só aceita HAPS, MSS_SS, MSS_D2D, SINGLE_EARTH_STATION, SINGLE_SPACE_STATION). Também getting started para outras áreas (database, terrain, sweeps, results, protection contour, SSH/run remoto, preview). Tudo em inglês. Corrigir o tour principal que cortava palavras.
7. Remover nomes de outros simuladores da interface.
8. Usar o hydra para roteamento/delegação e economia de tokens ("é para USAR").
9. Preview (fotos enviadas): **muitas coisas não fazem sentido** (raios azuis, frentes de onda, grade quadriculada, cones/estrelas brancas, pilar marrom, rótulos sobrepostos). Quer algo **refinado, no nível de simuladores profissionais**. **A barra lateral vertical de ícones irrita profundamente.** Muitas ferramentas não funcionam; algumas deveriam ficar ocultas em certos cenários; ferramentas de medição e plots ruins.
10. A aba **View** (dock da direita: Refresh Preview, Display Options, Heat map, Satellite footprint) é uma bagunça herdada de versão antiga: substituir.
11. **Raios, frentes de onda, Fresnel, mapas de calor têm de seguir a modelagem do motor: canal de propagação, potência emitida e tipo de elemento radiante.** Nada de "plot meio cagado com linhas que não fazem sentido".
12. **Os plots do preview têm de ser perfeitos. Revisar todos.**
13. Perguntou se as ferramentas removidas vão voltar consertadas (resposta abaixo).
14. Quando o uso do Claude chegar a ~80%, passar para a conta claude-b (ver "Hydra" no fim).
15. Este handoff.

## Feito (não commitado), com verificação

### Catálogo de parâmetros e árvore (pedidos 1, 3)
- `sharc/gui/core/params/`: `engine_schema.py` (803 folhas do motor, regra `dir()` igual a `ParametersBase`; escolhas = `Literal` ∪ listas do `validate()`, inclusive `self.x.upper() not in [...]` e constantes de módulo como `SHARC_IMPLEMENTED_SYSTEMS`; `KNOWN_CHOICES` para strings validadas fora da classe), `layout.py` (árvore por fluxo + regras de visibilidade: sistema, topologia, padrão de antena, bloco de canal, seletor `type`), `catalog.py` (`ParamSpec`), `model.py` (`ScenarioModel`, parse/validação, só escreve no YAML o que foi editado e está visível), `binding.py` (`ParamBinding`: sincroniza com as `SharcVar` antigas via `legacy_vars.json`; o que não tem var antiga é "pinned" e aplicado em `yaml_builder.build_yaml_structure`), `antenna_preview.py` (cortes/mapas pelo modelo de antena do motor), `catalog_text.json` (rótulos/unidades/ajuda gerados pelo hydra/Gemini: **precisam de revisão**; k/k_m já corrigidos à mão).
- `sharc/gui/ui/params/param_page.py` (página por nó: busca, "Show advanced", combos, Browse para caminhos, erro em vermelho) e `antenna_panel.py` (diagrama polar ao vivo + botão "Gain && directivity maps…" em toda página `.../Antenna`).
- `ui/shell/workbench.py`: árvore do catálogo substitui as páginas antigas General/IMT/Victim/Station/System; Data > Station database > Database explorer; Data > Terrain mesh > Terrain and map layers; página inicial = Simulation (`_open_param_home`).
- Defaults de antena IMT corrigidos para M.2101 (`imt_defaults.json`: multiplication factor 12, minimum array gain −200).
- Testes: `tests/gui/test_param_catalog.py` (11), `tests/gui/test_param_tree.py` (6): passam.
- Ferramentas: `sharc/gui/tools/param_coverage.py` (linha de base 405/1014 = 40% antes), `legacy_map.py`, `gen_catalog_text.py`.

### Tour, nomes de simuladores (pedidos 6 parcial, 7)
- `ui/shell/tour.py`: altura do cartão por `totalHeightForWidth` (não corta mais texto; 9 passos conferidos).
- `feko_layout.py` → `ribbon_layout.py` (`git mv`), modo "feko" → "ribbon" com alias para preferências antigas; nomes de simuladores removidos de UI, docstrings e comentários.

### Preview (pedidos 5, 9, 10, 11)
- **Removidos de vez** (esquemáticos, não vinham do motor): raios de espalhamento, frentes de onda, elipsoides de Fresnel (`app.js`, botões no `index.html`, `imt["waves"]` em `core/cesium_bridge.py`, `core/wave_overlay.py` apagado), grade métrica do chão (`addLocalGrid`), rótulo "INTERFERER · IMT network" no meio da rede. Cones de feixe viraram uma linha fina de boresight (camada "Antenna boresight").
- **Barra vertical escondida** (`hud.css`): no 3D ficam só Home e 2D/3D.
- **Painel Scene** (`ui/preview/scene_panel.py`) substitui a aba View: Analysis map (combo + texto de como foi calculado), Map style (recolhido), Layers, Overlays, View, Tools, Satellite footprint. Só mostra o que o cenário tem (o JS publica `publishCaps`; ações por `sharcMap`, `sharcLayer`, `sharcPress`). Ponte: `caps_changed`/`set_caps` em `web/cesium_preview/spike_widget.py`.
- **Mapa I/N do motor** (`core/engine_maps.py` + `ui/preview/engine_map_runner.py`, thread com debounce): roda 1 snapshot do motor (`SimulationDownlink`/`Uplink`), replica a estação vítima numa grade e usa o próprio `calculate_coupling_loss_system_imt` (canal da vítima, antenas dos dois lados, perdas) e `calculate_external_interference` (potência após controle de potência, sobreposição de banda, canal adjacente, ruído térmico). **Verificado: valor no ponto da vítima = I/N do snapshot do motor (97,318 dB no cenário padrão com ES em 3500 MHz).** 56×56 leva ~5 s, 24×24 ~1,2 s. Só para vítima no solo (SINGLE_EARTH_STATION); para os outros devolve o motivo. Escolhido automaticamente ao abrir a cena; escolha do usuário preservada (`heat.want`).
- Barras de cor dentro da vista (`hud.js` `setColorbars`); lista de camadas no 3D escondida (está no painel); o dock flutuante de legenda não abre mais sozinho.
- Land cover desligado por padrão (`ui/tabs/terrain.py`).
- Testes: `tests/gui/test_engine_maps.py` (3: valor na vítima, mudança de canal muda o mapa, motivos de indisponibilidade), `tests/gui/test_legend.py` (atualizado). Passam.

### Plots do preview (pedido 12): feito
- `core/engine_maps.py` já devolve em `plots`: `spectrum` (PSD por feixe após controle de potência sobre a banda alocada a cada UE; máscara espectral do motor quando há canal adjacente; banda da vítima), `contrib` (interferência de cada BS na vítima, rodando a agregação do motor com só os caminhos daquela BS abertos), `distance` (I/N ao afastar a vítima do centro da rede, ao longo da linha que passa por ela), `noise_dbm`. Conferido: maior contribuição (BS 4 = 3,34 dBm) ≈ I total (97,32 − 93,98 = 3,34 dBm). Unidades do motor: `tx_power`, `rx_interference` e `thermal_noise` estão em **dBm** (o comentário "dBW" em `simulation_downlink.py` está errado).
- PSD por feixe = 44,07 dBm/MHz no cenário padrão, conferido contra o código do motor (`simulation.py:232-235`, `simulation_downlink.py:157-159`). Conta: `tx_power = conducted_power (46) + bs_power_gain (10·log10(8×8) = 18,06, só para o padrão ARRAY) − 10·log10(k = 3)` = 59,29 dBm por feixe. Sobre ≈33 MHz por UE, dá 44,07 dBm/MHz.

- Painel Plots reescrito (`ui/components/preview_panels.py` `PlotsPanel` + `core/engine_plots.py`, matplotlib): resumo à esquerda (I/N da vítima colorido pelo veredito contra o limiar do `heat_style`, I, N, modelo, semente, BS ativas, tempo) e 2 ou 3 gráficos: espectro (PSD por feixe, máscara do motor, banda da vítima, nível da máscara dentro da banda), interferência por BS (top 12, % do total, linhas N, N+limiar, I total; legenda numa faixa vazia abaixo das barras) e I/N × distância (só vítima em solo, com distância de cruzamento). Alimentado por `EngineMapRunner.result_ready`; satélite (SSS) agora também roda o motor (`engine_maps._space_victim`, sem mapa de solo).
- Removido o caminho antigo de espaço livre: `preview_extras.plots`, `PyBridge.set_plots/set_satellite`, sinais `plots_changed/satellite_changed` e as chamadas em `app.js`.
- Exportação (File > figuras): `figure_export.export_figures(scene, folder, engine=...)` grava `heatmap_engine_inr` e `plots` (empilhados, fundo branco, título com I/N, I, N e modelo).
- Máscara `IMT-2020` do motor só tem tabela para BS outdoor entre 24,25 e 86 GHz; abaixo disso o motor quebra (`mask_dbm` ausente). `engine_maps._reason` traduz o erro e o help do catálogo avisa: usar `3GPP E-UTRA`.
- Conferido com 3 resultados reais salvos em `tests/gui/data/engine_result_{es,es_adjacent,sss}.json` (3500 MHz, 100 MHz, downlink, FSPL, semente 157): soma de potência das BS = I total (±0,2 dB); I/N = I − N (±0,02 dB). ES co-canal +97,3 dB; ES 3620/20 MHz só com máscara E-UTRA +25,8 dB, cruzamento −6 dB em 5,51 km; SSS −33,9 dB. Testes: `tests/gui/test_engine_plots.py` (12).
- HOTSPOT no preview falhava ao acaso (~27% dos sorteios): `core/geometry_3d.py` sorteava sem semente e usava atributos velhos da janela (isd 600, 3 hotspots) em vez do YAML atual. Agora usa `_preview_rng(data)` (semente do cenário, RANDOM→42) e o YAML prevalece. MACROCELL e outros ramos ainda leem atributos da janela por cima do YAML: revisar.

### Modelos 3D a partir do motor (pedido de 2026-12-13, fase 1 de 4): feito
- `core/station_models.py`: mastro com a altura da antena do motor; um painel por setor com a abertura do array do motor (`n_columns·dh·λ` × `n_rows·dv·λ`, espaçamentos em λ), no azimute do setor e inclinado pelo downtilt mecânico; estação terrena com pedestal vertical e refletor do diâmetro do motor (padrões sem diâmetro: 20·log(D/λ) ≈ G − 7,7, ITU-R F.699), f/D 0,35, alimentador no foco. JS: `addSiteModels`, `addEarthStationModels` em `app.js`.
- Convenção de eixos conferida no CesiumJS 1.119 do vendor via Node (`tests/gui/test_station_models.py`): glTF +Z = boresight, +X = esquerda, heading = −azimute, pitch = elevação.
- Corrigido: lóbulo de ganho espelhado esquerda/direita (`gain_lobe.build_lobe_model`, sinal de x); estação terrena 97 m abaixo do terreno em cena composta (`cesium_bridge._share_ground`).
- Próximas fases: 3 mapas de calor com o modelo de canal IMT do motor; 4 Fresnel em escala real com perfil do enlace.

### Feixes por snapshot (fase 2 de 4): feito
- O preview agora é o snapshot 1 de uma rodada: `engine_scene.build_engine_scene` sorteia com a semente secundária (`snapshot_seed`, igual a `sharc/model.py`) e na ordem do motor: `calculate_coordinates()` sem gerador (como `Simulation.initialize`), depois `calculate_coordinates(rng)`, BS, sistema, UE. Antes usava a semente geral e outra ordem, então UEs e HOTSPOTs não eram os da rodada.
- `core/beam_lobes.py`: roda `Simulation.connect_ue_to_bs` e `Simulation.select_ue` do motor em cópias das estações (estado do RNG guardado em `EngineScene.rng_state`). Resultado: um feixe por UE escalonado, com direção cortada pelo alcance de varredura como no motor, ganho para o UE e ganho para a vítima pelo `calculate_gain` do motor, co-canal e adjacente (`adjacent_antenna_model`); `g_victim_dbi` é o do canal que o motor agrega (`victim_channel`, regras de `Simulation.__init__`). Lóbulo GLB (grade 5°×4°) para os 24 feixes que mais iluminam a vítima, todos na mesma escala (raio 1 = pico do feixe mais forte); os demais aparecem como eixo.
- JS: `addSnapshotBeams` (hex e indoor) desenha lóbulo por feixe (heading = −azimute do setor), eixo até a distância do UE (tracejado se cortado) e UE escalonado, com cor pelo ganho para a vítima e legenda própria. Botão Lobes. O lóbulo de boresight só aparece sem feixes.
- Medido com 36 lóbulos: 1,0 s (o `_super_position_matrix` do motor domina; com o teto atual de 24 lóbulos não foi medido); GLB de 208 KB cada. Pico do lóbulo puxado até ~6° para o eixo do setor em feixes a ~58° (diagrama do elemento); o UE recebe até ~1,1 dB abaixo do pico.
- `model_factory.register`: limite 128 e reregistro renova a posição (antes um modelo em uso podia ser despejado). `gain_lobe._smooth_normals` usa `np.bincount`.
- Testes `tests/gui/test_beam_lobes.py` (6): posições e atividade do preview = `engine_maps._run_snapshot` (MACROCELL e HOTSPOT); feixes e índices = `sim.link`/`bs_to_ue_beam_rbs`; ganho para a vítima = `sim.imt_system_antenna_gain` e, no canal adjacente, `imt_system_antenna_gain_adjacent` (forma `(n_sys, num_bs·K)`); pico do lóbulo dentro de uma célula do pico fino; escala comum conferida no raio do GLB. Suíte GUI: 366/366. Capturas reais: vista geral e vista de cima de três feixes isolados (BS 18 az 59,4°: lóbulos apontando para os UEs (conferido só visualmente nas capturas)).
- Cache: `engine_scene._beams` refaz os lóbulos se um GLB saiu do registro (`model_factory.has_uri`).
- Achado no motor (não corrigido): SINGLE_BS com `azimuth: random` não é reprodutível. `Simulation.initialize()` chama `calculate_coordinates()` sem gerador e o padrão `np.random.RandomState()` usa entropia. Medido: 324°, 250° e 251° em três processos com a mesma semente. INDOOR com todos os prédios: mesmo padrão (só lido no código). O preview não consegue igualar a rodada nesses casos.
- Armadilha de teste: `tc.find('failure') or tc.find('error')` no JUnit XML esconde falhas (Element sem filhos é falso). Conferido: as rodadas antigas estavam limpas mesmo assim.

### Módulo híbrido CesiumJS + Godot 4 (pedido de 2026-12-13): em andamento
- Exigência do usuário: manter fotorrealismo e fotogrametria com o token ion atual, todo o framework Cesium, com o ganho do Godot; um híbrido de verdade.
- Caminho: plugin "3D Tiles for Godot" (Battle Road Labs, cesium-native, Apache-2.0, binário Win64 v1.0.1). API vista no código: `CesiumGDConfig.set_access_token`, `Cesium3DTileset.set_ion_asset_id` (2275207 = Google Photorealistic), `CesiumGeoreference` (lat/lon/alt, `get_tx_ecef_to_engine`). Godot 4.4.1 (`--wid` embute a janela num HWND do Qt).
- Baixados e conferidos (SHA512 do Godot, SHA256 do plugin) em `C:\tools\godot\dl`, extraídos em `C:\tools\godot\4.4.1` e `C:\tools\godot\plugin_v1.0.1`.
- Feito (2026-12-14), sem rodar o Godot ainda: projeto `sharc/gui/godot_view` (`main.gd`: tiles ion 2275207 + cena do motor em ENU, partículas como traçador, sol/sombras), `core/godot_view.py` (cena JSON + GLBs, cópia do plugin, `--wid`, câmera por socket TCP local, token só por variável de ambiente), slot `set_camera` no `PyBridge`, envio da pose no `app.js` (`setCameraSync`), menu View > Hybrid 3D view (Godot). Testes: `tests/gui/test_godot_view.py` 20/20.
- Pendente: o `--import` headless do Godot foi negado pelo modo automático; sem ele nada foi verificado no Godot (mapeamento de eixos ENU->Godot, encaixe da janela, sincronia da câmera). O plugin grava o token em texto puro em `%APPDATA%\Godot\app_userdata\SHARC Hybrid View\cache\ion_session.dat` (o `main.gd` e o `forget_token()` apagam ao fechar). Conferir se o `cesium-request-cache.sqlite` na mesma pasta guarda a URL com `access_token=`.
- Desenho: a mesma cena JSON do motor alimenta o CesiumJS (análise) e o Godot (Forward+: sombras na fotogrametria, neblina volumétrica, partículas na GPU, decal do mapa de calor projetado nos prédios, Fresnel com interseção por profundidade). Câmera sincronizada por socket local; GLBs servidos pelo `local_server.py`. Tudo que não vier do motor (p.ex. visada contra a fotogrametria) deve ser rotulado como geometria, não resultado do motor.

### Getting Started (pedido 6) e tour
- `core/guides.py` (dados, sem Qt): 30 guias, 296 passos, em 7 grupos: estação em terra (FSS ES, TVRO, FS, MetSat, EESS ES, RAS, terminal MSS, RNSS), satélite receptor (FSS SS, EESS SS, satélite MSS), interferência em IMT (HAPS, MSS_SS, MSS_D2D: definem `imt.interfered_with`), IMT a partir do céu (MSS-DC, NTN), primeiros passos, conceitos e ferramentas. Cada guia de sistema tem intro, tipo de sistema, bandas, portadora IMT, co/adjacente, ACLR/máscara/ACS, receptor, antena, apontamento, canal, rede IMT, antena e potência da BS, UE e controle de potência, cena 3D, snapshots, run e resultados. `apply` só ajusta opções do motor (sistema, padrão, apontamento, canal); números do estudo nunca são inventados.
- `ui/shell/guide_page.py`: aba "Getting started" (Start page > Learn, Help > Getting started guides) com cardápio de cartões, painel de detalhes (diagrama interferente → canal → vítima e lista de passos) e "Start interactive guide", que toca o guia no `TourOverlay`.
- `ui/shell/tour.py`: `TourStep` ganhou `keys`, `apply`, `tip`. O overlay recorta as linhas de parâmetro do passo (`ParamPage.highlight`, propriedade `guided`), acompanha a rolagem, marca "Done" quando o usuário edita uma das chaves (assinatura no `ScenarioModel`; a própria aplicação é ignorada) e tem "Apply suggested settings". Tour principal reescrito (sem toolbar/Fresnel/abas antigas).
- Raiz da árvore "Victim system" virou "Other system" (em HAPS/MSS o IMT é a vítima).
- Fileira dupla "Properties | View" corrigida (`_hide_stale_dock_tabbars` no workbench): era uma QTabBar antiga deixada pelo Qt.
- Testes: `tests/gui/test_guides.py` (chaves/páginas/opções existem no catálogo, todos os 5 sistemas do motor cobertos, guia tocado de ponta a ponta na janela real). Suíte GUI completa: 339 testes, 0 falhas (após atualizar `test_terrain_streaming` para o land cover desligado por padrão).

## Pendente (ordem sugerida)

1. ~~Plots~~: feito (ver acima). Falta revisar o diálogo "Link budget" (`preview_extras.links`, espaço livre nominal).
2. **Ferramenta de perfil de enlace** (substitui Fresnel): clicar num enlace BS→vítima e mostrar terreno, linha de visada, 1ª zona de Fresnel na frequência real e a perda do canal configurado com os termos do motor (P.452 etc.). Ferramenta de medida (distância, azimute, elevação).
3. "Raios" = overlay "Interference paths to the victim" (cor pela contribuição do motor; conferir que usa os mesmos números do `contrib`). **Frentes de onda não voltam**: o SHARC não faz ray tracing; só se `docs/proposal_raytracing/` for implementado.
4. Mapas "Aggregate IMT PSD" e "Strongest BS received power" (`core/heatmap.py`) ainda são espaço livre: refazer com o acoplamento intra-IMT do motor (`calculate_intra_imt_coupling_loss`) ou remover.
5. ~~Duas fileiras de abas "Properties | View"~~: feito.
6. Revisar visual de cada cenário (SES, SSS, HAPS, MSS_SS, MSS_D2D, países) com screenshots; garantir que cada ferramenta funciona ou some.
7. ~~Getting Started~~: feito (ver acima). Falta revisão visual de cada guia com screenshots.
8. Revisar `catalog_text.json`; salvar/abrir projeto com valores "pinned"; atualizar `GUI_REQUESTS_MAP.md`, `GUI_BACKLOG.md`, índice AST e graphify.
9. Defaults da GUI deixam o run real quebrado: `polarization_loss` vazio (o motor dá ValueError) e ES 3800 MHz × IMT 3500 MHz (sem sobreposição, I/N −inf). O painel do mapa já mostra o motivo; decidir defaults com o usuário.
10. Rodar a suíte GUI completa: `SHARC_GUI_NO_RESTORE=1 QT_QPA_PLATFORM=offscreen python -m pytest tests/gui -q` (segfault 139 na saída do processo é teardown do Qt e já existia). Depois revisão de código e só então perguntar sobre commit.

## Como ver o preview (screenshots)

Scripts em `C:\Users\thiag\AppData\Local\Temp\claude\s\331150396105\scratchpad\` (podem sumir): `scene_shot.py <SYSTEM> 1` (liga ES em 3500 MHz e polarization 3 dB, abre a aba 3D, salva `scene_<SYSTEM>.png` e imprime mapas/camadas do painel), `em_test.py <n> <freq>` (roda `engine_maps` sem tela). Rodar de `sharc/gui`. O Cesium precisa de janela real (`QT_QPA_PLATFORM=windows`); offscreen não inicializa WebGL.

## Hydra / troca para claude-b (pedido 14)

O hydra hoje só troca de conta em erro ou cooldown (`routes.toml` tem `limits.cooldown_minutes` e `timeout_seconds`; nenhuma regra de % de uso). A sessão do Claude Code não troca de conta sozinha. Implementar exige mudar `D:/my_projects/hydra_sentry` (ler o % de uso da conta e adicionar algo como `switch_at_pct = 80`). Ainda não feito; confirmar com o usuário.
