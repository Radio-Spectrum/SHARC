REFERENCIA PUBLICADA HUAWEI: RLAN INDOOR, IMT DOWNLINK

Fonte: ECC PT1(23)205, Huawei, 1 September 2023.
Figura 11(a), pagina 28; o mesmo painel aparece na Figura 4(a), pagina 19.
O caminho e SHA256 do PDF recebido constam do JSON ao lado do CSV.

O CSV contem digitalizacao aproximada das tres curvas do painel indoor. O PDF
traz uma imagem raster, sem as amostras numericas da simulacao. As coordenadas
dos eixos foram calibradas na imagem original de 1610 x 764 pixels. A resolucao
horizontal e aproximadamente 0.279 dB/pixel; espessura dos tracos e interpolacao
limitam a precisao. Nao interpretar os quatro decimais do CSV como essa precisao.
Os pixels da legenda e do marcador de deteccao foram excluidos. Nao houve ajuste
das curvas para aproximar os resultados SHARC ou para forcar o ponto de 75%.

Definicoes (o arquivo JSON registra as mesmas definicoes):
- imt_total_over_air_prx: potencia IMT total no local, somando os feixes das BSs
  em 80 MHz, sem ganho de antena ou body loss do UE. E a curva relevante para
  o limiar RLAN de -60 dBm/80 MHz e os aproximadamente 75% abaixo desse limiar.
- imt_intercell_pi: interferencia IMT intercelular no UE, incluindo ganho e body
  loss do UE. Nao e interferencia Wi-Fi nem a potencia total recebida no RLAN.
- imt_wanted_ps: sinal util IMT no UE, incluindo ganho e body loss do UE.
  Nao e uma curva de interferencia.

A curva PRx digitalizada resulta em CDF(-60 dBm) = aproximadamente 0.75085.
As curvas PS e PI ficam inicialmente ocultas nos HTMLs comparativos e podem ser
ativadas pela legenda. A curva PRx fica visivel, em preto, com o marco de 75%.

O documento nao fornece curvas distintas para LF20/LF50/LF90. A mesma referencia
publicada aparece nos tres graficos DL. Nao ha referencia Huawei para UL neste
documento e a comparacao nao foi aplicada aos graficos UL.

Os seis tracos de cada HTML SHARC sao preservados integralmente. Novos arquivos
recebem o sufixo _huawei; os HTMLs originais e CSVs de simulacao nao sao alterados.
As previas PNG usam uma selecao de pontos da CDF apenas para renderizacao; os
HTMLs comparativos mantem todos os pontos originais das seis series SHARC.

Para regenerar depois de atualizar os HTMLs da campanha (a partir de sharc/):
    python plot_huawei_comparison.py --campaign HUAWEI
Opcional: --lf 20 50 90, --show-ue-reference, --no-preview.

Para repetir a extracao, usando Python com pypdf, Pillow e numpy:
    python plots/digitize_huawei_reference.py "<PDF ECC PT1(23)205>"

Interpretacao: comparar PRx principalmente com a serie de potencia IMT recebida
no Wi-Fi (Wi-Fi - Externa), observando as diferencas de populacao, ganhos e perdas.
Os CSVs legados Wi-Fi do modo atual selecionam nos ativos; isso nao representa
automaticamente uma amostragem de todos os locais de sensoriamento do estudo.
Assim, CDF(-60) dessa serie nao e, por si so, a taxa de falha de deteccao da CCA.
A curva publicada e uma referencia de comparacao, nao uma validacao de cenario
identico: por exemplo, o documento usa 45 dBm/80 MHz totais de BS e os YAMLs
atuais usam 22 dBm por elemento em 80 MHz (46.08 dBm totais com 256 elementos).

Validacao realizada:
- Revisao visual das paginas 19 e 28, do painel original e das curvas extraidas.
- Tres curvas monotonicas, 201 pontos por curva; nenhuma correcao monotona foi
  necessaria. A digitalizacao reproduz os aproximadamente 75% no limiar pedido.
- Remover somente o bloco acrescentado recupera cada HTML original byte a byte.
- As seis series foram preservadas nos tres LFs, sem reamostragem no HTML.
- Conferencia visual das tres previas PNG e do layout interativo no navegador;
  alternancia da curva PI pela legenda conferida.
