"""Efeitos e transições do editor (v7.23). Formato no ESPEC-EFEITOS.md / LEIA-ME.

Tudo vira pedaço de filtergraph do ffmpeg que entra num rótulo e sai em outro, ligado só na
janela de tempo do efeito (enable), então fora dela o custo é quase zero. Nenhum efeito muda a
duração do vídeo (o congelar é contado na duração do trecho, no render.py).

Geometria (zoom, posição, rotação) usa o filtro perspective com eval=frame: subpixel, sem tremer.
O tempo dentro das expressões é o número do quadro do próprio fluxo (in) / fps, então vale tanto
no trecho (tempo local) quanto no vídeo montado (tempo final).

Números (pesquisa de 06/12/2026, pesquisa-efeitos/relatorio.md): px de referência são de um
quadro com lado menor 1080; k = lado menor / 1080 escala tudo.
"""
import math
import os
import random
import re
import tempfile

_cont = [0]


def _id(p="fx"):
    _cont[0] += 1
    return f"{p}{_cont[0]}"


def _n(x):
    return f"{float(x):.6f}"


def clip01(e):
    return f"clip({e},0,1)"


def curva_s(u):
    return f"(({u})*({u})*(3-2*({u})))"


def janela(F, a, b):
    """enable que pega os quadros cujo instante está em [a, b] (meio quadro de folga)."""
    return f"between(t,{a - 0.5 / F:.4f},{b + 0.5 / F:.4f})"


def geo(rin, rout, F, a, b, s="1", dx="0", dy="0", rot="0", px=0.5, py=0.5, blur=1, shutter=0.5):
    """Zoom s em volta do ponto (px, py) (fração do quadro), desloca dx, dy (px) e gira rot (graus).
    Expressões em T (segundos do fluxo). blur > 1 = borrão de movimento de verdade: média de `blur`
    amostras de tempo dentro do quadro (shutter = fração do quadro; 0.5 = 180 graus)."""
    en = janela(F, a, b)

    def persp(dt):
        T = f"(in/{F}+{dt:.6f})"
        S, DX, DY, R, PX, PY = (str(e).replace("T", T) for e in (s, dx, dy, rot, px, py))  # v7.46: foco pode andar
        R = f"(({R})*PI/180)"
        pts = []
        for (u, v) in [("0", "0"), ("W", "0"), ("0", "H"), ("W", "H")]:
            ux = f"(({u})-{PX}*W)/({S})"
            vy = f"(({v})-{PY}*H)/({S})"
            pts += [f"{PX}*W+cos({R})*{ux}-sin({R})*{vy}+({DX})",
                    f"{PY}*H+sin({R})*{ux}+cos({R})*{vy}+({DY})"]
        nomes = ["x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"]
        return ("perspective=" + ":".join(f"{n}='{e}'" for n, e in zip(nomes, pts))
                + f":eval=frame:interpolation=linear:enable='{en}'")

    if blur <= 1:
        return [f"[{rin}]{persp(0)}[{rout}]"]
    sid = _id("mb")
    partes = [f"[{rin}]split={blur}" + "".join(f"[{sid}_{i}]" for i in range(blur))]
    for i in range(blur):
        dt = ((i + 0.5) / blur - 0.5) * shutter / F
        partes.append(f"[{sid}_{i}]{persp(dt)}[{sid}_o{i}]")
    partes.append("".join(f"[{sid}_o{i}]" for i in range(blur)) + f"mix=inputs={blur}:enable='{en}'[{rout}]")
    return partes


def regiao(rin, rout, x, y, w, h, efeito):
    """Aplica efeito(rin, rout) só num pedaço do quadro (ex.: uma câmera do OmeTV empilhado)."""
    rid = _id("rg")
    out = [f"[{rin}]split[{rid}_a][{rid}_b]", f"[{rid}_b]crop={w}:{h}:{x}:{y}[{rid}_c]"]
    out += efeito(f"{rid}_c", f"{rid}_d")
    out.append(f"[{rid}_a][{rid}_d]overlay={x}:{y}[{rout}]")
    return out


def margem(A_px, rot_graus, k):
    """Zoom mínimo pra deslocar A px e girar rot graus sem aparecer borda (16:9 ou 9:16)."""
    return 1 + 2.4 * A_px / (1080 * k) + 0.032 * abs(rot_graus)


# ---------------------------------------------------------------- movimento de câmera

def movimento_p(a, b, de=1.0, ate=1.08, px=0.5, py=0.5, fim=None):
    """Parâmetros do geo() do movimento (v7.43: pra juntar com o balanço num perspective só)."""
    fim = b if fim is None else fim
    u = clip01(f"(T-{a})/{max(fim - a, 1e-3)}")
    return {"s": f"({de}+({ate - de})*{curva_s(u)})", "px": px, "py": py}


def movimento(rin, rout, F, a, b, de=1.0, ate=1.08, px=0.5, py=0.5, fim=None):
    """Zoom lento de `de` até `ate` entre a e `fim` (padrão b), curva S (aproximar se ate > de,
    afastar se menor); de `fim` até b segura o zoom onde parou (congelado do trecho)."""
    return geo(rin, rout, F, a, b, **movimento_p(a, b, de, ate, px, py, fim))


def balanco_p(forca=1.0, k=1.0):
    A, rot = 8 * forca * k, 0.4 * forca
    dx = f"{A}*(0.6*sin(2*PI*0.37*T)+0.3*sin(2*PI*0.83*T+1)+0.1*sin(2*PI*1.3*T+2))"
    dy = f"{A * 0.8}*(0.6*sin(2*PI*0.29*T+0.5)+0.3*sin(2*PI*0.71*T+2)+0.1*sin(2*PI*1.1*T))"
    r = f"{rot}*(0.7*sin(2*PI*0.23*T+1.3)+0.3*sin(2*PI*0.61*T))"
    return {"s": _n(margem(A, rot, k)), "dx": dx, "dy": dy, "rot": r}


def balanco(rin, rout, F, a, b, forca=1.0, k=1.0):
    """Câmera na mão: soma de senoides lentas. forca 1 = 8 px de 1080 e 0,4 graus."""
    return geo(rin, rout, F, a, b, **balanco_p(forca, k))


def geo_cadeia(rin, rout, F, a, b, lista):
    """v7.43: vários geo() seguidos (ex.: zoom lento + balanço) num perspective só. Cada perspective com
    eval=frame refaz a tabela da imagem inteira a cada quadro (~35 ms em 1080p); juntos, a conta é uma só
    e a imagem só é reamostrada uma vez. lista = parâmetros de geo() na ordem em que eram aplicados."""
    if len(lista) == 1:
        return geo(rin, rout, F, a, b, **lista[0])
    T = f"(in/{F})"

    def aplica(g, x, y):  # ponto da saída deste passo -> ponto da entrada dele (mesma conta do geo)
        px, py = g.get("px", 0.5), g.get("py", 0.5)
        S, DX, DY, R = (str(g.get(k, d)).replace("T", T) for k, d in (("s", "1"), ("dx", "0"), ("dy", "0"), ("rot", "0")))
        R = f"(({R})*PI/180)"
        ux, vy = f"(({x})-{px}*W)/({S})", f"(({y})-{py}*H)/({S})"
        return (f"({px}*W+cos({R})*{ux}-sin({R})*{vy}+({DX}))", f"({py}*H+sin({R})*{ux}+cos({R})*{vy}+({DY}))")

    pts = []
    for (u, v) in [("0", "0"), ("W", "0"), ("0", "H"), ("W", "H")]:
        x, y = u, v
        for g in reversed(lista):  # o último passo é o que está mais perto da saída
            x, y = aplica(g, x, y)
        pts += [x, y]
    nomes = ["x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"]
    return [f"[{rin}]perspective=" + ":".join(f"{n}='{e}'" for n, e in zip(nomes, pts))
            + f":eval=frame:interpolation=linear:enable='{janela(F, a, b)}'[{rout}]"]


