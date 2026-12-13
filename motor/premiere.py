"""v7.22 (03/12/2026): exporta o projeto.json como XML pro Premiere (formato Final Cut 7, o que o Premiere importa).

  python3 motor/premiere.py pasta/projeto.json            # cria pasta/<nome>_premiere/ (+ .zip quando os caminhos são relativos)
  python3 motor/render.py   pasta/projeto.json --xml      # mesma coisa, pelo render (sem renderizar)
  python3 motor/fazer.py    pasta/roteiro.json --final    # o final já sai com o XML junto

O que sai em <nome>_premiere/:
  <nome>.xml        Arquivo > Importar no Premiere: abre a sequência montada
  <nome>.srt        as legendas (EN e PT) pra quem quiser legenda nativa do Premiere
  textos/*.png      uma imagem transparente por legenda e pelo balão (mesmo visual do render)
  midia/            os arquivos usados (só no modo relativo; no modo absoluto o XML aponta pro original)

Trilhas:
  V1, V2...   os trechos. Bruto do OmeTV (empilhar) = uma trilha por câmera, cada uma com Crop + posição;
              "borrado" = fundo borrado na V1 e o clipe inteiro na V2
  depois      clipes por cima (sobre), uma trilha por pista
  depois      textos (legendas e balão), em cima de tudo
  última      o vídeo do render (<nome>.mp4), DESLIGADO, pra comparar (só se já existir)
  A1, A2...   faixas de áudio dos trechos (faixa do arquivo = trilha), som dos clipes por cima, efeitos, música

O que NÃO vai pro XML (faz no Premiere se quiser): ducking, volume final em -14 LUFS, reduzir ruído, realçar voz,
fundo do borrado um pouco mais escuro. Fica escrito no marcador do começo da sequência.
"""
import argparse
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.parse
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import render as R  # noqa: E402

log = R.log


# ------------------------------------------------------------------ utilidades

def _ascii(t):
    return unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode()


def nome_limpo(t, padrao="arquivo"):
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", _ascii(t)).strip("._")
    return base or padrao


