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
| `entrada` | `"mola"`, `"surgir"` ou `"desfoque"` | mola: 50% -> 120% em 5 quadros e assenta em 100% em mais 7. surgir: fade de 0,2 s. desfoque (v7.40): ver seção v7.40. |
| `saida` | `"mola"`, `"sumir"` ou `"desfoque"` | mola: encolhe até sumir nos últimos 0,2 s. sumir: fade de 0,2 s. desfoque (v7.40): ver seção v7.40. |
| `movimento`, `balanco`, `ancora` | ver seção v7.40 | zoom lento ancorado e flutuar no clipe por cima. |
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

## v7.27 (pedido do Zaza 07/12/2026): Efeitos por clipe, Filtros e layout tipo CapCut
Pedido dele: "efeito, filtro e transição são 3 coisas diferentes e deveriam ter 3 opções diferentes"; "granulado só aparece sem nenhum clipe selecionado e cai em todos os clipes, não faz sentido". Efeito = tipo aba Efeitos do CapCut (granulado, TV, olho de peixe...); Filtro = look de cor; Transição = no corte.

### `fx` no trecho e no clipe por cima (`sobre`)
Lista `fx`: efeitos que valem o clipe inteiro (andam com ele quando reordena, corta ou duplica: no corte os dois pedaços ficam com a lista). Item: `{"tipo": ..., "forca": 0..1, <campos do tipo>, "area": "cena"|"tela", "desativado": true}`. Só grava o que sai do padrão.
- `area` (padrão `"cena"`): com `encaixe` `borrado`/`conter` (clipe em moldura), `cena` pega só a imagem do clipe, não o fundo borrado/faixas; `tela` pega o quadro inteiro naquele tempo. Sem moldura, tanto faz.
- Ordem de aplicação: cor/filtro do clipe -> fx na ordem da lista -> (depois do clipe) textos por cima de tudo. Textos e balão nunca recebem fx.
- Os mesmos tipos também valem na lista `efeitos` do projeto (camada com `de`/`ate` no tempo final, pega a tela toda naquele intervalo), como os punch/crash/... de v7.23.
- Projeto antigo com `granulado` no projeto: render continua tratando como granulado em tudo. A página, ao abrir, converte em `{"tipo":"granulado","forca":g}` em cada trecho e apaga `P.granulado`.

Tipos (forca padrão entre parênteses; "px" = px de 1080, escala com o lado menor). O render é a referência; a prévia da página imita (WebGL onde canvas 2D não dá) e pode ser aproximada nos detalhes aleatórios:
| tipo | campos | o que faz |
|---|---|---|
| `granulado` | forca (0.3) | o ruído de v7.23.1 (meia resolução + overlay), agora por clipe. |
| `tv_antiga` | forca (0.7) | linhas de varredura (1 linha escura a cada 3 px, opacidade 0.35f), tela curva (barril leve, sem borda preta), canais R/B separados 3f px na horizontal, vinheta 0.5f, ruído leve, brilho piscando ±3%f. |
| `vhs` | forca (0.7), `texto` ("PLAY ▶", "" desliga), `data` (false) | cor vazando 6f px pro lado, saturação 0.85, 2 faixas horizontais (4% da altura) deslocadas 12f px descendo devagar, ruído; texto branco mono canto de cima à esquerda; data "DEZ 07 2026" embaixo à esquerda se `data`. |
| `vigilancia` | forca (1), `modo` ("pb" ou "noturna"), `hora` ("02:14:07") | P&B (noturna: verde) com contraste 1.2, granulado 0.35, "● REC" vermelho piscando 1 Hz em cima à esquerda, relógio correndo a partir de `hora` em cima à direita, 4 cantos de mira brancos, vinheta 0.4. forca = mistura com o original nas cores. |
| `rgb` | forca (0.5), `pulsar` (false) | vermelho pra um lado e azul pro outro, 10f px; `pulsar` multiplica por abs(sin(2π·2·t)). |
| `olho_peixe` | forca (0.6) | estufa o centro (barril), forte em 1; zoom de compensação pra não aparecer borda preta. |
| `filme_antigo` | forca (0.7) | sépia (mistura f), 1 a 3 riscos verticais finos por quadro, poeira (pontos), brilho oscilando ±5%f, granulado 0.25. |
| `brilho_suave` | forca (0.5) | partes claras irradiam: desfoque forte (sigma 20 px) das áreas acima de 60% de brilho, misturado em screen com opacidade 0.6f. |
| `vazamento_luz` | forca (0.6) | mancha laranja/vermelha (gradiente radial) atravessando o quadro da esquerda pra direita em ciclos de 4 s, screen com opacidade 0.7f. |
| `cor_isolada` | forca (1), `cor` ("#d02020"), `tolerancia` (0.25) | tudo P&B menos a cor escolhida (mistura f). |
| `pixelizar` | `bloco` (0.04 = fração do lado menor), `ret` (opcional {x,y,w,h} frações) | mosaico na tela/cena toda ou só no retângulo. |
| `barras_cinema` | `proporcao` (2.39) | faixas pretas em cima e embaixo até a proporção; entram nos primeiros 0.3 s e saem nos últimos 0.3 s. |
| `rastro` | forca (0.5) | cópias transparentes seguindo o movimento (quadro anterior misturado, decaimento 0.6+0.3f). |
| `onda` | forca (0.5) | ondulação horizontal senoidal: amplitude 12f px, comprimento de onda 25% da altura, 1 ciclo/s. |
| `negativo` | forca (1) | cores invertidas (mistura f). Normalmente curto, na camada `efeitos`. |
| `contorno` | forca (1) | só as bordas brancas sobre fundo escuro (raio-X); mistura f com o original. |