def tremida(rin, rout, F, a, dur=0.5, forca=1.0, k=1.0, freq=12):
    """Sacudida de impacto: forte no começo, some em `dur`. forca 1 = 30 px de 1080 e 1 grau; X > Y."""
    A, rot = 30 * forca * k, 1.0 * forca
    e = f"pow(1-{clip01(f'(T-{a})/{max(dur, 1e-3)}')},2)"
    w = 2 * math.pi * freq
    dx = f"{A}*{e}*(0.7*sin({w:.4f}*(T-{a})+0.3)+0.3*sin({w * 1.73:.4f}*(T-{a})+1.1))"
    dy = f"{A * 0.6}*{e}*(0.7*sin({w * 0.91:.4f}*(T-{a})+2.0)+0.3*sin({w * 1.41:.4f}*(T-{a})+0.4))"
    r = f"{rot}*{e}*sin({w * 0.77:.4f}*(T-{a})+0.9)"
    s = f"(1+({margem(A, rot, k) - 1})*{e})"
    return geo(rin, rout, F, a, a + dur, s=s, dx=dx, dy=dy, rot=r, blur=3, shutter=0.5)


def punch(rin, rout, F, a, b, zoom=1.2, px=0.5, py=0.42):
    """Zoom de corte: seco (sem animação), segura de a até b."""
    return geo(rin, rout, F, a, b - 0.5 / F, s=_n(zoom), px=px, py=py)


def crash(rin, rout, F, a, b, zoom=1.5, px=0.5, py=0.42, quadros=3, k=1.0):
    """Crash zoom de reação: 100% -> zoom em `quadros` quadros (expo-out), segura até b, com tranco."""
    d = max(1, quadros) / F
    u = clip01(f"(T-{a})/{d}")
    s = f"(1+({zoom - 1})*(1-pow(1-{u},3)))"
    mid = _id("cz")
    out = geo(rin, mid, F, a, b - 0.5 / F, s=s, px=px, py=py, blur=4, shutter=0.8)
    out += tremida(mid, rout, F, a + d * 0.6, dur=min(0.35, max(b - a - d, 0.1)), forca=0.6, k=k, freq=10)
    return out


# ---------------------------------------------------------------- luz

def lampejo(rin, rout, F, W, H, pico, sobe, desce, forca=0.9, cor="white"):
    """Clareia (ou escurece, cor=black) até `pico` em `sobe` s e volta em `desce` s.
    sobe=0: começa já no máximo (abrir do preto no começo do vídeo)."""
    fid = _id("lp")
    ini = max(0.0, pico - sobe)
    sobe_real = pico - ini
    d = sobe_real + desce
    if d <= 0:
        return [f"[{rin}]null[{rout}]"]
    fades = []
    if sobe_real > 0:
        fades.append(f"fade=t=in:st=0:d={sobe_real:.4f}:alpha=1")
    if desce > 0:
        fades.append(f"fade=t=out:st={sobe_real:.4f}:d={desce:.4f}:alpha=1")
    return [f"color=c={cor}@{forca}:s={W}x{H}:r={F}:d={d + 1 / F:.4f},format=yuva420p,"
            + ",".join(fades) + f",setpts=PTS+{max(0.0, ini - (0.5 / F if sobe_real > 0 else 0)):.4f}/TB[{fid}]",
            f"[{rin}][{fid}]overlay=eof_action=pass:repeatlast=0[{rout}]"]


# ---------------------------------------------------------------- transições no corte (sem sobreposição)

def trans_zoom(rin, rout, F, corte, dur=0.4, forca=1.5, px=0.5, py=0.5):
    """A acelera pra dentro, B chega de dentro e assenta. Borrão de movimento de 5 amostras."""
    h = dur / 2
    uA = clip01(f"(T-{corte - h})/{h}")
    uB = clip01(f"(T-{corte})/{h}")
    s = f"if(lt(T,{corte}),1+({forca - 1})*pow({uA},3),1+({forca - 1})*pow(1-{uB},3))"
    return geo(rin, rout, F, corte - h, corte + h, s=s, px=px, py=py, blur=5, shutter=1.0)


def trans_escurecer(rin, rout, F, W, H, corte, dur=0.6, primeiro=False):
    if primeiro:  # abre do preto
        return lampejo(rin, rout, F, W, H, 0.0, 0.0, dur, forca=1, cor="black")
    return lampejo(rin, rout, F, W, H, corte, dur / 2, dur / 2, forca=1, cor="black")


def trans_flash(rin, rout, F, W, H, corte, dur=0.3):
    return lampejo(rin, rout, F, W, H, corte, dur / 3, dur * 2 / 3, forca=0.92)


def trans_desfoque(rin, rout, F, corte, dur=0.5, k=1.0):
    """A desfoca até o corte, B começa desfocado e foca. Um gblur por quadro (só liga no seu quadro)."""
    S = 28 * k
    n0, n1 = int(round((corte - dur / 2) * F)), int(round((corte + dur / 2) * F))
    nc = int(round(corte * F))
    cadeia, atual = [], rin
    for n in range(n0, n1):
        u = (n - n0 + 1) / max(nc - n0, 1) if n < nc else 1 - (n - nc) / max(n1 - nc, 1)
        sig = S * max(0.0, min(1.0, u)) ** 1.5
        if sig < 0.3:
            continue
        prox = _id("df")
        t0 = n / F
        cadeia.append(f"[{atual}]gblur=sigma={sig:.2f}:enable='between(t,{t0 - 0.4 / F:.4f},{t0 + 0.4 / F:.4f})'[{prox}]")
        atual = prox
    cadeia.append(f"[{atual}]null[{rout}]")
    return cadeia


def trans_glitch(rin, rout, F, corte, dur=0.27, rgb=30, salto=120, k=1.0, semente=7):
    """RGB separado + saltos de posição em degraus (sem suavizar), quadro a quadro, centrado no corte."""
    quadros = max(2, int(round(dur * F)))
    rnd = random.Random(semente)
    n0 = int(round(corte * F)) - quadros // 2
    out, atual = [], rin
    for i in range(quadros):
        t0 = (n0 + i) / F
        pico = 1 - abs((i + 0.5) - quadros / 2) / (quadros / 2)
        r = int(rgb * k * pico * rnd.choice([1, -1]) * rnd.uniform(0.6, 1))
        en = f"between(t,{t0 - 0.4 / F:.4f},{t0 + 0.4 / F:.4f})"
        dx = int(salto * k * pico * rnd.uniform(-1, 1))
        prox = _id("gl")
        out.append(f"[{atual}]rgbashift=rh={r}:bh={-r // 2}:gv={int(r / 3)}:edge=smear:enable='{en}'[{prox}_c]")
        out += geo(f"{prox}_c", prox, F, t0, t0, s="1.06", dx=str(dx))
        atual = prox
    out.append(f"[{atual}]null[{rout}]")
    return out


# ---------------------------------------------------------------- transições com sobreposição

def trans_cruzada(ra, rb, rout, tipo, dur, W, H, F, k=1.0):
    """ra e rb: A (com sobra depois do corte) e B (com sobra antes), os dois com `dur` s.
    Devolve um clipe de `dur` s com a transição (dissolver ou chicote)."""
    if tipo == "chicote":
        r1, r2 = max(2, int(45 * k)), max(2, int(105 * k))
        h = dur / 2
        return [f"[{ra}][{rb}]xfade=transition=slideleft:duration={dur:.4f}:offset=0,"
                f"dblur=angle=0:radius={r1}:enable='between(t,{h * 0.2:.4f},{dur - h * 0.2:.4f})',"
                f"dblur=angle=0:radius={r2}:enable='between(t,{h * 0.55:.4f},{dur - h * 0.55:.4f})'[{rout}]"]
    return [f"[{ra}][{rb}]xfade=transition=fade:duration={dur:.4f}:offset=0[{rout}]"]


# ---------------------------------------------------------------- destaque

def mascara_destaque(W, H, x, y, raio, escurecer, anel, k):
    """Expressões geq (RGBA) da máscara: escuro em volta, círculo limpo, anel branco."""
    R = raio * min(W, H)
    esp = max(2.0, 5 * k)     # espessura do anel
    sua = max(2.0, 14 * k)    # borda suave do escuro
    cx, cy = x * W, y * H
    d = f"hypot(X-{cx:.1f},Y-{cy:.1f})"
    anel_e = f"lt(abs({d}-{R + esp:.1f}),{esp:.1f})" if anel else "0"
    alfa = f"if({anel_e},235,{255 * escurecer:.1f}*clip(({d}-{R:.1f})/{sua:.1f},0,1))"
    cor = f"if({anel_e},255,0)"
    return cor, alfa