def dims(cam):
    """(largura, altura) do vídeo/imagem, já girado se o arquivo tem rotação."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:stream_side_data=rotation:stream_tags=rotate", "-of", "json", cam],
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    import json
    try:
        s = json.loads(out)["streams"][0]
    except Exception:
        return None
    w, h = int(s.get("width") or 0), int(s.get("height") or 0)
    rot = s.get("tags", {}).get("rotate")
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = sd["rotation"]
    if rot is not None and abs(int(float(rot))) % 180 == 90:
        w, h = h, w
    return (w, h) if w and h else None


def url_absoluta(caminho):
    p = str(Path(caminho).resolve()).replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", p):
        return "file://localhost/" + urllib.parse.quote(p, safe="/:")
    return "file://localhost" + urllib.parse.quote(p, safe="/")


def ganho_xml(v):
    return max(0.00003, min(31.6228, float(v)))


# ------------------------------------------------------------------ XML

class Seq:
    def __init__(self, fps, W, H, relativo, pasta_saida):
        self.tb = int(round(fps))
        self.ntsc = abs(fps - self.tb) > 0.01
        self.W, self.H = W, H
        self.relativo = relativo
        self.saida = pasta_saida
        self.arquivos = {}   # caminho original -> id
        self.copias = {}     # caminho original -> caminho relativo dentro da saída
        self.n = 0

    def rate(self):
        return f"<rate><timebase>{self.tb}</timebase><ntsc>{'TRUE' if self.ntsc else 'FALSE'}</ntsc></rate>"

    def caminho_xml(self, cam, sub="midia"):
        """Caminho que vai no <pathurl>. Relativo: liga/copia o arquivo pra dentro da pasta de saída."""
        if not self.relativo:
            return url_absoluta(cam)
        if cam not in self.copias:
            if os.path.abspath(cam).startswith(os.path.abspath(self.saida) + os.sep):
                rel = os.path.relpath(cam, self.saida).replace("\\", "/")
            else:
                nome = nome_limpo(os.path.basename(cam))
                usados = set(self.copias.values())
                b, e = os.path.splitext(nome)
                k = 1
                while f"{sub}/{nome}" in usados:
                    k += 1
                    nome = f"{b}_{k}{e}"
                rel = f"{sub}/{nome}"
                dest = os.path.join(self.saida, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.exists(dest):
                    os.remove(dest)
                real = os.path.realpath(cam)   # midia/ às vezes é atalho (symlink): liga no arquivo de verdade
                try:
                    os.link(real, dest)
                except OSError:
                    shutil.copy2(real, dest)
            self.copias[cam] = rel
        return urllib.parse.quote(self.copias[cam], safe="/")

    def arquivo(self, cam, dur_f, tam=None, audios=0, video=True):
        if cam in self.arquivos:
            return f'<file id="{self.arquivos[cam]}"/>'
        fid = f"arq-{len(self.arquivos) + 1}"
        self.arquivos[cam] = fid
        mid = ""
        if video:
            fw, fh = tam or (self.W, self.H)
            mid += (f"<video><samplecharacteristics>{self.rate()}<width>{fw}</width><height>{fh}</height>"
                    "<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio><fielddominance>none</fielddominance>"
                    "</samplecharacteristics></video>")
        for _ in range(audios):
            mid += ("<audio><samplecharacteristics><depth>16</depth><samplerate>48000</samplerate></samplecharacteristics>"
                    "<channelcount>2</channelcount></audio>")
        return (f'<file id="{fid}"><name>{escape(os.path.basename(cam))}</name><pathurl>{escape(self.caminho_xml(cam))}</pathurl>'
                f"{self.rate()}<duration>{dur_f}</duration><media>{mid}</media></file>")

    def clip(self, nome, cam, ini, fim, entrada, dur_arq, tam=None, audios=0, video=True, faixa_audio=None,
             filtros="", ligado=True, imagem=False):
        """faixa_audio=None: clipe de vídeo; número (0, 1...) = clipe de áudio daquela faixa do arquivo."""
        self.n += 1
        trilha = ""
        if faixa_audio is not None:
            trilha = f"<sourcetrack><mediatype>audio</mediatype><trackindex>{faixa_audio + 1}</trackindex></sourcetrack>"
        elif imagem:
            trilha = "<sourcetrack><mediatype>video</mediatype><trackindex>1</trackindex></sourcetrack>"
        extra = "<alphatype>straight</alphatype>" if imagem else ""
        return (f'<clipitem id="clip-{self.n}"><name>{escape(nome)}</name><enabled>{"TRUE" if ligado else "FALSE"}</enabled>'
                f"<duration>{dur_arq}</duration>{self.rate()}<start>{ini}</start><end>{fim}</end>"
                f"<in>{entrada}</in><out>{entrada + fim - ini}</out>{extra}"
                f"{self.arquivo(cam, dur_arq, tam=tam, audios=audios, video=video)}{trilha}{filtros}</clipitem>")


def f_movimento(escala, cx, cy, W, H):
    """Basic Motion do Premiere: escala em % do tamanho original do arquivo; centro = onde cai o meio do
    arquivo, em fração do quadro a partir do centro (0,0 = meio; 0,5 = borda direita/de baixo)."""
    return ("<filter><effect><name>Basic Motion</name><effectid>basic</effectid><effectcategory>motion</effectcategory>"
            "<effecttype>motion</effecttype><mediatype>video</mediatype>"
            '<parameter authoringApp="PremierePro"><parameterid>scale</parameterid><name>Scale</name>'
            f"<valuemin>0</valuemin><valuemax>1000</valuemax><value>{escala:.4f}</value></parameter>"
            '<parameter authoringApp="PremierePro"><parameterid>center</parameterid><name>Center</name>'
            f"<value><horiz>{(cx - W / 2) / W:.6f}</horiz><vert>{(cy - H / 2) / H:.6f}</vert></value></parameter>"
            "</effect></filter>")


def f_movimento_kf(chaves, W, H):
    """Basic Motion com keyframes (v7.38): chaves = [(when, escala %, cx, cy, rotação graus)], when em quadros do
    arquivo (in + deslocamento; PNG começa em 0). Interpolação linear entre as chaves."""
    def par(pid, nome, fmt, extra=""):
        kf = "".join(f"<keyframe><when>{w}</when><value>{fmt(c)}</value></keyframe>" for w, *c in chaves)
        return (f'<parameter authoringApp="PremierePro"><parameterid>{pid}</parameterid><name>{nome}</name>{extra}'
                f"<value>{fmt(chaves[0][1:])}</value>{kf}</parameter>")
    centro = lambda c: f"<horiz>{(c[1] - W / 2) / W:.6f}</horiz><vert>{(c[2] - H / 2) / H:.6f}</vert>"
    return ("<filter><effect><name>Basic Motion</name><effectid>basic</effectid><effectcategory>motion</effectcategory>"
            "<effecttype>motion</effecttype><mediatype>video</mediatype>"
            + par("scale", "Scale", lambda c: f"{c[0]:.4f}", "<valuemin>0</valuemin><valuemax>1000</valuemax>")
            + par("rotation", "Rotation", lambda c: f"{c[3]:.4f}", "<valuemin>-8640</valuemin><valuemax>8640</valuemax>")
            + par("center", "Center", centro)
            + "</effect></filter>")


def chaves_sobre(o, F, x0, y0, w, h, escala0, W, H, ent, n):
    """Keyframes do movimento do clipe por cima (mesma conta do render: efeitos.plano_sobre/valores_sobre)."""
    dur = n / F
    pl = R.FX.plano_sobre(o, W, H, x0, y0, w, h, min(W, H) / 1080, dur)
    de, ds = R.FX.dur_anim(o, "durEntrada", dur), R.FX.dur_anim(o, "durSaida", dur)
    rapido = {"mola", "desfoque"}
    passo = 2 if pl["A"] > 0 else 3
    quadros = set(range(0, n, passo)) | {n - 1}
    if o.get("entrada") in rapido:
        quadros |= set(range(0, min(n, int(de * F) + 2)))
    if o.get("saida") in rapido:
        quadros |= set(range(max(0, n - int(ds * F) - 2), n))
    Px, Py = pl["P"]
    Cx, Cy = pl["Cv"]
    g = pl["g"]
    pcx, pcy = x0 + w / 2, y0 + h / 2
    qx, qy = Cx + g * (pcx - Cx) - Px, Cy + g * (pcy - Cy) - Py
    out = []
    for q in sorted(quadros):
        s, th, dx, dy = R.FX.valores_sobre(o, pl, F, dur, q / F)
        c, sn = R.math.cos(th), R.math.sin(th)
        out.append((ent + q, escala0 * s * g, Px + dx + s * (c * qx - sn * qy), Py + dy + s * (sn * qx + c * qy), R.math.degrees(th)))
    return out


def quadro_congelado(cam, t, png):
    """Grava o quadro do arquivo em t (s). v7.38: se t passa do início do último quadro, o ffmpeg não grava nada e não
    dá erro (o XML apontava pra um PNG que não existia): aí pega o último quadro de verdade (-sseof)."""
    if os.path.exists(png):
        os.remove(png)
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", cam,
                    "-frames:v", "1", "-update", "1", png], check=False)
    if not os.path.exists(png) or os.path.getsize(png) == 0:
        for volta in (0.5, 1.0, 2.0, 4.0):
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-sseof", f"-{volta}", "-i", cam,
                            "-update", "1", "-q:v", "1", png], check=False)  # o último quadro decodificado fica
            if os.path.exists(png) and os.path.getsize(png) > 0:
                break
    if not os.path.exists(png) or os.path.getsize(png) == 0:
        raise RuntimeError(f"não consegui tirar o quadro congelado de {cam} em {t:.3f}s")


def f_recorte(l, r, t, b):
    par = lambda k, v: (f"<parameter><parameterid>{k}</parameterid><name>{k}</name><valuemin>0</valuemin>"
                        f"<valuemax>100</valuemax><value>{v:.4f}</value></parameter>")
    return ("<filter><effect><name>Crop</name><effectid>crop</effectid><effectcategory>motion</effectcategory>"
            "<effecttype>motion</effecttype><mediatype>video</mediatype>"
            f"{par('left', l)}{par('right', r)}{par('top', t)}{par('bottom', b)}{par('edgefeather', 0)}</effect></filter>")


def f_remap(vel):
    """Speed/Duration (Time Remap do FCP7, v7.46): velocidade em %, sem quadro misturado."""
    par = lambda k, v, a, b: (f'<parameter authoringApp="PremierePro"><parameterid>{k}</parameterid><name>{k}</name>'
                              f"<valuemin>{a}</valuemin><valuemax>{b}</valuemax><value>{v}</value></parameter>")
    return ("<filter><effect><name>Time Remap</name><effectid>timeremap</effectid><effectcategory>motion</effectcategory>"
            "<effecttype>motion</effecttype><mediatype>video</mediatype>"
            + par("variablespeed", 0, 0, 1) + par("speed", f"{vel * 100:.4f}", -100000, 100000)
            + par("reverse", "FALSE", "", "") + par("frameblending", "FALSE", "", "") + "</effect></filter>")


def f_recorte_kf(chaves):
    """Crop com keyframes: chaves = [(when, l, r, t, b)] em %."""
    def par(i, k):
        kf = "".join(f"<keyframe><when>{c[0]}</when><value>{c[i]:.4f}</value></keyframe>" for c in chaves)
        return (f"<parameter><parameterid>{k}</parameterid><name>{k}</name><valuemin>0</valuemin><valuemax>100</valuemax>"
                f"<value>{chaves[0][i]:.4f}</value>{kf}</parameter>")
    return ("<filter><effect><name>Crop</name><effectid>crop</effectid><effectcategory>motion</effectcategory>"
            "<effecttype>motion</effecttype><mediatype>video</mediatype>"
            + par(1, "left") + par(2, "right") + par(3, "top") + par(4, "bottom") + "</effect></filter>")


SD_REF = 486.0   # o gerador Text mede a fonte num quadro de 486 linhas (o Premiere escala pro tamanho da sequência)


def texto_gerador(S, l, a, b, W, H, est_geral):
    """Texto livre (v7.46) como gerador Text editável no Premiere: mesma fonte, tamanho, cor e o MEIO do texto no
    mesmo ponto (origin = (x - W/2)/W, (y - H/2)/H; tamanho = px x 486/altura)."""
    e = {**(est_geral or {}), **(l.get("estilo") or {})}
    S.n += 1
    tam = float(e.get("tam_en", 40)) * SD_REF / H
    x, y = float(e.get("x", W / 2)), float(e.get("y", H / 2))
    cor = str(e.get("cor_en") or "#ffffff").lstrip("#")
    try:
        r, g, bl = (int(cor[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        r = g = bl = 255
    texto = (l.get("en") or l.get("pt") or "").replace("\r\n", "\n").replace("\n", "\r")
    estilo = 1 if int(e.get("peso_en", 700) or 700) < 600 else 2
    par = lambda k, nome, v: f"<parameter><parameterid>{k}</parameterid><name>{nome}</name><value>{v}</value></parameter>"
    return (f'<generatoritem id="texto-{S.n}"><name>{escape(("texto: " + texto.replace(chr(13), " / "))[:80])}</name>'
            f'<enabled>{"FALSE" if l.get("desativado") else "TRUE"}</enabled><duration>{b - a}</duration>{S.rate()}'
            f"<start>{a}</start><end>{b}</end><in>0</in><out>{b - a}</out><anamorphic>FALSE</anamorphic><alphatype>straight</alphatype>"
            "<effect><name>Text</name><effectid>Text</effectid><effectcategory>Text</effectcategory><effecttype>generator</effecttype>"
            "<mediatype>video</mediatype>"
            + par("str", "Text", escape(texto)) + par("fontname", "Font", escape(str(e.get("fonte_en") or "Montserrat")))
            + par("fontsize", "Size", f"{tam:.1f}") + par("fontstyle", "Style", estilo) + par("alignment", "Alignment", 2)
            + par("fontcolor", "Font Color", f"<alpha>255</alpha><red>{r}</red><green>{g}</green><blue>{bl}</blue>")
            + par("origin", "Origin", f"<horiz>{(x - W / 2) / W:.6f}</horiz><vert>{(y - H / 2) / H:.6f}</vert>")
            + "</effect></generatoritem>")


def f_borrao(raio=40):
    return ("<filter><effect><name>Gaussian Blur</name><effectid>Gaussian Blur</effectid><effectcategory>Blur &amp; Sharpen</effectcategory>"
            "<effecttype>filter</effecttype><mediatype>video</mediatype>"
            f"<parameter><parameterid>radius</parameterid><name>Radius</name><valuemin>0</valuemin><valuemax>100</valuemax>"
            f"<value>{raio}</value></parameter></effect></filter>")


def fx_txt(e):
    """Efeito v7.27 em texto curto pro marcador Leia: tipo, força e área quando não é o padrão."""
    partes = [e.get("tipo")]
    if e.get("forca") is not None:
        partes.append(f"força {float(e['forca']):.2f}")
    if e.get("area") == "tela":
        partes.append("tela inteira")
    return " ".join(str(x) for x in partes)


def f_volume(g):
    return ("<filter><effect><name>Audio Levels</name><effectid>audiolevels</effectid><effectcategory>audiolevels</effectcategory>"
            "<effecttype>audiolevels</effecttype><mediatype>audio</mediatype><parameter><parameterid>level</parameterid>"
            f"<name>Level</name><valuemin>0.00003</valuemin><valuemax>31.6228</valuemax><value>{ganho_xml(g):.5f}</value></parameter>"
            "</effect></filter>")


def transicao_fade(S, ini, fim):
    """fade no fim do som, no formato que o próprio Premiere exporta (Cross Fade +3dB, end-black)."""
    return (f"<transitionitem><start>{ini}</start><end>{fim}</end><alignment>end-black</alignment>{S.rate()}"
            "<effect><name>Cross Fade (+3dB)</name><effectid>KGAudioTransCrossFade3dB</effectid><effecttype>transition</effecttype>"
            "<mediatype>audio</mediatype><wipecode>0</wipecode><wipeaccuracy>100</wipeaccuracy><startratio>0</startratio>"
            "<endratio>1</endratio><reverse>FALSE</reverse></effect></transitionitem>")


def transicao_video(S, ini, fim):
    """Cross Dissolve centrado no corte (o Premiere usa a sobra do arquivo dos dois lados)."""
    return (f"<transitionitem><start>{ini}</start><end>{fim}</end><alignment>center</alignment>{S.rate()}"
            "<effect><name>Cross Dissolve</name><effectid>Cross Dissolve</effectid><effectcategory>Dissolve</effectcategory>"
            "<effecttype>transition</effecttype><mediatype>video</mediatype><wipecode>0</wipecode><wipeaccuracy>100</wipeaccuracy>"
            "<startratio>0</startratio><endratio>1</endratio><reverse>FALSE</reverse></effect></transitionitem>")


def trilha(itens, ligado=True):
    return f"<track><enabled>{'TRUE' if ligado else 'FALSE'}</enabled><locked>FALSE</locked>{''.join(itens)}</track>"


class Pistas:
    """Distribui itens com (início, fim) em trilhas sem sobreposição, na ordem em que chegam."""
    def __init__(self):
        self.trilhas, self.fins = [], []

    def por(self, ini, fim, xml):
        for k, f in enumerate(self.fins):
            if ini >= f:
                self.trilhas[k].append(xml)
                self.fins[k] = fim
                return
        self.trilhas.append([xml])
        self.fins.append(fim)


# ------------------------------------------------------------------ geometria

def cena_chaves(zc):
    """zoom_cena (v7.46) -> [(segundo, zoom, x, y)] (uma chave = parado)."""
    if isinstance(zc, (int, float)):
        zc = {"zoom": zc}
    if not isinstance(zc, dict):
        return []
    ch = [tuple(float(v) for v in c[:4]) for c in (zc.get("chaves") or []) if isinstance(c, (list, tuple)) and len(c) >= 4]
    if len(ch) >= 2:
        return sorted(ch)
    z = float(zc.get("zoom", 1) or 1)
    return [] if abs(z - 1) < 1e-4 else [(0.0, z, float(zc.get("x", 0.5)), float(zc.get("y", 0.5)))]


def frente_com_cena(c, sw, sh, z, x, y):
    """Camada da frente (borrado/conter) com o zoom dentro da moldura: Crop do que fica de fora + escala maior,
    o recorte no mesmo lugar da moldura. Mesma conta do render (zoom z em volta do ponto x, y da imagem)."""
    m = 1 - 1 / z
    rec = (100 * x * m, 100 * (1 - x) * m, 100 * y * m, 100 * (1 - y) * m)
    s = c["escala"] / 100
    return dict(c, escala=c["escala"] * z, recorte=rec,
                cx=c["cx"] + sw * s * (z - 1) * (0.5 - x), cy=c["cy"] + sh * s * (z - 1) * (0.5 - y))


def camadas(p, nome_midia, tam, encaixe, zoom, foco=None, zoom_cena=None, F=30, ent=0):
    """Como o render monta o quadro, em camadas do Premiere: [{escala %, cx, cy (px do quadro), recorte, borrao}].
    foco (v7.23) = ponto fixo do zoom no modo cobrir, fração do quadro (padrão o meio)."""
    W, H = p["formato"]["largura"], p["formato"]["altura"]
    sw, sh = tam
    z = float(zoom or 1)
    fx_, fy_ = float((foco or {}).get("x", 0.5)), float((foco or {}).get("y", 0.5))
    lay = p["_layout"].get(nome_midia)
    out = []
    if lay:   # recorta cada câmera e empilha (empilhar_filtro do render): cobre a faixa W x Hi
        n = len(lay)
        alts = [H // n] * n
        alts[-1] = H - sum(alts[:-1])
        y0 = 0
        for c, hi in zip(lay, alts):
            s = max(W / c["w"], hi / c["h"])
            cw, ch = min(c["w"], W / s), min(c["h"], hi / s)   # pedaço do original que aparece (cobre e corta o meio)
            mx, my = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
            rec = (100 * (mx - cw / 2) / sw, 100 * (sw - (mx + cw / 2)) / sw,
                   100 * (my - ch / 2) / sh, 100 * (sh - (my + ch / 2)) / sh)
            cx = W / 2 - (mx - sw / 2) * s
            cy = y0 + hi / 2 - (my - sh / 2) * s
            # zoom do trecho: o quadro empilhado inteiro cresce a partir do foco (meio, se não tiver)
            out.append({"escala": 100 * s * z, "cx": cx * z - fx_ * W * (z - 1), "cy": cy * z - fy_ * H * (z - 1),
                        "recorte": tuple(max(0.0, v) for v in rec)})
            y0 += hi
        return out
    cobre = max(W / sw, H / sh)
    contem = min(W / sw, H / sh)
    ch = cena_chaves(zoom_cena) if encaixe in ("borrado", "conter") else []

    def frente(c):
        if not ch:
            return c
        if len(ch) == 1:
            return frente_com_cena(c, sw, sh, *ch[0][1:])
        kf = []
        for seg_, z_, x_, y_ in ch:   # keyframes: Basic Motion + Crop no mesmo quadro (linha reta, como no render)
            c2 = frente_com_cena(c, sw, sh, z_, x_, y_)
            kf.append((ent + int(round(seg_ * F)), c2))
        return dict(kf[0][1], kf=kf)
    if encaixe == "borrado":
        out.append({"escala": 100 * cobre, "cx": W / 2, "cy": H / 2, "borrao": True})
        out.append(frente({"escala": 100 * contem * z, "cx": W / 2, "cy": H / 2}))
    elif encaixe == "conter":
        out.append(frente({"escala": 100 * contem, "cx": W / 2, "cy": H / 2}))
    else:  # cobre e corta: o render recorta em foco*(sobra), então o meio do arquivo cai em iw/2 - foco*(iw - W)
        iw, ih = sw * cobre * z, sh * cobre * z
        out.append({"escala": 100 * cobre * z, "cx": iw / 2 - fx_ * (iw - W), "cy": ih / 2 - fy_ * (ih - H)})
    return out


def filtros_camada(c, W, H):
    f = ""
    if c.get("kf"):   # v7.46: zoom dentro da moldura com keyframes
        f += f_recorte_kf([(w, *c2["recorte"]) for w, c2 in c["kf"]])
        f += f_movimento_kf([(w, c2["escala"], c2["cx"], c2["cy"], 0.0) for w, c2 in c["kf"]], W, H)
        if c.get("borrao"):
            f += f_borrao(40)
        return f
    if c.get("recorte"):
        f += f_recorte(*c["recorte"])
    f += f_movimento(c["escala"], c["cx"], c["cy"], W, H)
    if c.get("borrao"):
        f += f_borrao(40)
    return f


# ------------------------------------------------------------------ textos

def desenhar_itens(p, pasta):
    """Uma PNG transparente do tamanho do quadro por legenda e pelo balão. Devolve [(de, ate, png, nome)]."""
    # v7.38: uma chamada por legenda/balão. Antes era zip(html_textos, nomes): legenda com animar "palavra" vira
    # várias imagens (uma por palavra) e a lista de nomes andava torta, saindo só o "IT'S" e os nomes trocados.
    pares = []
    base = {k: v for k, v in p.items() if k not in ("legendas", "balao")}
    est_leg = (p.get("estilo") or {}).get("legenda") or {}
    for l in p.get("legendas", []):
        if {**est_leg, **(l.get("estilo") or {})}.get("livre"):
            continue   # v7.46: texto livre vai como gerador Text, não como imagem
        nome = "leg: " + " / ".join(x for x in (l.get("en"), l.get("pt")) if x)
        for it in R.html_textos(dict(base, legendas=[l])):
            pares.append((it, nome))
    b = p.get("balao")
    if b and b.get("texto"):
        for it in R.html_textos(dict(base, legendas=[], balao=b)):
            pares.append((it, "balão: " + b["texto"]))
    if not pares:
        return []
    from playwright.sync_api import sync_playwright
    W, H = p["formato"]["largura"], p["formato"]["altura"]
    css = open(R.CSS, encoding="utf-8").read()
    pasta_f = os.path.join(R.RAIZ, "fontes")
    fontes_css = open(os.path.join(pasta_f, "fontes.css"), encoding="utf-8").read().replace('url("', 'url("' + Path(pasta_f).as_uri() + '/')
    fontes_css += '@font-face { font-family: "Noto Color Emoji"; src: local("Noto Color Emoji"); }\n'
    os.makedirs(pasta, exist_ok=True)
    saida = []
    tmp = tempfile.mkdtemp(prefix="xmltextos_")
    try:
        with sync_playwright() as pw:
            nav = R.abrir_navegador(pw)
            pg = nav.new_page(viewport={"width": W, "height": H})
            doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>
{fontes_css}
html,body {{ margin:0; background: transparent; }}
{css}
.quadro {{ width:{W}px; height:{H}px; }}
</style></head><body><div class="quadro" id="q"></div></body></html>"""
            cam_doc = os.path.join(tmp, "textos.html")
            with open(cam_doc, "w", encoding="utf-8") as f:
                f.write(doc)
            pg.goto(Path(cam_doc).resolve().as_uri())
            pg.evaluate("async () => { await Promise.all([...document.fonts].map(f => f.load().catch(() => null))); }")
            for k, ((de, ate, h), nome) in enumerate(pares):
                png = os.path.join(pasta, f"{'balao' if nome.startswith('balão') else 'leg'}_{k + 1:03d}.png")
                pg.evaluate("async (h) => { document.getElementById('q').innerHTML = h; await document.fonts.ready; "
                            "await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }", h)
                pg.screenshot(path=png, omit_background=True, clip={"x": 0, "y": 0, "width": W, "height": H})
                saida.append((float(de), float(ate), png, nome))
            nav.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return saida