### Filtros = presets de `cor`
Filtro continua sendo um conjunto de valores de `cor` (Lumetri, v7.26), agora com 2 campos novos (tom dividido, como Shadow/Highlight Tint do Lumetri):
- `tom_sombras` e `tom_realces`: `{"matiz": 0..360, "forca": 0..1}`. Render: colorbalance com sombras (rs,gs,bs) e realces (rh,gh,bh) = 0.3·forca·(c - média(c)), c = RGB do matiz com saturação e valor 1. Página imita: peso sombras (1-L)², realces L² (L = luma), pixel += peso·0.3·forca·(c - média(c)).
Lista de filtros da aba (página): os 8 de v7.26 + teal_orange (sombras matiz 190, realces 30), thriller_verde, bleach_bypass, frio_investigacao, quente_dourado, filme_desbotado, sepia, vivido_pop (página define os valores; render só lê `cor`). Mesmos nomes repetidos ficam um só.

### Premiere
`fx` e os filtros novos vão no marcador "Leia" (tipo, clipe e tempo), como os outros. `negativo` pode virar Invert, `pixelizar` Mosaic se for fácil; senão Leia.

### Render: números exatos (motor/efeitos.py, v7.27)
Sem mudar campo nem semântica: é como o render faz cada tipo, pra prévia imitar. f = `forca` (já com o padrão do tipo), k = lado menor do QUADRO / 1080 (px abaixo são "px de 1080"), w x h = tamanho da área (a cena do clipe em moldura, o clipe por cima, ou a tela), T = segundos desde o começo do clipe (na camada `efeitos`, desde `de`; o congelado continua contando). "Mistura f" = resultado·f + original·(1-f).
- Onde entra: trecho com moldura e `area` cena: o efeito vai só na imagem do clipe (cor/espelhar vão nos dois lados, efeito depois da cor), antes de juntar com o fundo; sem moldura ou `tela`: no quadro inteiro do trecho, depois de cor, vinheta, movimento/balanço/congelar. Na sobra de uma transição cruzada (dissolver/chicote) o clipe já aparece com os efeitos (T continua o do clipe: negativo antes de B começar). Clipe por cima: `cena` = só o clipe (a transparência do PNG volta por cima depois; efeitos que entortam, como onda/olho de peixe, não entortam a transparência); `tela` = vira um item da camada `efeitos` de `em` a `em`+duração (pega o vídeo e todos os clipes por cima naquele tempo). Camada `efeitos`: o efeito vale do quadro round(de·fps) até round(ate·fps) (exclusive). Textos e balão sempre por cima, sem efeito.
- `granulado`: fonte cinza em meia resolução, noise c0s=40 temporal uniforme, ampliada bilinear, blend overlay com opacidade 0,2 + 0,6·f (igual v7.23.1).
- `olho_peixe`: K = 0,8·f. Origem do pixel = centro + d·(1 + K·r²), r = distância do centro / meia diagonal (1 no canto) (filtro lenscorrection, bilinear); depois zoom s = raiz de s³ − s² − K = 0 (×1,002 de folga), que leva o canto de volta ao canto: nunca aparece preto. (f=0,6 → K 0,48, s 1,32; f=1 → K 0,8, s 1,45.)
- `tv_antiga`: barril igual ao olho de peixe com K = 0,15·f; vermelho round(3fk) px pra esquerda e azul pra direita; brilho + 0,03f·(0,5 sin(2π·9,1T) + 0,5 sin(2π·23,3T + 0,7)); granulado 0,1; máscara preta: linha escura = a última de cada período de max(2, round(3k)) px, alfa 0,35f, combinada com a vinheta v7.26 de força 0,5f (alfa = 1 − (1 − linha)(1 − vinheta)).
- `vhs`: planos de cor (U e V) deslocados d = round(6fk) px pra direita; saturação 0,85; 2 faixas de altura round(0,04h) deslocadas round(12fk) px pra direita, topo em y = ((y0 + v·T)·h) mod (h − altura da faixa) com (y0, v) = (0,15, 0,07) e (0,62, 0,11); granulado 0,2; texto (padrão "PLAY ▶") em fontes/DejaVuSansMono-Bold.ttf, branco, 46k px, canto em (56k, 56k), sombra preta 60% deslocada 2k px; `data`: data do dia do render no formato "DEZ 07 2026", mesmo tamanho, embaixo à esquerda (56k da borda).
- `vigilancia`: matriz de cor = luma (0,299 R + 0,587 G + 0,114 B) em todos os canais (pb) ou × (0,25, 1, 0,3) por canal (noturna), mistura f com a original; contraste 1,2; granulado 0,35; vinheta v7.26 força 0,4; mira: 4 cantos em L brancos (alfa 235/255) com margem 5% do lado menor da área, braço 9%, espessura max(2, round(4k)) px; "● REC" #ff2a2a 44k px em (margem+28k, margem+26k), aceso quando (T mod 1) < 0,5; relógio HH:MM:SS = `hora` + T, branco, 44k px, alinhado à direita na mesma altura.
- `rgb`: d = 10fk px: vermelho pra esquerda d, azul pra direita d (bordas esticadas). `pulsar`: d·|sin(2π·2·T)| em 6 degraus.
- `filme_antigo`: matriz sépia (0,393 0,769 0,189 / 0,349 0,686 0,168 / 0,272 0,534 0,131) mistura f com a identidade; brilho + 0,05f·(0,6 sin(2π·5,3T) + 0,4 sin(2π·11,7T + 1,3)); 3 riscos verticais de largura max(2, round(2k)) px e altura toda (claro #e8e8e8 55%, escuro #101010 45%, claro #e0e0e0 50%), x = w·(0,08 + 0,84·aleatório que troca a cada 0,5 s) + 3k·sin(1,7·quadro + i), visíveis em 100% / 50% / 25% dos quadros; 6 pontos de poeira escuros de diâmetro max(2, round(5k)) px, cada um em 50% dos quadros, lugar novo a cada quadro; granulado 0,25.
- `brilho_suave`: em meia resolução, cada canal max(0, (v − 153)·2,5) (acima de 60%), desfoque gaussiano sigma 10k (= 20 px em resolução cheia), screen em RGB com opacidade 0,6f.
- `vazamento_luz`: mancha de diâmetro D = 1,3h, a = (1 − dist/(D/2))^1,6, cor (255a, 150a^1,5, 45a^2,5) sobre preto, centro a 40% da altura, borda esquerda em x = −D + (w + D)·(T mod 4)/4; screen em RGB com opacidade 0,7f.
- `cor_isolada`: colorhold (RGB) com similaridade = `tolerancia`, borda suave = min(0,2, tolerancia/2), mistura f.
- `pixelizar`: bloco = max(2, round(`bloco`·lado menor da área)) px, média por bloco com a grade começando no canto de cima à esquerda da área (ou do `ret`). `ret` em frações da área.
- `barras_cinema`: altura de cada barra = (h − w/`proporcao`)/2 arredondada pra par (nada se < 2 px); u = smoothstep(clip(T/0,3)·clip((dur − T)/0,3)), dur = duração do clipe (na camada, ate − de); a barra de cima desce de fora (y = −barra·(1 − u)) e a de baixo sobe (y = h − barra·u).
- `rastro`: média dos últimos 8 quadros com peso d^idade (d = 0,6 + 0,3f; idade 0 = quadro atual), dividida pela soma dos pesos.
- `onda`: x de origem = x + A·sin(2π(y/λ − T)), A = round(12fk) px (inteiro), λ = round(0,25h); borda espelhada (sem preto). A onda desce 1 comprimento por segundo.
- `negativo`: Y, U e V viram v + f·(255 − 2v).
- `contorno`: edgedetect (limiares 0,06 / 0,2), bordas brancas sobre preto, mistura f.
- Tom dividido (`tom_sombras`/`tom_realces`): colorbalance logo depois da temperatura (antes de nitidez e vinheta). c = RGB do matiz (saturação e valor 1); sombras rs,gs,bs e realces rh,gh,bh = 0,3·forca·(c − média(c)). Ex.: teal_orange (190, 30) com forca 1: sombras (−0,183, 0,067, 0,117), realces (0,15, 0, −0,15).
- Encode: com granulado no projeto ou qualquer efeito com ruído (granulado, tv_antiga, vhs, vigilancia, filme_antigo) em trecho, clipe por cima ou camada, o mp4 final sai em veryfast crf 20 (rascunho crf 26), como o granulado de v7.23.1.

## v7.40 (pedido do Zaza 08/12/2026): movimento no clipe por cima (`sobre`)
Pra o mascote de canto (PNG com transparência, cortado pela borda de baixo): zoom lento, flutuar e troca de expressão.
Clipe por cima SEM nenhum destes campos sai igual à v7.39 (mesmo caminho do render). Não vale com `metade` (tela dividida).

| campo | exemplo | o que faz |
|---|---|---|
| `movimento` | `{"tipo": "aproximar", "forca": 0.08}` | zoom lento durante o clipe inteiro, curva S (igual ao do trecho). `aproximar`: 1 -> 1+forca; `afastar`: 1+forca -> 1. forca 0 a 0.5 (padrão 0.08). Cresce a partir da `ancora`. |
| `balanco` | `1` | flutuar: deriva lenta (as mesmas senoides do balanço do trecho: dx 8 px de 1080 × valor, dy 0,8 disso, giro 0,4° × valor em volta da âncora). 0 a 3. SEM zoom de margem. |
| `ancora` | `"baixo"` / `{"x": 0.5, "y": 1}` | ponto fixo do zoom, da mola e do giro, em fração da PARTE VISÍVEL do clipe (o pedaço dele dentro do quadro). Nomes: centro, baixo, cima, esquerda, direita, baixo_esquerda, baixo_direita, cima_esquerda, cima_direita. Sem campo = automático: encosta no lado que toca a borda do quadro (clipe cortado embaixo = y 1; cortado à direita = x 1; nenhum = centro). |
| `entrada: "desfoque"` | `durEntrada` padrão 0.25 | chega desfocado (sigma 12 px de 1080 -> 0, curva (1-u)^1,5), 6% maior (1 + 0,06(1-u)²) e transparência 1-(1-u)². |
| `saida: "desfoque"` | `durSaida` padrão 0.25 | o contrário: sigma 12·u^1,5, cresce 1 + 0,06u², transparência 1-u². |

Só ter `ancora` (sem movimento) já liga o caminho novo: aí a `mola` cresce a partir da âncora (no mascote cortado embaixo, a mola não mostra mais a borda de baixo do PNG).

Conta (render = página = XML), em px do quadro, x pra direita, y pra baixo. Caixa do clipe: x0 = x·k, y0 = y·k (sem `y`: (H-h)/2), w = par(largura·k), h = par(w·altura/largura do arquivo); par = arredonda pra cima até o par.
- Parte visível: [max(x0,0), min(x0+w,W)] × [max(y0,0), min(y0+h,H)]; âncora P = canto da parte visível + (ax, ay) × tamanho dela. "Toca" uma borda = a caixa chega a 1 px dela ou passa.
- s(t) = movimento × mola × zoom do desfoque (t = tempo no clipe, quadro n = n/fps). th(t) = 0,4·b·(0,7 sin(2π·0,23t + 1,3) + 0,3 sin(2π·0,61t)) graus. dx = 8bk·(0,6 sin(2π·0,37t) + 0,3 sin(2π·0,83t + 1) + 0,1 sin(2π·1,3t + 2)) + bx; dy = 6,4bk·(0,6 sin(2π·0,29t + 0,5) + 0,3 sin(2π·0,71t + 2) + 0,1 sin(2π·1,1t)) + by (k = lado menor / 1080).
- Ponto p do clipe vai pra: P + (dx, dy) + R(th)·s·(q − P), com q = Cv + g·(p − Cv) (Cv = centro da parte visível).
- Borda que não descola: com balanço, pra cada borda que o clipe toca, o quanto ela poderia entrar no quadro = amplitude (0,8A em y, A em x) + s_max·(L·sin th_max + D·(1 − cos th_max)), menos o quanto a caixa já passa da borda (L = maior distância horizontal/vertical da âncora até a ponta da parte visível, D = distância da âncora até aquela borda, s_max = (1+forca)·(1,2 se mola)·(1,06 se desfoque)). Se der > 0, o clipe é empurrado pra fora por esse tanto, constante (by > 0 se toca embaixo, < 0 em cima; bx > 0 à direita, < 0 à esquerda). Tocando DUAS bordas opostas (ex.: imagem da altura do quadro), em vez de empurrar usa g = 1 + 2·max(entra)/tamanho visível naquele eixo (zoom de margem em volta de Cv). O zoom do movimento nunca descola a borda: s ≥ 1 em volta de um ponto dentro do clipe só empurra as bordas pra fora.
- Render: clipe no tamanho w×h em yuva444p → fades/transparência do desfoque → premultiply → numa tela transparente (caixa + o que ela cresce/anda + folga, canto em número par) → gblur por quadro (desfoque) → perspective (eval=frame, linear: subpixel, sem tremer) → unpremultiply. Cada clipe desses sai antes num arquivo (ffv1 com transparência + som do clipe, `pre_render_sobre`, um ffmpeg por clipe) e o grafo grande só põe por cima no canto da tela: no grafo grande a cadeia custava ~26 MB por clipe (7 clipes: pico 686 MB; pré-renderizado: 302 MB). Custo: ~0,6x tempo real por clipe. Transparência pré-multiplicada = sem franja de cor na borda do PNG ao girar/escalar/desfocar. (O overlay `alpha=premultiplied` do ffmpeg 5 erra o preto em YUV; por isso volta pra normal antes.)

Troca de expressão: clipe A com `saida: "desfoque"`; clipe B numa pista ACIMA, mesmo lugar, `entrada: "desfoque"`, com `em` = fim de A − 0,25 (o mesmo `durEntrada`/`durSaida`). No meio da troca os dois estão meio transparentes (soma ~0,94 de cobertura no pior quadro). `surgir`/`sumir` sobrepostos também funcionam, mas cruzam linear (cobertura cai pra 0,75 no meio) e sem desfoque.

Premiere (XML): `movimento`, `balanco`, `ancora` e o zoom da `mola`/`desfoque` viram keyframes do Basic Motion (Scale, Rotation, Center) a cada 2 quadros com balanço (3 sem), e quadro a quadro na entrada/saída; `when` = in do arquivo + quadro (PNG começa em 0). O desfoque e a transparência da troca e os fades vão no marcador Leia. Sentido do giro (horário positivo) e o `when` relativo ao in não foram conferidos num Premiere de verdade; giro é pequeno (0,4° × balanço).