def destaque(rin, rout, F, W, H, a, b, entrada, x=0.5, y=0.45, zoom=1.15):
    """Aproxima devagar em x,y e põe por cima a máscara (entrada = rótulo da PNG em loop) com fade de 0,2 s."""
    mid, mk = _id("dz"), _id("dm")
    dur = b - a
    sobe = min(0.45, dur / 2)
    u1 = clip01(f"(T-{a})/{sobe}")
    u2 = clip01(f"(T-{b - 0.2})/0.2")
    s = f"(1+({zoom - 1})*{curva_s(u1)}*(1-{curva_s(u2)}))"
    out = geo(rin, mid, F, a, b, s=s, px=x, py=y)
    fd = min(0.2, dur / 3)
    out.append(f"{entrada}fps={F},trim=duration={dur:.4f},format=yuva420p,"
               f"fade=t=in:st=0:d={fd:.3f}:alpha=1,fade=t=out:st={dur - fd:.3f}:d={fd:.3f}:alpha=1,"
               f"setpts=PTS-STARTPTS+{a:.4f}/TB[{mk}]")
    out.append(f"[{mid}][{mk}]overlay=eof_action=pass:repeatlast=0[{rout}]")
    return out


# ---------------------------------------------------------------- cor, espelho, granulado

def _c(cor, k, padrao=0.0):
    v = cor.get(k)
    return float(padrao if v is None else v)


def kelvin_rgb(k):
    """Cor da luz em k kelvin, a mesma conta do colortemperature do ffmpeg (kelvin2rgb)."""
    kv = k / 100.0
    if kv <= 66:
        r, g = 1.0, 0.39008157876901960784 * math.log(kv) - 0.63184144378862745098
    else:
        t = max(kv - 60.0, 1e-6)
        r, g = 1.29293618606274509804 * t ** -0.1332047592, 1.12989086089529411765 * t ** -0.0755148492
    b = 1.0 if kv >= 66 else (0.0 if kv <= 19 else 0.54320678911019607843 * math.log(kv - 10) - 1.19625408914)
    return [min(1.0, max(0.0, x)) for x in (r, g, b)]


def ganhos_temperatura(k, pl=0.5):
    """Ganho por canal igual ao colortemperature=temperature=k:pl=pl; a luminosidade preservada (pl) é a de
    um pixel cinza (no colortemperature ela muda pixel a pixel, mas a diferença fica abaixo de 1 nível)."""
    m = kelvin_rgb(k)
    luz = (max(m) + min(m)) / 2
    f = (1 - pl) + pl / luz if luz > 0 else 1.0
    return [x * f for x in m]


def filtro_cor(cor, sobre=False):
    """Cor estilo Lumetri (v7.26), mesma ordem e fórmulas da prévia (editor_modelo.html), com vírgula no fim ou ''.
    1) lutrgb: exposição, tons (pretos/sombras/realces/brancos), desbotado, tonalidade;
    2) eq: contraste, saturação (x vibração), brilho; 3) temperatura; 3b) tom dividido (v7.27); 4) nitidez/desfoque.
    A vinheta do trecho é feita à parte (vinheta()); no clipe por cima vai aproximada aqui (filtro vignette)."""
    if not cor:
        return ""
    f = []
    e, pr, so, re_, br_ = (_c(cor, k) for k in ("exposicao", "pretos", "sombras", "realces", "brancos"))
    d, t = min(1.0, max(0.0, _c(cor, "desbotado"))), _c(cor, "tonalidade")
    if any(abs(x) > 1e-4 for x in (e, pr, so, re_, br_, d, t)):
        x1 = f"clip(val/255*{2 ** (1.5 * e):.6f},0,1)" if abs(e) > 1e-4 else "(val/255)"
        x2 = (f"({x1}+{0.15 * pr:.5f}*pow(1-{x1},4)+{0.14 * 6.75 * so:.5f}*{x1}*pow(1-{x1},2)"
              f"+{0.14 * 6.75 * re_:.5f}*pow({x1},2)*(1-{x1})+{0.15 * br_:.5f}*pow({x1},4))")
        x3 = f"({0.2 * d:.5f}+{x2}*{1 - 0.28 * d:.5f})"
        ch = {"r": 0.05 * t, "g": -0.10 * t, "b": 0.05 * t}
        f.append("lutrgb=" + ":".join(f"{c}='clip(({x3}+{dt:.5f})*255,0,255)'" for c, dt in ch.items()))
    br = _c(cor, "brilho")
    ct = _c(cor, "contraste", 1)
    sa = _c(cor, "saturacao", 1) * (1 + 0.6 * _c(cor, "vibracao"))
    if abs(br) > 1e-3 or abs(ct - 1) > 1e-3 or abs(sa - 1) > 1e-3:
        f.append(f"eq=brightness={br:.3f}:contrast={ct:.3f}:saturation={max(0.0, sa):.3f}")
    te = _c(cor, "temperatura")
    if abs(te) > 1e-3:
        kelvin = 6500 - 3000 * te if te > 0 else 6500 - 9000 * te  # quente = luz mais baixa em K
        # v7.43: o colortemperature do ffmpeg custava ~60 ms por quadro em 1080p (metade do trecho inteiro).
        # Mesmo resultado com um ganho por canal (lutrgb, ~5x mais rápido): PSNR 50 dB contra o original.
        gr, gg, gb = ganhos_temperatura(kelvin)
        f.append(f"lutrgb=r='clip(val*{gr:.6f},0,255)':g='clip(val*{gg:.6f},0,255)':b='clip(val*{gb:.6f},0,255)'")
    td = tom_dividido(cor)  # v7.27: tom dividido (sombras/realces), depois da temperatura
    if td:
        f.append(td[:-1])
    n = _c(cor, "nitidez")
    if n > 1e-3:
        f.append(f"unsharp=5:5:{min(1.5, 1.0 * n):.3f}:5:5:0")
    elif n < -1e-3:
        f.append(f"gblur=sigma={3 * abs(n):.2f}")
    v = min(1.0, max(0.0, _c(cor, "vinheta")))
    if sobre and v > 1e-3:
        f.append(f"vignette=angle={0.25 + 0.75 * v:.3f}")
    return ",".join(f) + "," if f else ""


def vinheta(rin, rout, F, W, H, dur, v):
    """Escurece as bordas: pixel *= 1 - 0.8 v smoothstep(0.4, 1, d), d = distância do centro / meia diagonal.
    A máscara (preta com alfa) é calculada UMA vez (1 quadro + loop) e posta por cima."""
    v = min(1.0, max(0.0, float(v or 0)))
    if v <= 1e-3:
        return [f"[{rin}]null[{rout}]"]
    mid = _id("vi")
    dd = f"(hypot(X-{W / 2:.1f},Y-{H / 2:.1f})/{(W * W + H * H) ** 0.5 / 2:.3f})"
    u = f"clip(({dd}-0.4)/0.6,0,1)"
    a = f"255*{0.8 * v:.4f}*{u}*{u}*(3-2*{u})"
    return [f"color=c=black:s={W}x{H}:r={F}:d={1 / F:.5f},format=rgba,geq=r='0':g='0':b='0':a='{a}',"
            f"format=yuva420p,loop=loop=-1:size=1,trim=duration={dur:.4f},setpts=N/{F}/TB[{mid}]",  # v7.43: converte 1 vez só
            f"[{rin}][{mid}]overlay=eof_action=pass:repeatlast=0,format=yuv420p[{rout}]"]


def granulado(rin, rout, g, W, H, F):
    """Grão de filme: ruído em meia resolução (grão de ~2 px, sobrevive à compressão do YouTube/Instagram),
    só na luz, misturado em modo overlay. g 0-1 (0.3 = leve). Lista vazia se g = 0."""
    g = float(g or 0)
    if g <= 0:
        return []
    gid = _id("gr")
    return [f"color=c=gray:s={max(2, W // 4 * 2)}x{max(2, H // 4 * 2)}:r={F},format=yuv420p,"
            f"noise=c0s=40:c0f=t+u,scale={W}:{H}:flags=bilinear[{gid}]",
            f"[{rin}][{gid}]blend=all_mode=overlay:all_opacity={0.2 + 0.6 * min(g, 1):.3f}:shortest=1,format=yuv420p[{rout}]"]


