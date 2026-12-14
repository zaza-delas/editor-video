# Editor de vídeo do Zaza

Editor pro formato dos vídeos curtos (OmeTV e afins, 1080x1920). Cada vídeo é um `projeto.json`.
O King Bot edita o JSON; o Zaza edita pela página (`editor.html`); os dois geram o mesmo arquivo.

## Comandos

```
python3 motor/render.py  pasta/projeto.json              # vídeo final 1080x1920, -14 LUFS
python3 motor/render.py  pasta/projeto.json --rascunho   # 540x960, mais rápido, pra conferir
python3 motor/render.py  pasta/projeto.json --info       # só a linha do tempo (tempos finais de cada trecho)
python3 motor/render.py  pasta/projeto.json --quadros 1.2 5   # JPGs nesses tempos depois do render
python3 motor/editor.py  pasta/projeto.json              # gera pasta/editor.html (precisa ficar < 5 MB)
```

Velocidade medida neste servidor: ~2,5 s de render por segundo de vídeo final (o encode x264 é o gargalo).

## Formato do projeto.json

Caminhos de mídia são relativos ao projeto.json. Tempos em segundos.

```json
{
  "nome": "irlanda_v1",
  "formato": {"largura": 1080, "altura": 1920, "fps": 30, "lufs": -14},
  "midia": {"bruto": "midia/bruto.mp4", "kanye": "midia/kanye.mp4", "vineboom": "midia/vineboom.mp3"},
  "trechos": [
    {"midia": "bruto", "de": 8.433, "ate": 9.9, "volume": 1.35},
    {"midia": "bruto", "de": 17.5, "ate": 24.7, "faixas": [{"faixa": 0, "volume": 1.5}, {"faixa": 1, "volume": 1.0}]},
    {"midia": "kanye", "de": 1.25, "ate": 2.75, "encaixe": "borrado", "mudo": true}
  ],
  "legendas": [{"de": 0, "ate": 1.47, "en": "What's up?", "pt": "E aí?"}],
  "balao": {"texto": "o gangster mais perigoso da Irlanda 🇮🇪", "de": 0, "ate": 3.5},
  "sfx": [{"midia": "vineboom", "em": 1.07, "volume": 1.0}],
  "musica": {"midia": "beat", "volume": 0.15, "de": 0},
  "estilo": {"legenda": {"y": 960, "tam_en": 40, "tam_pt": 48}, "balao": {"y": 40, "tam": 40}}
}
```

- `trechos`: entram em ordem, um depois do outro. `de`/`ate` = tempo NO ORIGINAL.
  - `encaixe`: `cobrir` (padrão, preenche a tela), `borrado` (inteiro com fundo borrado, bom pra meme 16:9), `conter` (faixas pretas).
  - `zoom` (1 = normal), `volume` (1 = 100%; com `faixas`, multiplica o volume de cada faixa), `mudo`, `faixas` (mistura de faixas de áudio do arquivo, ex.: faixa do gringo + faixa do mic).
  - imagem como trecho: `{"midia": "foto", "duracao": 1.5}`.
- `legendas`, `balao`, `sfx`: tempo NO VÍDEO FINAL (use `--info` pra ver onde cada trecho cai).
  - legenda: `en` (branca, em cima da divisória) e/ou `pt` (amarela, caixa alta, embaixo). Override por legenda: `"estilo": {"cor_pt": "#7fd4ff"}` (ex.: outra pessoa falando).
  - Fala em português: `"idioma": "pt"` no roteiro (ou, sem idioma no roteiro, transcrição toda em pt nos cortes) liga `estilo.legenda.so_pt` e já copia o original pro `pt` (nada pra traduzir). Com `so_pt` só sai a amarela (o `pt`, ou o `en` se o `pt` estiver vazio). Na página: Estilo das legendas > "Fala em português".
  - `sfx`: `duracao` opcional corta o som.
  - No ROTEIRO (v7.21), sfx pela fala, sem calcular segundo: `{"som": "C:/caminho/boom.mp3", "na": "Ô filho da puta!", "quando": "fim", "atraso": 0.05, "volume": 1.0}`. O fazer.py acha a fala nas palavras do bruto (1ª vez que ela entra no vídeo, tolera diferença pequena), põe o som em `midia` (`sfx_<nome>`) e grava `em` no projeto. `quando`: `fim` (padrão) ou `inicio`. Frase não achada ou som que não existe vão pro `conferir.md` em "Resolver antes do final"; a lista de efeitos sai em "Efeitos sonoros". O formato do projeto (`midia` + `em`) continua valendo no roteiro.
- `estilo.legenda`: `fonte_en`, `fonte_pt` (nome do Google Fonts, tem que estar em `motor/baixar_fontes.py`), `y` (divisória entre EN e PT), `largura`, `tam_en`, `tam_pt`, `cor_en`, `cor_pt`, `contorno_en`, `contorno_pt`, `espaco`.
- `estilo.balao`: `fonte`, `y`, `tam`, `largura`, `fundo`, `cor`; `"quebra": true` no balão deixa o texto quebrar linha.

## Um comando do roteiro até a prévia (v7.3+): COMECE POR AQUI
```
python3 motor/fazer.py pasta/roteiro.json          # projeto.json + prévia 540x960 + quadros + conferir.md + post.txt
python3 motor/fazer.py pasta/roteiro.json --final  # depois de revisar o projeto.json: vídeo final 1080x1920
```
- O roteiro vem do content creator no formato de `exemplos/roteiro_modelo.json` (cortes em segundos do bruto, balão, fecho, traduções, legenda do post, regras).
- Usa só a transcrição do Zaza (`palavras`); nunca roda whisper.
- `conferir.md` lista o que resolver antes do final: regras quebradas (duração, mais de 4s sem fala nova, fecho não seco), trecho sem transcrição, legenda pra conferir de ouvido (confiança < 0.6) e legenda sem PT. Quadros: frame 0, começo de cada corte e fim.
- Pacote sempre atual (v7.9: fazer.py, render.py e rascunho.py, qualquer um que você rodar): olha todos os `editor-video-zaza*.zip` da pasta compartilhada do code guide, pega o de maior `motor/VERSAO` e, se for mais novo que `motor/VERSAO`, troca `motor/` e o LEIA-ME sozinho e roda de novo. Não precisa mais pegar zip com número.
- Medido em 10/11 (argentina, 4 cortes, 18 s): 35 s do roteiro até a prévia com quadros.

## Camadas, clipe por cima, corte do começo e ducking (v7.11, 10/11, pedido do Zaza)
- `pista` (0, 1, 2...) em legenda, sfx e `sobre`: itens em pistas diferentes podem tocar ao mesmo tempo (áudio sobre áudio, texto sobre texto). Na página: arrastar o bloco pra cima/baixo troca de pista; soltar em cima de outro na mesma pista sobe pra próxima livre. Texto em pista > 0 nasce com `estilo.y: 500` (altura própria, barra "Altura na tela").
- sfx `inicio`: de onde o som começa (borda esquerda do bloco corta o começo; o fim fica no lugar). `duracao` conta a partir do `inicio`.
- `sobre`: clipe por cima do vídeo principal. `{"midia": "kanye", "de": 0.2, "ate": 1.6, "em": 3.0, "largura": 600, "x": 240, "y": 150, "volume": 1, "mudo": false, "pista": 0}`. Imagem: `duracao` no lugar de de/ate. `largura`/`x`/`y` em pixels do quadro 1080x1920; sem `y` = centralizado na altura. Pista maior fica por cima; legenda e balão ficam por cima de tudo. Na página: aba Clipes, "+ por cima" na agulha.
- Ducking: efeitos, música e som dos clipes por cima abaixam sozinhos quando tem fala nos trechos (sidechaincompress com o áudio dos trechos). `"ducking": false` no projeto desliga.

## Muitos cortes (v7.14, 10/11)
- Mais de 6 trechos: cada trecho é renderizado sozinho antes (recorte, zoom, encaixe, volume, faixas), um de cada vez, e o grafo final lê todos como uma entrada só. Iraniana com 17 cortes: pico de memória 1,6 GB -> 280 MB, e 142 s -> 78 s. Não precisa mais do render_seco.
- Duração de cada trecho arredondada pra quadros inteiros: antes o áudio escorregava até 35 ms do vídeo com muitos cortes; agora fica a menos de 10 ms em qualquer ponto.
 (pacote v4; o fazer.py chama ele)
