#!/usr/bin/env python3
"""v7.27 (07/12/2026, pedido do Zaza): importa um XML de sequência (Final Cut 7 / xmeml, o que o Premiere exporta
em Arquivo > Exportar > Final Cut Pro XML, o que o premiere.py do Zaza Edit gera e o que os agentes montam)
como projeto do Zaza Edit: projetos/<nome>/projeto.json + midia/ (cópias) + importar.json (avisos e mídia faltando).

  python motor/importar_xml.py arquivo.xml  [--projeto NOME] [--pasta DIR ...] [--destino PASTA_DOS_PROJETOS]
  python motor/importar_xml.py pacote.zip   (o zip que o premiere.py gera: XML + midia/ + textos/ + .srt)
  python motor/importar_xml.py --religar projetos/NOME --pasta DIR   (mídia que faltou: procura nessa pasta)

O que vira o quê:
  sequência          -> formato (largura, altura, fps; 29,97 quando é NTSC)
  V1                 -> trechos (vazio entre clipes = "antes"); Escala/Centro -> zoom/foco (ou encaixe conter);
                        Horizontal Flip -> espelhar; Cross Dissolve -> transição dissolver, Dip to Black -> escurecer
  V2, V3...          -> clipes por cima (escala/centro -> largura/x/y; uma pista por trilha)
  áudio ligado ao V1 -> som do trecho (faixa e volume); ao clipe por cima -> som dele
  outros áudios      -> efeitos sonoros (música inclusa), com volume (Audio Levels), início e duração
  XML do Zaza Edit   -> PNGs de textos/ não viram imagem: o .srt ao lado vira legendas, o "balão:" vira balão;
                        o marcador "Leia" devolve transições, espelhar e efeitos que o XML não carrega
O que não dá pra trazer vai pra lista de avisos (não para a importação).
v7.38: o XML do premiere.py leva o projeto.json num comentário: se ele está lá (XML que não passou pelo Premiere),
o projeto volta igual (movimento, cor, balanço, força dos efeitos, entrada/saída, estilo, música, desligados).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.parse
import uuid
import zipfile
import xml.etree.ElementTree as ET

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
PASTA_PROJETOS = os.path.normpath(os.path.join(RAIZ, "..", "editor-video-projetos", "projetos"))

EXT_VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mxf", ".mts", ".m2ts"}
EXT_AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".aif", ".aiff"}
EXT_IMAGEM = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
EXT_OK = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac",
          ".jpg", ".jpeg", ".png", ".webp", ".gif"}   # o que a página/app do PC abre (tipo_da do app_pc)
EXT_IMAGEM_OUTRAS = {".tif", ".tiff", ".bmp", ".psd", ".ai", ".tga", ".exr", ".dpx"}

ARQ_INFO = "importar.json"
TOL = 1.01   # tolerância de quadros pra dizer que dois clipes são o mesmo (áudio ligado, camada)


class ErroImportar(Exception):
    """Mensagem já pronta pra mostrar ao Zaza."""


# ------------------------------------------------------------------ utilidades

def nome_seguro(txt, limite=40):
    """Mesma regra do app_pc (sem acento, só letras, números, _ e -)."""
    s = unicodedata.normalize("NFD", str(txt or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_")
    return s[:limite]


def r4(x):
    return round(float(x) + 0.0, 4)


def txt(el, caminho, padrao=None):
    if el is None:
        return padrao
    v = el.findtext(caminho)
    return v.strip() if v is not None and v.strip() != "" else padrao


def num(el, caminho, padrao=None):
    v = txt(el, caminho)
    try:
        return float(v) if v is not None else padrao
    except ValueError:
        return padrao


def sim(el, caminho, padrao=True):
    v = txt(el, caminho)
    return padrao if v is None else v.upper() == "TRUE"


def fps_de(el, padrao=None):
    """<rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate> -> 29.97003 (None se não tem)."""
    if el is None:
        return padrao
    tb = num(el, "rate/timebase")
    if not tb:
        return padrao
    return tb * 1000.0 / 1001.0 if sim(el, "rate/ntsc", False) else tb


def fps_bonito(f):
    """fps que vai pro projeto: 29.97, 23.976, 59.94 ou inteiro."""
    if abs(f - round(f)) < 0.001:
        return int(round(f))
    return round(f, 3)


def ffprobe(cam):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration",
                              "-of", "json", cam], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=60).stdout
        j = json.loads(out or "{}")
    except Exception:
        return None
    st = j.get("streams", [])
    vs = [s for s in st if s.get("codec_type") == "video" and s.get("width")]
    return {"audios": sum(1 for s in st if s.get("codec_type") == "audio"),
            "largura": vs[0]["width"] if vs else 0, "altura": vs[0]["height"] if vs else 0,
            "duracao": float(j.get("format", {}).get("duration") or 0)}


# ------------------------------------------------------------------ abrir o arquivo (xml ou zip)

def _xml_de_zip(zip_cam, pasta_tmp):
    try:
        z = zipfile.ZipFile(zip_cam)
    except zipfile.BadZipFile:
        raise ErroImportar("Esse .zip está quebrado (não consegui abrir).")
    with z:
        nomes = [i for i in z.infolist() if not i.is_dir()]
        xmls = [i for i in nomes if i.filename.lower().endswith(".xml") and "__macosx" not in i.filename.lower()]
        if not xmls:
            raise ErroImportar("O zip não tem nenhum arquivo .xml dentro.")
        raiz = os.path.realpath(pasta_tmp)
        for i in nomes:  # extrai tudo com proteção contra caminho ../ ou absoluto dentro do zip
            alvo = os.path.realpath(os.path.join(pasta_tmp, i.filename))
            if not alvo.startswith(raiz + os.sep):
                continue
            os.makedirs(os.path.dirname(alvo), exist_ok=True)
            with z.open(i) as src, open(alvo, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
    cands = []
    for i in xmls:
        cam = os.path.join(pasta_tmp, i.filename)
        try:
            with open(cam, "rb") as f:
                cab = f.read(4096)
        except OSError:
            continue
        if b"<xmeml" in cab or b"<sequence" in cab:
            cands.append((i.filename.count("/"), cam))
    if not cands:
        return os.path.join(pasta_tmp, xmls[0].filename), len(xmls)
    cands.sort()
    return cands[0][1], len(cands)


def ler_raiz(cam_xml):
    try:
        arv = ET.parse(cam_xml)
    except ET.ParseError as e:
        linha = getattr(e, "position", (0, 0))[0]
        raise ErroImportar(f"Esse XML está quebrado (erro na linha {linha}). Exporta de novo do Premiere.")
    except OSError as e:
        raise ErroImportar(f"Não consegui ler o arquivo: {e}")
    raiz = arv.getroot()
    tag = raiz.tag.split("}")[-1].lower()
    if tag == "fcpxml":
        raise ErroImportar("Esse é um XML do Final Cut Pro X (fcpxml). O Zaza Edit lê o XML do Premiere / Final Cut 7: "
                           "no Premiere, Arquivo > Exportar > Final Cut Pro XML.")
    if tag != "xmeml":
        raise ErroImportar("Esse XML não é uma sequência do Premiere / Final Cut 7 (xmeml). No Premiere: selecione a "
                           "sequência e use Arquivo > Exportar > Final Cut Pro XML.")
    return raiz


# ------------------------------------------------------------------ procurar a mídia

class Busca:
    """Acha arquivo pelo caminho do XML ou pelo nome, na pasta do XML e nas pastas extras (com subpastas)."""

    def __init__(self, pastas, prof=4, limite=60000):
        self.pastas = [p for p in dict.fromkeys(os.path.abspath(p) for p in pastas if p) if os.path.isdir(p)]
        self.prof, self.limite = prof, limite
        self.indice = None

    def _indexar(self):
        self.indice = {}
        vistos = 0
        for base in self.pastas:
            base_n = base.rstrip(os.sep).count(os.sep)
            for raiz, dirs, arqs in os.walk(base):
                if raiz.count(os.sep) - base_n >= self.prof:
                    dirs[:] = []
                dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in ("node_modules", "__macosx", "$recycle.bin")]
                for a in arqs:
                    self.indice.setdefault(a.lower(), []).append(os.path.join(raiz, a))
                    vistos += 1
                if vistos > self.limite:
                    return

    def por_nome(self, nome):
        if not nome:
            return None
        if self.indice is None:
            self._indexar()
        achados = self.indice.get(os.path.basename(nome.replace("\\", "/")).lower())
        return min(achados, key=len) if achados else None


def caminho_do_pathurl(pathurl, pasta_xml):
    """file://localhost/C%3a/Users/x/a.mp4 -> C:/Users/x/a.mp4; relativo -> junto da pasta do XML."""
    if not pathurl:
        return None
    u = pathurl.strip()
    if u.lower().startswith("file:"):
        p = urllib.parse.urlparse(u)
        cam = urllib.parse.unquote(p.path)
        if re.match(r"^/[A-Za-z]:", cam):
            cam = cam[1:]
        elif p.netloc and p.netloc.lower() != "localhost":
            cam = "//" + p.netloc + cam   # caminho de rede \\servidor\pasta
    else:
        cam = urllib.parse.unquote(u)
    if re.match(r"^[A-Za-z]:[\\/]", cam) or cam.startswith("/") or cam.startswith("\\\\") or cam.startswith("//"):
        return cam
    return os.path.normpath(os.path.join(pasta_xml, cam))


# ------------------------------------------------------------------ leitura da sequência

class Arquivo:
    def __init__(self, el, pasta_xml):
        self.id = el.get("id")
        self.nome = txt(el, "name") or ""
        self.pathurl = txt(el, "pathurl")
        self.caminho = caminho_do_pathurl(self.pathurl, pasta_xml)
        base = os.path.basename((self.caminho or self.nome).replace("\\", "/"))
        self.arquivo = base or self.nome
        self.ext = os.path.splitext(self.arquivo)[1].lower()
        self.largura = num(el, "media/video/samplecharacteristics/width")
        self.altura = num(el, "media/video/samplecharacteristics/height")
        self.n_audio_xml = len(el.findall("media/audio"))
        self.canais_xml = [int(num(a, "channelcount", 0) or 0) for a in el.findall("media/audio")]
        self.tem_video_xml = el.find("media/video") is not None
        self.fps = fps_de(el)
        self.real = None      # caminho achado no disco
        self.info = None      # ffprobe
        self.chave = None     # nome da mídia no projeto
        self.destino = None   # midia/<arquivo> dentro do projeto

    @property
    def imagem(self):
        return self.ext in EXT_IMAGEM or self.ext in EXT_IMAGEM_OUTRAS

    @property
    def tipo(self):
        if self.imagem:
            return "imagem"
        if self.ext in EXT_AUDIO:
            return "audio"
        return "video"

    def chave_igual(self):
        return (self.caminho or "").replace("\\", "/").lower() or self.arquivo.lower()

    def n_audios(self):
        if self.info:
            return self.info["audios"]
        return self.n_audio_xml or (0 if self.imagem else 1)

    def faixa_do_canal(self, idx, do_zaza):
        """trackindex do XML (0 = primeiro) -> faixa de áudio do arquivo. O premiere.py do Zaza Edit numera faixa;
        o Premiere numera canal (estéreo: 1-2 = faixa 0, 3-4 = faixa 1), usando os canais que o XML lista."""
        n = self.n_audios()
        if do_zaza or idx == 0:
            return idx if idx < max(1, n) else 0
        canais = [c for c in self.canais_xml if c > 0]
        if canais and sum(canais) > len(canais):   # tem faixa com mais de 1 canal: idx é canal
            soma = 0
            for j, c in enumerate(canais):
                soma += c
                if idx < soma:
                    return j if j < max(1, n) else 0
            return 0
        return idx if idx < max(1, n) else 0

    def dims(self):
        if self.largura and self.altura:
            return float(self.largura), float(self.altura)
        if self.info and self.info["largura"]:
            return float(self.info["largura"]), float(self.info["altura"])
        return None