def escala_mola(entrada, saida, dur, F, dur_entrada=0.2, dur_saida=0.2, t="t"):
    """Expressão (em t local) do tamanho relativo do clipe por cima; durações configuráveis.
    t: nome/expressão do tempo local (v7.38: o perspective usa (in/F))."""
    partes = []
    dur_entrada = min(dur, max(0.05, float(dur_entrada or 0.2)))
    dur_saida = min(dur, max(0.05, float(dur_saida or 0.2)))
    if entrada == "mola":
        F5, F7 = dur_entrada * 5 / 12, max(0.001, dur_entrada * 7 / 12)
        u1 = f"clip({t}/{F5:.4f},0,1)"
        u2 = f"clip(({t}-{F5:.4f})/{F7:.4f},0,1)"
        partes.append(f"if(lt({t},{F5:.4f}),0.5+0.7*(1-pow(1-{u1},2)),1.2-0.2*{u2}*{u2}*(3-2*{u2}))")
    if saida == "mola":
        uo = f"clip(({t}-{max(dur - dur_saida, 0):.4f})/{dur_saida:.4f},0,1)"
        partes.append(f"max(0.02,1-{uo}*{uo})")
    return "*".join(f"({p})" for p in partes) if partes else None


# ================================================================ v7.38: movimento do clipe por cima (`sobre`)
# Pedido do Zaza 08/12/2026 (mascote de canto por cima das cenas): zoom lento ancorado, flutuar/balanço sem zoom de
# margem e troca de expressão com desfoque. Contas iguais às da página (editor_modelo.html, planoSobre/geoSobre).
# Transformação, em px do quadro final (x para a direita, y para baixo):
#   q   = Cv + g * (p - Cv)                      (g: margem só quando o clipe encosta em DUAS bordas opostas)
#   out = P + D(t) + R(th(t)) * s(t) * (q - P)   (s = movimento x mola x desfoque; R gira em volta da âncora P)
#   D(t) = balanço (dx, dy) + empurrão constante (bx, by) que não deixa a borda encostada descolar do quadro.
ANCORAS = {"centro": (0.5, 0.5), "baixo": (0.5, 1.0), "cima": (0.5, 0.0), "esquerda": (0.0, 0.5), "direita": (1.0, 0.5),
           "baixo_esquerda": (0.0, 1.0), "baixo_direita": (1.0, 1.0), "cima_esquerda": (0.0, 0.0), "cima_direita": (1.0, 0.0)}
DESF_SIGMA = 12.0  # px de 1080 no começo da entrada / fim da saída "desfoque"
DESF_ZOOM = 0.06   # o clipe chega 6% maior e sai crescendo 6%
DESF_DUR = 0.25    # padrão de durEntrada/durSaida com desfoque
BAL_A, BAL_ROT = 8.0, 0.4  # balanço 1 = 8 px de 1080 e 0,4 grau (igual ao do trecho)


def _num(v, padrao, lo, hi):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return padrao
    return min(hi, max(lo, v)) if v == v else padrao


def sobre_movimento(o):
    mv = o.get("movimento") or {}
    return mv.get("tipo") if mv.get("tipo") in ("aproximar", "afastar") else None


def sobre_anima(o):
    """True = clipe por cima vai pelo caminho novo (v7.38). Sem nenhum campo novo, sai igual à v7.37."""
    return bool(sobre_movimento(o) or _num(o.get("balanco"), 0, 0, 3) > 0 or o.get("ancora")
                or o.get("entrada") == "desfoque" or o.get("saida") == "desfoque")


def dur_anim(o, campo, dur):
    padrao = DESF_DUR if o.get("entrada" if campo == "durEntrada" else "saida") == "desfoque" else 0.2
    v = o.get(campo)
    v = padrao if v in (None, "", 0) else v
    return min(dur, max(0.05, _num(v, padrao, 0.05, 60)))


def plano_sobre(o, W, H, x0, y0, w, h, kpx, dur):
    """Números fixos do movimento de um clipe por cima no quadro W x H (caixa x0, y0, w, h em px do quadro)."""
    tol = 1.0
    toca = {"b": y0 + h >= H - tol, "t": y0 <= tol, "l": x0 <= tol, "r": x0 + w >= W - tol}
    vx0, vx1, vy0, vy1 = max(x0, 0.0), min(x0 + w, float(W)), max(y0, 0.0), min(y0 + h, float(H))
    if vx1 - vx0 < 1 or vy1 - vy0 < 1:  # fora do quadro: usa a caixa inteira
        vx0, vx1, vy0, vy1 = x0, x0 + w, y0, y0 + h
    a = o.get("ancora") or "auto"
    if isinstance(a, dict):
        ax, ay = _num(a.get("x"), 0.5, 0, 1), _num(a.get("y"), 0.5, 0, 1)
    elif a in ANCORAS:
        ax, ay = ANCORAS[a]
    else:  # auto: encosta no lado que toca a borda do quadro (mascote cortado embaixo = âncora embaixo)
        ax = 0.0 if toca["l"] and not toca["r"] else 1.0 if toca["r"] and not toca["l"] else 0.5
        ay = 0.0 if toca["t"] and not toca["b"] else 1.0 if toca["b"] and not toca["t"] else 0.5
    Px, Py = vx0 + ax * (vx1 - vx0), vy0 + ay * (vy1 - vy0)
    tipo = sobre_movimento(o)
    f = _num((o.get("movimento") or {}).get("forca"), 0.08, 0.0, 0.5) if tipo else 0.0
    b = _num(o.get("balanco"), 0, 0, 3)
    A, rot = BAL_A * b * kpx, BAL_ROT * b
    th = math.radians(rot)
    s_max = (1 + f) * (1.2 if o.get("entrada") == "mola" else 1.0) * (1 + DESF_ZOOM if "desfoque" in (o.get("entrada"), o.get("saida")) else 1.0)
    bx = by = 0.0
    g = 1.0
    if b > 0:
        Lh = max(abs(vx0 - Px), abs(vx1 - Px))  # alcance horizontal da borda de baixo/cima a partir da âncora
        Lv = max(abs(vy0 - Py), abs(vy1 - Py))

        def solta(D, L, amp):  # quanto uma borda encostada pode entrar no quadro (px)
            return amp + s_max * (L * math.sin(th) + abs(D) * (1 - math.cos(th)))
        nb = solta(y0 + h - Py, Lh, 0.8 * A) - (y0 + h - H)  # 0.8 A = soma das senoides do dy
        nt = solta(Py - y0, Lh, 0.8 * A) - (0 - y0)
        nr = solta(x0 + w - Px, Lv, A) - (x0 + w - W)
        nl = solta(Px - x0, Lv, A) - (0 - x0)
        if toca["b"] and toca["t"]:
            g = max(g, 1 + 2 * max(nb, nt, 0) / max(vy1 - vy0, 1))
        elif toca["b"]:
            by = max(0.0, nb)
        elif toca["t"]:
            by = -max(0.0, nt)
        if toca["l"] and toca["r"]:
            g = max(g, 1 + 2 * max(nl, nr, 0) / max(vx1 - vx0, 1))
        elif toca["r"]:
            bx = max(0.0, nr)
        elif toca["l"]:
            bx = -max(0.0, nl)
    Cvx, Cvy = (vx0 + vx1) / 2, (vy0 + vy1) / 2
    # tela de trabalho (em px do quadro): a caixa inteira + o que ela pode crescer/andar, com folga
    st = s_max * g
    cs = []
    for (X, Y) in ((x0, y0), (x0 + w, y0), (x0, y0 + h), (x0 + w, y0 + h)):
        qx, qy = Cvx + g * (X - Cvx), Cvy + g * (Y - Cvy)
        cs.append((Px + s_max * (qx - Px), Py + s_max * (qy - Py)))
    Lmax = max(math.hypot(X - Px, Y - Py) for X, Y in cs)
    E = A + Lmax * math.sin(th) + abs(bx) + abs(by) + 4
    rx0 = math.floor(min([x0] + [c[0] for c in cs]) - E)
    ry0 = math.floor(min([y0] + [c[1] for c in cs]) - E)
    rx1 = math.ceil(max([x0 + w] + [c[0] for c in cs]) + E)
    ry1 = math.ceil(max([y0 + h] + [c[1] for c in cs]) + E)
    # não precisa ir além do quadro + a caixa original (o que sai do quadro não aparece; a caixa tem que caber inteira)
    rx0, ry0 = max(rx0, math.floor(min(x0, 0)) - 4), max(ry0, math.floor(min(y0, 0)) - 4)
    rx1, ry1 = min(rx1, math.ceil(max(x0 + w, W)) + 4), min(ry1, math.ceil(max(y0 + h, H)) + 4)
    # canto da tela em número PAR: o overlay em yuv420 arredonda x, y pra baixo até o par (1 px de diferença
    # mostrava a borda de baixo do PNG); o subpixel fica todo no perspective
    rx0, ry0 = rx0 - rx0 % 2, ry0 - ry0 % 2
    Wc, Hc = (rx1 - rx0 + 1) // 2 * 2, (ry1 - ry0 + 1) // 2 * 2
    return {"P": (Px, Py), "Cv": (Cvx, Cvy), "g": g, "tipo": tipo, "forca": f, "A": A, "rot": rot,
            "bx": bx, "by": by, "tela": (rx0, ry0, Wc, Hc), "toca": toca, "dur": dur, "s_max": s_max}