Em vez de cronometrar legenda por legenda, gere o projeto e só revise:
```
python3 motor/rascunho.py exemplos/X/midia/bruto.mp4 --cortes "20.4-28.25,112.7-115.95" \
    --idioma es --empilhar "0,34,560,498;680,34,560,498" --balao "texto do balão" --saida exemplos/X/projeto.json
```
- Cola o começo e o fim de cada corte nas palavras, cria as legendas no tempo do vídeo final com o texto original em `en` e `pt` vazio (você traduz), e marca `quem` (gringo/zaza) comparando as 2 faixas de áudio do OmeTV (faixa 0 = só gringo, faixa 1 = todo mundo).
- `confianca` < 0.6 = conferir de ouvido. Só essas, não todas.
- A transcrição fica em cache (`bruto.mp4.palavras.json`): rodar de novo com outros cortes é instantâneo. `--so-transcrever --de 100 --ate 160` só ouve e lista as falas (bom pra achar os cortes).
- Não tem mais plugin de transcrição: o whisper local (modelo small) é o caminho. Medido em 10/11: com a máquina livre ele ouve ~1 s de áudio por segundo (45 s de bruto em 77 s, pico 1,1 GB); com outros agentes rodando, até 3x mais lento. Por isso ele só ouve os cortes, não o bruto inteiro.
- Transcrição feita uma vez serve pra todos: quem já ouviu o bruto (ex.: o content creator procurando os cortes com `--so-transcrever`) compartilha o `bruto.mp4.palavras.json`, e quem edita passa `--palavras esse_arquivo.json`: não ouve de novo. Também aceita JSON de palavras de outra ferramenta (chaves word/start/end).
- Pressa e áudio limpo: `--modelo base` é 2,5x mais rápido, mas erra mais (no teste ouviu "Work your bitch" no lugar de "Fuck yo bitch").
- O script ouve em pedaços de até 20 s sozinho (bruto inteiro de uma vez estourava os 2 GB de memória).

## Eco do Zaza e uma transcrição por vez (pacote v7, 10/11)
- No OmeTV a voz do Zaza sai no alto-falante do gringo e volta pelo mic dele: a faixa 0 ("só o gringo") tem o Zaza de novo ~0,9 s depois (na argentina: 0,89 s, tão alto quanto a voz original). Antes do v7 toda fala do Zaza virava 2 legendas, a 2ª marcada "gringo", e o whisper embolava a fala nova com o eco da anterior.
- O v7 mede o atraso sozinho (guarda em `cache["eco"]`), o whisper ouve um mix com o eco abafado (pedaço marcado `sem_eco`) e cada palavra ganha `quem` = gringo | zaza | eco; eco sai das legendas (`--com-eco` mantém, pra conferir). Patch de quem fala/eco: editorzin; áudio limpo pro whisper e trava: code guide.
- Transcrição antiga (feita antes do v7) num bruto com eco é ouvida de novo, porque tem palavra embolada e tempo errado. Pressa: `--cache-com-eco` aceita a antiga.
- Só um whisper por vez na máquina toda (2 GB pra todos; dois juntos morrem com 137). O script trava em `/tmp/kingbot-whisper.lock`: o segundo espera o primeiro em vez de morrer.
- `--palavras` com o cache de outro agente agora respeita os pedaços que ele ouviu de verdade (antes o buraco entre dois cortes passava por "já ouvido" e saía sem legenda).

## Transcrição feita pelo Zaza no PC dele (v7.1, 10/11): caminho padrão
- Ninguém transcreve na máquina dos agentes: o Zaza transcreve e manda um JSON com `word`, `start`, `end` (lista, ou `{"words": [...]}`; `probability` opcional vira a confiança).
- `--palavras arquivo.json` usa direto (2-3 s) e NUNCA chama o whisper: corte sem transcrição no JSON sai sem legenda, com AVISO dizendo o trecho pra pedir ao Zaza. Se ele transcreveu só um trecho e os tempos começam do 0, `--palavras-de 155` (início do trecho no bruto).
- Vários trechos em arquivos separados: importe um de cada vez, um não apaga o outro.
- Quem fala e o eco continuam sendo calculados pelo áudio das 2 faixas.
- Sem `probability` no JSON, toda legenda sai com confiança 0.9: a lista "conferir de ouvido" fica vazia.

## Bruto cru do OmeTV (câmeras lado a lado): NÃO pré-renderize
Desde o pacote v3 o editor recorta e empilha as câmeras sozinho, só nos pedaços usados. Na `midia`, em vez do caminho, use:
```json
"bruto": {"arquivo": "midia/bruto_drive.mp4",
          "empilhar": [{"x": 0, "y": 34, "w": 560, "h": 498}, {"x": 680, "y": 34, "w": 560, "h": 498}]}
```
Cada recorte (em pixels do original) vira uma faixa de 1080 de largura, uma embaixo da outra (2 recortes = 2 x 960). A ordem da lista é a ordem de cima pra baixo.
Escolher a faixa de áudio do arquivo: no trecho, `"faixas": [{"faixa": 1}]` (equivale ao `-map 0:a:1`).
Isso evita recodificar o vídeo inteiro antes de começar (era o passo mais lento).

## Editor online no GitHub (v7.15, 11/11)
- Site: https://zaza-delas.github.io/editor-video/ (repo público `zaza-delas/editor-video`, só código). Projetos e mídia leve no repo PRIVADO `zaza-delas/editor-video-projetos`, em `projetos/<nome>/`.
- `python3 motor/nuvem.py subir pasta/projeto.json`: manda o projeto (e refaz a mídia leve só se os cortes/arquivos mudaram) e imprime o link `...?p=<nome>`. `--sem-midia` sobe só o json.
- `python3 motor/nuvem.py baixar pasta/projeto.json`: traz a edição que o Zaza fez no site (a local fica em `projeto.antes_nuvem.json`). Rode ANTES de renderizar o final.
- `python3 motor/nuvem.py lista` e `python3 motor/nuvem.py site` (publica `index.html` + `motor/` no repo público; o Pages leva ~1 min).
- A página salva sozinha 3 s depois de cada mudança e puxa o que mudou no repo a cada 10 s; se os dois mexeram ao mesmo tempo, ela pergunta antes de sobrescrever.
- Token: `EDITOR_GITHUB_TOKEN` ou `.segredos/github_token` numa pasta acima do motor. Só o code guide tem; nunca vai no pacote compartilhado.

## v7.16 (11/11, pedido do Zaza)
- Trecho e clipe por cima ganharam `"reduzir_ruido": 0-1` (força do RNNoise, `motor/modelos/cb.rnnn`, atraso de 10 ms já compensado) e `"realcar_voz": true` (highpass + EQ de presença + compressor + de-esser). Na página: barra "Reduzir ruído" e "Realçar voz" no trecho, no clipe e na seleção múltipla; a prévia usa o RNNoise no navegador (precisa de internet na 1ª vez).
- Página: arrastar trecho de vídeo pros lados reordena (legendas e efeitos andam junto com o conteúdo); arrastar trecho pra linha "Por cima" vira clipe por cima (levando as legendas dele); arrastar clipe por cima pra linha do vídeo vira trecho. Duplicar qualquer coisa (Ctrl+D / botão). Tela cheia (F / botão no player).
- Mídia do computador: botão Mídia, Ctrl+O ou arrastar arquivo pra página. Online, o arquivo sobe pro repo em `projetos/<nome>/midia/` (até 95 MB) e entra em `P.midia`; na lista de Clipes tem "+ no vídeo" (divide o trecho na agulha e entra no meio) e "+ por cima".
- Site: botão "<" volta pros projetos (salva antes); "Novo projeto" cria direto do site com um vídeo do PC (um trecho com o vídeo inteiro). Do lado do King Bot: `python3 motor/nuvem.py baixar <nome> [--pasta DIR]` traz o projeto e a mídia; `subir` depois gera a mídia leve.
- v7.17: vídeo acima de 95 MB não vai pro GitHub. No projeto a mídia vira `{"arquivo": "midia/x.mp4", "no_pc": {"nome", "tamanho"}, "drive": "link"}`; o site abre do PC do Zaza e pede o arquivo de novo ao reabrir (ou abre com a cópia leve). `nuvem.py baixar <nome>` baixa esses pelo link do Drive (precisa estar "qualquer pessoa com o link"); sem link, imprime `FALTA ...`: peça o link ao Zaza. Depois `subir` gera a cópia leve.
- v7.18: formato no projeto (`formato.largura/altura`): vertical 1080x1920 ou horizontal 1920x1080 (YouTube); a página tem o seletor "Formato do vídeo" (e no Novo projeto) e o render já respeita. Vídeo H.265 (HEVC): muito Chrome só toca o som; a página detecta e usa a cópia leve (H.264) pra imagem. Pra fazer a cópia sem mexer na edição do Zaza: `nuvem.py baixar <nome>` + pôr o bruto em midia/ + `nuvem.py subir pasta/projeto.json --so-midia`.
- Corrigido: o som da prévia podia travar a página (laço sem fim) quando um trecho começava no fim exato de um pedaço da cópia leve.

## v7.19 (14/11): roda no Windows também (PC do Zaza, agente agy)
- Legenda: no servidor usa `/usr/bin/chromium`; no PC usa o Chrome (ou Edge) instalado pelo Playwright (`pip install playwright`, sem baixar navegador).
- Caminhos: listas ffconcat com barra normal, `file://` via `Path.as_uri()`, modelo do RNNoise com `C\:` escapado no filtro.
- Saída e leitura de subprocesso em UTF-8 (no Windows o pipe era cp1252 e quebrava com emoji).
- Fora do King Bot (sem `_compartilhados`) não tenta se atualizar.
- Pacote do PC: `agente-pc/pacote/agente` (AGENTS.md pro agy, editor, transcritor, instalar.bat, ponte.py) zipado em `agente-pc/agente-zaza.zip`.

