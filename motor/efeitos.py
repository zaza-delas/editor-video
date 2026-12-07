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
import random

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
        S, DX, DY, R = (str(e).replace("T", T) for e in (s, dx, dy, rot))
        R = f"(({R})*PI/180)"
        pts = []
        for (u, v) in [("0", "0"), ("W", "0"), ("0", "H"), ("W", "H")]:
            ux = f"(({u})-{px}*W)/({S})"
            vy = f"(({v})-{py}*H)/({S})"
            pts += [f"{px}*W+cos({R})*{ux}-sin({R})*{vy}+({DX})",
                    f"{py}*H+sin({R})*{ux}+cos({R})*{vy}+({DY})"]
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

def movimento(rin, rout, F, a, b, de=1.0, ate=1.08, px=0.5, py=0.5, fim=None):
    """Zoom lento de `de` até `ate` entre a e `fim` (padrão b), curva S (aproximar se ate > de,
    afastar se menor); de `fim` até b segura o zoom onde parou (congelado do trecho)."""
    fim = b if fim is None else fim
    u = clip01(f"(T-{a})/{max(fim - a, 1e-3)}")
    return geo(rin, rout, F, a, b, s=f"({de}+({ate - de})*{curva_s(u)})", px=px, py=py)


def balanco(rin, rout, F, a, b, forca=1.0, k=1.0):
    """Câmera na mão: soma de senoides lentas. forca 1 = 8 px de 1080 e 0,4 graus."""
    A, rot = 8 * forca * k, 0.4 * forca
    dx = f"{A}*(0.6*sin(2*PI*0.37*T)+0.3*sin(2*PI*0.83*T+1)+0.1*sin(2*PI*1.3*T+2))"
    dy = f"{A * 0.8}*(0.6*sin(2*PI*0.29*T+0.5)+0.3*sin(2*PI*0.71*T+2)+0.1*sin(2*PI*1.1*T))"
    r = f"{rot}*(0.7*sin(2*PI*0.23*T+1.3)+0.3*sin(2*PI*0.61*T))"
    return geo(rin, rout, F, a, b, s=_n(margem(A, rot, k)), dx=dx, dy=dy, rot=r)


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


def filtro_cor(cor, sobre=False):
    """Cor estilo Lumetri (v7.26), mesma ordem e fórmulas da prévia (editor_modelo.html), com vírgula no fim ou ''.
    1) lutrgb: exposição, tons (pretos/sombras/realces/brancos), desbotado, tonalidade;
    2) eq: contraste, saturação (x vibração), brilho; 3) temperatura; 4) nitidez/desfoque.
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
        f.append(f"colortemperature=temperature={kelvin:.0f}:pl=0.5")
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
            f"loop=loop=-1:size=1,trim=duration={dur:.4f},setpts=N/{F}/TB,format=yuva420p[{mid}]",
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


def escala_mola(entrada, saida, dur, F):
    """Expressão (em t local) do tamanho relativo do clipe por cima, ou None."""
    partes = []
    if entrada == "mola":
        F5, F7 = 5 / F, 7 / F
        u1 = f"clip(t/{F5},0,1)"
        u2 = f"clip((t-{F5})/{F7},0,1)"
        partes.append(f"if(lt(t,{F5}),0.5+0.7*(1-pow(1-{u1},2)),1.2-0.2*{u2}*{u2}*(3-2*{u2}))")
    if saida == "mola":
        uo = f"clip((t-{max(dur - 0.2, 0):.4f})/0.2,0,1)"
        partes.append(f"max(0.02,1-{uo}*{uo})")
    return "*".join(f"({p})" for p in partes) if partes else None


DUR_TRANSICAO = {  # (horizontal, vertical)
    "zoom": (0.4, 0.27), "dissolver": (0.47, 0.3), "escurecer": (0.6, 0.4), "chicote": (0.4, 0.3),
    "flash": (0.3, 0.25), "glitch": (0.27, 0.2), "desfoque": (0.5, 0.35),
}
CRUZADAS = {"dissolver", "chicote"}
