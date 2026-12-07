# Efeitos e transições (v7.23, 06/12/2026): formato no projeto.json

Contrato entre o motor (render.py, premiere.py) e a página (editor_modelo.html). Tudo opcional:
projeto sem nenhum campo novo sai igual ao v7.22.

Números de referência vêm da pesquisa (`pesquisa-efeitos/relatorio.md`) e do protótipo
(`efeitos-demo/proto/fx.py`, prévias em `efeitos-demo/saida/*.mp4`). "px de 1080" = pixels num
quadro cujo lado MENOR tem 1080; em outro tamanho escala junto (k = lado menor / 1080).
x, y de efeito = fração do quadro inteiro (0 a 1, origem no canto de cima à esquerda).

## No trecho (anda junto com o trecho quando ele é reordenado)

| campo | exemplo | o que faz |
|---|---|---|
| `foco` | `{"x": 0.5, "y": 0.42}` | centro do `zoom` do trecho (padrão: centro do quadro). |
| `movimento` | `{"tipo": "aproximar", "forca": 0.08}` | zoom lento de 0 até (ate - de), curva S (ease-in-out); no congelado segura onde parou. `aproximar` vai de `zoom` até `zoom*(1+forca)`; `afastar` faz o contrário. forca 0.02 a 0.3 (padrão 0.08). Centro = `foco`. |
| `balanco` | `1` | câmera na mão: deriva lenta (senoides 0,37/0,83/1,3 Hz), 8 px de 1080 e 0,4° vezes o valor (0 a 3). Zoom de margem automático pra não aparecer borda. |
| `espelhar` | `true` | vira a imagem na horizontal. |
| `cor` | `{"brilho": 0.05, "contraste": 1.1, "saturacao": 1.2, "temperatura": -0.3}` | brilho -0.3 a 0.3 (0 = normal), contraste 0.5 a 1.5 (1), saturacao 0 a 2 (1; 0 = preto e branco), temperatura -1 (frio/azul) a 1 (quente/laranja) (0). |
| `transicao` | `{"tipo": "dissolver", "dur": 0.47}` | transição ENTRANDO neste trecho (do anterior pra ele). No 1º trecho só `escurecer` vale (abre do preto). Não muda a duração do vídeo: metade antes do corte, metade depois. |
| `congelar` | `{"dur": 1.5, "flash": true, "aproximar": 0.08}` | congela o ÚLTIMO quadro do trecho por `dur` s (som mudo nesse tempo). `flash` = flash branco na entrada; `aproximar` = zoom lento durante o congelado (0 = parado). A duração do trecho passa a ser `(ate - de) + congelar.dur` (a página e o render contam assim; legendas depois andam junto). |

Com bruto do OmeTV empilhado (`midia.empilhar`), `movimento` e `balanco` agem em cada câmera
separada (a divisória não mexe).

Tipos de `transicao` (dur padrão horizontal / vertical):
- `zoom` 0.4 / 0.27: A acelera pra dentro (1 -> 1,5x), B chega de dentro (1,5 -> 1x), borrão de movimento. Sem sobreposição.
- `dissolver` 0.47 / 0.3: cruza A e B (usa a sobra do arquivo depois de A e antes de B; sem sobra, repete o quadro da ponta).
- `escurecer` 0.6 / 0.4: A escurece até preto, B abre do preto.
- `chicote` 0.4 / 0.3: A sai pra esquerda e B entra pela direita, borrão só na horizontal (usa sobra como o dissolver).
- `flash` 0.3 / 0.25: clareia até branco no corte e volta.
- `glitch` 0.27 / 0.2: canais RGB separados + saltos de posição, quadro a quadro, centrado no corte.
- `desfoque` 0.5 / 0.35: A desfoca até o corte, B começa desfocado e foca.

## Lista `efeitos` (tempo NO VÍDEO FINAL, como sfx e legendas)

Todo item: `tipo`, `de`, `ate`, opcional `pista` (linha na página), `desativado`, `camera`.
`camera` (índice do recorte em `empilhar`, 0 = de cima) prende o efeito na faixa daquela câmera
quando o trecho embaixo é empilhado; x, y continuam fração do quadro inteiro.

| tipo | campos (padrão) | o que faz |
|---|---|---|
| `punch` | `zoom` 1.2, `x` 0.5, `y` 0.42 | zoom seco (sem animação) de `de` a `ate`, em volta de x,y. |
| `crash` | `zoom` 1.5, `x`, `y`, `quadros` 3 | zoom violento em `quadros` quadros (expo-out) + tranco, segura até `ate`. |
| `tremida` | `forca` 1 (= 30 px de 1080 e 1°) | sacudida forte no começo que some em `ate`-`de` (padrão 0.5 s); X maior que Y. |
| `destaque` | `x`, `y`, `raio` 0.16 (fração do lado menor), `escurecer` 0.6, `zoom` 1.15, `anel` true | escurece em volta de um círculo em x,y, anel branco no círculo, aproxima devagar. Entra e sai em 0,2 s. |
| `flash` | `forca` 0.9 | sobe linear em min(0.06, (ate-de)/4) s a partir de `de` até a força, desce linear até 0 em `ate`. |

## Clipe por cima (`sobre`)