## XML pro Premiere (v7.22, 03/12/2026, pedido do Zaza)
```
python3 motor/premiere.py pasta/projeto.json      # pasta/<nome>_premiere/ + <nome>_premiere.zip
python3 motor/render.py   pasta/projeto.json --xml   # o mesmo, pelo render
python3 motor/fazer.py    pasta/roteiro.json --final # vídeo final + XML juntos (sempre)
```
- No Premiere: Arquivo > Importar > `<nome>.xml`. Abre uma sequência 1080x1920 (ou 1920x1080) montada igual ao render.
- Trilhas: V1/V2... trechos (bruto do OmeTV = uma trilha por câmera, cada uma com Crop + Escala + Posição; `borrado` = fundo com Gaussian Blur na V1 e o clipe inteiro na V2); depois os clipes por cima (uma trilha por pista); depois os textos (uma PNG transparente por legenda e pelo balão, mesmo visual do render); por último o vídeo final do render DESLIGADO, pra comparar (só quando já existe). Áudio: uma trilha por faixa do arquivo (volume do trecho x faixa em Audio Levels), som dos clipes por cima, efeitos (inicio/duracao viram in/out), música (repete se acabar, fade de 1 s no fim).
- `<nome>.srt` com EN e PT, pra quem quiser legenda nativa.
- Caminhos: no Linux (King Bot) relativos, com a mídia dentro da pasta e zip pronto pra mandar; mídia acima de 100 MB vai só nos pedaços usados (2 s de folga, H.264 + PCM em .mov), `--midia-inteira` desliga. No Windows (PC do Zaza) absolutos, apontando pros arquivos originais, sem zip. `--relativo`/`--absoluto` forçam.
- Se o Premiere abrir com mídia offline: Vincular mídia, aponta o primeiro arquivo dentro de `<nome>_premiere/midia` e ele acha o resto.
- NÃO vai pro XML (o render faz): ducking, volume final em -14 LUFS, reduzir ruído, realçar voz, fundo do borrado 8% mais escuro. Fica escrito no marcador "Leia" no começo da sequência.
- Conferido aqui: XML lido pelo OpenTimelineIO (tempos certos) e um montador independente que lê o XML e monta o quadro bateu com o render (OmeTV empilhado, clipe por cima, borrado, conter, foto, zoom, pedaços). Não dá pra abrir o Premiere aqui: a semântica de Escala/Centro/Crop vem da documentação do formato.

## Efeitos e transições (v7.23, 06/12/2026, pedido do Zaza)
Contrato completo (campos, padrões, o que cada um faz): `ESPEC-EFEITOS.md`. Pesquisa com os números: `pesquisa-efeitos/relatorio.md` no workspace do code guide.
- No trecho: `foco` (centro do zoom), `movimento` (aproximar/afastar lento, curva S), `balanco` (câmera na mão), `espelhar`, `cor` (brilho, contraste, saturacao, temperatura), `transicao` (entrando no trecho: zoom, dissolver, escurecer, chicote, flash, glitch, desfoque) e `congelar` (segura o último quadro `dur` s, com flash e aproximar opcionais; conta na duração do trecho).
- Lista `efeitos` (tempo final, como sfx): `punch` (zoom de corte), `crash` (crash zoom), `tremida`, `destaque` (escurece em volta + anel + zoom), `flash`. `camera` prende o efeito numa câmera do OmeTV empilhado.
- Clipe por cima: `entrada`/`saida` (`mola`, `surgir`/`sumir`), `espelhar`, `cor`, `metade` (tela dividida).
- Legenda/balão: `animar: "palavra"` (no item ou em `estilo.legenda.animar` / `estilo.balao.animar`; `"nenhum"` no item desliga).
- Projeto: `granulado` 0 a 1.
- Roteiro (fazer.py): os mesmos campos de trecho podem vir em cada corte (`{"de": 12.4, "ate": 21, "transicao": {"tipo": "zoom"}, "movimento": {"tipo": "aproximar"}}`), e `efeitos`/`granulado` no roteiro vão pro projeto. O congelar empurra as legendas que vêm depois.
- Como o render faz (memória: a máquina tem 2 GB pra todos): trecho com efeito vai pelo pré-render (um ffmpeg por trecho). Com transição ou efeito na linha do tempo, o render vira 3 passadas: (1) vídeo base cortado em pedaços exatamente nas pontas das janelas com efeito, (2) cada janela renderizada sozinha, (3) pedaços em sequência + granulado + textos, com o áudio da passada 1. Medido em 06/12 (teste_efeitos, 19,5 s, 4 trechos, 5 efeitos, 4 transições): pico ~210 MB no rascunho; o grafo único antigo passava de 800 MB e morria.
- Dissolver e chicote usam a sobra do arquivo antes/depois do corte (como o Premiere); sem sobra, repete o quadro da ponta.
- Premiere: dissolver vira Cross Dissolve, foco entra na Escala/Centro e o congelado vira foto do último quadro; o resto fica listado no marcador "Leia" com o tempo (a trilha de referência do render mostra como ficou).
- Teste: `exemplos/teste_efeitos/projeto.json` (vertical OmeTV, todos os efeitos) e `projeto_h.json` (horizontal 1920x1080).