def filtros(el):
    """Lê os filtros do clipitem: {nome_minúsculo: {parametro: valor}} + lista de nomes, e se tinha keyframes."""
    out, nomes, chaves = {}, [], False
    for fl in el.findall("filter"):
        ef = fl.find("effect")
        if ef is None:
            continue
        if not sim(fl, "enabled", True):
            continue
        nome = (txt(ef, "name") or txt(ef, "effectid") or "").strip()
        eid = (txt(ef, "effectid") or "").strip().lower()
        k = nome.lower()
        par = {}
        for p in ef.findall("parameter"):
            pid = (txt(p, "parameterid") or txt(p, "name") or "").lower()
            v = p.find("value")
            if p.find("keyframe") is not None:
                chaves = True
                if v is None:
                    v = p.find("keyframe/value")
            if v is None:
                continue
            if len(v):
                par[pid] = {c.tag: _f(c.text) for c in v}
            else:
                par[pid] = _f(v.text)
        out[k] = par
        out.setdefault("@" + eid, par)
        nomes.append(nome)
    return out, nomes, chaves


def _f(t):
    try:
        return float((t or "").strip())
    except ValueError:
        return (t or "").strip()


# ------------------------------------------------------------------ v7.46: texto, Transform e velocidade do Premiere

VOL_ANIMADO = "volume animado (keyframes: ducking/fade feito no Premiere): cada som ficou no volume mais usado, sem a animação (o Zaza Edit abaixa a música na fala sozinho com o ducking)"
SD_REF = 486.0   # o gerador Text do FCP7/Premiere mede a fonte num quadro de 486 linhas (SD): px = size * altura / 486
FONTES_PROJETO = None


def fontes_disponiveis():
    """Famílias que o Zaza Edit desenha (fontes/fontes.css)."""
    global FONTES_PROJETO
    if FONTES_PROJETO is None:
        try:
            with open(os.path.join(RAIZ, "fontes", "fontes.css"), encoding="utf-8") as f:
                FONTES_PROJETO = set(re.findall(r'font-family:\s*"([^"]+)"', f.read()))
        except OSError:
            FONTES_PROJETO = set()
    return FONTES_PROJETO