def srt(p, cam):
    def tc(s):
        ms = int(round(max(0.0, s) * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    blocos = []
    for l in sorted((x for x in p.get("legendas", []) if not x.get("desativado")), key=lambda x: x["de"]):
        txt = "\n".join(x for x in (l.get("en"), l.get("pt")) if x)
        if txt:
            blocos.append(f"{len(blocos) + 1}\n{tc(l['de'])} --> {tc(l['ate'])}\n{txt}\n")
    if blocos:
        with open(cam, "w", encoding="utf-8") as f:
            f.write("\n".join(blocos))
    return len(blocos)


# ------------------------------------------------------------------ montagem

LEVE_MB = 100   # mídia maior que isso, no modo relativo, vai só nos pedaços usados
FOLGA = 2.0     # s de sobra antes e depois de cada pedaço (pra esticar o corte no Premiere)


MARCA_PROJETO = "zaza-edit-projeto:v1:"


def embutir_projeto(caminho_projeto):
    """v7.38: o projeto.json inteiro vai num comentário dentro do XML (zlib + base64; o Premiere ignora comentário).
    O importar_xml.py lê e devolve movimento, cor, balanço, força dos efeitos, entrada/saída dos clipes por cima,
    estilo das legendas etc. com os valores certos, em vez de só listar no marcador Leia."""
    import base64
    import json
    import zlib
    with open(caminho_projeto, encoding="utf-8") as f:
        bruto = json.load(f)
    dados = json.dumps(bruto, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    b64 = base64.b64encode(zlib.compress(dados, 9)).decode("ascii")
    return f"<!--{MARCA_PROJETO}{b64}-->"


def grupos_aninhar(p, sobre):
    """v7.46: clipes por cima que andam juntos (mascote trocando de expressão): com movimento/flutuar, mesmo lugar e
    tamanho, um começando até 0,5 s depois (ou antes) do fim do outro. {id(clipe): grupo} só pra grupos com 2+."""
    anim = [o for o in sobre if R.FX.sobre_anima(o) and o["midia"] not in p["_layout"] and not o.get("metade")]
    anim.sort(key=lambda o: float(o.get("em", 0)))
    grupos = []
    for o in anim:
        lugar = (round(float(o.get("largura", 0))), round(float(o.get("x", 0))), round(float(o.get("y", 0) or 0)))
        g = next((g for g in grupos if g["lugar"] == lugar and float(o.get("em", 0)) <= g["fim"] + 0.5), None)
        if g is None:
            g = {"lugar": lugar, "membros": [], "fim": 0.0, "itens": []}
            grupos.append(g)
        g["membros"].append(o)
        g["fim"] = max(g["fim"], float(o.get("em", 0)) + o["_dur"])
    return {id(o): g for g in grupos if len(g["membros"]) > 1 for o in g["membros"]}


def sequencia_aninhada(S, g, p, W, H, F):
    """Os clipes do grupo (parados) numa sequência aninhada; o movimento/flutuar do primeiro vira keyframes do Basic
    Motion do clipe da sequência (vale pra todos os de dentro). Devolve (início, fim, xml)."""
    itens = sorted(g["itens"], key=lambda x: x[0])
    a = min(x[0] for x in itens)
    b = max(x[1] for x in itens)
    n = b - a
    o0 = itens[0][3]
    x0, y0, larg, alt, esc0 = itens[0][4]
    # mesmo movimento do 1º clipe, esticado pro grupo todo (sem a entrada/saída de cada um)
    o_g = {k: v for k, v in o0.items() if k not in ("entrada", "saida", "durEntrada", "durSaida")}
    ch = chaves_sobre(o_g, F, x0, y0, larg, alt, esc0, W, H, 0, n)
    pcx, pcy = x0 + larg / 2, y0 + alt / 2
    kf = []
    for w, esc, cx, cy, rot in ch:   # transformação do quadro inteiro que leva o meio do clipe parado até onde ele anda
        s_ = esc / esc0
        th = R.math.radians(rot)
        qx, qy = pcx - W / 2, pcy - H / 2
        kf.append((w, 100 * s_, cx - s_ * (R.math.cos(th) * qx - R.math.sin(th) * qy),
                   cy - s_ * (R.math.sin(th) * qx + R.math.cos(th) * qy), rot))
    trilhas = Pistas()
    for ini, fim, xml, _, _ in itens:   # tempos de dentro começam no 0 da sequência aninhada
        xml = re.sub(r"<start>-?\d+</start><end>-?\d+</end>", f"<start>{ini - a}</start><end>{fim - a}</end>", xml, count=1)
        trilhas.por(ini - a, fim - a, xml)
    S.n += 1
    fmt = (f"<format><samplecharacteristics>{S.rate()}<width>{W}</width><height>{H}</height><anamorphic>FALSE</anamorphic>"
           "<pixelaspectratio>square</pixelaspectratio><fielddominance>none</fielddominance></samplecharacteristics></format>")
    nomes = ", ".join(dict.fromkeys(x[3]["midia"] for x in itens))
    seq = (f'<sequence id="aninhada-{S.n}"><name>{escape(("mascote: " + nomes)[:80])}</name><duration>{n}</duration>{S.rate()}'
           f"<media><video>{fmt}{''.join(trilha(t) for t in trilhas.trilhas)}</video></media></sequence>")
    xml = (f'<clipitem id="clip-{S.n}"><name>{escape(("mascote (aninhado): " + nomes)[:80])}</name><enabled>TRUE</enabled>'
           f"<duration>{n}</duration>{S.rate()}<start>{a}</start><end>{b}</end><in>0</in><out>{n}</out>{seq}"
           f"{f_movimento_kf(kf, W, H)}</clipitem>")
    return a, b, xml


def exportar(caminho_projeto, relativo=None, saida=None, zipar=None, referencia=None, leve=True, balanco="keyframes"):
    """Gera a pasta do Premiere. relativo=None: relativo no Linux (pra mandar zipado), absoluto no Windows (o PC do Zaza).
    balanco (v7.46): movimento/flutuar dos clipes por cima (mascote) "keyframes" (em cada clipe), "aninhado" (clipes
    no mesmo lugar, um seguido do outro, vão numa sequência aninhada e o movimento fica no clipe da sequência: dá pra
    trocar a expressão dentro dela) ou "sem" (parados). Devolve o caminho do XML."""
    p = R.ler_projeto(caminho_projeto)
    if relativo is None:
        relativo = os.name != "nt"
    if zipar is None:
        zipar = relativo
    W, H, F = p["formato"]["largura"], p["formato"]["altura"], p["formato"]["fps"]
    nome = p.get("nome") or os.path.splitext(os.path.basename(caminho_projeto))[0]
    nome_arq = nome_limpo(nome, "projeto")
    pasta = saida or os.path.join(p["_base"], f"{nome_arq}_premiere")
    if os.path.isdir(pasta):
        shutil.rmtree(pasta)
    os.makedirs(pasta)
    S = Seq(F, W, H, relativo, pasta)
    fr = lambda s: int(round(float(s) * F))
    total = fr(p["_total"])
    tams, durs = {}, {}

    def info_arq(cam, sond=None):
        if cam not in tams:
            tams[cam] = dims(cam) or (W, H)
            d = (sond or R.sondar(cam))["duracao"]
            durs[cam] = max(1, fr(d)) if d else None
        return tams[cam], durs[cam]

    # mídia grande + caminho relativo: em vez de copiar o bruto inteiro, recorta só os pedaços usados (com folga)
    seg = {}   # caminho original -> [(início s, fim s, arquivo do pedaço)]
    if relativo and leve:
        usos = {}
        for o in list(p["trechos"]) + [x for x in p.get("sobre", []) if not x.get("desativado")]:
            if not o["_imagem"]:
                de = float(o.get("de", 0))
                usos.setdefault(p["_midia"][o["midia"]], []).append((de, de + o.get("_src", o["_dur"]) * R.vel_de(o)))
        for sx in p.get("sfx", []):  # áudio de vídeo desvinculado (v7.25) também usa pedaço do bruto
            if sx.get("duracao") and not sx.get("desativado"):
                a0 = float(sx.get("inicio", 0) or 0)
                usos.setdefault(p["_midia"][sx["midia"]], []).append((a0, a0 + float(sx["duracao"])))
        for cam, rs in usos.items():
            if os.path.getsize(cam) < LEVE_MB * 1e6:
                continue
            dur = R.sondar(cam)["duracao"] or 1e9
            juntos = []
            for a, b in sorted(rs):
                a, b = max(0.0, a - FOLGA), min(dur, b + FOLGA)
                if juntos and a <= juntos[-1][1]:
                    juntos[-1][1] = max(juntos[-1][1], b)
                else:
                    juntos.append([a, b])
            base_n = nome_limpo(os.path.splitext(os.path.basename(cam))[0])
            os.makedirs(os.path.join(pasta, "midia"), exist_ok=True)
            for k, (a, b) in enumerate(juntos):
                dest = os.path.join(pasta, "midia", f"{base_n}_pedaco{k + 1:02d}.mov")
                subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", cam,
                                "-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "2",
                                "-pix_fmt", "yuv420p", "-r", str(F), "-c:a", "pcm_s16le", "-ar", "48000", dest], check=True)
                seg.setdefault(cam, []).append((a, b, dest))
            log(f"  {os.path.basename(cam)} ({os.path.getsize(cam) / 1e6:.0f} MB): só os {len(juntos)} pedaço(s) usados vão pro zip")

    def fonte(cam, de):
        for a, b, c in seg.get(cam, []):
            if a - 1e-6 <= de <= b:
                return c, de - a
        return cam, de

    fora = []   # o que o render faz e o XML não leva
    # ---- trechos
    v_trechos, a_trechos = [], []
    n_camadas_ant = 0
    for k, t in enumerate(p["trechos"]):
        cam0 = p["_midia"][t["midia"]]
        cam, de_local = fonte(cam0, float(t.get("de", 0)))
        tam, dur_arq = info_arq(cam, t["_info"] if cam == cam0 else None)
        ini, n_tot = fr(t["_ini"]), fr(t["_dur"])
        n = fr(t["_src"]) if not t["_imagem"] else n_tot   # congelado (v7.23) entra depois como foto
        vel = 1.0 if t["_imagem"] else R.vel_de(t)
        # v7.46: com velocidade, in/out no tempo já mudado (jeito do FCP7: out - in = duração na timeline)
        ent = 0 if t["_imagem"] else int(round(fr(de_local) / vel))
        if t["_imagem"] or not dur_arq:
            dur_arq = max(ent + n, dur_arq or 0)
        dur_arq = max(int(round(dur_arq / vel)), ent + n)   # trecho que passa do fim do arquivo: o Premiere congela/encurta
        f_vel = f_remap(vel) if abs(vel - 1) > 1e-4 else ""
        nome_c = f"T{k + 1:02d} {t['midia']}"
        cams = camadas(p, t["midia"], tam, t.get("encaixe", "cobrir"), t.get("zoom"), t.get("foco"),
                       zoom_cena=t.get("zoom_cena"), F=F, ent=ent)
        congelado = None
        if n_tot > n:  # último quadro do trecho vira foto (mesmo tamanho do arquivo, mesmas camadas)
            os.makedirs(os.path.join(pasta, "midia"), exist_ok=True)
            congelado = os.path.join(pasta, "midia", f"congelado_T{k + 1:02d}.png")
            quadro_congelado(cam0, float(t["de"]) + t["_src"] * vel - 1 / F, congelado)
        trans = (t.get("transicao") or {}) if k else {}
        cruza = trans.get("tipo") == "dissolver" and len(cams) == n_camadas_ant
        for j, c in enumerate(cams):
            while len(v_trechos) <= j:
                v_trechos.append([])
            if cruza:
                d = fr(float(trans.get("dur") or 0.47))
                d -= d % 2
                v_trechos[j].append(transicao_video(S, ini - d // 2, ini + d // 2))
            v_trechos[j].append(S.clip(nome_c + (f" cam {j + 1}" if len(cams) > 1 and not c.get("borrao") else (" fundo" if c.get("borrao") else "")),
                                       cam, ini, ini + n, ent, dur_arq, tam=tam, audios=t["_info"]["audios"],
                                       filtros=f_vel + filtros_camada(c, W, H), imagem=t["_imagem"]))
            if congelado:
                v_trechos[j].append(S.clip(f"{nome_c} congelado", congelado, ini + n, ini + n_tot, 0, n_tot - n, tam=tam,
                                           filtros=filtros_camada(c, W, H), imagem=True))
        n_camadas_ant = len(cams)
        for campo, txt in (("movimento", "movimento"), ("balanco", "balanço"), ("cor", "cor"), ("espelhar", "espelhar")):
            if t.get(campo):
                fora.append(f"T{k + 1:02d}: {txt}")
        if any((t.get("cor") or {}).get(c) for c in ("tom_sombras", "tom_realces")):
            fora.append(f"T{k + 1:02d}: tom dividido (sombras/realces) do filtro")
        fxs = R.FX.fx_ativos(t.get("fx"))  # v7.27: efeitos do clipe
        if fxs:
            fora.append(f"T{k + 1:02d} ({t['_ini']:.2f}-{t['_ini'] + t['_dur']:.2f}s): efeito " + ", ".join(fx_txt(e) for e in fxs))
        if congelado:
            cg = t.get("congelar") or {}
            if cg.get("flash") or cg.get("aproximar"):
                fora.append(f"T{k + 1:02d}: flash/aproximar do congelado")
        if trans.get("tipo") and not cruza:
            fora.append(f"T{k + 1:02d}: transição {trans['tipo']} em {t['_ini']:.2f}s")
        elif k == 0 and (t.get("transicao") or {}).get("tipo") == "escurecer":
            fora.append("T01: abre do preto")
        if not (t.get("mudo") or t["_imagem"] or t["_info"]["audios"] == 0):
            base = float(t.get("volume", 1.0))
            for j, fx in enumerate(t.get("faixas") or [{"faixa": 0}]):
                while len(a_trechos) <= j:
                    a_trechos.append([])
                a_trechos[j].append(S.clip(f"{nome_c} faixa {fx.get('faixa', 0)}", cam, ini, ini + n, ent, dur_arq, tam=tam,
                                           audios=t["_info"]["audios"], faixa_audio=int(fx.get("faixa", 0)),
                                           filtros=f_vel + f_volume(float(fx.get("volume", 1.0)) * base)))
        if t.get("reduzir_ruido"):
            fora.append(f"T{k + 1:02d}: reduzir ruído {t['reduzir_ruido']}")
        if t.get("realcar_voz"):
            fora.append(f"T{k + 1:02d}: realçar voz")
        if f_vel and t.get("interpolar"):
            fora.append(f"T{k + 1:02d}: câmera lenta com quadros calculados (no Premiere: Interpolação de tempo > Fluxo óptico)")
    if any(t.get("encaixe") == "borrado" for t in p["trechos"]):
        fora.append("fundo do borrado no render fica 8% mais escuro")
    # ---- clipes por cima
    v_sobre, a_sobre = Pistas(), Pistas()
    sobre = sorted((o for o in p.get("sobre", []) if not o.get("desativado")), key=lambda o: o.get("pista", 0))
    aninhar = grupos_aninhar(p, sobre) if balanco == "aninhado" else {}
    for j, o in enumerate(sobre):
        cam0 = p["_midia"][o["midia"]]
        cam, de_local = fonte(cam0, float(o.get("de", 0)))
        tam, dur_arq = info_arq(cam, o["_info"] if cam == cam0 else None)
        ini, n = fr(o.get("em", 0)), fr(o["_dur"])
        vel = 1.0 if o["_imagem"] else R.vel_de(o)
        ent = 0 if o["_imagem"] else int(round(fr(de_local) / vel))
        dur_arq = max(int(round((dur_arq or 0) / vel)), ent + n)
        f_vel = f_remap(vel) if abs(vel - 1) > 1e-4 else ""
        # quadro "virtual" do clipe: o arquivo (ou as câmeras empilhadas em W x H), depois reduzido pra largura e posto em x, y
        if o["midia"] in p["_layout"]:
            base = camadas(p, o["midia"], tam, "cobrir", 1)
            vw, vh = W, H
        else:
            base = [{"escala": 100.0, "cx": tam[0] / 2, "cy": tam[1] / 2}]
            vw, vh = tam
        larg = float(o.get("largura", W))
        kk = larg / vw
        alt = vh * kk
        x0 = float(o.get("x", 0))
        y0 = float(o["y"]) if o.get("y") is not None else (H - alt) / 2
        anima = R.FX.sobre_anima(o) and o["midia"] not in p["_layout"] and not o.get("metade")
        grupo = aninhar.get(id(o))
        if anima and balanco != "keyframes":
            anima = False   # v7.46: "sem" = parado; "aninhado" = o movimento vai no clipe da sequência aninhada
        for c in base:
            c2 = dict(c, escala=c["escala"] * kk, cx=x0 + c["cx"] * kk, cy=y0 + c["cy"] * kk)
            fil = (f_movimento_kf(chaves_sobre(o, F, x0, y0, larg, alt, c2["escala"], W, H, ent, n), W, H) if anima
                   else filtros_camada(c2, W, H))  # v7.38: movimento/balanço/âncora viram keyframes do Basic Motion
            item = S.clip(f"por cima: {o['midia']}", cam, ini, ini + n, ent, dur_arq, tam=tam,
                          audios=o["_info"]["audios"], filtros=f_vel + fil, imagem=o["_imagem"])
            if grupo is not None:
                grupo["itens"].append((ini, ini + n, item, o, (x0, y0, larg, alt, c2["escala"])))
            else:
                v_sobre.por(ini, ini + n, item)
        if not (o.get("mudo") or o["_imagem"] or o["_info"]["audios"] == 0):
            fx = (o.get("faixas") or [{"faixa": 0}])[0].get("faixa", 0)
            a_sobre.por(ini, ini + n, S.clip(f"por cima: {o['midia']} (som)", cam, ini, ini + n, ent, dur_arq, tam=tam,
                                             audios=o["_info"]["audios"], faixa_audio=int(fx), filtros=f_vel + f_volume(o.get("volume", 1.0))))
        if o.get("reduzir_ruido") or o.get("realcar_voz"):
            fora.append(f"clipe por cima {o['midia']}: reduzir ruído/realçar voz")
    for g in {id(g): g for g in aninhar.values()}.values():   # v7.46: mascote numa sequência aninhada
        a, b, xml_n = sequencia_aninhada(S, g, p, W, H, F)
        v_sobre.por(a, b, xml_n)
    if balanco == "sem" and any(R.FX.sobre_anima(o) for o in sobre):
        fora.append("movimento/flutuar dos clipes por cima (exportado sem, a pedido)")
    # ---- textos
    v_txt = Pistas()
    est_leg = (p.get("estilo") or {}).get("legenda") or {}
    livres = [l for l in p.get("legendas", []) if {**est_leg, **(l.get("estilo") or {})}.get("livre")]
    for l in sorted(livres, key=lambda l: l["de"]):   # v7.46: texto livre vira gerador Text (editável no Premiere)
        a, b = fr(l["de"]), min(fr(l["ate"]), total)
        if b > a and (l.get("en") or l.get("pt")):
            v_txt.por(a, b, texto_gerador(S, l, a, b, W, H, est_leg))
    pngs = desenhar_itens(p, os.path.join(pasta, "textos"))
    for de, ate, png, nm in sorted(pngs, key=lambda x: x[0]):
        a, b = fr(de), min(fr(ate), total)
        if b <= a:
            continue
        v_txt.por(a, b, S.clip(nm[:80], png, a, b, 0, b - a, tam=(W, H), filtros="", imagem=True))
    # ---- efeitos sonoros
    a_sfx = Pistas()
    for s in (x for x in p.get("sfx", []) if not x.get("desativado")):
        cam0 = p["_midia"][s["midia"]]
        cam, ini_local = fonte(cam0, float(s.get("inicio", 0) or 0))  # áudio desvinculado de vídeo grande: pedaço
        _, dur_arq = info_arq(cam)
        ent = fr(ini_local)
        n = fr(s["duracao"]) if s.get("duracao") else (dur_arq or 0) - ent
        ini = fr(s["em"])
        n = min(n, total - ini)
        if n <= 0:
            continue
        a_sfx.por(ini, ini + n, S.clip("sfx: " + s["midia"], cam, ini, ini + n, ent, max(dur_arq or 0, ent + n), audios=max(1, int(s.get("faixa", 0) or 0) + 1),
                                       video=False, faixa_audio=int(s.get("faixa", 0) or 0), filtros=f_volume(s.get("volume", 1.0))))
    # ---- música (repete se acabar antes do vídeo, como o render; fade de 1 s no fim)
    t_mus = []
    m = p.get("musica")
    if m:
        cam = p["_midia"][m["midia"]]
        _, dur_arq = info_arq(cam)
        ent, pos = fr(m.get("de", 0)), 0
        while dur_arq and pos < total:
            n = min(dur_arq - ent, total - pos)
            if n <= 0:
                break
            x = S.clip("música: " + m["midia"], cam, pos, pos + n, ent, dur_arq, audios=1, video=False, faixa_audio=0,
                       filtros=f_volume(m.get("volume", 0.15)))
            pos += n
            ent = 0
            if pos >= total and n > F:
                x = x.replace(f"<end>{pos}</end>", "<end>-1</end>", 1) + transicao_fade(S, pos - F, pos)
            t_mus.append(x)
    for e in p.get("efeitos", []):
        if not e.get("desativado"):
            fora.append(f"efeito {fx_txt(e) if e.get('tipo') in R.FX.TIPOS_FX else e.get('tipo')} {float(e.get('de', 0)):.2f}-{float(e.get('ate', 0)):.2f}s")
    for o in sobre:
        extras = [x for x in ("entrada", "saida", "metade", "espelhar", "cor") if o.get(x)]
        if R.FX.sobre_anima(o) and o["midia"] not in p["_layout"] and not o.get("metade"):  # mola já vai nos keyframes
            extras = [x for x in extras if not (x in ("entrada", "saida") and o.get(x) == "mola")]
        if R.FX.sobre_anima(o) and (o["midia"] in p["_layout"] or o.get("metade")):
            extras.append("movimento/flutuar")
        if "desfoque" in (o.get("entrada"), o.get("saida")):
            extras.append("desfoque e transparência da troca (o zoom dela vai nos keyframes)")
        extras += ["efeito " + fx_txt(e) for e in R.FX.fx_ativos(o.get("fx"))]
        if extras:
            fora.append(f"clipe por cima {o['midia']} em {float(o.get('em', 0)):.2f}-{float(o.get('em', 0)) + o['_dur']:.2f}s: {', '.join(extras)}")
    if p.get("granulado"):
        fora.append(f"granulado {p['granulado']}")
    if p.get("ducking", True) and (p.get("sfx") or p.get("musica") or a_sobre.trilhas):
        fora.append("ducking (efeitos e música abaixam sozinhos na fala)")
    fora.append(f"volume final em {p['formato'].get('lufs', -14)} LUFS")
    # ---- referência: o vídeo do render, desligado
    ref = referencia or os.path.join(p["_base"], f"{nome}.mp4")
    v_ref = a_ref = []
    if ref and os.path.exists(ref):
        rt, rd = info_arq(ref)
        n = min(total, rd or total)
        v_ref = [S.clip("REFERÊNCIA: render do editor (liga pra comparar)", ref, 0, n, 0, max(rd or 0, n), tam=rt, audios=1,
                        ligado=False)]
        a_ref = [S.clip("REFERÊNCIA (som)", ref, 0, n, 0, max(rd or 0, n), tam=rt, audios=1, faixa_audio=0, ligado=False)]
    # ---- sequência
    fmt = (f"<format><samplecharacteristics>{S.rate()}<width>{W}</width><height>{H}</height><anamorphic>FALSE</anamorphic>"
           "<pixelaspectratio>square</pixelaspectratio><fielddominance>none</fielddominance></samplecharacteristics></format>")
    video = ("".join(trilha(t) for t in v_trechos) + "".join(trilha(t) for t in v_sobre.trilhas)
             + "".join(trilha(t) for t in v_txt.trilhas) + (trilha(v_ref, ligado=False) if v_ref else ""))
    audio = ("".join(trilha(t) for t in a_trechos) + "".join(trilha(t) for t in a_sobre.trilhas)
             + "".join(trilha(t) for t in a_sfx.trilhas) + (trilha(t_mus) if t_mus else "") + (trilha(a_ref, ligado=False) if a_ref else ""))
    nota = "Não veio no XML (o render faz): " + "; ".join(dict.fromkeys(fora))
    marca = f"<marker><name>Leia</name><comment>{escape(nota)}</comment><in>0</in><out>-1</out></marker>"
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">'
           f'<sequence id="seq-1"><name>{escape(nome)}</name><duration>{total}</duration>{S.rate()}'
           f"<timecode>{S.rate()}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat></timecode>"
           f"<media><video>{fmt}{video}</video><audio><numOutputChannels>2</numOutputChannels>{audio}</audio></media>"
           f"{marca}</sequence>{embutir_projeto(caminho_projeto)}</xmeml>\n")
    arq_xml = os.path.join(pasta, f"{nome_arq}.xml")
    with open(arq_xml, "w", encoding="utf-8") as f:
        f.write(xml)
    import xml.dom.minidom
    xml.dom.minidom.parse(arq_xml)   # quebra aqui se o XML saiu malformado
    n_srt = srt(p, os.path.join(pasta, f"{nome_arq}.srt"))
    log(f"xml: {arq_xml}")
    log(f"  {len(p['trechos'])} trechos em {len(v_trechos)} trilha(s) de vídeo, {sum(len(t) for t in v_sobre.trilhas)} clipes por cima, "
        f"{len(pngs)} textos em imagem, {len(livres)} textos editáveis, {sum(len(t) for t in a_sfx.trilhas)} efeitos, música: {'sim' if t_mus else 'não'}, "
        f"referência: {'sim' if v_ref else 'não'}, srt: {n_srt} legendas")
    log(f"  caminhos {'relativos (mídia copiada pra pasta)' if relativo else 'absolutos (aponta pros arquivos originais)'}")
    log("  " + nota)
    if zipar:
        arq_zip = pasta + ".zip"
        with zipfile.ZipFile(arq_zip, "w") as z:
            for raiz, _, arqs in os.walk(pasta):
                for a in arqs:
                    c = os.path.join(raiz, a)
                    comp = zipfile.ZIP_STORED if a.lower().endswith((".mp4", ".mov", ".mp3", ".m4a", ".png", ".jpg", ".webm")) else zipfile.ZIP_DEFLATED
                    z.write(c, os.path.join(os.path.basename(pasta), os.path.relpath(c, pasta)), compress_type=comp)
        log(f"zip: {arq_zip} ({os.path.getsize(arq_zip) / 1e6:.1f} MB)")
    return arq_xml


def main():
    from atualizar import atualizar
    atualizar(__file__)
    ap = argparse.ArgumentParser(description="projeto.json -> XML do Premiere")
    ap.add_argument("projeto")
    ap.add_argument("--saida", help="pasta de saída (padrão: <nome>_premiere ao lado do projeto)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--relativo", action="store_true", help="copia a mídia pra pasta e usa caminho relativo (padrão no Linux)")
    g.add_argument("--absoluto", action="store_true", help="aponta pros arquivos originais (padrão no Windows)")
    ap.add_argument("--sem-zip", action="store_true")
    ap.add_argument("--midia-inteira", action="store_true", help="no modo relativo, copia o bruto inteiro mesmo se for grande")
    ap.add_argument("--referencia", help="vídeo pra trilha de comparação (padrão: <nome>.mp4 ao lado do projeto)")
    ap.add_argument("--balanco", choices=("keyframes", "aninhado", "sem"), default="keyframes",
                    help="movimento/flutuar do mascote: keyframes em cada clipe, numa sequência aninhada, ou sem")
    a = ap.parse_args()
    rel = True if a.relativo else (False if a.absoluto else None)
    try:
        exportar(a.projeto, relativo=rel, saida=a.saida, zipar=False if a.sem_zip else None, referencia=a.referencia,
                 leve=not a.midia_inteira, balanco=a.balanco)
    except R.ErroProjeto as e:
        log(f"ERRO: {e}")
        sys.exit(2)


if __name__ == "__main__":
    main()