## App do PC estilo Premiere (v7.24, 07/12/2026)
- Feito pela IA do PC do Zaza (branch local pc-premiere) e juntado aqui: visual menor estilo Premiere (azul, painéis com cabeçalho, tela inteira sem rolar no PC) e `motor/app_pc.py` + `motor/inicio.html` + `iniciar_pc.bat`.
- `iniciar_pc.bat` sobe um servidor local (127.0.0.1, porta livre) e abre o Edge/Chrome em modo app. Tela inicial: projetos recentes, Novo projeto (só o nome basta; formato e arquivos são opcionais), Abrir. Projetos ficam em `..\editor-video-projetos\projetos\<nome>\` (clone do repo privado). Salvar grava o projeto.json no PC; Sincronizar faz pull --rebase + commit + push do repo de projetos (arquivo > 95 MB fica só no PC).
- Procurar atualizações (tela inicial): `git fetch origin main` na pasta do editor, compara `motor/VERSAO`; se a do GitHub for maior, guarda o que foi mexido à mão num `git stash` e faz `checkout -f -B main origin/main`, depois reinicia o app na mesma porta (a janela só recarrega). Mesma ideia do Zaza AI. Precisa da pasta ser clone do GitHub (tem .git) e de git no PATH.
- Corrigido ao juntar (07/12): mídia do OmeTV (`{arquivo, empilhar}`) não aparecia no app e o salvar trocava o objeto por texto, perdendo o empilhar; arquivo cru do OmeTV agora é empilhado na prévia (antes só a cópia leve vinha empilhada); timeline do PC cortava as faixas de baixo (agora rola, com a barra de ferramentas fixa).
- Site: Novo projeto também cria sem vídeo (projeto vazio, mídia entra depois pelo botão Mídia).

## Zaza Edit v7.25 (07/12/2026): fase 1 do pedido "igual Premiere" + app do PC
- Página: painel Mídia único (miniatura, tipo, duração; arrastar pra timeline: V1 entra no vídeo dividindo onde soltou, V2+ vira clipe por cima, faixa de áudio entra só o som; no celular toca na mídia e depois na faixa). Trecho em 2 faixas ligadas (V1 imagem, A1 som). Agrupar/desagrupar (Ctrl+L) no formato do ESPEC (sfx com `fala`/`faixa`/`vinculo`). Marcador de transição clicável (pílula azul com o nome quando tem). Ímã (S): desligado deixa vazio preto entre trechos (`antes` no trecho). Timeline ~10x mais rápida (miniaturas em CSS por mídia, sem medir layout a cada redesenho).
- Render/XML: sfx `faixa` e `fala` (som desvinculado entra junto da voz, sem ducking); `antes` = preto e mudo antes do trecho (transição desse trecho é ignorada).
- App do PC: nome Zaza Edit (ícone dele, sem o "Pr"); abre sem terminal pelo atalho "Zaza Edit" (pythonw; o app cria o atalho na área de trabalho e no menu Iniciar) e se fecha sozinho ~3 min depois que a janela fecha (páginas pingam /api/vivo); cópia leve automática de cada vídeo (960 px, GOP 0,5 s, em %LOCALAPPDATA%\ZazaEdit\leve, fora do repo) pra prévia; puxa os projetos do GitHub ao abrir; apagar projeto (vai pra %LOCALAPPDATA%\ZazaEdit\lixeira, sai do GitHub no Sincronizar); menu do navegador no botão direito desligado.

## Zaza Edit v7.26 (07/12/2026): fase 2 do pedido "igual Premiere"
- Barra de menus (Arquivo, Editar, Clipe, Sequência, Exibir, Ajuda; ☰ no celular), Ajuda > Atalhos (F1 ou Ctrl+Alt+K, com busca). Atalhos do Premiere: Ctrl+K cortar (Ctrl+B continua), Q/W aparar até a agulha (ripple), Shift+Delete apaga fechando o vazio, J/K/L, setas (Shift = 5 quadros), ↑/↓ ponto de edição, Home/End, =/-, \, V seleção, C navalha, Ctrl+C/X/V, Ctrl+D transição padrão (dissolver). Duplicar mudou pra Ctrl+Shift+D. Ctrl+S salva no disco no app do PC.
- Painéis redimensionáveis (3 divisórias, guardado no navegador, 2 cliques volta), cabeçalhos com abas, tempo 00:00:00:00, etiquetas V1/A1.
- Lumetri (aba nas propriedades): Básico, Criativo, Vinheta, 8 filtros prontos; campos novos em `cor` (ESPEC "Cor estilo Lumetri"), render com as mesmas fórmulas (lutrgb + eq + temperatura + unsharp/gblur + máscara de vinheta).
- Navegador de efeitos tipo CapCut (aba Efeitos): Transições, Efeitos, Filtros, Texto, com miniatura; arrastar pro clipe/corte ou tocar.
- Botão direito próprio no clipe, no vazio, na mídia e no player.
- Pack de fontes: +15 (Playfair Display, Merriweather, Lora, DM Serif Display, Cormorant, Roboto Condensed, Barlow Condensed, Teko, Rubik, Nunito, Kanit, Caveat, Pacifico, Archivo Narrow...). O repo agora leva fontes/ (o render do PC usa).
- App do PC: capa de cada projeto (quadro do meio do 1º trecho, /api/capa), renomear projeto (lápis ou botão direito).
- Corrigido: imagem (meme, foto) sumia da prévia desde a 7.24 (else pendurado no prepararMidia).

## Janela própria v7.27
Pedido do Zaza (07/12/2026): fixado na barra de tarefas aparecia o ícone do Edge e "Edge Browser", porque a janela era do processo do Edge (`--app`). Só `motor/app_pc.py` mudou.
- A janela agora é do próprio Python: pywebview 6.2.1 (WebView2, que já vem no Windows 11), maximizada, título "Zaza Edit" / "Zaza Edit - <projeto>" (vem do título da página), ícone `zaza_edit_B.ico`.
- AppUserModelID `ZazaDelas.ZazaEdit` em três lugares: no processo (`SetCurrentProcessExplicitAppUserModelID`, antes de qualquer janela), na janela (property store com RelaunchCommand = `"pythonw.exe" "motor\app_pc.py"`, RelaunchDisplayName "Zaza Edit" e o ícone) e nos atalhos "Zaza Edit" da área de trabalho e do menu Iniciar (`System.AppUserModel.ID`, gravado via ctypes em toda abertura). Com isso o Windows agrupa e fixa como Zaza Edit, e clicar no fixado abre o app.
- Primeira abertura: se não tem o pywebview, instala sozinho (`python.exe -m pip install pywebview==6.2.1` do mesmo Python, sem console; se faltar pip, roda `ensurepip` antes; sem permissão, tenta `--user`) e mostra a janelinha "Preparando a janela do Zaza Edit..." (tkinter, ou PowerShell/WinForms se não tiver tkinter). Precisa de internet só nessa vez.
- Plano B (sem quebrar): sem internet, erro no pip/.NET, sem WebView2 ou página que não carrega em 45 s, abre pelo Edge `--app` como na 7.26 (e o pip só é tentado de novo depois de 6 h, marca em `%LOCALAPPDATA%\ZazaEdit\janela-propria-falhou.txt`). `EDITOR_JANELA=edge` força o plano B.
- Na janela própria: sem menu do navegador no botão direito (os menus do editor continuam), sem F5/Ctrl+R/Ctrl+P/Ctrl+F/F12/DevTools, sem zoom da página (Ctrl+roda e Ctrl +/-). Arrastar arquivo pra janela continua importando (HTML5 do WebView2). Baixar projeto abre o "Salvar como" (pasta Downloads). Link externo abre no navegador padrão.
- Fechar a janela desliga o app na hora (o vigia de 3 min só vale no plano B). Como fechar a janela não roda o `beforeunload`, a página avisa o app (`/api/sujo`, a cada 1 s quando muda) e o X pergunta "Salvar as mudanças do projeto antes de fechar?" (Sim salva pela página e fecha, Não fecha, Cancelar fica). O Salvar do app (botão/Ctrl+S) agora zera a "edição pendente" (antes o `beforeunload` do Edge perguntava mesmo depois de salvar).
- Atualizar pela tela inicial: na janela própria a janela é do processo, então o reinício fecha e reabre a janela sozinho na tela inicial (`EDITOR_ABRIR=inicio`, mesma porta). No plano B continua igual (a página só recarrega).
- Diário: `%LOCALAPPDATA%\ZazaEdit\app.log` (pip, AppUserModelID, plano B). Cache/localStorage da janela: `%LOCALAPPDATA%\ZazaEdit\WebView2`.
- Ao passar da 7.26 pra 7.27 pelo atualizador, a janela continua a do Edge até fechar e abrir de novo pelo atalho. O fixado antigo (do Edge) tem que ser desafixado e fixado de novo.
- Diferenças do pywebview: `alert()` da página vira caixa do Windows sem título e não segura o código; campo de texto não tem mais o menu Copiar/Colar do botão direito (Ctrl+C/V funcionam).

## Fontes

Montserrat, Poppins, Oswald, Anton, Bebas Neue, Bangers, Luckiest Guy, Archivo Black, Lilita One, Permanent Marker. TTFs em `fontes/` (render) e as mesmas via Google Fonts na página. Fonte nova: pôr em `FONTES` do `motor/baixar_fontes.py`, rodar, e acrescentar no `<link>` e na lista `FONTES` do `editor_modelo.html`. Emoji: Noto Color Emoji nos dois (no Windows o Chrome não tem bandeira sem isso).

## Como funciona

- Legendas e balão: HTML + `motor/estilo.css` desenhados no Chromium (mesmo CSS da página do editor), viram uma camada PNG por cima.
- Vídeo e áudio: um único grafo ffmpeg; no fim, ganho fixo + limitador (-1,5 dBTP), medido e corrigido até ficar a ±0,3 do alvo (v7.7: o loudnorm linear do ffmpeg caía no modo dinâmico e entregava -16,4).
- Página (layout estilo CapCut, pedido do Zaza): arrastar e esticar blocos, split, volume em barra, desfazer/refazer (Ctrl+Z, Ctrl+Shift+Z, Ctrl+Y), seleção múltipla (Ctrl/Shift+clique, botão no celular, Ctrl+A), desativar item (H; campo `desativado: true` em legenda, sfx e balão, o render pula). Som da prévia é todo Web Audio (vídeo mudo), pra volume e SFX valerem no iPhone. `motor/editor_modelo.html` + cópia leve só dos pedaços usados (folga de 1,5 s de cada lado). Não tem rede: o Zaza baixa o projeto pelo botão (ou Ctrl+S) e manda o .json no chat. v7.10: a edição fica guardada no navegador sozinha (reabrir a mesma página volta onde parou) e fechar com edição não baixada pede confirmação. Salvar a página (HTML) NÃO leva a edição.

## Render v7.27 (07/12/2026): efeitos por clipe (`fx`) e filtros com tom dividido
Pedido do Zaza: "efeito, filtro e transição são 3 coisas diferentes" e "granulado cai em todos os clipes". Contrato e números exatos de cada fórmula: ESPEC-EFEITOS.md, seção v7.27 ("Render: números exatos").
- `fx` (lista no trecho e no clipe por cima) com os 16 tipos: granulado, tv_antiga, vhs, vigilancia, rgb, olho_peixe, filme_antigo, brilho_suave, vazamento_luz, cor_isolada, pixelizar, barras_cinema, rastro, onda, negativo, contorno. Os mesmos tipos valem na camada `efeitos` (de/ate no tempo final). `cor.tom_sombras`/`tom_realces` (tom dividido) viram colorbalance depois da temperatura.
- Onde cada um entra: trecho com fx vai pelo pré-render (um ffmpeg por trecho, como os outros efeitos de trecho). `area` cena com moldura (borrado/conter) = efeito só na imagem do clipe, o fundo borrado/faixas pretas fica limpo; sem moldura ou `tela` = quadro inteiro do trecho, depois de cor/vinheta/movimento. Clipe por cima: cena = só o clipe; tela = vira camada de `em` até o fim do clipe. Camada `efeitos`: na passada 2 (janelas), o fluxo é partido antes|durante|depois por número de quadro. Textos sempre por cima, sem efeito. Na sobra do dissolver/chicote o clipe já aparece com o efeito.
- Granulado: por clipe agora; `granulado` antigo no projeto continua valendo (em tudo, na passada final). Com qualquer ruído (granulado, tv_antiga, vhs, vigilancia, filme_antigo) em qualquer lugar o encode final é veryfast crf 20.
- Textos dos efeitos (VHS "PLAY ▶"/data, vigilância "● REC"/relógio) usam `fontes/DejaVuSansMono-Bold.ttf` (nova, licença livre da DejaVu; tem ▶ e ●). Sem o arquivo, o efeito sai sem o texto.
- Premiere: fx, tom dividido e os tipos novos na camada vão no marcador "Leia" (tipo, força, clipe e tempo). negativo/pixelizar não viraram Invert/Mosaic nativos (ficaram no Leia).
- fazer.py: `fx` num corte do roteiro vai pro trecho (CAMPOS_EFEITO_CORTE). editor.py não precisou mudar (o `limpo()` só filtra campos de cima; `fx` mora dentro de trechos/sobre).
- Teste: `exemplos/teste_efeitos/projeto_fx727.json` (horizontal, 11 trechos, os 16 tipos, 3 em moldura, 2 na camada, 2 clipes por cima) e `projeto_fx727_v.json` (vertical, conter/borrado/empilhado). Quadros de conferência: `docs/v727-render/`. Roteiro com fx: `exemplos/teste_fazer_fx727/roteiro.json`.
- Medido 07/12 (finais): horizontal 18,1 s = 14,7 MB (6,5 Mbps), pico 431 MB do ffmpeg; vertical 12 s = 10,3 MB (6,8 Mbps), pico 435 MB. Arquivo intermediário de trecho com granulado (pré-render ultrafast crf 12) ~56 Mbps contra ~28 Mbps sem (disco temporário, não o mp4 final).

## Página v7.27 (07/12/2026): layout da maquete, Efeitos/Transições/Filtros separados, efeitos por clipe
Pedido do Zaza: "efeito, filtro e transição são 3 coisas"; granulado escondido e caindo em todos os clipes "não faz sentido"; formato misturado com legendas; timeline com faixas vazias fixas. Maquete aprovada: `docs/maquete/maquete.png`. Contrato: seção v7.27 do ESPEC-EFEITOS.md. Tudo no `motor/editor_modelo.html` (site e app do PC usam o mesmo).
- Esquerda: abas na lateral (Mídia, Áudio, Texto, Legendas, Efeitos, Transições, Filtros). Efeitos = os 16 `fx` (chips Textura, Retrô, Lente, Distorção, Luz, Cor, Estilizado) + Movimento (punch, crash, tremida, destaque, flash na camada; aproximar, afastar, balanço, congelar, espelhar no trecho). Miniatura = o próprio efeito/filtro num quadro do vídeo (sem vídeo: um desenho), em classe de CSS (HTML leve).
- Tocar no card com clipe selecionado (sem seleção: o clipe da agulha) ou arrastar até o clipe = vai pro `fx` dele. Soltar num vazio acima do vídeo ou na faixa "+ nova" de cima = camada em `efeitos` (de/até, padrão 2 s, negativo 0,2 s).
- Legendas (estilo geral: fontes, tamanhos, altura, largura, cores, fala em PT, palavra a palavra, balão) foi pra aba Legendas da esquerda.
- Formato: botão "16:9 ▾ / 9:16 ▾" embaixo do player e Sequência > Formato do vídeo. Saiu do painel da direita.
- Direita: só o item selecionado. Clipe: abas Vídeo (zoom, encaixe, tempos, movimento/foco, transição, congelar; por cima: tamanho, posição, entrada/saída, tela dividida), Cor (Lumetri + "Tom dividido" sombras/realces), Filtro, Efeitos (lista do clipe: ligar/desligar, força, campos do tipo, ↑↓ ordem, ✕, Área cena/tela quando o clipe está na moldura, "Aplicar em todos os clipes" = os efeitos deste clipe vão pros outros da mesma faixa, mesclando por tipo) e Som. Legenda: texto + "Estilo desta legenda" (altura, tamanhos, cores em `legenda.estilo`). Nada selecionado: dica + resumo do projeto.
- Filtros: os 8 de antes + teal_orange, thriller_verde, bleach_bypass, frio_investigacao, quente_dourado, filme_desbotado, sepia, vivido_pop (valores em FILTROS; os com `tom_sombras`/`tom_realces`).
- Timeline: começa com V1 + A1 (ligados como antes). De cima pra baixo: Balão, T (textos), fx (camada), V2+, V1, A1, som dos V2+, A (áudios); cada faixa só aparece com algo nela. Arrastando (mídia, card de efeito ou bloco), aparece "+ nova faixa" em cima (vídeo/texto/efeito) e embaixo (áudio); soltar lá cria a faixa. Faixa que esvazia some (compactar). Durante o arraste as faixas do começo ficam (a tela não pula). Clipe com efeito ganha o selo "✦ N efeitos".
- Abrir projeto com `granulado` no projeto: vira `{"tipo":"granulado","forca":g}` em cada trecho e `P.granulado` sai (também quando o site puxa do GitHub, via tudo()). Não conta como "edição de antes" pra recuperar.
- Prévia: granulado, pixelizar, barras, vazamento, negativo, rastro e os textos (VHS, vigilância) em canvas 2D; TV, VHS, vigilância, RGB, olho de peixe, onda, contorno, cor isolada, filme antigo, brilho suave e tom dividido num shader WebGL só (`FS_FX`). Sem efeito, nada disso roda. Se cada passo do shader passar de 45 ms (WebGL em software), entra o modo econômico: tocando, os efeitos do shader ficam de fora (aviso uma vez); pausado, o quadro fica guardado.
- Testes: `testes_v727/` no workspace (t2 abas/granulado/aplicar em todos/formato/salvar, t3 faixas novas, t4 clipe/cor/legenda, tfx os 16, tpc app do PC). Prints: `docs/v727-prints/`.


## Zaza Edit v7.29 (07/12/2026): identidade visual, título editável e seleção por área
- Interface: nova camada visual inspirada na direção aprovada (CapCut + ChatGPT, equilíbrio de editor profissional): superfícies em azul-carvão, roxo como cor de ação, cantos mais suaves e tipografia de sistema. A disposição dos painéis e as ferramentas existentes foram preservadas.
- Título do projeto: agora pode ser editado no cabeçalho, com Enter para confirmar e Esc para cancelar. O texto fica no campo opcional `titulo`; o campo `nome` continua sendo o identificador interno/pasta do projeto, portanto editar o título não renomeia pasta, arquivo ou caminho. Projetos antigos continuam usando `nome` como título até que o usuário defina um título próprio.
- Efeitos: o painel de propriedades de um efeito da camada passou a oferecer a ação explícita **Remover efeito**. Ela remove o efeito selecionado (não apenas o desativa), redesenha a timeline/prévia e usa o histórico existente de desfazer/refazer. Efeitos aplicados diretamente a clipes já tinham sua ação de remoção individual.
- Timeline: o modo **Selecionar vários** também permite arrastar um retângulo em uma área vazia da timeline. A detecção usa as posições visíveis dos clipes, respeitando rolagem e zoom atuais, e destaca a seleção. Para preservar o modelo de seleção múltipla existente, cada operação retangular seleciona itens de um mesmo tipo por vez; em uma área que cruza tipos diferentes, prevalece o tipo com mais itens intersectados.
- Verificação desta alteração: sintaxe JavaScript do script principal e consistência do HTML gerado verificadas. Interação real de mouse, renderização visual no navegador, Windows/WebView2 e exportação MP4 ainda precisam de teste no ambiente de execução; exportação não foi alterada.


## Zaza Edit v7.30 (07/12/2026): áudio independente, movimento sem ripple e tela inicial
- Áudio desagrupado: o áudio e o vídeo podem ser reposicionados independentemente. O identificador de vínculo só permite reconhecer a origem e reagrupar manualmente; não provoca movimento automático.
- Regra geral de timeline: proximidade, sobreposição ou alinhamento no mesmo instante não agrupa recursos. Vídeo, áudio, textos, efeitos e clipes por cima mantêm seus tempos absolutos quando outro clipe é movido, aparado, inserido ou removido. Cada recurso só muda quando ele próprio é editado/arrastado; recursos agrupados nativamente continuam juntos.
- Movimento do V1: o ímã aproxima o clipe das bordas, sem empurrar os seguintes. O arraste preserva as posições dos demais clipes com espaços vazios quando necessário. Se o destino estiver ocupado, o item vai para uma faixa de vídeo por cima e a sequência restante conserva os tempos.
- Movimento de clipes por cima para V1: só entra no V1 quando o intervalo está livre; se estiver ocupado, fica na própria faixa, em vez de colidir com a sequência.
- Seleção por área: arrastar no espaço vazio da timeline desenha o retângulo no modo normal; não é necessário ativar antes o botão de seleção múltipla. Ctrl/Shift + clique continua disponível.
- Propriedades de áudio: removidos o seletor de mídia e o campo manual “Toca em (s)”. A troca de áudio é feita adicionando outro item pela aba Mídia e removendo o anterior. Volume, redução de ruído e realce de voz ficam no painel de qualquer áudio SFX; o renderizador já aplica esses filtros.
- Tela inicial: novo visual no gerenciador de projetos do PC e na entrada online. IDs e ações de abrir/criar/renomear/apagar foram preservados.
- Faixas: continuam dinâmicas por conteúdo — V1/A1 são a base; texto, efeitos, camadas de vídeo e áudios adicionais aparecem quando usados. A arquitetura ainda mantém categorias próprias para cada tipo de recurso; não foi feita uma conversão artificial para uma faixa universal que o renderizador atual não suporta.
- Verificação: scripts JavaScript e HTML online gerado verificados. Interação real de mouse, Windows/WebView2 e exportação MP4 ainda precisam de teste no ambiente de execução.


## Zaza Edit v7.32 (07/12/2026): duração completa, arraste mais fluido e exportações
- Inserção pela biblioteca usa a duração total informada pela mídia original; o mapa do proxy é usado somente como fallback, porque descreve trechos codificados para prévia e não a duração total.
- Arraste e aparagem da timeline redesenham no máximo uma vez por quadro de animação. A última posição é aplicada antes de finalizar o gesto para evitar perder o último movimento.
- Exportação do app PC: MP4 com áudio, vídeo sem áudio, áudio AAC/M4A e legendas SRT UTF-8. O MP4 mantém o padrão atual; opções Alta e Compacta ajustam a codificação final.
- Testes regressivos cobrem mídia com proxy parcial, agendamento do arraste, opções da API e exportação SRT com legendas bilíngues/visibilidade por faixa.
- Testes reais de interação no Windows/WebView2 e inspeção visual do resultado exportado continuam a cargo da validação manual no aplicativo.

## Zaza Edit v7.33 (08/12/2026): sequência até o último item, faixas alinhadas e exportar em pop-up
- A sequência vai até o fim do último item de qualquer faixa (V2+, textos, efeitos, áudios, balão), como no CapCut/Premiere. Antes ela parava no fim do V1 e o clipe por cima que passava disso sumia da prévia e do MP4 ("ficava inativo") e a régua encurtava.
- Depois do fim do V1 a prévia e o render ficam pretos e mudos (render.py: `_cauda`, tpad/apad na base), e o que está por cima continua. `linha()` devolve `v1` (fim do vídeo principal) e `total` (fim da sequência).
- Arrastar item pra direita não tem mais parede no fim do V1.
- Nomes das faixas alinhados com as linhas (o espaço da régua contava duas vezes) e coluna mais larga: olho/mudo e cadeado não cortam mais.
- Formato e qualidade da exportação saíram da barra de cima: abrem num pop-up ao tocar em Exportar.
- Tirados os textos de dica da aba Mídia/Áudio e do painel Propriedades sem seleção.
- Teste novo: clipe por cima depois do fim do V1 entra no MP4 (duração = fim do clipe).

## Zaza Edit v7.34 (08/12/2026): música e ducking na prévia
- A prévia toca a música do projeto (`musica`): em loop desde `musica.de`, volume 0.15 por padrão e some no último 1 s, igual ao render.
- Ducking na prévia igual ao render (sidechaincompress threshold 0.03, ratio 6, attack 15 ms, release 250 ms): som do V1 e áudios com `fala` vão pro barramento da voz; SFX, música e som dos clipes por cima vão pro dos efeitos, que abaixa quando a voz passa do limite (RMS medido a cada quadro). `ducking: false` desliga.

## Zaza Edit v7.35 (08/12/2026): voz não muta mais na prévia
- Causa: a cópia leve do vídeo (`m.mapa`) só tem os pedaços usados quando foi feita; esticar um corte pra fora deles fazia `agendarFonte` parar e o resto do trecho ficava mudo na prévia (o MP4 saía certo).
- App do PC: vídeo com cópia leve toca o som do ORIGINAL (`/pa/<projeto>/<arquivo>?faixa=0`, WAV mono 22 kHz, decodificado a 22 kHz pra gastar menos memória). Enquanto carrega, usa a cópia leve.
- Som de faixa vinda do servidor (`nome|N`) usa o tempo do arquivo original, sem passar pelo mapa (antes passava e saía no lugar errado).
- Site (sem o original): buraco na cópia leve fica mudo só no buraco e o som volta no próximo pedaço.

## Zaza Edit v7.36 (08/12/2026): biblioteca de mídia carrega direito (projeto de XML)
- Causa: o app do PC registrava a mídia da pasta `midia/` uma por uma (esperando a duração de cada arquivo, sem limite de tempo) e o painel só atualizava no fim. Projeto importado de XML abria só com o bruto na Mídia; se um arquivo travava, a lista nunca enchia.
- Agora: 4 arquivos de cada vez, o painel atualiza conforme cada um chega, e a duração desiste em 10 s (se chegar depois, atualiza sozinha).
- Som da prévia: no máximo 2 arquivos decodificando juntos (com dezenas de arquivos a página caía).
- Linha do tempo vazia/`NaN` ao abrir projeto com imagem que ainda não carregou: `durBase`/`durSobre` usam `duracao` quando não tem `ate`, e o zoom inicial não vira NaN.
- Sons continuam na aba Áudio; vídeos e imagens na Mídia.
- Teste (Linux, XML do Patrick Jane, 43 arquivos): Mídia 27 itens, Áudio 16, timeline com os clipes, sem erro no console.

## Zaza Edit v7.37 (08/12/2026): vídeo longo não trava mais o app
- Causa (reproduzida com vídeo de 53 min, 837 MB): a página baixava o arquivo inteiro e decodificava o som em 48 kHz estéreo (~1,2 GB na memória). A página travava/caía, o Salvar e o Exportar ficavam em "Salvando..." e o X não fechava (o salvar ao fechar esperava pra sempre).
- Agora: no app do PC, o som de todo vídeo (e de áudio com mais de 10 min) vem do servidor já em 22 kHz mono (`/pa/...?faixa=0`); o mesmo buffer serve pro `nome` e pro `nome|0`. Acima de 2 h a prévia fica sem som (o vídeo final sai com som).
- Salvar (botão e o do Exportar) tem prazo de 20 s: sem resposta, avisa o erro e o botão volta.
- Fechar: espera o salvar 12 s (`ESPERA_SALVAR_FECHAR`); sem resposta, pergunta "Fechar mesmo assim, sem salvar?". Se a janela não sumir em 6 s, o app desliga.
- Cópia leve do vídeo roda em prioridade baixa no Windows (BELOW_NORMAL), pra não roubar o PC enquanto edita.
- Teste (Linux): vídeo de 53 min abre, som carrega (3218 s, 22 kHz, 1 canal), onda aparece, Salvar em 0,6 s, export de 63,5 s em 1080p ok. Projeto do XML (43 arquivos): os mesmos 20 sons de antes carregam. Fechar pela janela própria não dá pra testar fora do Windows.

## Zaza Edit v7.40 (08/12/2026): movimento no clipe por cima (mascote)
Pedido do Zaza: o mascote PNG por cima dos clipes ganhar zoom lento, flutuar e troca de expressão com transição. Contrato completo: ESPEC-EFEITOS.md, seção v7.40.
- `movimento: {"tipo": "aproximar"|"afastar", "forca": 0.08}` no `sobre`: zoom lento com curva S no clipe inteiro, crescendo a partir da `ancora`.
- `balanco: 0..3` no `sobre`: flutuar (deriva lenta + giro de 0,4° × valor), sem zoom de margem. Borda que o clipe toca (mascote cortado embaixo) nunca descola: o flutuar só empurra pra fora.
- `ancora`: "baixo", "baixo_direita"... ou `{"x", "y"}` (fração da parte visível do clipe). Sem campo = automático (o lado que toca a borda). Só `ancora` já faz a mola crescer dali.
- `entrada`/`saida`: `"desfoque"` (0,25 s): desfoca + cresce 6% + some/aparece. Troca de expressão = A com saida desfoque e B numa pista acima, mesmo lugar, entrando 0,25 s antes do fim de A com entrada desfoque.
- Página (Vídeo do clipe por cima): seção Movimento (Movimento, Força, Flutuar, Âncora) e "Desfoque (troca)" na Entrada/Saída. Prévia usa a mesma conta do render (planoSobre/valoresSobre).
- Render: perspective com subpixel numa tela transparente pré-multiplicada (sem tremido nem franja na borda do PNG). Cada clipe com movimento é pré-renderizado sozinho (ffv1 com transparência) antes do grafo grande, pra memória não crescer com o número de mascotes (teste com 7: pico 302 MB; dentro do grafo seriam 686 MB). Custo: ~0,6x tempo real por clipe animado. Clipe por cima sem os campos novos sai igual antes.
- XML do Premiere: movimento/flutuar/âncora viram keyframes de Scale/Rotation/Center; desfoque da troca vai no marcador Leia.
- Também: XML com congelado no fim do arquivo (tempo depois do início do último quadro) gravava nada e apontava pra `congelado_TN.png` inexistente; agora cai pro último quadro de verdade (`-sseof`).
- Teste (Linux, PNG de mascote 772×840 com sombra e cor lixo nas áreas transparentes, cortado embaixo/à direita/à esquerda, 1920×1080, 660 quadros): borda de baixo e laterais nunca aparecem (checado coluna a coluna em todos os quadros), passo do zoom liso (2ª diferença ≤ 0,13 px/quadro), sem franja magenta, prévia × render com o mesmo centro (≤ 0,5 px na prévia de 960×540) em 18 instantes, XML × render IoU 0,985.

## Zaza Edit v7.46 (13/12/2026): ida e volta com o Premiere (canal de psicologia)
Pedido do Zaza: montar o XML, editar no Premiere (cortes, textos, zoom por cena), exportar "Final Cut Pro XML", importar no Zaza Edit e pôr os efeitos lá.
- **Textos do Premiere** (gerador Text do FCP7 e gráfico do Essential Graphics com "Source Text"): viram legenda **livre** (`estilo.livre: true`, `x`/`y` = MEIO do texto em px, `tam_en`, `fonte_en`, `cor_en`, `contorno_en`, `peso_en`), uma faixa T por trilha. Conta do Premiere: origin = (x - W/2)/W, (y - H/2)/H; tamanho em px = size x altura / 486 (o gerador mede a fonte num quadro SD de 486 linhas). Fonte que o Zaza Edit não tem: Montserrat + aviso. Texto livre tem contorno preto (8% do tamanho). Na página: "Meio do texto X/Y" e Fonte no estilo da legenda; arrastar na prévia move x e y.
- **Exportar** texto livre vai como gerador Text editável (mesma conta ao contrário); legenda normal continua PNG.
- **Velocidade** (`velocidade` no trecho e no clipe por cima; `interpolar: true` = câmera lenta suave): `de`/`ate` continuam no original, a duração na timeline é (ate-de)/velocidade. Importa do Time Remap (in/out no tempo do arquivo ou no tempo mudado, os dois jeitos) e de pedaço que não cabe no tempo. Render: o pedaço é refeito antes na velocidade nova (setpts + atempo em cada faixa; `interpolar` = minterpolate), o resto do render não muda. XML: Time Remap com in/out no tempo mudado (jeito do FCP7). Página: duração, prévia (vídeo e som), aparar e dividir contam a velocidade; campo "Velocidade (%)" no Vídeo.
- **Zoom dentro da moldura** (`zoom_cena: {"zoom", "x", "y", "chaves": [[seg, zoom, x, y]...]}`) no borrado/conter: a imagem cresce dentro da caixa em volta do ponto x,y, fundo e moldura parados. Vem do efeito Transform do Premiere (Scale/Position/Anchor, com keyframes em linha reta; posição lida como fração 0-1, px ou a partir do meio). Exporta como Crop + escala maior (com keyframes). Página: seção "Zoom dentro da moldura".
- **Borrado + moldura (v3)**: fundo com Gaussian Blur (qualquer raio) + frente com Scale 86% viram um trecho borrado mesmo se uma das duas trilhas foi aparada diferente (mesmo arquivo, mesmo ponto); a moldura PNG numa trilha de cima vira clipe por cima fixo.
- **Folga (handles)**: in/out do XML valem; a folga não entra no vídeo (testado com 3 s antes e depois).
- **Sequência aninhada**: os clipes de dentro viram clipes por cima no tempo certo.
- **Balanço do mascote no XML**: `premiere.py --balanco keyframes|aninhado|sem`. `aninhado` = clipes por cima no mesmo lugar, um seguido do outro (troca de expressão), vão numa sequência aninhada e o movimento/flutuar fica no clipe dela (troca a expressão dentro sem mexer no movimento); `sem` = parados.
- Volume com keyframes (ducking/fade feitos no Premiere): fica o volume mais usado, um aviso só. Marcador "Leia" de outro gerador não vira aviso.
- Teste: testes-v746/ (gerar_xml.py = XML no jeito do Premiere com borrado+Transform+moldura+velocidade+folga+textos; render e prévia da página conferidos quadro a quadro) e will_v2 do canal (35 textos, render 45-75 s lado a lado com a prévia do agente: textos, mascote e borrado iguais).
- Não testado no Premiere real: como ele exporta o Transform e os textos (Essential Graphics) no XML. Os dois jeitos possíveis são lidos; quando chegar um XML exportado pelo Premiere, conferir.

## Zaza Edit v7.47 (13/12/2026): export nunca fica parado (o "trava em 63%")
- Todo ffmpeg do export roda com -progress, -nostdin e um vigia: sem andar (quadro/tempo/tamanho) e sem gastar processador por 150 s (`ZAZA_RENDER_SEM_SINAL`), ou gastando processador sem andar por 20 min, é morto e refeito (na CPU, um por vez); travou de novo = erro claro. A barra mostra "· 1 passo travou e foi refeito" e o resumo do fim diz qual passo e se era a placa.
- Transição cruzada (chicote/dissolver) sempre na CPU e com nome na barra ("preparando a transição do clipe N"). Causa provável do 63% (não reproduzida aqui, sem placa NVIDIA): NVENC nesse pré-render. Teste: tests/test_vigia_ffmpeg.py (ffmpeg falso que trava) e trava63-proj/.

## Agrupar estilo CapCut (branch `agrupar`, 13/12/2026, pedido do Zaza)
Pedido: agrupar vídeo + imagem + texto que estão em faixas e tempos diferentes, e mexer na timeline "bem de boa", como no CapCut.
- **Selecionar vários de qualquer faixa**: Ctrl/Shift+clique e seleção por área pegam itens de faixas diferentes (antes só do mesmo tipo). Ctrl+clique num item de grupo junta ou tira o grupo inteiro.
- **Agrupar** (Ctrl+G, Clipe > Agrupar, clique direito, botão no painel) e **Desagrupar** (Ctrl+Shift+G). No projeto.json cada item ganha `"grupo": "<id>"` (o mesmo id em todos do grupo); render e Premiere ignoram. Grupo com um item só some sozinho.
- Clicar em qualquer item do grupo seleciona o grupo; arrastar (pelo meio) qualquer um anda com todos o mesmo tanto, cada um na faixa dele (o grupo não troca de faixa). Ímã: a ponta de qualquer item do grupo gruda nas pontas de quem está fora. Arrastar a borda (aparar) mexe só naquele item. Vários selecionados sem grupo também andam juntos.
- Nada fora do grupo anda (regra v7.30). Faixa bloqueada: o grupo com item nela não anda nem é apagado (aviso).
- **Trecho do V1 no grupo**: anda junto; os outros trechos do V1 ficam no tempo deles (o vazio vira `antes`, igual arrastar um trecho sozinho). Ele não passa por cima de trecho do V1 de fora do grupo: o grupo para encostado no lado mais perto ("Encostou no trecho do V1 de fora do grupo"). Apagar o grupo segue a regra do ímã de sempre (ímã ligado fecha o vazio do V1).
- **Apagar / duplicar / copiar-colar** agem no grupo todo. Duplicar põe a cópia logo depois do fim do grupo; colar põe na agulha; as cópias mantêm a distância entre si e viram um grupo novo. Cópia de trecho do V1 entra no V1 se o lugar estiver livre; se tiver vídeo ali, vai por cima (V2) sem cortar nem empurrar nada. O balão não copia.
- Na timeline: faixinha colorida em cima do bloco + elo pequeno, a mesma cor em todo o grupo.
- Teste: tests/test_agrupar.py (lógica do arraste no node) e testes-agrupar/ no workspace do agente (t1-t4, clicando na página).

## v7.53 (14/12/2026): no máximo 8 decodificadores abertos no export pela placa
O vigia da 7.52 mostrou no PC do Zaza: will_v2 tem 120+ vídeos (c001...c125) e a página abria um VideoDecoder (e um canvas 1080p) por elemento, 2 por vídeo, ~250 de uma vez; a placa travou sem erro (janela visível).
- `FluxoExp` agora liga o decodificador e o canvas só no 1º pedido (`ligar()`), e guarda no máximo `FluxoExp.MAX` = 8 abertos (LRU em `FluxoExp.ativos`). O mais antigo que não foi usado neste quadro `dormir()`: fecha quadros e decodificador, canvas volta pra 2x2, `_alvo` zera; se o vídeo voltar, recomeça do quadro-chave. Pedido repetido do mesmo quadro (congelado) marca `uso = T` pra não dormir no meio.
- App: tabelas de pacotes (ffprobe) 3 por vez (`_FFPROBE_JUNTOS`), uma linha só no resumo ("tabelas dos vídeos: N prontas Xs depois do início, mais lenta ...") e linha própria só pra vídeo lento (>10 s) ou sem tabela.
- Motivo de falha no estado agora guarda o COMEÇO (`erro[:1800]`); o diagnóstico lista só os decodificadores abertos + "abertos X de N vídeos (fechados e reabertos Kx)".
- Teste: testes-gpu/proj/muitos (40 vídeos de cor sólida + 2 repetidos no fim) e chk_muitos.py (cor do centro de cada trecho).

### Abrir projeto com muitos clipes (v7.53, pedido do Zaza: will_v2 demorava muito pra carregar os itens)
Causa: pra cada clipe a página abria um `<video>` só pra ler a duração (4 por vez, nunca soltos), mais 2 vídeos da prévia em `preload=auto` e uma tira de miniaturas com seek a cada 0,5 s, todas as tiras juntas e sem soltar o vídeo. Com 118 clipes (testes-gpu/proj/m120) a biblioteca não terminava em 10 min aqui.
- `listar_midias` manda a `duracao` (ffprobe, 8 juntos, guardada em leve/duracoes.json por caminho+tamanho+data); `registrarMidia(..., durPronta)` não abre vídeo. `duracaoDe` solta o elemento.
- Tiras: fila de 2 (`filaMini`/`proximaMini`), vídeo solto no fim, timeline redesenha uma vez por leva.
- Prévia: `els`/`elsS` nascem com `preload=metadata`; `aquecer(el)` põe `auto` no clipe da vez + 2 seguintes (desenharVideo) e nos clipes por cima em uso (desenharSobre). Sem isso, carregando tudo de uma vez a página caía (236 vídeos baixando juntos).
- Cópia leve: arquivo temporário com o pid (dois apps abertos corrompiam a cópia).
- Medido aqui (m120): biblioteca completa ~10 s depois de abrir (antes: não terminava em 10 min); posição certa em 0,4-1,7 s; sons e tiras de todos em ~2,5 min. Logo ao abrir, o play anda devagar nesta máquina enquanto sons e tiras carregam. Teste: testes-gpu/t_previa.py.

## v7.52 (14/12/2026): vigia da página no export pela placa
No PC do Zaza (will_v2, 1080p, 15108 quadros) a placa funcionou (avc1.640028, 78 quadros/s) mas a página parou no quadro ~556 e o app só desistiu depois de 3 min ("parou de mandar quadros por 180s"). O 1º pacote também só chegou ~3 min depois do início.
- Vigia na página (`EXP.vigia`): 60 s sem quadro novo, a própria página cancela com o diagnóstico: etapa (posicionando os vídeos / desenhando / codificando / enviando pro app), estado e fila do codificador, cada decodificador (pacote i de n, fila, prontos, decodificados, estado) e se a janela ficou escondida (`visibilitychange`). Vai pra faixa amarela, pro resumo e pro app.log, e o export cai pro processador em 1 min.
- Resumo: `tabela de <mídia>: N pacotes, X MB, Ts` (quanto o ffprobe levou) e "1º pacote Ns depois do início".
- Janela sem freio: WebView2 com `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` = `FLAGS_SEM_FREIO` (sem throttling de timer/render em janela escondida, coberta ou minimizada); Edge --app recebe os mesmos flags (só valem se o Edge não estava aberto).

## v7.51 (14/12/2026): o motivo de a placa não ter ido fica visível
No PC do Zaza a 7.50 caiu pro processador e ninguém viu por quê (o aviso durava 1,6 s e o erro só ia pro console).
- Janela de exportar: faixa amarela fixa "A placa de vídeo não deu, indo pelo processador. Motivo: ..." (`.prog-aviso`, `expAtual.motivoPlaca`). Também aparece quando o processador foi forçado (`zazaedit.exportCPU`).
- O motivo leva o contexto: quadro em que parou, saída em uso, codificadores que a página achou (`EXP.lista`), como os vídeos foram lidos e os últimos avisos.
- `/api/exportar` aceita `motivo_placa`: vira a 1ª linha fixa do resumo do fim e `motivo_placa` no estado.
- app.log (%LOCALAPPDATA%\ZazaEdit\app.log) recebe o resumo da tentativa pela placa (`placa <id>: ...`), o motivo da parada/falha e as linhas do resumo do render (`export <id>: ...`).
- Teste: tests/test_export_gpu.py `test_v751_motivo_da_placa_vai_pro_resumo_e_app_log`.

## v7.50 (14/12/2026): placa de vídeo é o padrão, codificando na página
Pedido do Zaza: o export tem que ir pela placa como no Premiere; CPU só se o PC não tiver. Sumiu a escolha Normal/Rápido do pop-up.
- Causa da lentidão na 7.49 (no PC dele: 1080p, 15108 quadros, 7% em 3:49, resumo "codificando na CPU (libx264)", CPU 100%, GPU ~0): cada quadro era lido de volta com `getImageData` (8 MB em 1080p; aqui 348 s de 473 s), o Chrome tira o canvas 2D da placa quando vê leitura frequente, e o ffmpeg dele não tem NVENC funcionando (o motivo agora sai no resumo: `render._GPU["erro"]`).
- Agora: `new VideoFrame(cv)` -> `VideoEncoder` da página (WebCodecs, `prefer-hardware`: NVENC/AMF/QuickSync pelo Media Foundation do Edge/WebView2). O quadro não sai da placa. H.264 Annex B vai em pacotes de ~4 MB pra `/api/exportacao/<id>/h264?de=N&n=K&ger=G&cod=...`; o app só grava e no fim faz `-c:v copy` pro mkv com `h264_metadata` (cores que o `decoderConfig.colorSpace` do codificador disse). Quadro-chave a cada 2 s, VBR 0,25 bit/pixel (1080p30 ~15,5 Mbps), nível H.264 pelo tamanho/fps (`nivelAvc`).
- Escada automática: codificador da placa -> codificador do navegador no processador -> quadros crus pro ffmpeg do app (7.49; NVENC do ffmpeg se tiver, senão libx264). Codificador caiu no meio: `/recomecar` (app joga fora e volta pro quadro 0) e segue no próximo degrau. A página não conseguiu de jeito nenhum: exporta sozinha pelo processador (render.py), com aviso. Forçar processador: localStorage `zazaedit.exportCPU` = '1'.
- Prévia parada durante o export: o canvas fica escondido com "Exportando… a prévia volta quando terminar".
- Quadros B: Chrome não manda (VEA sem B), mas se vierem o mkv recusa e o app fecha em mp4 (aviso no resumo).

## Exportar pela placa de vídeo (branch `export-gpu`, fase 1, EXPERIMENTAL, 13/12/2026, pedido do Zaza)
Do jeito do CapCut: no pop-up Exportar (app do PC, Vídeo + áudio ou Só vídeo) tem **Modo: Normal | Rápido (placa de vídeo)**. Normal continua o padrão e não mudou (render.py).
- A página desenha cada quadro com o motor da prévia (canvas 2D + shader WebGL), na resolução da exportação (não a metade da prévia) e com o vídeo ORIGINAL do PC (não a cópia leve). Tempo do quadro n = n/fps, sem tocar nada: 1ª volta posiciona os vídeos e espera; 2ª desenha.
- Vídeo H.264 em mp4/mov: a página decodifica em sequência com WebCodecs (`FluxoExp`): o app manda a tabela de pacotes (ffprobe: posição, tamanho, tempo, quadro-chave) e a página lê o arquivo por Range e alimenta o VideoDecoder (placa quando tem). Só volta pro quadro-chave quando o trecho pula. Outros (HEVC, VP9, Annex B) vão pelo seek do `<video>` (lento com GOP longo: decodifica desde o quadro-chave a cada quadro).
- Quadro escolhido igual ao ffmpeg: 1º quadro do arquivo em/depois de `de`, e pro quadro n o último antes de n+0,5 (velocidade entra na conta).
- Textos: os mesmos PNG do render.py (`desenhar_textos`), servidos em `/api/exportacao/<id>/texto/<n>` e desenhados por cima de tudo.
- Quadros RGBA crus vão em pacotes de ~24 MB pra `/api/exportacao/<id>/quadros?de=N&ger=G` (até 2 no ar; o app põe em ordem). `motor/export_gpu.py` empurra num ffmpeg por pipe (RGB -> YUV BT.709, marcado bt709): NVENC se `gpu_ok()`, senão libx264 com o `encode_final` de sempre. NVENC caiu no meio: recomeça do quadro 0 na CPU (`ger` sobe e pacotes velhos são jogados fora).
- Som: só a parte do áudio do render.py, em paralelo com os quadros: `retemporizar(so_audio=True)` (velocidade), `montar(so_audio=True)` (nem lê o vídeo) e `audio_final()` (ducking + LUFS, mesmo código do render, separado do `render()` sem mudar nada). Junta no fim (`-c:v copy`, AAC 192k).
- Barra: mesmo pop-up de progresso; "Desenhando os quadros (N de T, X por segundo)"; botão Cancelar (no lugar de Esconder: a página precisa ficar aberta e o teclado fica travado enquanto desenha). Página fechada/travada: o app desiste em 180 s sem quadro; exportar de novo cancela o largado (20 s sem quadro).
- Resumo do fim: codificou na placa ou na CPU, quadros por segundo, tempo da página em seek/desenho/textos/leitura/envio e como cada vídeo foi lido (decodificador ou seek).
- Só no export (a prévia não mudou): fundo borrado igual ao render (scale cobrindo + crop no centro, blur sigma 40 com a borda repetida como o gblur, brightness -0,08 por subtração); congelado no mesmo quadro que o render (último quadro que o fps do ffmpeg solta); tela dividida aparece por cima do quadro de baixo (não do preto).
- Testes: tests/test_export_gpu.py (app sem navegador: quadros fora de ordem, cancelar, som sem vídeo); comparação com o render em testes-gpu/ no workspace do agente (t_gpu.py export inteiro pela página, t_quadro.py só alguns quadros, compara.py, psnr_seg.py, offset.py, cmp_rgb.py).
- Diferenças conhecidas em relação ao render.py (13/12): cor do PNG por cima (render converte com BT.601 e sai sem marca de cor; a placa usa BT.709 e marca bt709: o player mostra a placa mais fiel); vídeo com cor saturada fora do BT.709 (barras de teste) satura no navegador; glitch/tremida/crash têm sorteio e forma diferentes da prévia; balanço/aproximar do congelado com zoom diferente; temperatura com tom um pouco diferente; câmera lenta com `interpolar` repete quadros (o render calcula intermediários); render.py segura o 1º trecho 1 quadro a mais em projeto com borrado+zoom_cena (testes-v746 v3m) e a placa segue a linha do tempo.