def fonte_mais_perto(nome):
    """'Lora-Bold', 'Lora Bold', 'lora' -> 'Lora'. None se o Zaza Edit não tem."""
    if not nome:
        return None
    fs = fontes_disponiveis()
    limpo = re.sub(r"[-_ ]?(regular|bold|italic|bolditalic|black|semibold|medium|light|extrabold|heavy|mt|std|pro)$", "",
                   nome.strip(), flags=re.I)
    for cand in (nome.strip(), limpo, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", limpo)):
        for f in fs:
            if f.lower().replace(" ", "") == cand.lower().replace(" ", "").replace("-", ""):
                return f
    return None


def _ponto(v):
    """Valor de um parâmetro de ponto: <horiz>/<vert>, 'x,y' ou 'x:y'. (x, y) ou None."""
    if isinstance(v, dict):
        try:
            return float(v.get("horiz")), float(v.get("vert"))
        except (TypeError, ValueError):
            return None
    if isinstance(v, str):
        m = re.match(r"^\s*(-?[\d.]+)\s*[,:]\s*(-?[\d.]+)", v)
        if m:
            return float(m.group(1)), float(m.group(2))
    return None


def _valor(el):
    """<value> -> float, dict (ponto/cor) ou texto."""
    if el is None:
        return None
    if len(el):
        return {c.tag: (c.text or "").strip() for c in el}
    return _f(el.text)


def parametros(ef):
    """{nome/id minúsculo: {"v": valor, "kf": [(quando, valor)]}} de um <effect>."""
    out = {}
    for p in ef.findall("parameter"):
        chaves = []
        for k in p.findall("keyframe"):
            w = num(k, "when")
            if w is not None:
                chaves.append((w, _valor(k.find("value"))))
        v = _valor(p.find("value"))
        if v is None and chaves:
            v = chaves[0][1]
        d = {"v": v, "kf": chaves}
        for k in {(txt(p, "parameterid") or "").lower(), (txt(p, "name") or "").lower()} - {""}:
            out.setdefault(k, d)
    return out


def _strings_blob(b):
    """Textos dentro do 'Source Text' do Premiere (flatbuffer: uint32 tamanho + bytes UTF-8)."""
    import struct
    achados = []
    i = 0
    while i + 4 <= len(b):
        n = struct.unpack_from("<I", b, i)[0]
        if 1 <= n <= 4000 and i + 4 + n <= len(b):
            pedaco = b[i + 4:i + 4 + n]
            try:
                t = pedaco.decode("utf-8")
            except UnicodeDecodeError:
                t = None
            if t and all(c.isprintable() or c in "\r\n\t" for c in t) and t.strip():
                achados.append(t)
                i += 4 + n
                continue
        i += 1
    return achados


def texto_do_gerador(el):
    """Texto de um generatoritem/clipitem sem arquivo: gerador Text (FCP7) ou gráfico do Premiere (Source Text).
    Devolve {"texto", "fonte", "tam" (do arquivo), "estilo" (1 normal, 2 negrito...), "cor" (#rrggbb), "origem" (h, v)
    ou None, "alinhar" (1 esq, 2 meio, 3 dir), "grafico" (True = veio do Essential Graphics)} ou None."""
    for ef in el.iter("effect"):
        par = parametros(ef)
        nome = (txt(ef, "name") or txt(ef, "effectid") or "").lower()
        if "str" in par and isinstance(par["str"]["v"], (str, float)) and ("text" in nome or "título" in nome or "title" in nome or "fontname" in par):
            texto = str(par["str"]["v"] if not isinstance(par["str"]["v"], float) else txt(ef, "parameter/value"))
            cor = par.get("fontcolor", {}).get("v")
            hexa = None
            if isinstance(cor, dict):
                try:
                    hexa = "#%02x%02x%02x" % tuple(int(float(cor.get(k, 255))) for k in ("red", "green", "blue"))
                except ValueError:
                    hexa = None
            g = lambda k, d=None: par[k]["v"] if k in par and isinstance(par[k]["v"], float) else d
            return {"texto": texto.replace("\r\n", "\n").replace("\r", "\n"), "fonte": (par.get("fontname") or {}).get("v"),
                    "tam": g("fontsize", 36.0), "estilo": int(g("fontstyle", 1)), "cor": hexa,
                    "origem": _ponto((par.get("origin") or {}).get("v")), "alinhar": int(g("alignment", 2)), "grafico": False}
        st = par.get("source text")
        if st and isinstance(st["v"], str) and len(st["v"]) > 16:
            import base64
            try:
                blob = base64.b64decode(st["v"])
            except Exception:
                continue
            ss = _strings_blob(blob)
            if not ss:
                continue
            fonte = next((x for x in ss if re.match(r"^[A-Za-z][\w-]*$", x) and len(x) > 2 and x != ss[-1]), None)
            return {"texto": ss[-1].rstrip("\r\n").replace("\r\n", "\n").replace("\r", "\n"), "fonte": fonte, "tam": None,
                    "estilo": 2 if fonte and "bold" in fonte.lower() else 1, "cor": None, "origem": None, "alinhar": 2,
                    "grafico": True}
    return None


def ler_transform(el, fps_clip, ent_quadros):
    """Efeito Transform do Premiere (AE.ADBE Geometry/Geometry2) no clipe. Devolve {"escala": %, "pos": (x, y),
    "ancora": (x, y), "chaves": [(seg, escala, (x, y))], "unidade": "fração"|"centro"|"px", "rot": graus} ou None.
    Posição: fração do quadro do clipe a partir do canto (0,5 = meio), como o Premiere guarda; valor maior que 2 = px;
    com número negativo pequeno = a partir do meio (jeito do FCP)."""
    for fl in el.findall("filter"):
        ef = fl.find("effect")
        if ef is None or not sim(fl, "enabled", True):
            continue
        nome = (txt(ef, "name") or "").lower().strip()
        eid = (txt(ef, "effectid") or "").lower()
        if not (nome == "transform" or "geometry" in eid or nome == "transformar"):
            continue
        par = parametros(ef)
        esc_p = par.get("uniform scale") if isinstance((par.get("uniform scale") or {}).get("v"), float) and (par.get("uniform scale") or {}).get("v") not in (0.0, 1.0) else None
        esc_p = esc_p or par.get("scale") or par.get("scale height") or par.get("escala")
        pos_p = par.get("position") or par.get("posição") or par.get("center")
        anc_p = par.get("anchor point") or par.get("ponto de ancoragem")
        rot_p = par.get("rotation") or par.get("rotação")
        esc = esc_p["v"] if esc_p and isinstance(esc_p["v"], float) else 100.0
        pos = _ponto(pos_p["v"]) if pos_p else None
        anc = _ponto(anc_p["v"]) if anc_p else None
        rot = rot_p["v"] if rot_p and isinstance(rot_p["v"], float) else 0.0
        vals = [x for pt in (pos, anc) if pt for x in pt]
        if any(abs(x) > 2 for x in vals):
            un = "px"
        elif any(x < -0.01 for x in vals):
            un = "centro"
        else:
            un = "fração"
        tempos = sorted({w for d in (esc_p, pos_p) if d for w, _ in d["kf"]})
        chaves = []
        if len(tempos) >= 2:
            def em(d, w, padrao, conv):
                if not d or not d["kf"]:
                    return padrao
                ks = sorted(d["kf"], key=lambda k: k[0])
                antes = [k for k in ks if k[0] <= w] or ks[:1]
                depois = [k for k in ks if k[0] >= w] or ks[-1:]
                a, b = antes[-1], depois[0]
                va, vb = conv(a[1]), conv(b[1])
                if va is None or vb is None:
                    return padrao
                if b[0] == a[0]:
                    return va
                u = (w - a[0]) / (b[0] - a[0])
                return tuple(x + (y - x) * u for x, y in zip(va, vb)) if isinstance(va, tuple) else va + (vb - va) * u
            for w in tempos:
                e_ = em(esc_p, w, esc, lambda v: v if isinstance(v, float) else None)
                p_ = em(pos_p, w, pos, _ponto)
                chaves.append(((w - ent_quadros) / fps_clip, e_, p_))
        return {"escala": esc, "pos": pos, "ancora": anc, "rot": rot, "chaves": chaves, "unidade": un}
    return None


def velocidade_de(el):
    """Time Remap (Speed/Duration do Premiere): (velocidade 1 = normal, ré?, mistura de quadros?) ou None."""
    for fl in el.findall("filter"):
        ef = fl.find("effect")
        if ef is None:
            continue
        if (txt(ef, "effectid") or "").lower() != "timeremap" and "time remap" not in (txt(ef, "name") or "").lower():
            continue
        par = parametros(ef)
        v = (par.get("speed") or {}).get("v")
        if not isinstance(v, float) or v == 0:
            return None
        re_ = str((par.get("reverse") or {}).get("v") or "").upper() == "TRUE" or v < 0
        mist = str((par.get("frameblending") or {}).get("v") or "").upper() == "TRUE"
        return abs(v) / 100.0, re_, mist
    return None


class Clip:
    def __init__(self, el, trilha, tipo, idx, seq_fps, arquivos, itens, pos):
        self.el = el
        self.id = el.get("id") or f"_{tipo}{trilha}_{idx}"
        self.nome = txt(el, "name") or ""
        self.trilha, self.tipo = trilha, tipo
        self.ligado = sim(el, "enabled", True)
        fel = el.find("file")
        self.arq = None
        if fel is not None:
            self.arq = arquivos.get(fel.get("id")) if fel.get("id") in arquivos else None
        self.aninhado = el.find("sequence") is not None
        self.gerador = el.tag == "generatoritem" or (fel is None and not self.aninhado)
        cf = fps_de(el, None) or seq_fps
        self.fps_clip = cf
        ini, fim = num(el, "start", 0), num(el, "end", 0)
        ent, sai = num(el, "in", 0), num(el, "out", 0)
        cab = itens[pos - 1] if pos > 0 and itens[pos - 1].tag == "transitionitem" else None
        cauda = itens[pos + 1] if pos + 1 < len(itens) and itens[pos + 1].tag == "transitionitem" else None
        self.pela_transicao = ini == -1 or fim == -1   # in/out incluem a sobra da transição: não dá pra medir velocidade
        if ini == -1 and cab is not None:   # clipe começa dentro de uma transição: o corte é o ponto dela
            corte = corte_transicao(cab)
            ent += (corte - num(cab, "start", corte)) * cf / seq_fps
            ini = corte
        if fim == -1 and cauda is not None:
            fim = corte_transicao(cauda)
        if fim == -1:
            fim = ini + (sai - ent) * seq_fps / cf
        self.ini_f, self.fim_f = ini, fim
        self.ini = ini / seq_fps
        self.fim = fim / seq_fps
        self.de = ent / cf
        self.dur_src = (sai - ent) / cf
        # v7.46: velocidade (Time Remap). in/out podem vir no tempo do arquivo (out-in = duração x velocidade) ou
        # no tempo já mudado (out-in = duração na timeline): aí o começo no arquivo é in x velocidade.
        self.vel, self.re, self.mistura = 1.0, False, False
        vr = velocidade_de(el) if tipo == "video" or el.find("file") is not None else None
        dur_tl = (fim - ini) / seq_fps
        if vr:
            self.vel, self.re, self.mistura = vr
            if abs(self.vel - 1) > 1e-4 and dur_tl > 0 and abs(self.dur_src - dur_tl) * cf <= 1.01:
                self.de = ent / cf * self.vel
                self.dur_src = dur_tl * self.vel
        elif dur_tl > 0 and not self.pela_transicao and abs(self.dur_src - dur_tl) * seq_fps > 1.5:
            self.vel = self.dur_src / dur_tl   # sem Time Remap, mas o pedaço do arquivo não cabe no tempo: velocidade
        self.ent_quadros = ent
        st = el.find("sourcetrack")
        self.faixa = int(num(st, "trackindex", 1) or 1) - 1 if st is not None else 0
        self.f, self.f_nomes, self.chaves = filtros(el)
        self.links = [txt(l, "linkclipref") for l in el.findall("link") if txt(l, "linkclipref")]
        self.texto = texto_do_gerador(el) if (self.gerador or el.find("file") is None) and not self.aninhado else None
        self.tf = ler_transform(el, cf, ent)
        if self.tf:   # Transform tem keyframes próprios; os de Basic Motion continuam contando em self.chaves
            self.chaves = any(p.find("keyframe") is not None for fl in el.findall("filter") for ef in fl.findall("effect")
                              if (txt(ef, "name") or "").lower().strip() not in ("transform", "transformar")
                              and "geometry" not in (txt(ef, "effectid") or "").lower() for p in ef.findall("parameter"))

    @property
    def dur(self):
        return self.fim - self.ini

    def nivel(self):
        """Audio Levels: ganho linear (1 = 0 dB). Valor negativo = veio em dB.
        v7.46: com keyframes (ducking/fade feito no Premiere) vale o nível mais usado (a mediana), não o primeiro."""
        par = self.f.get("audio levels") or self.f.get("@audiolevels")
        if not par:
            return 1.0
        v = par.get("level")
        for fl in self.el.findall("filter"):
            ef = fl.find("effect")
            if ef is None or "level" not in (txt(ef, "name") or txt(ef, "effectid") or "").lower():
                continue
            ks = sorted(_f(k.findtext("value")) for pp in ef.findall("parameter") for k in pp.findall("keyframe"))
            ks = [x for x in ks if isinstance(x, float)]
            if ks:
                v = ks[len(ks) // 2]
            break
        if not isinstance(v, float):
            return 1.0
        return 10 ** (v / 20) if v < 0 else v

    def movimento(self):
        """(escala em fração, centro x, centro y em fração a partir do meio, rotação) do Basic Motion."""
        par = self.f.get("basic motion") or self.f.get("@basic") or self.f.get("motion") or {}
        esc = par.get("scale", 100.0)
        esc = esc if isinstance(esc, float) else 100.0
        c = par.get("center") or {}
        h = c.get("horiz", 0.0) if isinstance(c, dict) else 0.0
        v = c.get("vert", 0.0) if isinstance(c, dict) else 0.0
        rot = par.get("rotation", 0.0)
        return esc / 100.0, (h if isinstance(h, float) else 0.0), (v if isinstance(v, float) else 0.0), (rot if isinstance(rot, float) else 0.0)

    def tem_movimento(self):
        return bool(self.f.get("basic motion") or self.f.get("@basic") or self.f.get("motion"))

    def recorte(self):
        par = self.f.get("crop") or self.f.get("@crop")
        if not par:
            return None
        g = lambda k: float(par.get(k, 0.0)) if isinstance(par.get(k, 0.0), float) else 0.0
        r = (g("left"), g("right"), g("top"), g("bottom"))
        return r if any(x > 0.01 for x in r) else None

    def espelhado(self):
        return any(k in self.f for k in ("horizontal flip", "@horizontal flip", "@hflip", "flip horizontal"))

    def borrado(self):
        return any("blur" in k for k in self.f)

    def opacidade(self):
        par = self.f.get("opacity") or self.f.get("@opacity")
        v = (par or {}).get("opacity")
        return v if isinstance(v, float) else 100.0

    def mesmo_que(self, o, fps):
        """Mesmo arquivo, mesmo lugar na timeline e mesmo ponto de entrada (camada ou som ligado)."""
        if not (self.arq and o.arq) or self.arq.chave_igual() != o.arq.chave_igual():
            return False
        return (abs(self.ini - o.ini) * fps <= TOL and abs(self.fim - o.fim) * fps <= TOL
                and abs(self.de - o.de) * fps <= TOL)


def corte_transicao(tr):
    a = num(tr, "start", 0)
    b = num(tr, "end", a)
    al = (txt(tr, "alignment") or "center").lower()
    if al in ("end", "end-black"):
        return b
    if al in ("start", "start-black"):
        return a
    return int((a + b) / 2)


TRANSICOES = [  # nome do Premiere (minúsculo, contém) -> tipo do Zaza Edit
    ("dip to black", "escurecer"), ("fade to black", "escurecer"), ("dip to white", "flash"),
    ("cross dissolve", "dissolver"), ("dissolve", "dissolver"), ("cross fade", "dissolver"), ("morph", "dissolver"),
    ("push", "chicote"), ("slide", "chicote"), ("whip", "chicote"), ("swipe", "chicote"),
    ("zoom", "zoom"), ("blur", "desfoque"), ("glitch", "glitch"), ("flash", "flash"),
]


def tipo_transicao(nome):
    n = (nome or "").lower()
    for k, t in TRANSICOES:
        if k in n:
            return t, True
    return "dissolver", False


def escolher_sequencia(raiz):
    seqs = list(raiz.findall("sequence")) + [s for s in raiz.iter("sequence") if s not in raiz.findall("sequence")]
    # só as de cima (as que estão dentro de clipitem são aninhadas)
    aninhadas = {id(s) for ci in raiz.iter("clipitem") for s in ci.findall("sequence")}
    seqs = [s for s in seqs if id(s) not in aninhadas and s.find("media") is not None]
    if not seqs:
        raise ErroImportar("O XML não tem nenhuma sequência. No Premiere, selecione a sequência na janela Projeto e use "
                           "Arquivo > Exportar > Final Cut Pro XML.")
    return seqs[0], len(seqs)


# ------------------------------------------------------------------ montar o projeto

def importar_raiz(raiz, pasta_xml, busca, avisos, nome_arquivo=""):
    seq, n_seq = escolher_sequencia(raiz)
    nome_seq = txt(seq, "name") or os.path.splitext(nome_arquivo)[0] or "importado"
    if n_seq > 1:
        avisos.append(f"O XML tinha {n_seq} sequências: importei só a primeira ({nome_seq}).")
    F = fps_de(seq) or fps_de(seq.find("media/video/format/samplecharacteristics")) or 30.0
    W = num(seq, "media/video/format/samplecharacteristics/width")
    H = num(seq, "media/video/format/samplecharacteristics/height")

    # arquivos por id (o <file id="x"/> vazio aponta pro primeiro que tem conteúdo)
    arquivos = {}
    for fe in raiz.iter("file"):
        fid = fe.get("id")
        if fid and len(fe) and fid not in arquivos:
            arquivos[fid] = Arquivo(fe, pasta_xml)
    sem_id = 0
    for fe in raiz.iter("file"):
        if not fe.get("id") and len(fe):
            sem_id += 1
            fe.set("id", f"_sem_id_{sem_id}")
            arquivos[fe.get("id")] = Arquivo(fe, pasta_xml)

    media = seq.find("media")
    v_trilhas, a_trilhas = [], []
    for tipo, lista in (("video", v_trilhas), ("audio", a_trilhas)):
        bloco = media.find(tipo) if media is not None else None
        if bloco is None:
            continue
        for k, tr in enumerate(bloco.findall("track")):
            if tipo == "audio" and tr.get("currentExplodedTrackIndex", "0") != "0" and tr.get("totalExplodedTrackCount", "1") != "1":
                continue   # Premiere exporta trilha estéreo como 2 (um canal em cada): a 2ª é o mesmo som
            itens = [e for e in tr if e.tag in ("clipitem", "generatoritem", "transitionitem")]
            clips = []
            for pos, e in enumerate(itens):
                if e.tag == "transitionitem":
                    continue
                clips.append(Clip(e, k, tipo, pos, F, arquivos, itens, pos))
            trans = [e for e in itens if e.tag == "transitionitem"]
            lista.append({"k": k, "ligada": sim(tr, "enabled", True), "clips": clips, "trans": trans})

    todos = [c for t in v_trilhas + a_trilhas for c in t["clips"]]
    if not any(c.arq for c in todos):
        raise ErroImportar("A sequência do XML está vazia (nenhum clipe com arquivo).")

    # XML do próprio Zaza Edit (premiere.py)? Marcador "Leia" + nomes T01/sfx:/leg:
    leia = None
    for m in seq.findall("marker"):
        if (txt(m, "name") or "").lower() == "leia":
            leia = txt(m, "comment") or ""
    do_zaza = bool(leia and leia.startswith("Não veio no XML")) or any(re.match(r"^T\d{2} ", c.nome) for c in v_trilhas[0]["clips"]) if v_trilhas else False

    # acha a mídia no disco
    for a in arquivos.values():
        if a.caminho and os.path.isfile(a.caminho):
            a.real = a.caminho
        else:
            a.real = busca.por_nome(a.arquivo) or (busca.por_nome(a.nome) if a.nome and a.nome != a.arquivo else None)
        if a.real:
            a.info = ffprobe(a.real)
    if not (W and H):
        d = next((a.dims() for c in (v_trilhas[0]["clips"] if v_trilhas else []) for a in [c.arq] if a and a.dims()), None)
        W, H = d if d else (1920, 1080)
        avisos.append(f"O XML não dizia o tamanho da sequência: usei {int(W)}x{int(H)}.")
    W, H = int(round(W)), int(round(H))

    p = {"nome": "", "formato": {"largura": W, "altura": H, "fps": fps_bonito(F)}, "midia": {},
         "trechos": [], "legendas": [], "sfx": [], "sobre": [], "estilo": {}}
    if W > H:
        p["estilo"] = {"legenda": {"y": 900, "largura": 1500}}  # igual ao Novo projeto horizontal do app

    usados = {}   # chave do arquivo -> Arquivo usado no projeto

    def midia_de(a):
        k = a.chave_igual()
        if k in usados:
            return usados[k].chave
        base = nome_seguro(os.path.splitext(a.arquivo)[0], 30) or "midia"
        n, j = base, 2
        while n in p["midia"]:
            n = f"{base}_{j}"
            j += 1
        a.chave = n
        ext = a.ext if a.ext else ".mp4"
        arq_rel = f"midia/{n}{ext}"
        p["midia"][n] = arq_rel
        a.destino = arq_rel
        usados[k] = a
        return n

    fora = {}   # o que não veio: texto -> contagem

    def nao_veio(t):
        fora[t] = fora.get(t, 0) + 1

    def tempo(s):
        return f"{s:.2f}s".replace(".", ",")

    # ---------------- V1: trechos
    trilhas_v = [t for t in v_trilhas if t["ligada"]]
    for t in v_trilhas:
        if not t["ligada"] and not all("REFER" in c.nome.upper() for c in t["clips"]):
            nao_veio(f"trilha de vídeo V{t['k'] + 1} desligada (ficou de fora)")
    if not trilhas_v or not any(c.arq and c.ligado for c in trilhas_v[0]["clips"]):
        # sem V1 com arquivo: a primeira trilha com clipe vira a base
        trilhas_v = [t for t in trilhas_v if any(c.arq for c in t["clips"])]
    base = trilhas_v[0] if trilhas_v else {"clips": [], "trans": [], "k": 0}
    v1 = []
    textos_ger = []   # (trilha ordinal, clip) com texto do Premiere
    for c in base["clips"]:
        if not c.ligado:
            if "REFER" not in c.nome.upper():
                nao_veio(f"clipe desligado em V{base['k'] + 1}: {c.nome or '?'} em {tempo(c.ini)}")
            continue
        if c.aninhado:
            nao_veio(f"sequência aninhada (nest) {c.nome!r} em {tempo(c.ini)}: ficou um vazio no lugar")
            continue
        if c.texto:   # v7.46: texto do Premiere vira texto do Zaza Edit
            textos_ger.append((0, c))
            continue
        if c.gerador or not c.arq:
            nao_veio(f"gráfico do Premiere {c.nome!r} em {tempo(c.ini)} (não é texto; o XML não traz o desenho)")
            continue
        if c.dur <= 0.5 / F:
            continue
        v1.append(c)
    v1.sort(key=lambda c: c.ini)

    # camadas do mesmo trecho em outras trilhas (borrado = fundo + clipe; OmeTV = uma trilha por câmera)
    camadas = {c.id: [c] for c in v1}
    resto_v = []   # (trilha ordinal, clip) que vão virar clipe por cima
    textos_zaza = []
    for ordv, t in enumerate(trilhas_v[1:], start=1):
        for c in t["clips"]:
            if not c.ligado:
                if "REFER" not in c.nome.upper():
                    nao_veio(f"clipe desligado em V{t['k'] + 1}: {c.nome or '?'} em {tempo(c.ini)}")
                continue
            caminho_png = (c.arq.pathurl or "") if c.arq else ""
            if do_zaza and (re.match(r"^(leg|balão|balao): ", c.nome) or
                            re.search(r"(^|/)textos/(leg|balao)_\d+\.png$", urllib.parse.unquote(caminho_png).replace("\\", "/"))):
                textos_zaza.append(c)
                continue
            if c.aninhado:   # v7.46: os clipes de dentro viram clipes por cima no tempo certo (mascote aninhado)
                dentro = abrir_aninhada(c, F, arquivos)
                if not dentro:
                    nao_veio(f"sequência aninhada (nest) {c.nome!r} em {tempo(c.ini)}")
                for j, ci in dentro:
                    if ci.texto:
                        textos_ger.append((ordv + j / 100, ci))
                    elif ci.arq and ci.ligado:
                        resto_v.append((ordv + j / 100, ci))
                if dentro and (c.chaves or (c.tem_movimento() and (abs(c.movimento()[0] - 1) > 0.002 or any(abs(x) > 0.002 for x in c.movimento()[1:3])))):
                    nao_veio(f"movimento da sequência aninhada {c.nome!r} em {tempo(c.ini)} (vale só pro que veio do Zaza Edit: lá volta como flutuar)")
                continue
            if c.texto:
                textos_ger.append((ordv, c))
                continue
            if c.gerador or not c.arq:
                nao_veio(f"gráfico do Premiere {c.nome!r} em {tempo(c.ini)} (não é texto; o XML não traz o desenho)")
                continue
            dono = next((b for b in v1 if b.mesmo_que(c, F)), None)
            if dono is None:   # v7.46: cena com fundo borrado aparada só numa das trilhas: mesmo arquivo, mesmo ponto
                dono = next((b for b in v1 if len(camadas[b.id]) == 1 and b.borrado() != c.borrado()
                             and b.arq and c.arq and b.arq.chave_igual() == c.arq.chave_igual()
                             and abs((b.de - b.ini * b.vel) - (c.de - c.ini * c.vel)) * F <= 2.01 and abs(b.vel - c.vel) < 1e-3
                             and min(b.fim, c.fim) - max(b.ini, c.ini) >= 0.8 * max(b.dur, c.dur)), None)
                if dono is not None and (abs(dono.ini - c.ini) * F > TOL or abs(dono.fim - c.fim) * F > TOL):
                    nao_veio(f"fundo borrado e clipe da frente com cortes diferentes em {tempo(dono.ini)}: valeu o corte do V{base['k'] + 1}")
            if dono is not None:
                camadas[dono.id].append(c)
            else:
                resto_v.append((ordv, c))

    # marcador Leia: T01/T02 do nome do clipe -> trecho
    rotulo = {}
    for c in v1:
        m = re.match(r"^T(\d{2,}) ", c.nome)
        if m and not c.nome.endswith(" congelado"):
            rotulo.setdefault(int(m.group(1)), c.id)

    # áudio: separa o que é som de trecho / de clipe por cima e o resto (efeitos)
    trilhas_a = [t for t in a_trilhas if t["ligada"]]
    for t in a_trilhas:
        if not t["ligada"] and not all("REFER" in c.nome.upper() for c in t["clips"]):
            nao_veio(f"trilha de áudio A{t['k'] + 1} desligada (ficou de fora)")
    clips_a = []
    for t in trilhas_a:
        for c in t["clips"]:
            if not c.ligado:
                if "REFER" not in c.nome.upper():
                    nao_veio(f"som desligado em A{t['k'] + 1}: {c.nome or '?'} em {tempo(c.ini)}")
                continue
            if not c.arq:
                continue
            clips_a.append(c)
        for tr in t["trans"]:
            ef = (txt(tr, "effect/name") or "").lower()
            if do_zaza and (txt(tr, "alignment") or "") == "end-black":
                continue   # fade de 1 s da música do premiere.py: o aviso da música já fala dele
            if "cross fade" in ef or "fade" in ef or "power" in ef or "gain" in ef:
                nao_veio("fade de áudio (Cross Fade/Constant Power) nas pontas do som")
            else:
                nao_veio(f"transição de áudio {txt(tr, 'effect/name')!r}")

    def som_de(alvo, c):
        if do_zaza and c.nome.startswith(("sfx: ", "música: ")):
            return False
        ligado = alvo.id in c.links
        return alvo.mesmo_que(c, F) or (ligado and abs(alvo.ini - c.ini) * F <= TOL and abs(alvo.fim - c.fim) * F <= TOL)

    som_trecho = {c.id: [] for c in v1}
    sobra_a = []
    for c in clips_a:
        dono = next((b for b in v1 if som_de(b, c)), None)
        if dono is not None:
            som_trecho[dono.id].append(c)
        else:
            sobra_a.append(c)

    # ---------------- trechos
    fim_ant = 0.0
    trechos = []   # (trecho dict, clip base)
    for c in v1:
        a = c.arq
        if trechos and c.nome.endswith(" congelado") and re.match(r"^T\d+ ", c.nome) and a.arquivo.startswith("congelado_T"):
            t_ant = trechos[-1][0]
            t_ant["congelar"] = {"dur": r4(c.dur)}
            fim_ant = max(fim_ant, c.fim)
            continue
        n = midia_de(a)
        t = {"midia": n}
        if a.imagem:
            t["duracao"] = r4(c.dur)
        else:
            t["de"] = r4(c.de)
            t["ate"] = r4(c.de + c.dur * c.vel)
            if abs(c.vel - 1) > 1e-3:   # v7.46: Speed/Duration do Premiere
                t["velocidade"] = round(c.vel, 5)
                if c.mistura and c.vel < 1:
                    t["interpolar"] = True
            if c.re:
                nao_veio(f"clipe de trás pra frente (Reverse Speed) em {a.arquivo} ({tempo(c.ini)}): ficou pra frente")
        vazio = c.ini - fim_ant
        if vazio * F > 0.5:
            t["antes"] = r4(vazio)
        elif vazio * F < -0.5 and trechos:
            nao_veio(f"clipes encavalados no V1 em {tempo(c.ini)} (o Zaza Edit põe um depois do outro)")
        fim_ant = max(fim_ant, c.fim)
        geometria_trecho(t, camadas[c.id], a, W, H, p, avisos, nao_veio, resto_v, tempo)
        # som
        sons = som_trecho[c.id]
        if a.tipo != "imagem":
            if not sons:
                t["mudo"] = True
            else:
                vistos, faixas = set(), []
                for s in sorted(sons, key=lambda s: s.faixa):
                    fx = a.faixa_do_canal(s.faixa, do_zaza)
                    if fx in vistos:
                        continue
                    vistos.add(fx)
                    faixas.append({"faixa": fx, "volume": r4(s.nivel())})
                if len(faixas) == 1 and faixas[0]["faixa"] == 0:
                    if abs(faixas[0]["volume"] - 1) > 0.001:
                        t["volume"] = faixas[0]["volume"]
                else:
                    for fx in faixas:
                        if abs(fx["volume"] - 1) <= 0.001:
                            del fx["volume"]
                    t["faixas"] = faixas
                if any(s.chaves for s in sons):
                    nao_veio(VOL_ANIMADO)
        t["_clip"] = c
        trechos.append((t, c))
    # transições do V1
    inis = [(c.ini_f, t) for t, c in trechos]
    for tr in base.get("trans", []):
        nome_t = txt(tr, "effect/name") or txt(tr, "effect/effectid") or "transição"
        a0, b0 = num(tr, "start", 0), num(tr, "end", 0)
        al = (txt(tr, "alignment") or "center").lower()
        dur = r4((b0 - a0) / F)
        tipo, conhecido = tipo_transicao(nome_t)
        if al == "end-black":
            nao_veio(f"transição {nome_t!r} saindo pro preto em {tempo(b0 / F)} (no Zaza Edit a transição é na entrada do trecho)")
            continue
        corte = a0 if al == "start-black" else corte_transicao(tr)
        alvo = next((t for f0, t in inis if abs(f0 - corte) <= max(1.01, (b0 - a0) / 2 + 1)), None)
        if alvo is None:
            nao_veio(f"transição {nome_t!r} em {tempo(corte / F)} (não achei o corte)")
            continue
        primeiro = alvo is trechos[0][0] if trechos else False
        if al == "start-black" or primeiro:
            if tipo in ("dissolver", "escurecer"):
                tipo = "escurecer"   # do preto pro 1º clipe
            elif primeiro:
                nao_veio(f"transição {nome_t!r} no começo do vídeo (no 1º trecho só escurecer vale)")
                continue
        if alvo.get("antes"):
            nao_veio(f"transição {nome_t!r} em {tempo(corte / F)} depois de um vazio (o Zaza Edit ignora transição após vazio)")
        alvo["transicao"] = {"tipo": tipo, "dur": dur}
        if not conhecido:
            nao_veio(f"transição {nome_t!r} não existe no Zaza Edit: virou dissolver")

    # ---------------- clipes por cima
    trilha_ord = sorted({o for o, _ in resto_v})
    pista_de = {o: j for j, o in enumerate(trilha_ord)}
    sobre_clip = []
    for ordv, c in resto_v:
        a = c.arq
        n = midia_de(a)
        o = {"midia": n, "em": r4(c.ini)}
        if a.imagem:
            o["duracao"] = r4(c.dur)
        else:
            o["de"] = r4(c.de)
            o["ate"] = r4(c.de + c.dur * c.vel)
            if abs(c.vel - 1) > 1e-3:
                o["velocidade"] = round(c.vel, 5)
                if c.mistura and c.vel < 1:
                    o["interpolar"] = True
        if c.tf:
            nao_veio(f"efeito Transform no clipe por cima {a.arquivo} em {tempo(c.ini)}: só o Movimento (Motion) do Premiere vale no clipe por cima")
        esc, h, v, rot = c.movimento()
        d = a.dims() or (W, H)
        larg = d[0] * esc
        alt = d[1] * esc
        cx, cy = W / 2 + h * W, H / 2 + v * H
        o["largura"] = int(round(larg))
        o["x"] = int(round(cx - larg / 2))
        o["y"] = int(round(cy - alt / 2))
        if not a.dims():
            nao_veio(f"tamanho de {a.arquivo} desconhecido (mídia faltando): posição do clipe por cima aproximada")
        if c.espelhado():
            o["espelhar"] = True
        if abs(rot) > 0.01:
            nao_veio(f"rotação ({rot:.0f}°) de {a.arquivo} em {tempo(c.ini)}")
        if c.recorte():
            nao_veio(f"recorte (Crop) de {a.arquivo} em {tempo(c.ini)}: veio inteiro")
        if c.opacidade() < 99.5:
            nao_veio(f"opacidade {c.opacidade():.0f}% de {a.arquivo} em {tempo(c.ini)}")
        if c.chaves:
            nao_veio(f"animação (keyframes) em {a.arquivo} em {tempo(c.ini)}: ficou o primeiro valor")
        pista = pista_de[ordv]
        if pista:
            o["pista"] = pista
        if a.tipo == "video":
            sons = [s for s in sobra_a if som_de(c, s)]
            if sons:
                o["volume"] = r4(sons[0].nivel())
                if abs(o["volume"] - 1) <= 0.001:
                    del o["volume"]
                fx = a.faixa_do_canal(sons[0].faixa, do_zaza)
                if fx:
                    o["faixas"] = [{"faixa": fx}]
                for s in sons:
                    sobra_a.remove(s)
            else:
                o["mudo"] = True
        sobre_clip.append((o, c))
    p["sobre"] = [o for o, _ in sorted(sobre_clip, key=lambda x: (x[0].get("pista", 0), x[0]["em"]))]
    acomodar(p["sobre"], lambda o: (o["em"], o["em"] + (o.get("duracao") or (o["ate"] - o.get("de", 0)) / o.get("velocidade", 1))))

    # ---------------- v7.46: textos do Premiere (gerador Text / Essential Graphics) -> textos livres
    p["_textos_ger"] = textos_premiere(textos_ger, W, H, nao_veio, tempo)

    # ---------------- efeitos sonoros (tudo que não é som de trecho/clipe por cima)
    total = trechos_total(p, trechos)
    ord_a = sorted({c.trilha for c in sobra_a})
    pista_a = {k: j for j, k in enumerate(ord_a)}
    midias_trecho = {t["midia"] for t, _ in trechos}
    sfx = []
    for c in sorted(sobra_a, key=lambda c: (pista_a[c.trilha], c.ini)):
        a = c.arq
        n = midia_de(a)
        s = {"midia": n, "em": r4(c.ini)}
        if c.de > 0.0005:
            s["inicio"] = r4(c.de)
        s["duracao"] = r4(c.dur)
        vol = r4(c.nivel())
        if abs(vol - 1) > 0.001:
            s["volume"] = vol
        fx = a.faixa_do_canal(c.faixa, do_zaza) if a.info else c.faixa  # mídia faltando: confere quando apontar a pasta
        if fx:
            s["faixa"] = fx
        if pista_a[c.trilha]:
            s["pista"] = pista_a[c.trilha]
        voz = re.search(r"(^|[\s_:-])(voz|narra|narração|narracao|voice|vo|fala|dialogo|diálogo)([\s_:\d-]|$)", c.nome.lower())
        if (n in midias_trecho and a.tipo == "video") or voz or (a.tipo == "video" and not do_zaza):
            s["fala"] = True
        if c.chaves:
            nao_veio(VOL_ANIMADO)
        if do_zaza and c.nome.startswith("música: ") and total and c.fim >= total - 1 / F:
            nao_veio("fade de 1 s no fim da música (o render fazia; agora é um efeito sonoro normal)")
        if total and c.fim > total + 0.5 / F:
            nao_veio(f"som {a.arquivo} passa do fim do vídeo ({tempo(total)}): o fim fica cortado")
        sfx.append(s)
    acomodar(sfx, lambda s: (s["em"], s["em"] + s["duracao"]))
    p["sfx"] = sfx

    # áudio desvinculado (v7.25) que veio do próprio Zaza Edit: trecho mudo + sfx do mesmo pedaço = par com vinculo
    for t, c in trechos:
        if not t.get("mudo"):
            continue
        ini = c.ini
        for s in sfx:
            if s.get("vinculo") or s["midia"] != t["midia"] or not s.get("fala"):
                continue
            if (abs(s["em"] - ini) * F <= TOL and abs(s.get("inicio", 0) - t.get("de", 0)) * F <= TOL
                    and abs(s["duracao"] - (t.get("ate", 0) - t.get("de", 0))) * F <= TOL):
                vid = uuid.uuid4().hex[:8]
                t["vinculo"] = s["vinculo"] = vid
                if s.get("faixa"):
                    t.setdefault("faixas", [{"faixa": s["faixa"]}])

    # ---------------- XML do Zaza Edit: legendas (srt), balão, e o que o marcador Leia lista
    p["trechos"] = [t for t, _ in trechos]
    if not do_zaza and (sfx or any(not o.get("mudo") for o in p["sobre"])):
        p["ducking"] = False   # o Premiere toca com volume fixo; o ducking do Zaza Edit abaixaria música/efeitos na fala
        nao_veio("ducking desligado pra soar igual ao XML: música e efeitos ficam no volume fixo, não abaixam sozinhos na fala")
    if do_zaza:
        if (leia or "").startswith("Não veio no XML"):   # v7.46: marcador "Leia" de outro gerador não é lista do premiere.py
            restaurar_leia(p, leia or "", rotulo, trechos, avisos, nao_veio)
        balao = next((c for c in textos_zaza if c.nome.startswith(("balão: ", "balao: "))), None)
        if balao:
            texto = balao.nome.split(": ", 1)[1]
            p["balao"] = {"texto": texto, "de": r4(balao.ini), "ate": r4(balao.fim)}
            if len(balao.nome) >= 80:
                nao_veio("texto do balão pode ter vindo cortado (o nome do clipe tem limite de 80 letras)")
        if textos_zaza:
            nao_veio("estilo das legendas e do balão (fonte, tamanho, cor, altura) voltou no padrão: o XML só tem a imagem")
    for t in p["trechos"]:
        t.pop("_clip", None)
    return p, nome_seq, textos_zaza, do_zaza, usados, fora


def abrir_aninhada(c, F, arquivos):
    """Clipes de vídeo de dentro de uma sequência aninhada, com os tempos da sequência de fora (só o pedaço que
    aparece: in/out do clipe aninhado). Devolve [(trilha de dentro, Clip)]."""
    seq = c.el.find("sequence")
    out = []
    bloco = seq.find("media/video") if seq is not None else None
    if bloco is None:
        return out
    desloc = c.ini - c.de   # 0 da sequência de dentro, no tempo de fora
    for j, tr in enumerate(bloco.findall("track")):
        if not sim(tr, "enabled", True):
            continue
        itens = [e for e in tr if e.tag in ("clipitem", "generatoritem", "transitionitem")]
        for pos, e in enumerate(itens):
            if e.tag == "transitionitem":
                continue
            ci = Clip(e, c.trilha, "video", pos, F, arquivos, itens, pos)
            a, b = max(ci.ini + desloc, c.ini), min(ci.fim + desloc, c.fim)
            if b - a <= 0.5 / F:
                continue
            corte = a - (ci.ini + desloc)
            ci.de += corte * ci.vel
            ci.ini, ci.fim = a, b
            ci.ini_f, ci.fim_f = a * F, b * F
            out.append((j, ci))
    return out


def textos_premiere(textos_ger, W, H, nao_veio, tempo):
    """Clipes de texto do Premiere -> legendas 'livres' do Zaza Edit: o meio do texto no mesmo ponto, mesma fonte
    (ou a mais parecida), tamanho e cor; contorno preto (o estilo dos textos do canal). Uma faixa T por trilha."""
    ords = sorted({o for o, _ in textos_ger})
    pista_de = {o: j for j, o in enumerate(ords)}
    out = []
    sem_fonte = {}
    for ordv, c in sorted(textos_ger, key=lambda x: (x[0], x[1].ini)):
        tx = c.texto
        if not tx["texto"].strip() or c.dur <= 0:
            continue
        esc, h, v, _ = c.movimento() if c.tem_movimento() else (1.0, 0.0, 0.0, 0.0)
        tam = (tx["tam"] or 0) * H / SD_REF if tx["tam"] else 0.075 * H   # gráfico sem tamanho legível: ~81 px em 1080
        tam *= esc
        ox, oy = tx["origem"] or (0.0, 0.0)
        cx = W / 2 + (ox + h) * W
        cy = H / 2 + (oy + v) * H
        fonte = fonte_mais_perto(tx["fonte"])
        if tx["fonte"] and not fonte:
            sem_fonte[tx["fonte"]] = sem_fonte.get(tx["fonte"], 0) + 1
        est = {"livre": True, "x": int(round(cx)), "y": int(round(cy)), "tam_en": int(round(tam)),
               "fonte_en": fonte or "Montserrat", "cor_en": tx["cor"] or "#ffffff",
               "contorno_en": max(2, int(round(tam * 0.08)))}
        if tx["estilo"] in (1, 3):
            est["peso_en"] = 400
        l = {"de": r4(c.ini), "ate": r4(c.fim), "en": tx["texto"], "pt": "", "estilo": est}
        if pista_de[ordv]:
            l["pista"] = pista_de[ordv]
        if c.ligado is False:
            l["desativado"] = True
        if tx["grafico"] and not tx["tam"]:
            nao_veio(f"texto do Essential Graphics {tx['texto'][:30]!r} em {tempo(c.ini)}: tamanho e lugar não vêm no XML (ficou no meio, ~{int(round(tam))} px)")
        if tx["alinhar"] in (1, 3):
            nao_veio(f"texto {tx['texto'][:30]!r} em {tempo(c.ini)} alinhado à {'esquerda' if tx['alinhar'] == 1 else 'direita'}: ficou centralizado no mesmo ponto")
        out.append(l)
    for f_, n in sem_fonte.items():
        nao_veio(f"fonte {f_!r} não tem no Zaza Edit: usei Montserrat ({n} texto{'s' if n > 1 else ''})")
    acomodar(out, lambda l: (l["de"], l["ate"]))
    return out


def trechos_total(p, trechos):
    tot = 0.0
    for t, c in trechos:
        tot = max(tot, c.fim + (t.get("congelar") or {}).get("dur", 0))
    return tot


def acomodar(lista, iv):
    """Mantém a pista de cada item e sobe pra próxima livre se encavalar (como a página faz)."""
    ocup = {}
    for o in lista:
        a, b = iv(o)
        k = o.get("pista", 0)
        while any(min(b, y) - max(a, x) > 0.001 for x, y in ocup.get(k, [])):
            k += 1
        ocup.setdefault(k, []).append((a, b))
        if k:
            o["pista"] = k
        else:
            o.pop("pista", None)
    usadas = sorted({o.get("pista", 0) for o in lista})
    novo = {k: j for j, k in enumerate(usadas)}
    for o in lista:
        j = novo[o.get("pista", 0)]
        if j:
            o["pista"] = j
        else:
            o.pop("pista", None)


def geometria_trecho(t, lay, a, W, H, p, avisos, nao_veio, resto_v, tempo):
    """Escala/Centro/Crop/Blur das camadas do trecho -> zoom, foco, encaixe, empilhar (OmeTV), espelhar."""
    c0 = lay[0]
    d = a.dims()
    if c0.espelhado() or any(c.espelhado() for c in lay[1:]):
        t["espelhar"] = True
    if c0.chaves:
        nao_veio(f"animação (keyframes) de escala/posição em {a.arquivo} ({tempo(c0.ini)}): ficou o primeiro valor")
    if abs(c0.movimento()[3]) > 0.01:
        nao_veio(f"rotação de {a.arquivo} em {tempo(c0.ini)}")
    if c0.opacidade() < 99.5:
        nao_veio(f"opacidade {c0.opacidade():.0f}% de {a.arquivo} em {tempo(c0.ini)}")
    if not d:
        if c0.tem_movimento() and abs(c0.movimento()[0] - 1) > 0.01:
            nao_veio(f"tamanho de {a.arquivo} desconhecido (mídia faltando): escala/posição do trecho em {tempo(c0.ini)} ficou no padrão")
        return
    sw, sh = d
    cobre, contem = max(W / sw, H / sh), min(W / sw, H / sh)
    # borrado: fundo com Gaussian Blur + o clipe por cima
    if len(lay) == 2 and lay[0].borrado() != lay[1].borrado():
        frente = lay[1] if lay[0].borrado() else lay[0]
        t["encaixe"] = "borrado"
        z = frente.movimento()[0] / contem
        zc_crop = cena_do_crop(frente)   # v7.46: o premiere.py leva o zoom dentro da moldura como Crop + escala maior
        if zc_crop:
            z /= zc_crop["zoom"] if not zc_crop.get("chaves") else zc_crop["chaves"][0][1]
            t["zoom_cena"] = zc_crop
        if abs(z - 1) > 0.002:
            t["zoom"] = round(z, 3)
        if frente.tf:   # v7.46: Transform na frente = zoom no rosto dentro da moldura
            zc = zoom_do_transform(frente.tf, sw, sh, nao_veio, f"{a.arquivo} em {tempo(c0.ini)}")
            if zc:
                t["zoom_cena"] = zc
        if any(c.tf for c in lay if c is not frente):
            nao_veio(f"Transform no fundo borrado de {a.arquivo} em {tempo(c0.ini)}: o fundo fica cobrindo a tela")
        return
    # OmeTV empilhado: uma camada por câmera, cada uma com Crop, uma embaixo da outra cobrindo a largura
    if len(lay) >= 2 and all(c.recorte() for c in lay):
        reg = []
        for c in lay:
            l, r, tp, b = c.recorte()
            s, h, v, _ = c.movimento()
            x0, x1 = l * sw / 100, sw - r * sw / 100
            y0, y1 = tp * sh / 100, sh - b * sh / 100
            cx, cy = W / 2 + h * W, H / 2 + v * H
            rx = cx + ((x0 + x1) / 2 - sw / 2) * s
            ry = cy + ((y0 + y1) / 2 - sh / 2) * s
            reg.append({"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "s": s, "rx": rx, "ry": ry})
        reg.sort(key=lambda r_: r_["ry"])
        zs = [r_["w"] * r_["s"] / W for r_ in reg]
        n = len(reg)
        alts = [H // n] * n
        alts[-1] = H - sum(alts[:-1])
        ok = max(zs) - min(zs) < 0.03 * max(zs)
        z = sum(zs) / n
        if ok:
            midia = p["midia"][t["midia"]]
            emp = [{"x": int(round(r_["x"])), "y": int(round(r_["y"])), "w": int(round(r_["w"])), "h": int(round(r_["h"]))} for r_ in reg]
            atual = midia.get("empilhar") if isinstance(midia, dict) else None
            if atual and atual != emp:
                nao_veio(f"recortes diferentes do mesmo arquivo {a.arquivo}: usei os do primeiro trecho")
            elif not atual:
                p["midia"][t["midia"]] = {"arquivo": midia if isinstance(midia, str) else midia["arquivo"], "empilhar": emp}
            if abs(z - 1) > 0.003:
                t["zoom"] = round(z, 3)
                # centro da 1ª câmera sem zoom = (W/2, alts[0]/2); com zoom em volta do foco: p*z - f*(z-1)
                fx = (W / 2 * z - reg[0]["rx"]) / (W * (z - 1))
                fy = (alts[0] / 2 * z - reg[0]["ry"]) / (H * (z - 1))
                fx, fy = min(1, max(0, fx)), min(1, max(0, fy))
                if abs(fx - 0.5) > 0.005 or abs(fy - 0.5) > 0.005:
                    t["foco"] = {"x": round(fx, 3), "y": round(fy, 3)}
            return
    if len(lay) >= 2:   # camadas que não deu pra entender: a primeira é o trecho, as outras viram clipe por cima
        for c in lay[1:]:
            resto_v.append((c.trilha, c))
        nao_veio(f"{a.arquivo} em {tempo(c0.ini)} estava em {len(lay)} trilhas iguais: as de cima viraram clipe por cima")
    if c0.recorte():
        nao_veio(f"recorte (Crop) de {a.arquivo} em {tempo(c0.ini)}: veio inteiro")
    s, h, v, _ = c0.movimento()
    if c0.tf:   # v7.46: Transform num clipe só: conter vira zoom dentro; cobrir soma no zoom/foco
        zc = zoom_do_transform(c0.tf, sw, sh, nao_veio, f"{a.arquivo} em {tempo(c0.ini)}")
        if zc and s < cobre * 0.995:
            t["zoom_cena"] = zc
        elif zc:
            if zc.get("chaves"):
                z0, z1 = zc["chaves"][0][1], zc["chaves"][-1][1]
                if abs(z1 / z0 - 1) > 0.005:
                    t["movimento"] = {"tipo": "aproximar" if z1 > z0 else "afastar", "forca": round(abs(z1 / z0 - 1), 3)}
                    nao_veio(f"keyframes do Transform em {a.arquivo} ({tempo(c0.ini)}): viraram zoom lento (curva suave, não reta)")
                zc = {"zoom": z0, "x": zc["chaves"][0][2], "y": zc["chaves"][0][3]}
            # cobrir: o recorte do Transform dentro do quadro já cheio = zoom maior em volta do mesmo ponto
            s = s * zc["zoom"]
            iw, ih = sw * s, sh * s
            h = h + (0.5 - zc["x"]) * (zc["zoom"] - 1) * (sw * s / zc["zoom"]) / W
            v = v + (0.5 - zc["y"]) * (zc["zoom"] - 1) * (sh * s / zc["zoom"]) / H
    if s >= cobre * 0.995:
        z = s / cobre
        if abs(z - 1) > 0.002:
            t["zoom"] = round(z, 3)
        iw, ih = sw * s, sh * s
        cx, cy = W / 2 + h * W, H / 2 + v * H
        fx = (iw / 2 - cx) / (iw - W) if iw - W > 1 else 0.5
        fy = (ih / 2 - cy) / (ih - H) if ih - H > 1 else 0.5
        if fx < -0.02 or fx > 1.02 or fy < -0.02 or fy > 1.02:
            nao_veio(f"posição de {a.arquivo} em {tempo(c0.ini)} saía do quadro: ficou encostada na borda")
        fx, fy = min(1, max(0, fx)), min(1, max(0, fy))
        if abs(fx - 0.5) > 0.005 or abs(fy - 0.5) > 0.005:
            t["foco"] = {"x": round(fx, 3), "y": round(fy, 3)}
    else:
        t["encaixe"] = "conter"
        if abs(s - contem) > 0.01 * contem or abs(h) > 0.002 or abs(v) > 0.002:
            nao_veio(f"{a.arquivo} em {tempo(c0.ini)} estava menor que a tela ({s * 100:.0f}%): ficou inteiro com faixas pretas (conter)")


def cena_do_crop(c):
    """Crop + escala na frente do borrado (como o premiere.py exporta o zoom_cena): z = 1/(1 - (esq+dir)/100),
    ponto x = esq/(esq+dir), y = cima/(cima+baixo). Com keyframes de Crop/escala, uma chave por quadro marcado."""
    def um(l, r, t_, b):
        m = (l + r) / 100
        if m < 0.002 or m >= 0.95:
            return None
        z = 1 / (1 - m)
        return z, (l / (l + r) if l + r > 1e-6 else 0.5), (t_ / (t_ + b) if t_ + b > 1e-6 else 0.5)
    crop = mov = None
    for fl in c.el.findall("filter"):
        ef = fl.find("effect")
        if ef is None or not sim(fl, "enabled", True):
            continue
        nm = (txt(ef, "effectid") or txt(ef, "name") or "").lower()
        if nm == "crop":
            crop = parametros(ef)
        elif nm in ("basic", "basic motion"):
            mov = parametros(ef)
    if not crop:
        return None
    lados = ("left", "right", "top", "bottom")
    tempos = sorted({w for k in lados for w, _ in (crop.get(k) or {}).get("kf", [])})
    if len(tempos) >= 2:
        def em(d, w):
            ks = sorted((k for k in (d or {}).get("kf", []) if isinstance(k[1], float)), key=lambda k: k[0])
            if not ks:
                v = (d or {}).get("v")
                return v if isinstance(v, float) else 0.0
            antes = [k for k in ks if k[0] <= w] or ks[:1]
            depois = [k for k in ks if k[0] >= w] or ks[-1:]
            a, b = antes[-1], depois[0]
            return a[1] if b[0] == a[0] else a[1] + (b[1] - a[1]) * (w - a[0]) / (b[0] - a[0])
        ch = []
        for w in tempos:
            r = um(*(em(crop.get(k), w) for k in lados))
            z, x, y = r if r else (1.0, 0.5, 0.5)
            ch.append([r4((w - c.ent_quadros) / c.fps_clip), round(z, 4), round(x, 4), round(y, 4)])
        return {"zoom": ch[0][1], "x": ch[0][2], "y": ch[0][3], "chaves": ch}
    g = lambda k: (crop.get(k) or {}).get("v") if isinstance((crop.get(k) or {}).get("v"), float) else 0.0
    r = um(*(g(k) for k in lados))
    if not r:
        return None
    return {"zoom": round(r[0], 4), "x": round(r[1], 4), "y": round(r[2], 4)}


def zoom_do_transform(tf, sw, sh, nao_veio, onde):
    """Transform do Premiere -> {"zoom", "x", "y", "chaves"} do zoom_cena (x/y = ponto que fica parado, fração da
    imagem). Conta: com a âncora no ponto A e a posição em P, o recorte que aparece começa em A - P/z; o Zaza Edit
    guarda esse começo como fração do que sobra (x*(1-1/z)). Zoom menor que 100% fica 100% (aviso)."""
    def norm(pt, padrao):
        if pt is None:
            return padrao
        x, y = pt
        if tf["unidade"] == "px":
            return x / sw, y / sh
        if tf["unidade"] == "centro":
            return x + 0.5, y + 0.5
        return x, y

    def calc(esc, pos):
        z = max(1.0, (esc or 100.0) / 100.0)
        ax, ay = norm(tf["ancora"], (0.5, 0.5))
        px, py = norm(pos, (0.5, 0.5))
        if z - 1 < 1e-4:
            return 1.0, 0.5, 0.5
        fx = (ax - px / z) / (1 - 1 / z)
        fy = (ay - py / z) / (1 - 1 / z)
        return z, min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy))

    if (tf["escala"] or 100) < 99.5 and not tf["chaves"]:
        nao_veio(f"Transform com escala {tf['escala']:.0f}% em {onde}: menor que 100% ficou 100%")
    if abs(tf.get("rot") or 0) > 0.05:
        nao_veio(f"rotação do Transform ({tf['rot']:.1f}°) em {onde}")
    if tf["chaves"]:
        ch = []
        for seg, esc, pos in tf["chaves"]:
            z, fx, fy = calc(esc, pos)
            ch.append([r4(max(0.0, seg)), round(z, 4), round(fx, 4), round(fy, 4)])
        if all(abs(c[1] - 1) < 1e-4 for c in ch):
            return None
        return {"zoom": ch[0][1], "x": ch[0][2], "y": ch[0][3], "chaves": ch}
    z, fx, fy = calc(tf["escala"], tf["pos"])
    if abs(z - 1) < 1e-4:
        return None
    return {"zoom": round(z, 4), "x": round(fx, 4), "y": round(fy, 4)}


def restaurar_leia(p, leia, rotulo, trechos, avisos, nao_veio):
    """Marcador "Leia" do premiere.py: devolve o que dá (transições, espelhar, efeitos com força, camada de efeitos,
    granulado); o resto ele só lista sem os valores."""
    corpo = leia.split(":", 1)[1] if ":" in leia else leia
    itens = [x.strip() for x in corpo.split(";") if x.strip()]
    por_id = {c.id: t for t, c in trechos}
    tem_ducking = False
    sem_valor = []

    def trecho(n):
        cid = rotulo.get(int(n))
        return por_id.get(cid)

    def fx_lista(s):
        out = []
        for parte in s.split(", "):
            m = re.match(r"^(\w+)(?: força ([\d.]+))?( tela inteira)?$", parte.strip())
            if not m:
                return None
            e = {"tipo": m.group(1)}
            if m.group(2):
                e["forca"] = float(m.group(2))
            if m.group(3):
                e["area"] = "tela"
            out.append(e)
        return out

    for it in itens:
        m = re.match(r"^T(\d+): transição (\w+) em [\d.]+s$", it)
        if m and trecho(m.group(1)) is not None:
            trecho(m.group(1))["transicao"] = {"tipo": m.group(2)}
            continue
        m = re.match(r"^T(\d+): abre do preto$", it)
        if m and trecho(m.group(1)) is not None:
            trecho(m.group(1))["transicao"] = {"tipo": "escurecer"}
            continue
        m = re.match(r"^T(\d+): câmera lenta com quadros calculados", it)   # v7.46
        if m and trecho(m.group(1)) is not None:
            trecho(m.group(1))["interpolar"] = True
            continue
        if it.startswith("movimento/flutuar dos clipes por cima (exportado sem"):
            continue
        m = re.match(r"^T(\d+): espelhar$", it)
        if m and trecho(m.group(1)) is not None:
            trecho(m.group(1))["espelhar"] = True
            continue
        m = re.match(r"^T(\d+) \([\d.]+-[\d.]+s\): efeito (.+)$", it)
        if m and trecho(m.group(1)) is not None and fx_lista(m.group(2)):
            trecho(m.group(1))["fx"] = fx_lista(m.group(2))
            continue
        m = re.match(r"^efeito (.+) ([\d.]+)-([\d.]+)s$", it)
        if m:
            lst = fx_lista(m.group(1))
            if lst and len(lst) == 1:
                e = dict(lst[0], de=float(m.group(2)), ate=float(m.group(3)))
                p.setdefault("efeitos", []).append(e)
                if e["tipo"] in ("punch", "crash", "destaque", "tremida", "flash"):
                    sem_valor.append(f"{e['tipo']} {m.group(2)}-{m.group(3)}s (voltou com zoom/posição/força padrão)")
                continue
        m = re.match(r"^granulado ([\d.]+)$", it)
        if m:
            p["granulado"] = float(m.group(1))
            continue
        if it.startswith("ducking"):
            tem_ducking = True
            continue
        if it.startswith("volume final em") or it.startswith("fundo do borrado"):
            continue
        sem_valor.append(it)
    if not tem_ducking and (p.get("sfx") or any(not o.get("mudo") for o in p.get("sobre", []))):
        p["ducking"] = False
    if sem_valor:
        nao_veio("o XML só dizia que tinha (sem os valores), refaça se quiser: " + "; ".join(sem_valor))


# ------------------------------------------------------------------ v7.38: projeto embutido no XML do Zaza Edit
MARCA_PROJETO = "zaza-edit-projeto:v1:"


def ler_projeto_embutido(cam_xml):
    """O premiere.py (v7.38+) põe o projeto.json num comentário <!--zaza-edit-projeto:v1:BASE64-->. Devolve o dict ou None
    (XML de outro programa, XML do Zaza Edit antigo ou que passou pelo Premiere, que joga os comentários fora)."""
    import base64
    import zlib
    try:
        with open(cam_xml, "rb") as f:
            bruto = f.read()
        i = bruto.rfind(b"<!--" + MARCA_PROJETO.encode())
        if i < 0:
            return None
        j = bruto.find(b"-->", i)
        b64 = bruto[i + 4 + len(MARCA_PROJETO):j].strip()
        o = json.loads(zlib.decompress(base64.b64decode(b64)).decode("utf-8"))
        return o if isinstance(o, dict) and isinstance(o.get("trechos"), list) else None
    except Exception:
        return None


def restaurar_projeto(p, o, F):
    """Põe de volta o projeto original (o) em cima do importado (p): a estrutura e os valores vêm do original, o que
    é arquivo vem do importado (chave da mídia e, quando o vídeo grande veio só nos pedaços, o de/ate deslocado).
    Devolve (True, perdas) ou (False, motivo) quando o XML não bate com o projeto embutido."""
    import copy
    tol = 1.6 / F
    trechos_o = o.get("trechos") or []
    if len(trechos_o) != len(p["trechos"]):
        return False, f"o XML tem {len(p['trechos'])} trechos e o projeto guardado nele {len(trechos_o)}"
    mapa = {}      # chave da mídia no original -> [(chave importada, deslocamento do de)]
    perdas = []

    def dur_de(x):
        if x.get("duracao") is not None:
            return float(x["duracao"])
        if x.get("ate") is not None:
            return float(x["ate"]) - float(x.get("de", 0) or 0)
        return None

    def trocar(orig, imp, campo_de="de", campo_ate="ate"):
        novo = copy.deepcopy(orig)
        novo["midia"] = imp["midia"]
        desl = 0.0
        if campo_de in imp or campo_de in orig:
            desl = float(imp.get(campo_de, 0) or 0) - float(orig.get(campo_de, 0) or 0)
            if abs(desl) > 0.0005:
                novo[campo_de] = r4(float(imp.get(campo_de, 0) or 0))
                if campo_ate and orig.get(campo_ate) is not None:
                    novo[campo_ate] = r4(float(orig[campo_ate]) + desl)
        mapa.setdefault(orig["midia"], []).append((imp["midia"], desl))
        return novo

    def chave_inteira(k):
        """Mídia do original que veio inteira (sem pedaço): a chave importada, senão None."""
        usos = mapa.get(k) or []
        ks = {a for a, _ in usos}
        if len(ks) == 1 and all(abs(d) <= 0.0005 for _, d in usos):
            return usos[0][0]
        return None

    # trechos: mesma ordem (T01, T02...)
    p["trechos"] = [trocar(t_o, t_i) for t_o, t_i in zip(trechos_o, p["trechos"])]

    # clipes por cima: casa pelo início e duração (os desligados não vão pro XML)
    livres = list(p.get("sobre", []))
    sobre_novo, pendentes = [], []
    for s_o in o.get("sobre") or []:
        if s_o.get("desativado"):
            pendentes.append((len(sobre_novo), s_o))
            sobre_novo.append(None)
            continue
        em, d = float(s_o.get("em", 0) or 0), dur_de(s_o)
        cand = [s for s in livres if abs(float(s.get("em", 0)) - em) <= tol
                and (d is None or dur_de(s) is None or abs(dur_de(s) - d) <= tol)]
        if not cand:
            perdas.append(f"clipe por cima {s_o.get('midia')} em {em:.2f}s (não achei no XML)")
            continue
        s_i = cand[0]
        livres.remove(s_i)
        for x in cand[1:]:   # câmeras empilhadas do mesmo clipe viram uma trilha cada no XML
            if x["midia"] == s_i["midia"] and x in livres:
                livres.remove(x)
        sobre_novo.append(trocar(s_o, s_i))

    # efeitos sonoros e música (a música vira um ou mais clipes "música:" no XML)
    livres_sfx = list(p.get("sfx", []))
    sfx_novo, pend_sfx = [], []
    for s_o in o.get("sfx") or []:
        if s_o.get("desativado"):
            pend_sfx.append((len(sfx_novo), s_o))
            sfx_novo.append(None)
            continue
        em = float(s_o.get("em", 0) or 0)
        ini = float(s_o.get("inicio", 0) or 0)
        cand = [s for s in livres_sfx if abs(float(s.get("em", 0)) - em) <= tol]
        d = dur_de(s_o)
        cand.sort(key=lambda s: (abs((dur_de(s) or 0) - d) if d is not None else 0, abs(float(s.get("inicio", 0) or 0) - ini)))
        if not cand:
            perdas.append(f"efeito sonoro {s_o.get('midia')} em {em:.2f}s (não achei no XML)")
            continue
        s_i = cand[0]
        livres_sfx.remove(s_i)
        sfx_novo.append(trocar(s_o, s_i, "inicio", None))
    m_o = o.get("musica")
    if m_o and m_o.get("midia"):
        de = float(m_o.get("de", 0) or 0)
        prim = next((s for s in livres_sfx if float(s.get("em", 0)) <= tol and abs(float(s.get("inicio", 0) or 0) - de) <= tol), None)
        if prim:
            k = prim["midia"]
            livres_sfx = [s for s in livres_sfx if s["midia"] != k]
            p["musica"] = dict(copy.deepcopy(m_o), midia=k)
            mapa.setdefault(m_o["midia"], []).append((k, 0.0))
        else:
            perdas.append(f"música {m_o['midia']} (não achei no XML)")
    for s in livres_sfx:   # sobrou som no XML que o projeto não tinha: fica como estava importado
        sfx_novo.append(s)

    # desligados: só voltam se a mídia veio inteira no XML (senão o arquivo nem está no pacote)
    for lista, pend, rot in ((sobre_novo, pendentes, "clipe por cima"), (sfx_novo, pend_sfx, "efeito sonoro")):
        for i, x in pend:
            k = chave_inteira(x["midia"])
            if k:
                lista[i] = dict(copy.deepcopy(x), midia=k)
            else:
                perdas.append(f"{rot} desligado {x.get('midia')} (a mídia dele não vai no XML)")
    p["sobre"] = [x for x in sobre_novo if x is not None]
    p["sfx"] = [x for x in sfx_novo if x is not None]

    # mídia: o que o original guardava além do arquivo (recortes do empilhado etc.)
    for k_o, usos in mapa.items():
        info_o = (o.get("midia") or {}).get(k_o)
        if not isinstance(info_o, dict):
            continue
        for k_i in {a for a, _ in usos}:
            atual = p["midia"].get(k_i)
            arq = atual["arquivo"] if isinstance(atual, dict) else atual
            p["midia"][k_i] = dict(copy.deepcopy(info_o), arquivo=arq)

    # o resto (legendas, balão, estilo, efeitos, granulado, ducking, formato...) volta igual
    for k, v in o.items():
        if k in ("nome", "midia", "trechos", "sobre", "sfx", "musica") or k.startswith("_"):
            continue
        p[k] = copy.deepcopy(v)
    for k in list(p):   # padrão que o importador pôs (estilo da legenda etc.) e o original não tinha
        if k not in o and k not in ("nome", "midia", "trechos", "sobre", "sfx", "formato"):
            p.pop(k)
    return True, perdas



def ler_srt(cam):
    try:
        with open(cam, encoding="utf-8-sig", errors="replace") as f:
            dados = f.read().replace("\r\n", "\n").replace("\r", "\n")
    except OSError:
        return []

    def seg(tc):
        h, m, s = tc.strip().replace(".", ",").split(":")
        s, ms = (s.split(",") + ["0"])[:2]
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000

    out = []
    for bloco in re.split(r"\n\s*\n", dados.strip()):
        linhas = [l for l in bloco.split("\n") if l.strip()]
        k = next((i for i, l in enumerate(linhas) if "-->" in l), None)
        if k is None:
            continue
        try:
            a, b = (seg(x.split()[0] if x.split() else x) for x in linhas[k].split("-->"))
        except Exception:
            continue
        texto = [re.sub(r"<[^>]+>", "", l).strip() for l in linhas[k + 1:]]
        texto = [x for x in texto if x]
        if not texto or b <= a:
            continue
        l = {"de": r4(a), "ate": r4(b)}
        if len(texto) == 1:
            x = texto[0]
            caixa_alta = x == x.upper() and x != x.lower()
            l["pt" if caixa_alta else "en"] = x
        else:
            l["en"] = " ".join(texto[:-1])
            l["pt"] = texto[-1]
        out.append(l)
    return out


# ------------------------------------------------------------------ gravar

def copiar(origem, destino, mover=False):
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    tmp = destino + ".copiando"
    if mover:
        shutil.move(origem, tmp)
    else:
        shutil.copyfile(origem, tmp)
    os.replace(tmp, destino)


def nome_livre(pasta_projetos, base):
    base = nome_seguro(base) or "importado"
    n, k = base, 2
    while os.path.exists(os.path.join(pasta_projetos, n)):
        sufixo = f"_{k}"
        n = base[:40 - len(sufixo)] + sufixo
        k += 1
    return n


def importar(arquivo, destino=None, nome=None, pastas=(), ao_copiar=None, nome_original=None, substituir=False):
    """Importa o .xml ou .zip e cria destino/<nome>/. Devolve um resumo (dict) com ok, nome, pasta, faltando, avisos.
    nome_original: nome do arquivo como o Zaza escolheu (quando veio por upload, o arquivo é temporário)."""
    destino = destino or PASTA_PROJETOS
    if not os.path.isfile(arquivo):
        raise ErroImportar(f"Arquivo não encontrado: {arquivo}")
    nome_arq = nome_original or os.path.basename(arquivo)
    tmp = None
    avisos = []
    pastas_busca = list(pastas)
    try:
        ext = os.path.splitext(nome_arq)[1].lower()
        if ext == ".zip" or zipfile.is_zipfile(arquivo):
            tmp = tempfile.mkdtemp(prefix="zazaxml_")
            cam_xml, n_xml = _xml_de_zip(arquivo, tmp)
            if n_xml > 1:
                avisos.append(f"O zip tinha {n_xml} XMLs: importei {os.path.basename(cam_xml)}.")
            pasta_xml = os.path.dirname(cam_xml)
            pastas_busca = [pasta_xml, tmp] + ([os.path.dirname(os.path.abspath(arquivo))] if not nome_original else []) + pastas_busca
        else:
            cam_xml = arquivo
            pasta_xml = os.path.dirname(os.path.abspath(arquivo))
            pastas_busca = ([pasta_xml] if not nome_original else []) + pastas_busca
        raiz = ler_raiz(cam_xml)
        busca = Busca(pastas_busca)
        p, nome_seq, textos_zaza, do_zaza, usados, fora = importar_raiz(raiz, pasta_xml, busca, avisos, nome_arq)
        textos_ger = p.pop("_textos_ger", [])
        restaurado = False
        orig = ler_projeto_embutido(cam_xml)   # v7.38: XML do Zaza Edit traz o projeto inteiro num comentário
        if orig:
            ok, extra = restaurar_projeto(p, orig, float(p["formato"]["fps"]))
            if ok:
                restaurado = do_zaza = True
                fora = {f"não voltou: {x}": 1 for x in extra}
            else:
                avisos.append(f"Não deu pra usar o projeto guardado no XML ({extra}): importei só o que o XML mostra.")

        # legendas: .srt com o mesmo nome do XML (ou o único .srt da pasta)
        srt = None
        if not nome_original or tmp:
            stem = os.path.splitext(os.path.basename(cam_xml))[0]
            cand = os.path.join(pasta_xml, stem + ".srt")
            if os.path.isfile(cand):
                srt = cand
            else:
                srts = [x for x in os.listdir(pasta_xml) if x.lower().endswith(".srt")]
                if len(srts) == 1:
                    srt = os.path.join(pasta_xml, srts[0])
        if restaurado:
            pass   # legendas, estilo e balão já vieram do projeto guardado no XML
        elif srt:
            p["legendas"] = ler_srt(srt)
        elif do_zaza and textos_zaza:
            for c in sorted(textos_zaza, key=lambda c: c.ini):
                if c.nome.startswith("leg: "):
                    partes = c.nome[5:].split(" / ")
                    l = {"de": r4(c.ini), "ate": r4(c.fim), "en": partes[0]}
                    if len(partes) > 1:
                        l["pt"] = " / ".join(partes[1:])
                    p["legendas"].append(l)
            if p["legendas"]:
                fora["legendas vieram do nome dos clipes (sem o .srt ao lado): texto longo pode ter vindo cortado"] = 1

        if textos_ger:   # v7.46: textos do Premiere entram junto (sem repetir um que o projeto guardado já tem)
            ja = {((l.get("en") or l.get("pt") or "").strip().lower(), round(float(l.get("de", 0)), 1)) for l in p.get("legendas", [])}
            base_p = 1 + max([l.get("pista", 0) for l in p.get("legendas", [])], default=-1) if p.get("legendas") else 0
            novos = [l for l in textos_ger if (l["en"].strip().lower(), round(l["de"], 1)) not in ja]
            for l in novos:
                if base_p:
                    l["pista"] = l.get("pista", 0) + base_p
            p.setdefault("legendas", [])
            p["legendas"] = sorted(p["legendas"] + novos, key=lambda l: l["de"])

        if not p["trechos"]:
            raise ErroImportar("A sequência não tem nenhum clipe de vídeo/imagem na trilha V1 que o Zaza Edit consiga usar.")

        if nome:
            nome_proj = nome_seguro(nome)
            if not nome_proj:
                raise ErroImportar("Nome de projeto inválido.")
            if os.path.exists(os.path.join(destino, nome_proj)) and not substituir:
                raise ErroImportar(f"Já existe um projeto chamado {nome_proj}.")
        else:
            nome_proj = nome_livre(destino, nome_seq)
        p["nome"] = nome_proj
        pasta = os.path.join(destino, nome_proj)
        if substituir and os.path.isdir(pasta):
            shutil.rmtree(pasta)
        os.makedirs(os.path.join(pasta, "midia"), exist_ok=True)

        faltando = []
        copiados = 0
        for a in usados.values():
            dest = os.path.join(pasta, a.destino.replace("/", os.sep))
            item = {"midia": a.chave, "arquivo": a.destino, "procurar": a.arquivo, "caminho": a.caminho or a.pathurl or a.nome}
            if a.ext and a.ext not in EXT_OK:
                avisos.append(f"{a.arquivo}: formato que o Zaza Edit não abre ({a.ext}); converta pra MP4/PNG/MP3.")
            if a.real and os.path.isfile(a.real):
                mover = bool(tmp) and os.path.realpath(a.real).startswith(os.path.realpath(tmp) + os.sep)
                copiar(a.real, dest, mover=mover)
                copiados += 1
                if ao_copiar:
                    try:
                        ao_copiar(dest)
                    except Exception:
                        pass
            else:
                faltando.append(item)
        ajustar_faixas(p, pasta)

        if fora:
            for t_, n_ in fora.items():
                avisos.append(t_ + (f" ({n_}x)" if n_ > 1 else ""))
        with open(os.path.join(pasta, "projeto.json"), "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False, indent=2)
        info = {"origem": nome_arq, "sequencia": nome_seq, "do_zaza_edit": do_zaza, "restaurado": restaurado, "avisos": avisos, "faltando": faltando,
                "legendas_srt": os.path.basename(srt) if srt else None}
        with open(os.path.join(pasta, ARQ_INFO), "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=2)
        return {"ok": True, "nome": nome_proj, "pasta": pasta, "sequencia": nome_seq, "faltando": faltando, "avisos": avisos,
                "copiados": copiados, "do_zaza_edit": do_zaza, "restaurado": restaurado,
                "resumo": {"trechos": len(p["trechos"]), "sobre": len(p["sobre"]), "sfx": len(p["sfx"]),
                           "legendas": len(p["legendas"]), "duracao": round(sum(
                               (t.get("antes", 0) + (t.get("duracao") or (t.get("ate", 0) - t.get("de", 0)) / (t.get("velocidade") or 1))
                                + (t.get("congelar") or {}).get("dur", 0)) for t in p["trechos"]), 2),
                           "formato": p["formato"]}}
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def ajustar_faixas(p, pasta):
    """Faixa de áudio que o arquivo não tem (Premiere numera canal, o Zaza Edit numera faixa): volta pra faixa 0.
    Só mexe em mídia que já está na pasta (a que falta é conferida quando ela chegar)."""
    info = {}

    def audios(nome):
        rel = p["midia"].get(nome)
        rel = rel.get("arquivo") if isinstance(rel, dict) else rel
        cam = os.path.join(pasta, rel or "")
        if not rel or not os.path.isfile(cam):
            return None
        if cam not in info:
            i = ffprobe(cam)
            info[cam] = i["audios"] if i else None
        return info[cam]

    mudou = False
    for t in p.get("trechos", []):
        n = audios(t["midia"])
        if n is None:
            continue
        if t.get("faixas"):
            vistos, novas = set(), []
            for fx in t["faixas"]:
                f = fx.get("faixa", 0) if fx.get("faixa", 0) < n else 0
                if f in vistos:
                    continue
                vistos.add(f)
                novas.append(dict(fx, faixa=f))
            if n == 0:
                del t["faixas"]
                mudou = True
            elif novas != t["faixas"]:
                t["faixas"] = novas
                mudou = True
        if n == 0 and not t.get("mudo") and not t.get("duracao"):
            pass  # sem som no arquivo: o render já ignora
    for s in p.get("sfx", []) + p.get("sobre", []):
        n = audios(s["midia"])
        if n is None:
            continue
        if s.get("faixa") and s["faixa"] >= n:
            del s["faixa"]
            mudou = True
        if s.get("faixas") and any(fx.get("faixa", 0) >= n for fx in s["faixas"]):
            del s["faixas"]
            mudou = True
    return mudou


def ler_info(pasta):
    """importar.json com a lista de faltando atualizada (o que já está na pasta sai da lista)."""
    cam = os.path.join(pasta, ARQ_INFO)
    if not os.path.isfile(cam):
        return None
    try:
        with open(cam, encoding="utf-8") as f:
            info = json.load(f)
    except Exception:
        return None
    info["faltando"] = [x for x in info.get("faltando", []) if not os.path.isfile(os.path.join(pasta, x["arquivo"].replace("/", os.sep)))]
    return info


def religar(pasta, pasta_busca=None, arquivos=None, ao_copiar=None):
    """Mídia que faltou na importação: procura pelo nome em pasta_busca (com subpastas) ou usa arquivos
    (lista de caminhos), copia pro midia/ do projeto no nome que o projeto.json já usa."""
    info = ler_info(pasta)
    if info is None:
        raise ErroImportar("Esse projeto não veio de um XML (não tem importar.json).")
    falt = info["faltando"]
    if not falt:
        return {"ok": True, "achados": [], "faltando": []}
    if pasta_busca and not os.path.isdir(pasta_busca):
        raise ErroImportar(f"Pasta não encontrada: {pasta_busca}")
    busca = Busca([pasta_busca] if pasta_busca else [], prof=6, limite=200000)
    por_nome = {os.path.basename(a).lower(): a for a in (arquivos or [])}
    achados, resta = [], []
    for x in falt:
        orig = por_nome.get(x["procurar"].lower()) if arquivos else busca.por_nome(x["procurar"])
        if orig and os.path.isfile(orig):
            dest = os.path.join(pasta, x["arquivo"].replace("/", os.sep))
            copiar(orig, dest, mover=bool(arquivos))
            achados.append(x["procurar"])
            if ao_copiar:
                try:
                    ao_copiar(dest)
                except Exception:
                    pass
        else:
            resta.append(x)
    if achados:
        pj = os.path.join(pasta, "projeto.json")
        with open(pj, encoding="utf-8") as f:
            p = json.load(f)
        if ajustar_faixas(p, pasta):
            with open(pj, "w", encoding="utf-8") as f:
                json.dump(p, f, ensure_ascii=False, indent=2)
    info["faltando"] = resta
    with open(os.path.join(pasta, ARQ_INFO), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    return {"ok": True, "achados": achados, "faltando": resta}


def main():
    ap = argparse.ArgumentParser(description="XML (Premiere / Final Cut 7 / Zaza Edit) -> projeto do Zaza Edit")
    ap.add_argument("arquivo", nargs="?", help=".xml ou .zip (o zip que o premiere.py gera)")
    ap.add_argument("--projeto", help="nome do projeto (padrão: nome da sequência, sem repetir um que já existe)")
    ap.add_argument("--pasta", action="append", default=[], help="pasta extra onde procurar a mídia (pode repetir)")
    ap.add_argument("--destino", default=PASTA_PROJETOS, help=f"pasta dos projetos (padrão: {PASTA_PROJETOS})")
    ap.add_argument("--substituir", action="store_true", help="apaga e refaz o projeto se o nome já existir")
    ap.add_argument("--religar", metavar="PASTA_DO_PROJETO", help="procura a mídia que faltou na --pasta e copia pro projeto")
    a = ap.parse_args()
    try:
        if a.religar:
            if not a.pasta:
                raise ErroImportar("Diga onde procurar: --pasta DIR")
            r = {"ok": True, "achados": [], "faltando": []}
            for pz in a.pasta:
                r2 = religar(a.religar, pz)
                r["achados"] += r2["achados"]
                r["faltando"] = r2["faltando"]
        else:
            if not a.arquivo:
                ap.error("faltou o arquivo .xml ou .zip")
            r = importar(a.arquivo, destino=a.destino, nome=a.projeto, pastas=a.pasta, substituir=a.substituir)
    except ErroImportar as e:
        print(f"ERRO: {e}", file=sys.stderr)
        sys.exit(2)
    if a.religar:
        print(f"achados: {len(r['achados'])}; ainda faltando: {len(r['faltando'])}")
        for x in r["faltando"]:
            print(f"  falta: {x['procurar']}")
    else:
        rs = r["resumo"]
        print(f"projeto: {r['pasta']}")
        print(f"  sequência {r['sequencia']!r}: {rs['formato']['largura']}x{rs['formato']['altura']} {rs['formato']['fps']} fps, "
              f"{rs['duracao']}s, {rs['trechos']} trechos, {rs['sobre']} clipes por cima, {rs['sfx']} efeitos sonoros, "
              f"{rs['legendas']} legendas; mídia copiada: {r['copiados']}"
              + (" (XML do Zaza Edit)" if r["do_zaza_edit"] else ""))
        for x in r["faltando"]:
            print(f"  FALTA: {x['procurar']} ({x['caminho']})")
        for x in r["avisos"]:
            print(f"  aviso: {x}")
    sys.exit(0)


if __name__ == "__main__":
    main()