def expr_sobre(o, pl, F, dur, T):
    """Expressões (em T = tempo local do clipe) de s, th (radianos), dx, dy."""
    partes = []
    if pl["tipo"]:
        S = curva_s(clip01(f"{T}/{max(dur, 1e-3):.4f}"))
        partes.append(f"(1+{pl['forca']:.5f}*{S})" if pl["tipo"] == "aproximar" else f"(1+{pl['forca']:.5f}*(1-{S}))")
    de, ds = dur_anim(o, "durEntrada", dur), dur_anim(o, "durSaida", dur)
    mola = escala_mola(o.get("entrada"), o.get("saida"), dur, F, de, ds, t=T)
    if mola:
        partes.append(f"({mola})")
    if o.get("entrada") == "desfoque":
        partes.append(f"(1+{DESF_ZOOM}*pow(1-{clip01(f'{T}/{de:.4f}')},2))")
    if o.get("saida") == "desfoque":
        partes.append(f"(1+{DESF_ZOOM}*pow({clip01(f'({T}-{max(dur - ds, 0):.4f})/{ds:.4f}')},2))")
    s = "*".join(partes) if partes else "1"
    A, rot = pl["A"], pl["rot"]
    if A > 0:
        dx = (f"({A:.4f}*(0.6*sin(2*PI*0.37*{T})+0.3*sin(2*PI*0.83*{T}+1)+0.1*sin(2*PI*1.3*{T}+2))+{pl['bx']:.4f})")
        dy = (f"({A * 0.8:.4f}*(0.6*sin(2*PI*0.29*{T}+0.5)+0.3*sin(2*PI*0.71*{T}+2)+0.1*sin(2*PI*1.1*{T}))+{pl['by']:.4f})")
        th = f"({rot:.4f}*(0.7*sin(2*PI*0.23*{T}+1.3)+0.3*sin(2*PI*0.61*{T}))*PI/180)"
    else:
        dx, dy, th = f"{pl['bx']:.4f}", f"{pl['by']:.4f}", "0"
    return s, th, dx, dy


def valores_sobre(o, pl, F, dur, T):
    """Os mesmos números de expr_sobre (s, th em radianos, dx, dy) no instante T, calculados em Python."""
    def _if(c, a, b):
        return a if c else b
    amb = {"clip": lambda x, a, b: min(b, max(a, x)), "sin": math.sin, "cos": math.cos, "pow": pow, "_if": _if,
           "lt": lambda a, b: a < b, "max": max, "PI": math.pi}
    return tuple(float(eval(e.replace("if(", "_if("), {"__builtins__": {}}, amb))
                 for e in expr_sobre(o, pl, F, dur, f"({T:.6f})"))


def geo_sobre(rin, rout, F, o, pl, dur, frac=(0.0, 0.0)):
    """perspective (subpixel) na tela de trabalho. frac: quanto o clipe ficou à esquerda/acima do lugar exato
    (foi posto em pixel inteiro na tela); entra no deslocamento."""
    rx0, ry0, Wc, Hc = pl["tela"]
    T = f"((in-1)/{F})"  # no perspective o `in` começa em 1 (frame_count_out + 1)
    s, th, dx, dy = expr_sobre(o, pl, F, dur, T)
    Pox, Poy = pl["P"][0] - rx0, pl["P"][1] - ry0           # âncora onde ela tem que aparecer
    Pix, Piy = Pox - frac[0], Poy - frac[1]                 # âncora no conteúdo da tela (posto em pixel inteiro)
    Cx, Cy = pl["Cv"][0] - rx0 - frac[0], pl["Cv"][1] - ry0 - frac[1]
    g = pl["g"]
    pts = []
    for (u, v) in ((0, 0), (Wc, 0), (0, Hc), (Wc, Hc)):
        ox = f"({u}-{Pox:.4f}-{dx})"
        oy = f"({v}-{Poy:.4f}-{dy})"
        qx = f"({Pix:.4f}+(cos({th})*{ox}+sin({th})*{oy})/({s}))"
        qy = f"({Piy:.4f}+(-sin({th})*{ox}+cos({th})*{oy})/({s}))"
        if abs(g - 1) > 1e-6:
            qx, qy = f"({Cx:.4f}+({qx}-{Cx:.4f})/{g:.6f})", f"({Cy:.4f}+({qy}-{Cy:.4f})/{g:.6f})"
        pts += [qx, qy]
    nomes = ["x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"]
    return [f"[{rin}]perspective=" + ":".join(f"{n}='{e}'" for n, e in zip(nomes, pts)) + f":eval=frame:interpolation=linear[{rout}]"]


def desfoque_sobre(rin, rout, o, F, dur, kpx, alfa):
    """Entrada/saída "desfoque": um filtro por quadro só no quadro dele. alfa=True: multiplica a transparência
    (antes do premultiply); False: gblur (depois do premultiply, na tela de trabalho)."""
    cadeia, atual = [], rin
    n_tot = max(1, int(round(dur * F)))
    de, ds = dur_anim(o, "durEntrada", dur), dur_anim(o, "durSaida", dur)
    for n in range(n_tot):
        T = n / F
        a, sig = 1.0, 0.0
        if o.get("entrada") == "desfoque" and T < de:
            u = T / de
            a *= 1 - (1 - u) ** 2
            sig = max(sig, DESF_SIGMA * kpx * (1 - u) ** 1.5)
        if o.get("saida") == "desfoque" and T > dur - ds:
            u = min(1.0, (T - (dur - ds)) / ds)
            a *= 1 - u * u
            sig = max(sig, DESF_SIGMA * kpx * u ** 1.5)
        en = f"enable='between(t,{T - 0.4 / F:.4f},{T + 0.4 / F:.4f})'"
        prox = _id("ds")
        if alfa and a < 0.999:
            cadeia.append(f"[{atual}]lutyuv=a='val*{a:.4f}':{en}[{prox}]")
        elif not alfa and sig >= 0.3:
            cadeia.append(f"[{atual}]gblur=sigma={sig:.2f}:{en}[{prox}]")
        else:
            continue
        atual = prox
    cadeia.append(f"[{atual}]null[{rout}]")
    return cadeia


DUR_TRANSICAO = {  # (horizontal, vertical)
    "zoom": (0.4, 0.27), "dissolver": (0.47, 0.3), "escurecer": (0.6, 0.4), "chicote": (0.4, 0.3),
    "flash": (0.3, 0.25), "glitch": (0.27, 0.2), "desfoque": (0.5, 0.35),
}
CRUZADAS = {"dissolver", "chicote"}


# ================================================================ v7.27: efeitos por clipe (`fx`), tipo aba Efeitos do CapCut
# Cada efeito é uma cadeia que entra num rótulo e sai em outro, no tamanho do que recebe (w x h: a cena do
# clipe ou a tela inteira). Nada de entrada extra de arquivo (cada uma custa ~25 MB): fontes de cor/ruído e
# máscaras de 1 quadro são geradas dentro do grafo. Tempo do efeito T = tempo do clipe (t0 = tempo do 1º
# quadro que entra; na sobra de uma transição cruzada ele é negativo ou passa do fim).
# Números de cada fórmula no ESPEC-EFEITOS.md (seção v7.27, "Render: números").

TIPOS_FX = ("granulado", "tv_antiga", "vhs", "vigilancia", "rgb", "olho_peixe", "filme_antigo", "brilho_suave",
            "vazamento_luz", "cor_isolada", "pixelizar", "barras_cinema", "rastro", "onda", "negativo", "contorno")
RUIDO_FX = {"granulado", "tv_antiga", "vhs", "vigilancia", "filme_antigo"}  # encode final veryfast (ver render.encode_final)
FORCA_FX = {"granulado": 0.3, "tv_antiga": 0.7, "vhs": 0.7, "vigilancia": 1.0, "rgb": 0.5, "olho_peixe": 0.6,
            "filme_antigo": 0.7, "brilho_suave": 0.5, "vazamento_luz": 0.6, "cor_isolada": 1.0, "rastro": 0.5,
            "onda": 0.5, "negativo": 1.0, "contorno": 1.0}