| campo | exemplo | o que faz |
|---|---|---|
| `entrada` | `"mola"` ou `"surgir"` | mola: 50% -> 120% em 5 quadros e assenta em 100% em mais 7. surgir: fade de 0,2 s. |
| `saida` | `"mola"` ou `"sumir"` | mola: encolhe até sumir nos últimos 0,2 s. sumir: fade de 0,2 s. |
| `espelhar`, `cor` | igual ao trecho | |
| `metade` | `"direita"` / `"esquerda"` / `"cima"` / `"baixo"` | TELA DIVIDIDA: o clipe preenche essa metade (cobrindo, centro) e o vídeo principal vai pra outra metade (recorte do centro). Ignora largura/x/y. |

## Legenda e balão

- `animar`: `"palavra"` na legenda/balão (ou em `estilo.legenda.animar` / `estilo.balao.animar` pra todas; `"nenhum"` no item desliga): as palavras aparecem uma a uma, cada uma com fade + desfoque de 0,12 s, espalhadas nos primeiros 70% do tempo do item (no máximo 0,35 s por palavra). Com EN e PT, as duas linhas animam juntas (palavra i de cada uma no mesmo passo proporcional).

## Projeto

- `granulado`: 0 a 1 (0.3 = leve, filme). Ruído que muda a cada quadro, por cima do vídeo e embaixo dos textos.

## Premiere (XML)

- vira efeito nativo: `dissolver` (Cross Dissolve), `escurecer` (Dip to Black), `espelhar` (Horizontal Flip), `foco`+`zoom` (Escala/Centro).
- o resto (movimento, balanço, cor, punch/crash/tremida/destaque/flash, chicote/zoom/glitch/desfoque/flash de transição, congelar, mola, tela dividida, palavra a palavra, granulado) vai listado no marcador "Leia" com o tempo de cada um; o vídeo final do render (trilha de referência) mostra como ficou.

## Áudio desvinculado do vídeo (v7.25, pedido do Zaza 07/12/2026: "agrupar/desagrupar")
Na página, o trecho aparece como 2 faixas ligadas (vídeo em V1, som em A1), como no Premiere. Desagrupar:
- o trecho ganha `"mudo": true` e `"vinculo": "<id>"`;
- entra em `sfx` um item `{"midia": <a do trecho>, "em": <início do trecho no vídeo final>, "inicio": <de do trecho>, "duracao": <ate - de>, "faixa": <faixa do trecho, padrão 0>, "volume": <volume do trecho x faixa>, "fala": true, "vinculo": "<mesmo id>"}` (reduzir_ruido/realcar_voz do trecho vão junto).
- Daí o som anda/corta sozinho (é um sfx normal). Agrupar de novo: se o sfx com o mesmo `vinculo` ainda bate com o trecho (mesmo em/inicio/duracao, tolerância de 1 quadro), volta pro trecho (tira `mudo`/`vinculo`, apaga o sfx); se não bate, só tira o `vinculo` dos dois.
- Render: sfx com `fala: true` entra junto da voz (não abaixa no ducking); `faixa` escolhe a faixa de áudio do arquivo. Testado: exemplos/teste_efeitos/projeto_desv.json.
- Trecho com várias `faixas`: um sfx por faixa, todos com o mesmo `vinculo`, volume = volume do trecho × volume da faixa. Reagrupar só volta pro trecho se TODOS baterem (volta as faixas com o volume de cada sfx); senão tira o `vinculo` de todos.
- Clipe por cima (`sobre`) com som: desagrupar = `sobre.mudo: true` + `vinculo`, e sfx SEM `fala` (continua abaixando no ducking, como o som do clipe por cima), com `faixa`, `inicio` (o `de` do clipe), `duracao`, `em`, `volume` e reduzir_ruido/realcar_voz se tiver. Reagrupar: mesma regra do trecho.

## Vazio entre trechos (ímã desligado, v7.25, pedido do Zaza 07/12/2026)
- Trecho com `"antes": <segundos>`: vazio preto e mudo antes dele (só gravar se > 0). O início do trecho no vídeo final = soma de (antes + duração) dos anteriores.
- Trecho com `antes` > 0 não faz `transicao` (página e render ignoram; o campo fica guardado e volta a valer se o buraco fechar).
- Render: buraco entra como preto + silêncio no concat (e no pré-render). Premiere: os clipes já caem no tempo certo, o buraco fica vazio na trilha. fazer.py conta o `antes` ao achar a fala dos sfx.

## Cor estilo Lumetri (v7.26)
`cor` (trecho e clipe por cima) ganha, além de brilho/contraste/saturacao/temperatura: `exposicao, tonalidade, realces, sombras, brancos, pretos, vibracao, nitidez` (-1 a 1, 0 = normal), `desbotado` e `vinheta` (0 a 1). Só grava o que sai do normal. Fórmulas (página e render iguais), x = canal 0..1:
1) x1 = clip(x·2^(1,5·exposicao)); 2) x2 = x1 + 0,15·pretos·(1-x1)^4 + 0,14·sombras·6,75·x1·(1-x1)^2 + 0,14·realces·6,75·x1^2·(1-x1) + 0,15·brancos·x1^4; 3) x3 = 0,2·d + x2·(1-0,28·d) (d = desbotado); 4) tonalidade t: R += 0,05t, G -= 0,10t, B += 0,05t.
Depois eq (contraste, saturação × (1+0,6·vibracao), brilho), temperatura, nitidez (n>0 unsharp 5x5 amount 1,0n; n<0 desfoque sigma 3|n|) e por último vinheta: pixel × (1 - 0,8v·smoothstep(0,4; 1; distância do centro / meia diagonal)). No clipe por cima o render aproxima a vinheta com o filtro vignette.