FONTE_MONO = "DejaVuSansMono-Bold.ttf"  # tem ▶ e ● (VHS, vigilância); fica em fontes/
MESES = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]


def fx_ativos(lista):
    """Itens de `fx` que valem (tipo conhecido, não desativado)."""
    return [e for e in (lista or []) if isinstance(e, dict) and e.get("tipo") in TIPOS_FX and not e.get("desativado")]


def forca(e):
    v = e.get("forca")
    return max(0.0, min(1.0, float(FORCA_FX.get(e.get("tipo"), 1.0) if v is None else v)))


def _hash(n, s):
    """Pseudoaleatório 0..1 a partir do número do quadro (expressão do ffmpeg), igual em toda rodada."""
    return f"mod(abs(sin(({n})*12.9898+{s * 78.233:.3f}))*43758.5453,1)"


def _mistura(rin, rout, f, cadeia):
    """cadeia(r1, r2) aplicada e misturada com o original na proporção f (1 = só o efeito)."""
    if f >= 0.999:
        return cadeia(rin, rout)
    i = _id("mx")
    out = [f"[{rin}]split[{i}a][{i}b]"]
    out += cadeia(f"{i}a", f"{i}c")
    out.append(f"[{i}c][{i}b]blend=all_mode=normal:all_opacity={f:.3f}:shortest=1,format=yuv420p[{rout}]")
    return out


def _mascara(w, h, F, r, a):
    """Fonte de 1 quadro RGBA calculada uma vez (geq); o overlay repete o último quadro até o fim."""
    return f"color=c=black:s={w}x{h}:r={F}:d={1 / F:.5f},format=rgba,geq=r='{r}':g='{r}':b='{r}':a='{a}',format=yuva420p"


def _vinheta_alfa(w, h, v):
    """Alfa (0-255) da vinheta de v7.26: 0.8 v smoothstep(0.4, 1, d), d = distância do centro / meia diagonal."""
    dd = f"(hypot(X-{w / 2:.1f},Y-{h / 2:.1f})/{(w * w + h * h) ** 0.5 / 2:.3f})"
    u = f"clip(({dd}-0.4)/0.6,0,1)"
    return f"255*{0.8 * v:.4f}*{u}*{u}*(3-2*{u})"


def _barril(rin, rout, w, h, K):
    """Barril (estufa o centro) sem borda preta: lenscorrection k1=K (r normalizado: 1 = canto) e zoom s,
    a raiz de s^3 - s - K = 0, que leva o canto do quadro de volta ao canto (nada amostrado fora)."""
    if K <= 1e-4:
        return [f"[{rin}]null[{rout}]"]
    s = 1.0
    for _ in range(40):
        s -= (s ** 3 - s * s - K) / (3 * s * s - 2 * s)
    s *= 1.002  # meio pixel de folga
    zw, zh = par_(w * s), par_(h * s)
    return [f"[{rin}]lenscorrection=cx=0.5:cy=0.5:k1={K:.4f}:k2=0:i=bilinear,"
            f"scale={zw}:{zh}:flags=bicubic,crop={w}:{h}:{(zw - w) // 2}:{(zh - h) // 2}[{rout}]"]


def par_(n):
    n = int(math.ceil(n))
    return n + (n % 2)


def _texto(c, txt, x, y, tam, cor, extra="", sombra=True):
    """drawtext com a fonte mono de fontes/ (texto num arquivo: sem dor de cabeça com escape)."""
    if not c.get("fonte") or not os.path.exists(c["fonte"]):
        return ""
    arq = os.path.join(c["tmp"], f"fxtxt_{_id('t')}.txt")
    with open(arq, "w", encoding="utf-8") as f:
        f.write(txt)
    esc = lambda p: p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    sb = f":shadowcolor=black@0.6:shadowx={max(1, round(2 * c['k']))}:shadowy={max(1, round(2 * c['k']))}" if sombra else ""
    return (f",drawtext=fontfile='{esc(c['fonte'])}':textfile='{esc(arq)}':fontsize={max(8, round(tam))}:"
            f"fontcolor={cor}:x={x}:y={y}{sb}{extra}")


# ---- um por tipo: fn(rin, rout, e, c) com c = {w, h, F, k, t0, dur, tmp, fonte}

def fx_granulado(rin, rout, e, c):
    out = granulado(rin, rout, forca(e), c["w"], c["h"], c["F"])
    return out or [f"[{rin}]null[{rout}]"]


def fx_negativo(rin, rout, e, c):
    f = forca(e)
    ex = f"clip(val+{f:.3f}*(255-2*val),0,255)"
    return [f"[{rin}]lutyuv=y='{ex}':u='{ex}':v='{ex}'[{rout}]"]


def fx_rgb(rin, rout, e, c):
    d = 10 * forca(e) * c["k"]
    if not e.get("pulsar"):
        di = max(1, round(d))
        return [f"[{rin}]rgbashift=rh={-di}:bh={di}:edge=smear[{rout}]"]
    # pulsar: d * |sin(2π·2·T)|, em 6 degraus (um rgbashift ligado por degrau)
    out, atual = [], rin
    T = f"(t+{c['t0']:.4f})"
    for j in range(1, 7):
        di = max(1, round(d * j / 6))
        prox = _id("rg")
        out.append(f"[{atual}]rgbashift=rh={-di}:bh={di}:edge=smear:enable='eq(round(abs(sin(2*PI*2*{T}))*6),{j})'[{prox}]")
        atual = prox
    out.append(f"[{atual}]null[{rout}]")
    return out


def fx_olho_peixe(rin, rout, e, c):
    return _barril(rin, rout, c["w"], c["h"], 0.8 * forca(e))


def fx_onda(rin, rout, e, c):
    """x de origem = x + A sin(2π (y/λ - T)): A = 12f px, λ = 25% da altura, 1 ciclo/s. displace com mapa em
    yuv444p (o deslocamento vale igual nos 3 planos) e borda espelhada (sem preto)."""
    w, h, F = c["w"], c["h"], c["F"]
    A = max(1, round(12 * forca(e) * c["k"]))
    lam = max(4, round(0.25 * h))
    i = _id("on")
    ex = f"128+{A}*sin(2*PI*Y/{lam})"
    return [f"color=c=black:s=2x{h + lam}:r={F}:d={1 / F:.5f},format=yuv444p,geq=lum='{ex}':cb='{ex}':cr='{ex}',"
            f"loop=loop=-1:size=1,setpts=N/{F}/TB,crop=2:{h}:0:'{lam}-mod((n/{F}+{c['t0']:.4f})*{lam},{lam})',"
            f"scale={w}:{h}:flags=neighbor[{i}x]",
            f"color=c=black:s={w}x{h}:r={F}:d={1 / F:.5f},format=yuv444p,geq=lum=128:cb=128:cr=128,"
            f"loop=loop=-1:size=1,setpts=N/{F}/TB[{i}y]",
            f"[{rin}]format=yuv444p[{i}i]",
            f"[{i}i][{i}x][{i}y]displace=edge=mirror,format=yuv420p[{rout}]"]


def fx_pixelizar(rin, rout, e, c):
    w, h = c["w"], c["h"]
    b = max(2, round(float(e.get("bloco", 0.04) or 0.04) * min(w, h)))
    r = e.get("ret")
    if not r:
        return [f"[{rin}]pixelize=w={b}:h={b}[{rout}]"]
    x0 = max(0, min(w - 2, round(float(r.get("x", 0)) * w)))
    y0 = max(0, min(h - 2, round(float(r.get("y", 0)) * h)))
    rw = max(2, min(w - x0, round(float(r.get("w", 0.3)) * w)))
    rh = max(2, min(h - y0, round(float(r.get("h", 0.3)) * h)))
    i = _id("px")
    return [f"[{rin}]split[{i}a][{i}b]", f"[{i}b]crop={rw}:{rh}:{x0}:{y0},pixelize=w={b}:h={b}[{i}c]",
            f"[{i}a][{i}c]overlay={x0}:{y0}[{rout}]"]


def fx_barras_cinema(rin, rout, e, c):
    w, h, F = c["w"], c["h"], c["F"]
    prop = max(0.2, float(e.get("proporcao", 2.39) or 2.39))
    hb = int(round((h - w / prop) / 4)) * 2  # par: o overlay em yuv420 arredonda y pra par
    if hb < 2:
        return [f"[{rin}]null[{rout}]"]
    T = f"(n/{F}+{c['t0']:.4f})"
    dur = max(c["dur"], 1 / F)
    u = f"(clip({T}/0.3,0,1)*clip(({dur:.4f}-{T})/0.3,0,1))"
    U = curva_s(u)
    i = _id("bc")
    return [f"color=c=black:s={w}x{hb}:r={F}[{i}t]", f"color=c=black:s={w}x{hb + 2}:r={F}[{i}u]",  # a de baixo sobra 2 px pra fora
            f"[{rin}][{i}t]overlay=x=0:y='-{hb}+{hb}*{U}':eval=frame:shortest=1[{i}m]",
            f"[{i}m][{i}u]overlay=x=0:y='{h}-{hb}*{U}':eval=frame:shortest=1[{rout}]"]


def fx_rastro(rin, rout, e, c):
    """Eco: média dos últimos 8 quadros com peso d^idade, d = 0,6 + 0,3 f (o tmix normaliza pela soma)."""
    d = 0.6 + 0.3 * forca(e)
    n = 8
    pesos = " ".join(f"{d ** (n - 1 - j):.4f}" for j in range(n))  # do mais velho pro atual
    return [f"[{rin}]tmix=frames={n}:weights='{pesos}'[{rout}]"]


def fx_cor_isolada(rin, rout, e, c):
    cor = str(e.get("cor") or "#d02020").strip().lstrip("#")
    if len(cor) == 3:
        cor = "".join(ch * 2 for ch in cor)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", cor):
        cor = "d02020"
    tol = max(0.01, min(1.0, float(e.get("tolerancia", 0.25) or 0.25)))
    return _mistura(rin, rout, forca(e), lambda a, b: [
        f"[{a}]format=rgb24,colorhold=color=0x{cor}:similarity={tol:.3f}:blend={min(0.2, tol / 2):.3f},format=yuv420p[{b}]"])


def fx_contorno(rin, rout, e, c):
    return _mistura(rin, rout, forca(e), lambda a, b: [
        f"[{a}]edgedetect=low=0.06:high=0.2:mode=wires,format=yuv420p[{b}]"])


def fx_brilho_suave(rin, rout, e, c):
    """Partes claras irradiam: (canal - 60%) x 2,5, desfoque sigma 20 px (feito em meia resolução, sigma 10),
    misturado em screen com opacidade 0,6 f (em RGB planar)."""
    w, h = c["w"], c["h"]
    f = forca(e)
    i = _id("bs")
    return [f"[{rin}]split[{i}a][{i}b]",
            f"[{i}b]scale={par_(w / 2)}:{par_(h / 2)},format=rgb24,lutrgb=r='clip((val-153)*2.5,0,255)':"
            f"g='clip((val-153)*2.5,0,255)':b='clip((val-153)*2.5,0,255)',gblur=sigma={max(1.0, 10 * c['k']):.2f},"
            f"scale={w}:{h},format=gbrp[{i}g]",
            f"[{i}a]format=gbrp[{i}o]",
            f"[{i}o][{i}g]blend=all_mode=screen:all_opacity={0.6 * f:.3f}:shortest=1,format=yuv420p[{rout}]"]


def fx_vazamento_luz(rin, rout, e, c):
    """Mancha radial laranja/vermelha (diâmetro 1,3 x altura, centro a 40% da altura) atravessando da esquerda
    pra direita a cada 4 s, em screen com opacidade 0,7 f."""
    w, h, F = c["w"], c["h"], c["F"]
    f = forca(e)
    D = par_(1.3 * h)
    q = max(8, D // 4)
    i = _id("vl")
    a = f"pow(clip(1-hypot(X-{q / 2:.1f},Y-{q / 2:.1f})/{q / 2:.1f},0,1),1.6)"
    T = f"(n/{F}+{c['t0']:.4f})"
    return [f"color=c=black:s={q}x{q}:r={F}:d={1 / F:.5f},format=gbrp,"
            f"geq=r='255*{a}':g='150*pow({a},1.5)':b='45*pow({a},2.5)',scale={D}:{D}:flags=bicubic,"
            f"loop=loop=-1:size=1,setpts=N/{F}/TB[{i}m]",
            f"color=c=black:s={w}x{h}:r={F},format=gbrp[{i}p]",
            f"[{i}p][{i}m]overlay=x='-{D}+({w}+{D})*mod({T},4)/4':y='{0.4 * h - D / 2:.1f}':eval=frame:format=gbrp:shortest=1[{i}l]",
            f"[{rin}]format=gbrp[{i}o]",
            f"[{i}o][{i}l]blend=all_mode=screen:all_opacity={0.7 * f:.3f}:shortest=1,format=yuv420p[{rout}]"]


def _riscos_poeira(rin, rout, c, n0):
    """Filme antigo: 1 a 3 riscos verticais finos (posição muda a cada 0,5 s com tremidinha; o 2º aparece em
    50% dos quadros, o 3º em 25%) e 6 grãos de poeira (cada um em 50% dos quadros, lugar novo a cada quadro)."""
    w, h, F, k = c["w"], c["h"], c["F"], c["k"]
    out, atual = [], rin
    N = f"(n+{n0})"
    sw = max(2, round(2 * k))
    for j, (prob, cor) in enumerate([(1.0, "0xe8e8e8@0.55"), (0.5, "0x101010@0.45"), (0.25, "0xe0e0e0@0.5")]):
        i = _id("rs")
        bloco = f"floor({N}/{max(1, round(F / 2))})"
        x = f"{w}*(0.08+0.84*{_hash(bloco, 11 + j)})+{3 * k:.2f}*sin({N}*1.7+{j})"
        y = "0" if prob >= 1 else f"if(lt({_hash(N, 31 + j)},{prob}),0,{h + 4})"
        out.append(f"color=c={cor}:s={sw}x{h}:r={F},format=yuva420p[{i}]")
        out.append(f"[{atual}][{i}]overlay=x='{x}':y='{y}':eval=frame:shortest=1[{i}o]")
        atual = f"{i}o"
    ds = max(2, round(5 * k))
    for j in range(6):
        i = _id("po")
        x = f"{w}*{_hash(N, 50 + j)}"
        y = f"if(lt({_hash(N, 70 + j)},0.5),{h}*{_hash(N, 90 + j)},{h + 10})"
        out.append(f"color=c=black:s={ds}x{ds}:r={F},format=rgba,geq=r='20':g='18':b='15':"
                   f"a='200*clip(1-hypot(X-{ds / 2 - 0.5:.1f},Y-{ds / 2 - 0.5:.1f})/{ds / 2:.1f},0,1)',format=yuva420p[{i}]")
        out.append(f"[{atual}][{i}]overlay=x='{x}':y='{y}':eval=frame:shortest=1[{i}o]")
        atual = f"{i}o"
    out.append(f"[{atual}]null[{rout}]")
    return out


def fx_filme_antigo(rin, rout, e, c):
    f = forca(e)
    F = c["F"]
    S = [[0.393, 0.769, 0.189], [0.349, 0.686, 0.168], [0.272, 0.534, 0.131]]
    m = [[f * S[r][q] + (1 - f) * (1 if r == q else 0) for q in range(3)] for r in range(3)]
    mix = ":".join(f"{a}{b}={m[r][q]:.4f}" for r, a in enumerate("rgb") for q, b in enumerate("rgb"))
    T = f"(n/{F}+{c['t0']:.4f})"
    br = f"{0.05 * f:.4f}*(0.6*sin(2*PI*5.3*{T})+0.4*sin(2*PI*11.7*{T}+1.3))"
    i = _id("fa")
    out = [f"[{rin}]colorchannelmixer={mix},eq=brightness='{br}':eval=frame,format=yuv420p[{i}a]"]
    out += _riscos_poeira(f"{i}a", f"{i}b", c, round(c["t0"] * F))
    out += granulado(f"{i}b", rout, 0.25, c["w"], c["h"], F)
    return out


def fx_tv_antiga(rin, rout, e, c):
    """Barril 0,15 f, R/B 3f px, brilho ±3%f piscando, ruído leve (granulado 0,1), linhas (1 escura a cada
    3 px, opacidade 0,35 f) e vinheta 0,5 f numa máscara só."""
    w, h, F, k = c["w"], c["h"], c["F"], c["k"]
    f = forca(e)
    i = _id("tv")
    out = _barril(rin, f"{i}a", w, h, 0.15 * f)
    d = max(1, round(3 * f * k))
    T = f"(n/{F}+{c['t0']:.4f})"
    br = f"{0.03 * f:.4f}*(0.5*sin(2*PI*9.1*{T})+0.5*sin(2*PI*23.3*{T}+0.7))"
    out.append(f"[{i}a]rgbashift=rh={-d}:bh={d}:edge=smear,eq=brightness='{br}':eval=frame,format=yuv420p[{i}b]")
    out += granulado(f"{i}b", f"{i}c", 0.1, w, h, F)
    per = max(2, round(3 * k))
    sl = f"if(eq(mod(Y,{per}),{per - 1}),{0.35 * f:.4f},0)"
    vg = f"({_vinheta_alfa(w, h, 0.5 * f)})/255"
    out.append(_mascara(w, h, F, "0", f"255*(1-(1-{sl})*(1-{vg}))") + f"[{i}m]")
    out.append(f"[{i}c][{i}m]overlay=0:0,format=yuv420p[{rout}]")
    return out


def fx_vhs(rin, rout, e, c):
    """Cor vazando 6f px (planos de cor deslocados), saturação 0,85, 2 faixas de 4% da altura deslocadas 12f px
    descendo (7% e 11% da altura por segundo), ruído (granulado 0,2), texto e data em mono branco."""
    w, h, F, k = c["w"], c["h"], c["F"], c["k"]
    f = forca(e)
    i = _id("vh")
    d = max(1, round(6 * f * k))
    out = [f"[{rin}]chromashift=cbh={d}:crh={d}:edge=smear,eq=saturation=0.85,format=yuv420p[{i}a]"]
    hb = max(2, round(0.04 * h))
    dx = max(1, round(12 * f * k))
    atual = f"{i}a"
    for j, (vel, ini) in enumerate([(0.07, 0.15), (0.11, 0.62)]):
        y = f"mod(({ini}+{vel}*(t+{c['t0']:.4f}))*{h},{h - hb})"
        out += [f"[{atual}]split[{i}s{j}][{i}c{j}]",
                f"[{i}c{j}]crop={w}:{hb}:0:'{y}'[{i}f{j}]",
                f"[{i}s{j}][{i}f{j}]overlay=x={dx}:y='{y}':eval=frame[{i}o{j}]"]
        atual = f"{i}o{j}"
    out += granulado(atual, f"{i}g", 0.2, w, h, F)
    txt = e.get("texto")
    txt = "PLAY ▶" if txt is None else str(txt)
    tam = 46 * k
    m = round(56 * k)
    dt = ""
    if txt:
        dt += _texto(c, txt, m, m, tam, "white", ":expansion=none")
    if e.get("data"):
        import datetime
        hoje = datetime.date.today()
        dt += _texto(c, f"{MESES[hoje.month - 1]} {hoje.day:02d} {hoje.year}", m, f"h-th-{m}", tam, "white", ":expansion=none")
    out.append(f"[{i}g]null{dt}[{rout}]")
    return out


def fx_vigilancia(rin, rout, e, c):
    """P&B (noturna: verde) misturado f com o original, contraste 1,2, granulado 0,35, vinheta 0,4 + 4 cantos
    de mira brancos (máscara de 1 quadro), "● REC" vermelho piscando 1 Hz, relógio correndo desde `hora`."""
    w, h, F, k = c["w"], c["h"], c["F"], c["k"]
    f = forca(e)
    L = [0.299, 0.587, 0.114]
    alvo = [[x * g for x in L] for g in ((0.25, 1.0, 0.3) if e.get("modo") == "noturna" else (1, 1, 1))]
    m3 = [[f * alvo[r][q] + (1 - f) * (1 if r == q else 0) for q in range(3)] for r in range(3)]
    mix = ":".join(f"{a}{b}={m3[r][q]:.4f}" for r, a in enumerate("rgb") for q, b in enumerate("rgb"))
    i = _id("vg")
    out = [f"[{rin}]colorchannelmixer={mix},eq=contrast=1.2,format=yuv420p[{i}a]"]
    out += granulado(f"{i}a", f"{i}b", 0.35, w, h, F)
    mg = round(0.05 * min(w, h))
    ln = round(0.09 * min(w, h))
    th = max(2, round(4 * k))
    cx = (f"((lt(X,{mg + ln})*gte(X,{mg}))+(gt(X,{w - mg - ln})*lte(X,{w - mg})))")
    cy = (f"((lt(Y,{mg + ln})*gte(Y,{mg}))+(gt(Y,{h - mg - ln})*lte(Y,{h - mg})))")
    bx = f"((gte(X,{mg})*lt(X,{mg + th}))+(gt(X,{w - mg - th})*lte(X,{w - mg})))"
    by = f"((gte(Y,{mg})*lt(Y,{mg + th}))+(gt(Y,{h - mg - th})*lte(Y,{h - mg})))"
    canto = f"gt({cx}*{cy}*({bx}+{by}),0)"
    out.append(_mascara(w, h, F, f"255*{canto}", f"if({canto},235,{_vinheta_alfa(w, h, 0.4)})") + f"[{i}m]")
    hora = str(e.get("hora") or "02:14:07")
    try:
        hh, mm, ss = (int(x) for x in (hora.split(":") + ["0", "0"])[:3])
    except ValueError:
        hh, mm, ss = 2, 14, 7
    base = hh * 3600 + mm * 60 + ss + c["t0"]
    tam = 44 * k
    xm, ym = mg + round(28 * k), mg + round(26 * k)
    T = f"(t+{c['t0']:.4f})"
    dt = _texto(c, "● REC", xm, ym, tam, "0xff2a2a", f":expansion=none:enable='lt(mod({T},1),0.5)'")
    dt += _texto(c, "%{pts:gmtime:" + f"{base:.3f}" + ":%H\\:%M\\:%S}", f"w-tw-{xm}", ym, tam, "white")
    out.append(f"[{i}b][{i}m]overlay=0:0,format=yuv420p{dt}[{rout}]")
    return out


FUNCOES_FX = {
    "granulado": fx_granulado, "tv_antiga": fx_tv_antiga, "vhs": fx_vhs, "vigilancia": fx_vigilancia, "rgb": fx_rgb,
    "olho_peixe": fx_olho_peixe, "filme_antigo": fx_filme_antigo, "brilho_suave": fx_brilho_suave,
    "vazamento_luz": fx_vazamento_luz, "cor_isolada": fx_cor_isolada, "pixelizar": fx_pixelizar,
    "barras_cinema": fx_barras_cinema, "rastro": fx_rastro, "onda": fx_onda, "negativo": fx_negativo,
    "contorno": fx_contorno,
}


def cadeia_fx(rin, rout, lista, w, h, F, k, t0=0.0, dur=1.0, tmp=None, fonte=None):
    """Aplica a lista `fx` (na ordem) num fluxo w x h. t0 = tempo do clipe no 1º quadro; dur = duração do clipe
    (barras de cinema saem nos últimos 0,3 s)."""
    itens = fx_ativos(lista)
    if not itens:
        return [f"[{rin}]null[{rout}]"]
    c = {"w": int(w), "h": int(h), "F": F, "k": k, "t0": float(t0), "dur": float(dur), "tmp": tmp or tempfile.gettempdir(),
         "fonte": fonte}
    out, atual = [], rin
    for e in itens:
        prox = _id("fxo")
        out += FUNCOES_FX[e["tipo"]](atual, prox, e, c)
        atual = prox
    out.append(f"[{atual}]format=yuv420p[{rout}]")
    return out


def tom_dividido(cor):
    """colorbalance do tom dividido (v7.27): sombras e realces = 0,3 forca (c - média(c)), c = RGB do matiz
    (saturação e valor 1). Com vírgula no fim, ou ''."""
    partes = []
    for campo, pre in (("tom_sombras", "s"), ("tom_realces", "h")):
        tm = cor.get(campo) or {}
        fo = max(0.0, min(1.0, float(tm.get("forca", 0) or 0)))
        if fo <= 1e-3:
            continue
        hh = (float(tm.get("matiz", 0) or 0) % 360) / 60
        x = 1 - abs(hh % 2 - 1)
        rgb = [(1, x, 0), (x, 1, 0), (0, 1, x), (0, x, 1), (x, 0, 1), (1, 0, x)][int(hh) % 6]
        med = sum(rgb) / 3
        partes += [f"r{pre}={0.3 * fo * (rgb[0] - med):.4f}", f"g{pre}={0.3 * fo * (rgb[1] - med):.4f}",
                   f"b{pre}={0.3 * fo * (rgb[2] - med):.4f}"]
    return ("colorbalance=" + ":".join(partes) + ",") if partes else ""
