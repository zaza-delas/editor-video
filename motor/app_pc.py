#!/usr/bin/env python3
"""Servidor local do Editor de Vídeo para PC (estilo Premiere) com sync no GitHub.

v2 (tela inicial): ao abrir, mostra o menu (inicio.html) com projetos recentes e "Novo projeto"
(nome + formato + arquivos). O editor continua sendo o editor_modelo.html, sem nenhuma alteração:
abre em /?projeto=<nome>.
"""
import ctypes
import http.server
import importlib
import importlib.util
import sys
import json
import mimetypes
import os
import re
import socketserver
import hashlib
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import uuid
import webbrowser

if os.name == "nt":  # rodando pelo pythonw (sem console): git/ffmpeg/powershell não podem abrir janela preta
    _Popen_orig = subprocess.Popen

    class _PopenSemJanela(_Popen_orig):
        def __init__(self, *a, **k):
            if not k.get("creationflags"):
                k["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            k.setdefault("stdin", subprocess.DEVNULL)
            super().__init__(*a, **k)

    subprocess.Popen = _PopenSemJanela  # subprocess.run usa o Popen por baixo

EH_WINDOWS = os.name == "nt"
AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
PASTA_PROJETOS = os.path.normpath(os.path.join(RAIZ, "..", "editor-video-projetos", "projetos"))
REPO_PROJETOS = os.path.normpath(os.path.join(RAIZ, "..", "editor-video-projetos"))

EXT_VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
EXT_AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
EXT_IMAGEM = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
FORMATOS = {"vertical": (1080, 1920), "horizontal": (1920, 1080)}

_trava = threading.Lock()
_TRAVA_EXPORTACOES = threading.Lock()
_EXPORTACOES = {}


def estado_exportacao(job_id, **campos):
    with _TRAVA_EXPORTACOES:
        if job_id in _EXPORTACOES:
            _EXPORTACOES[job_id].update(campos)


def pasta_saida_padrao():
    """Onde a exportação salva se a pessoa não escolheu: Vídeos\\Zaza Edit (dá pra achar no Explorer);
    sem pasta Vídeos, a pasta do app."""
    videos = os.path.join(os.path.expanduser("~"), "Videos")
    if EH_WINDOWS and os.path.isdir(videos):
        return os.path.join(videos, "Zaza Edit")
    return os.path.join(PASTA_APP, "exportacoes")


def nome_livre(pasta, base, sufixo):
    """nome.mp4, ou nome (2).mp4, (3)... se já existe arquivo com esse nome na pasta."""
    cam = os.path.join(pasta, base + sufixo)
    n = 2
    while os.path.exists(cam):
        cam = os.path.join(pasta, f"{base} ({n}){sufixo}")
        n += 1
    return cam


RESOLUCOES_EXPORT = ("projeto", "2160", "1080", "720", "480")  # lado menor do vídeo; "projeto" = a do projeto


def executar_exportacao(nome, job_id, rascunho=False, tipo="mp4", qualidade="padrao", pasta_saida=None, resolucao=None,
                        balanco="keyframes", motivo_placa=None):
    """Renderiza a exportação escolhida em segundo plano, fora da pasta sincronizada."""
    import shutil

    projeto = os.path.join(pasta_do(nome), "projeto.json")
    pasta_saida = pasta_saida or pasta_saida_padrao()
    tipos = {"mp4", "video", "audio", "legendas", "xml"}
    qualidades = {"padrao", "alta", "compacta"}
    sufixo = {"mp4": ".mp4", "video": "_video.mp4", "audio": "_audio.m4a", "legendas": ".srt", "xml": "_premiere"}
    pasta_tmp = None
    try:
        if tipo not in tipos:
            raise ValueError("Tipo de exportação inválido.")
        if qualidade not in qualidades:
            raise ValueError("Qualidade de exportação inválida.")
        if resolucao not in (None,) + RESOLUCOES_EXPORT:
            raise ValueError("Resolução de exportação inválida.")
        if not os.path.isfile(projeto):
            raise FileNotFoundError("Projeto não encontrado.")
        os.makedirs(pasta_saida, exist_ok=True)
        saida = nome_livre(pasta_saida, nome, sufixo[tipo])
        sys.path.insert(0, AQUI)
        spec = importlib.util.spec_from_file_location("zaza_render_" + job_id, os.path.join(AQUI, "render.py"))
        if not spec or not spec.loader:
            raise RuntimeError("Não consegui carregar o motor de renderização.")
        motor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(motor)

        resumo = []  # v7.43: tempos de cada parte, mostrados no fim (pra saber onde o export demora no PC)
        # v7.51: por que não foi pela placa fica no topo do resumo (não sai quando o render escreve mais linhas)
        fixo = [f"placa de vídeo não deu, foi pelo processador: {motivo_placa}"] if motivo_placa else []
        if fixo:
            registrar(f"export {job_id[:8]} ({nome}): {fixo[0]}")
            estado_exportacao(job_id, resumo="\n".join(fixo), motivo_placa=motivo_placa)
        chaves = ("processador", "placa de vídeo", "textos prontos", "trechos prontos", "por cima com movimento",
                  "janela(s)", "vídeo montado", "pronto:", "falhou", "memória livre baixa", "resolução da exportação")

        def registrar_log(*args):
            linha = " ".join(str(x) for x in args)
            if any(k in linha for k in chaves):
                resumo.append(os.path.basename(linha) if linha.startswith("pronto:") else linha[-200:])
                registrar(f"export {job_id[:8]}: {resumo[-1]}")
                estado_exportacao(job_id, resumo="\n".join(fixo + resumo[-12:]))
            estado_exportacao(job_id, detalhe=linha[-300:])

        def registrar_progresso(pct, etapa):
            # a parte do render vai até 97%; o resto é do passo final (extrair áudio/vídeo, copiar)
            estado_exportacao(job_id, progresso=round(min(97.0, pct * 0.97), 1), mensagem=etapa)

        motor.log = registrar_log
        motor.PROGRESSO = registrar_progresso
        estado_exportacao(job_id, status="renderizando", progresso=0, mensagem="Lendo o projeto",
                          inicio=time.time())
        p = motor.ler_projeto(projeto)

        if tipo == "xml":  # v7.45: pasta <nome>_premiere com o .xml (aponta pros arquivos deste PC) + imagens dos textos
            estado_exportacao(job_id, progresso=30, mensagem="Gerando o XML do Premiere")
            spec_x = importlib.util.spec_from_file_location("zaza_premiere_" + job_id, os.path.join(AQUI, "premiere.py"))
            premiere = importlib.util.module_from_spec(spec_x)
            spec_x.loader.exec_module(premiere)
            premiere.log = registrar_log
            saida = premiere.exportar(projeto, relativo=False, saida=saida, zipar=False,
                                      balanco=balanco if balanco in ("keyframes", "aninhado", "sem") else "keyframes")
        elif tipo == "legendas":
            estado_exportacao(job_id, progresso=50, mensagem="Gerando arquivo de legendas SRT")
            quantidade = motor.gerar_legendas_srt(p, saida)
            if quantidade == 0:
                try:
                    os.remove(saida)
                except OSError:
                    pass
                raise RuntimeError("O projeto não tem legendas visíveis para exportar.")
        else:
            pasta_tmp = tempfile.mkdtemp(prefix="zaza_export_")
            master = os.path.join(pasta_tmp, nome + "_master.mp4")
            qualidade_video = qualidade if tipo in ("mp4", "video") else "padrao"
            # resolução só vale pro vídeo; o "só áudio" sai do mesmo render no tamanho do projeto
            motor.render(p, master, rascunho, qualidade_video, resolucao=resolucao if tipo in ("mp4", "video") else None)

            bitrate_audio = {"padrao": "192k", "alta": "256k", "compacta": "128k"}[qualidade]

            if tipo == "audio":
                estado_exportacao(job_id, progresso=98, mensagem="Extraindo o áudio")
                cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", master,
                       "-map", "0:a:0", "-vn", "-c:a", "aac", "-b:a", bitrate_audio,
                       "-movflags", "+faststart", saida]
                subprocess.run(cmd, check=True)
            elif tipo == "video":
                estado_exportacao(job_id, progresso=98, mensagem="Tirando o áudio do vídeo")
                cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", master,
                       "-map", "0:v:0", "-an", "-c:v", "copy", "-movflags", "+faststart", saida]
                subprocess.run(cmd, check=True)
            else:
                # O motor já codificou o MP4 no CRF escolhido; copiar evita uma segunda perda por recompressão.
                estado_exportacao(job_id, progresso=99, mensagem="Salvando o arquivo")
                shutil.copy2(master, saida)

        if not os.path.isfile(saida) or os.path.getsize(saida) <= 0:
            raise RuntimeError("A exportação terminou sem gerar um arquivo.")
        estado_exportacao(job_id, status="concluido", progresso=100, mensagem="Exportação pronta", arquivo=saida,
                          pasta=os.path.dirname(saida), fim=time.time(),
                          nome_arquivo=os.path.basename(saida), tamanho=os.path.getsize(saida),
                          tipo=tipo, qualidade=qualidade, resolucao=resolucao or "projeto")
    except Exception as e:
        registrar(f"export {job_id[:8]} ({nome}) falhou: {e}")
        estado_exportacao(job_id, status="falhou", mensagem="Falha na exportação", erro=str(e)[-1800:], fim=time.time())
    finally:
        if pasta_tmp:
            shutil.rmtree(pasta_tmp, ignore_errors=True)


def iniciar_exportacao_gpu(nome, job_id, tipo="mp4", qualidade="padrao", pasta_saida=None, resolucao=None):
    """v7.49 (fase 1, experimental): exportar pela placa de vídeo. A página desenha os quadros (motor da prévia)
    e manda pra cá; export_gpu.py põe no ffmpeg (NVENC ou CPU) e junta o som do render.py."""
    try:
        if tipo not in ("mp4", "video"):
            raise ValueError("O modo rápido (placa de vídeo) só exporta vídeo (MP4).")
        pasta_saida = pasta_saida or pasta_saida_padrao()
        os.makedirs(pasta_saida, exist_ok=True)
        saida = nome_livre(pasta_saida, nome, ".mp4" if tipo == "mp4" else "_video.mp4")
        sys.path.insert(0, AQUI)
        import export_gpu
        export_gpu.iniciar(job_id, nome, pasta_do(nome), saida, tipo, qualidade, resolucao or "projeto",
                           lambda **c: estado_exportacao(job_id, **c),
                           log_app=lambda linha: estado_exportacao(job_id, detalhe=linha[-300:]), diario=registrar)
    except Exception as e:
        registrar(f"export pela placa {job_id[:8]} ({nome}) não começou: {e}")
        estado_exportacao(job_id, status="falhou", mensagem="Falha na exportação", erro=str(e)[-1800:], fim=time.time())


def trabalho_gpu(job_id):
    if "export_gpu" not in sys.modules:
        return None
    return sys.modules["export_gpu"].TRABALHOS.get(job_id)


# ------------------------------------------------------------------ nomes e pastas

def nome_seguro(txt, limite=40):
    """Nome de projeto/arquivo: sem acento, só letras, números, _ e - (mesma regra da página)."""
    s = unicodedata.normalize("NFD", str(txt or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_")
    return s[:limite]


def nome_valido(nome):
    """Nome vindo da URL: nada de caminho, nada de .. (protege as pastas fora dos projetos)."""
    return bool(nome) and nome not in (".", "..") and os.path.basename(nome) == nome and "\\" not in nome


def pasta_do(nome):
    return os.path.join(PASTA_PROJETOS, nome)


def tipo_da(ext):
    ext = ext.lower()
    if ext in EXT_VIDEO:
        return "video"
    if ext in EXT_AUDIO:
        return "audio"
    if ext in EXT_IMAGEM:
        return "imagem"
    return None


LIMITE_GITHUB = 95 * 1000 * 1000  # o GitHub recusa arquivo > 100 MB; o LEIA-ME já usa 95 MB como teto


def desmarcar_grandes(repo):
    """Tira do commit os arquivos acima de 95 MB (ficam só no PC), pra um vídeo grande não
    travar o Sincronizar. Os menores continuam indo pro GitHub, como já era. Devolve os nomes."""
    r = subprocess.run(["git", "-C", repo, "diff", "--cached", "--name-only", "-z"],
                       capture_output=True, text=True)
    puladas = []
    for rel in [x for x in r.stdout.split("\0") if x]:
        cam = os.path.join(repo, rel)
        if os.path.isfile(cam) and os.path.getsize(cam) > LIMITE_GITHUB:
            subprocess.run(["git", "-C", repo, "reset", "-q", "HEAD", "--", rel], capture_output=True)
            puladas.append(rel)
    return puladas


# ------------------------------------------------------------------ cópia leve (v7.25: o app estava lento)
# A página tocava o vídeo original (1080p, GOP longo): pular na timeline e o som (Web Audio baixa o arquivo
# inteiro) pesavam. Igual ao site: a prévia usa uma cópia leve (lado maior 960, quadro-chave a cada 0,5 s,
# som AAC com todas as faixas). Fica fora da pasta do projeto (não vai pro GitHub). O render usa o original.

PASTA_LEVE = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "ZazaEdit", "leve")
_fila_leve, _fazendo_leve = [], set()
PRIORIDADE_BAIXA = (0x08000000 | 0x00004000) if os.name == "nt" else 0  # sem janela + BELOW_NORMAL_PRIORITY_CLASS
_cond_leve = threading.Condition()


def chave_leve(cam):
    st = os.stat(cam)
    return hashlib.sha1(f"{os.path.abspath(cam)}|{st.st_size}|{st.st_mtime}".encode()).hexdigest()[:20]


def leve_pronta(cam):
    """(arquivo da cópia leve, escala em relação ao original) se já existe; senão None e põe na fila."""
    try:
        k = chave_leve(cam)
    except OSError:
        return None
    mp4, info = os.path.join(PASTA_LEVE, k + ".mp4"), os.path.join(PASTA_LEVE, k + ".json")
    if os.path.isfile(mp4) and os.path.isfile(info):
        try:
            with open(info, encoding="utf-8") as f:
                return mp4, float(json.load(f).get("escala", 1))
        except Exception:
            pass
    with _cond_leve:
        if k not in _fazendo_leve:
            _fazendo_leve.add(k)
            _fila_leve.append((k, cam))
            _cond_leve.notify()
    return None


def _trabalhador_leve():
    while True:
        with _cond_leve:
            while not _fila_leve:
                _cond_leve.wait()
            k, cam = _fila_leve.pop(0)
        try:
            os.makedirs(PASTA_LEVE, exist_ok=True)
            r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                "-of", "csv=p=0", cam], capture_output=True, text=True, timeout=60)
            w, h = (int(x) for x in r.stdout.strip().split(",")[:2])
            esc = min(1.0, 960 / max(w, h))
            nw, nh = max(2, int(w * esc) // 2 * 2), max(2, int(h * esc) // 2 * 2)
            tmp = os.path.join(PASTA_LEVE, f"{k}.{os.getpid()}.tmp.mp4")  # v7.53: dois apps abertos não escrevem no mesmo
            r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", cam, "-map", "0:v:0", "-map", "0:a?",
                                "-vf", f"scale={nw}:{nh}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "27",
                                "-g", "15", "-keyint_min", "15", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
                                "-movflags", "+faststart", tmp], capture_output=True, timeout=6 * 3600,
                               creationflags=PRIORIDADE_BAIXA)  # v7.37: vídeo longo leva minutos; não rouba o PC do editor
            if r.returncode == 0:
                os.replace(tmp, os.path.join(PASTA_LEVE, k + ".mp4"))
                with open(os.path.join(PASTA_LEVE, k + ".json"), "w", encoding="utf-8") as f:
                    json.dump({"original": os.path.abspath(cam), "escala": nw / w}, f)
        except Exception:
            pass
        finally:
            with _cond_leve:
                _fazendo_leve.discard(k)


threading.Thread(target=_trabalhador_leve, daemon=True).start()


_DUR_CACHE = {}
_DUR_TRAVA = threading.Lock()


def duracoes(caminhos):
    """v7.53: duração de cada vídeo/áudio pelo ffprobe (8 juntos), guardada por caminho+tamanho+data em
    PASTA_LEVE/duracoes.json. A página não precisa mais abrir um <video> por arquivo só pra saber a duração
    (projeto com 120+ clipes abria devagar por isso)."""
    arq = os.path.join(PASTA_LEVE, "duracoes.json")
    with _DUR_TRAVA:
        if not _DUR_CACHE:
            try:
                with open(arq, encoding="utf-8") as f:
                    _DUR_CACHE.update(json.load(f))
            except Exception:
                pass
    def chave(cam):
        st = os.stat(cam)
        return f"{os.path.abspath(cam)}|{st.st_size}|{int(st.st_mtime)}"
    out, falta = {}, []
    for cam in caminhos:
        try:
            k = chave(cam)
        except OSError:
            continue
        if k in _DUR_CACHE:
            out[cam] = _DUR_CACHE[k]
        else:
            falta.append((cam, k))
    if falta:
        def medir(item):
            cam, k = item
            try:
                r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", cam],
                                   capture_output=True, text=True, timeout=30, creationflags=SEM_JANELA)
                return cam, k, float(r.stdout.strip().split()[0])
            except Exception:
                return cam, k, 0.0
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as ex:
            for cam, k, d in ex.map(medir, falta):
                if d > 0:
                    out[cam] = d
                    with _DUR_TRAVA:
                        _DUR_CACHE[k] = d
        try:
            os.makedirs(PASTA_LEVE, exist_ok=True)
            with _DUR_TRAVA:
                dados = json.dumps(_DUR_CACHE)
            with open(arq + ".tmp", "w", encoding="utf-8") as f:
                f.write(dados)
            os.replace(arq + ".tmp", arq)
        except Exception:
            pass
    return out


def listar_midias(nome):
    """Arquivos da pasta midia/ do projeto, pra página registrar na biblioteca. Vídeo com cópia leve pronta
    vai pela cópia (/pl/), com a escala pro recorte do OmeTV; sem ela, pelo original e a cópia entra na fila."""
    pasta = os.path.join(pasta_do(nome), "midia")
    out = []
    if os.path.isdir(pasta):
        for arq in sorted(os.listdir(pasta)):
            t = tipo_da(os.path.splitext(arq)[1])
            cam = os.path.join(pasta, arq)
            if t and os.path.isfile(cam):
                it = {"arquivo": arq, "tipo": t,
                      "url": "/pm/" + urllib.parse.quote(nome) + "/" + urllib.parse.quote(arq)}
                if t == "video":
                    lv = leve_pronta(cam)
                    if lv:
                        it["url"], it["escala"] = "/pl/" + os.path.basename(lv[0]), lv[1]
                    else:
                        it["preparando"] = True
                it["_cam"] = cam
                out.append(it)
    durs = duracoes([it["_cam"] for it in out if it["tipo"] in ("video", "audio")])
    for it in out:
        d = durs.get(it.pop("_cam"))
        if d:
            it["duracao"] = round(d, 3)
    return out


def listar_projetos():
    """Projetos que existem na pasta (mais recente primeiro). A pasta é a fonte da verdade."""
    if not os.path.isdir(PASTA_PROJETOS):
        return []
    out = []
    for nome in os.listdir(PASTA_PROJETOS):
        pj = os.path.join(PASTA_PROJETOS, nome, "projeto.json")
        if not os.path.isfile(pj):
            continue
        mt = os.path.getmtime(pj)
        info = {"nome": nome, "mtime": mt, "quando": time.strftime("%d/%m %H:%M", time.localtime(mt)),
                "formato": "vertical", "trechos": 0, "midias": 0}
        try:
            with open(pj, "r", encoding="utf-8") as f:
                p = json.load(f)
            fm = p.get("formato") or {}
            if (fm.get("largura") or 1080) > (fm.get("altura") or 1920):
                info["formato"] = "horizontal"
            info["trechos"] = len(p.get("trechos") or [])
            info["midias"] = len(p.get("midia") or {})
        except Exception:
            pass
        out.append(info)
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def criar_projeto(nome_bruto, formato):
    nome = nome_seguro(nome_bruto)
    if not nome:
        return 400, {"ok": False, "erro": "Dá um nome pro projeto (letras e números)."}
    if formato not in FORMATOS:
        return 400, {"ok": False, "erro": "Formato inválido."}
    pasta = pasta_do(nome)
    if os.path.exists(pasta):
        return 409, {"ok": False, "erro": f"Já existe um projeto chamado {nome}."}
    w, h = FORMATOS[formato]
    projeto = {"nome": nome, "formato": {"largura": w, "altura": h, "fps": 30}, "midia": {},
               "trechos": [], "legendas": [], "sfx": [], "sobre": [], "estilo": {}}
    if formato == "horizontal":  # mesma legenda que a página põe quando troca pra horizontal
        projeto["estilo"] = {"legenda": {"y": 900, "largura": 1500}}
    os.makedirs(os.path.join(pasta, "midia"), exist_ok=True)
    with open(os.path.join(pasta, "projeto.json"), "w", encoding="utf-8") as f:
        json.dump(projeto, f, ensure_ascii=False, indent=2)
    return 200, {"ok": True, "nome": nome}


PASTA_CAPAS = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "ZazaEdit", "capas")


def capa_projeto(nome):
    """JPG 320x180 com um quadro do projeto (meio do 1º trecho de vídeo/imagem), já recortado do jeito do
    projeto (OmeTV empilhado; vertical vai em cima de um fundo borrado). Guardado até o projeto.json mudar."""
    pasta = pasta_do(nome)
    pj = os.path.join(pasta, "projeto.json")
    try:
        with open(pj, encoding="utf-8") as f:
            p = json.load(f)
    except Exception:
        return None
    fm = p.get("formato") or {}
    W, H = int(fm.get("largura") or 1080), int(fm.get("altura") or 1920)
    w, h = (180, 320) if H > W else (320, 180)
    for t in p.get("trechos") or []:
        md = (p.get("midia") or {}).get(t.get("midia"))
        rel = md.get("arquivo") if isinstance(md, dict) else md
        if not rel:
            continue
        cam = rel if os.path.isabs(rel) else os.path.join(pasta, rel)
        if not os.path.isfile(cam):
            continue
        img = tipo_da(os.path.splitext(cam)[1]) == "imagem"
        dur = float(t.get("ate", 0) or 0) - float(t.get("de", 0) or 0)
        quando = 0 if img else float(t.get("de", 0) or 0) + max(0.0, min(dur / 2, 2.0))
        st = os.stat(pj)
        chave = hashlib.sha1(f"{pj}|{st.st_mtime}|{cam}|{quando}".encode()).hexdigest()[:20]
        out = os.path.join(PASTA_CAPAS, chave + ".jpg")
        if os.path.isfile(out):
            return out
        emp = md.get("empilhar") if isinstance(md, dict) else None
        if emp and len(emp) > 1:  # recorta as câmeras e empilha, como o render
            n = len(emp)
            alts = [h // n] * (n - 1) + [h - (h // n) * (n - 1)]
            partes = [f"[0:v]split={n}" + "".join(f"[s{i}]" for i in range(n))]
            for i, c in enumerate(emp):
                partes.append(f"[s{i}]crop={c['w']}:{c['h']}:{c['x']}:{c['y']},scale={w}:{alts[i]}:force_original_aspect_ratio=increase,crop={w}:{alts[i]}[c{i}]")
            partes.append("".join(f"[c{i}]" for i in range(n)) + f"vstack={n}[q]")
        else:
            partes = [f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}[q]"]
        if H > W:  # cartão é 16:9: o quadro em pé no meio, com o próprio quadro borrado atrás
            partes.append("[q]split[q1][q2];[q1]scale=320:180:force_original_aspect_ratio=increase,crop=320:180,gblur=sigma=12,eq=brightness=-0.15[bg];"
                          "[q2]scale=-2:180[fg];[bg][fg]overlay=(W-w)/2:0[o]")
        else:
            partes.append("[q]null[o]")
        os.makedirs(PASTA_CAPAS, exist_ok=True)
        tmp = out + ".tmp.jpg"
        try:
            r = subprocess.run(["ffmpeg", "-y", "-v", "error"] + ([] if img else ["-ss", f"{quando:.3f}"]) + ["-i", cam,
                               "-filter_complex", ";".join(partes), "-map", "[o]", "-frames:v", "1", "-q:v", "4", tmp],
                               capture_output=True, timeout=60)
            if r.returncode == 0 and os.path.isfile(tmp):
                os.replace(tmp, out)
                return out
        except Exception:
            pass
        return None
    return None


def renomear_projeto(nome, novo_bruto):
    """Troca o nome da pasta, o "nome" dentro do projeto.json e a entrada do índice do site."""
    novo = nome_seguro(novo_bruto)
    if not novo:
        return 400, {"ok": False, "erro": "Dá um nome (letras e números)."}
    if novo == nome:
        return 200, {"ok": True, "nome": nome}
    velha, nova = pasta_do(nome), pasta_do(novo)
    if not os.path.isfile(os.path.join(velha, "projeto.json")):
        return 404, {"ok": False, "erro": "Projeto não encontrado."}
    if os.path.exists(nova):
        return 409, {"ok": False, "erro": f"Já existe um projeto chamado {novo}."}
    try:
        with _trava:
            os.rename(velha, nova)
            pj = os.path.join(nova, "projeto.json")
            with open(pj, encoding="utf-8") as f:
                p = json.load(f)
            p["nome"] = novo
            with open(pj, "w", encoding="utf-8") as f:
                json.dump(p, f, ensure_ascii=False, indent=2)
            ind = os.path.join(PASTA_PROJETOS, "indice.json")
            if os.path.isfile(ind):
                with open(ind, encoding="utf-8") as f:
                    lista = json.load(f)
                for x in lista:
                    if x.get("nome") == nome:
                        x["nome"] = novo
                with open(ind, "w", encoding="utf-8") as f:
                    json.dump(lista, f, ensure_ascii=False, indent=1)
    except Exception as e:
        return 500, {"ok": False, "erro": f"Não consegui renomear: {e}"}
    return 200, {"ok": True, "nome": novo}


def apagar_projeto(nome):
    """Move a pasta do projeto pra lixeira do Zaza Edit (fora do repo) e tira do índice do site.
    No próximo Sincronizar a remoção vai pro GitHub. Dá pra recuperar copiando a pasta de volta."""
    pasta = pasta_do(nome)
    if not os.path.isfile(os.path.join(pasta, "projeto.json")):
        return 404, {"ok": False, "erro": "Projeto não encontrado."}
    lixeira = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "ZazaEdit", "lixeira")
    os.makedirs(lixeira, exist_ok=True)
    destino = os.path.join(lixeira, f"{nome}_{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        import shutil
        with _trava:
            shutil.move(pasta, destino)
            ind = os.path.join(PASTA_PROJETOS, "indice.json")
            if os.path.isfile(ind):
                with open(ind, encoding="utf-8") as f:
                    lista = json.load(f)
                with open(ind, "w", encoding="utf-8") as f:
                    json.dump([x for x in lista if x.get("nome") != nome], f, ensure_ascii=False, indent=1)
    except Exception as e:
        return 500, {"ok": False, "erro": f"Não consegui apagar: {e}"}
    return 200, {"ok": True, "lixeira": destino}


def guardar_midia(nome, arquivo_original, leitor, tamanho):
    """Grava o arquivo em projetos/<nome>/midia/ (em pedaços, aguenta vídeo grande) e põe no projeto.json."""
    pasta = pasta_do(nome)
    pj = os.path.join(pasta, "projeto.json")
    if not os.path.isfile(pj):
        return 404, {"ok": False, "erro": "Projeto não encontrado."}
    stem, ext = os.path.splitext(arquivo_original)
    ext = ext.lower()
    if not tipo_da(ext):
        return 400, {"ok": False, "erro": f"{arquivo_original}: não é vídeo, áudio nem imagem."}
    base = nome_seguro(stem, 30) or "midia"
    os.makedirs(os.path.join(pasta, "midia"), exist_ok=True)
    with _trava:
        with open(pj, "r", encoding="utf-8") as f:
            p = json.load(f)
        p.setdefault("midia", {})
        n, k = base, 2
        while n in p["midia"] or os.path.exists(os.path.join(pasta, "midia", n + ext)):
            n = f"{base}_{k}"
            k += 1
        arq = n + ext
        destino = os.path.join(pasta, "midia", arq)
        open(destino + ".enviando", "wb").close()  # reserva o nome
    tmp = destino + ".enviando"
    restante = tamanho
    with open(tmp, "wb") as f:
        while restante > 0:
            b = leitor.read(min(1 << 20, restante))
            if not b:
                break
            f.write(b)
            restante -= len(b)
    if restante > 0:
        os.remove(tmp)
        return 400, {"ok": False, "erro": "O envio foi cortado no meio."}
    os.replace(tmp, destino)
    with _trava:
        with open(pj, "r", encoding="utf-8") as f:
            p = json.load(f)
        p.setdefault("midia", {})[n] = "midia/" + arq
        with open(pj, "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False, indent=2)
    if tipo_da(ext) == "video":
        leve_pronta(destino)  # já começa a cópia leve
    return 200, {"ok": True, "nome": n, "arquivo": arq, "tipo": tipo_da(ext)}


def faixa_de_audio(cam, faixa):
    """WAV mono (22 kHz) só com a faixa de áudio N do arquivo, pra prévia tocar a faixa certa (OmeTV tem 2;
    o navegador só lê a primeira). Fica guardado numa pasta temporária; volta None se o ffmpeg falhar."""
    st = os.stat(cam)
    chave = hashlib.sha1(f"{os.path.abspath(cam)}|{st.st_size}|{st.st_mtime}|{faixa}".encode()).hexdigest()[:16]
    pasta = os.path.join(tempfile.gettempdir(), "editor_faixas")
    os.makedirs(pasta, exist_ok=True)
    out = os.path.join(pasta, chave + ".wav")
    if os.path.isfile(out) and os.path.getsize(out) > 44:
        return out
    tmp = out + f".{threading.get_ident()}.tmp.wav"
    try:
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", cam, "-map", f"0:a:{faixa}", "-vn", "-ac", "1",
                            "-ar", "22050", "-c:a", "pcm_s16le", tmp], capture_output=True, timeout=600,
                           creationflags=SEM_JANELA)
        if r.returncode != 0 or not os.path.isfile(tmp):
            return None
        os.replace(tmp, out)
        return out
    except Exception:
        return None
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ------------------------------------------------------------------ importar XML (v7.27)
# O trabalho todo está em motor/importar_xml.py (o mesmo que os agentes rodam no servidor). Aqui só: escolher o
# arquivo/pasta com o diálogo do Windows, receber o arquivo arrastado (upload) e mostrar no editor a mídia que faltou.

def _ix():
    if AQUI not in sys.path:
        sys.path.insert(0, AQUI)
    import importar_xml
    return importar_xml


def _leve_se_video(cam):
    if tipo_da(os.path.splitext(cam)[1]) == "video":
        leve_pronta(cam)  # cópia leve já começa (igual ao guardar_midia)


PS_ESCOLHER = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$dono = New-Object System.Windows.Forms.Form
$dono.TopMost = $true; $dono.ShowInTaskbar = $false; $dono.Opacity = 0; $dono.StartPosition = 'CenterScreen'
$dono.Show(); $dono.Activate()
if ('__TIPO__' -eq 'saida') {
  $d = New-Object System.Windows.Forms.FolderBrowserDialog
  $d.Description = 'Pasta onde salvar o arquivo exportado'
  $d.ShowNewFolderButton = $true
  if ('__INICIAL__' -ne '') { $d.SelectedPath = '__INICIAL__' }
  $r = $d.ShowDialog($dono); $saida = $d.SelectedPath
} elseif ('__TIPO__' -eq 'pasta') {
  $d = New-Object System.Windows.Forms.FolderBrowserDialog
  $d.Description = 'Pasta onde estão as mídias do XML (procura nas subpastas também)'
  $d.ShowNewFolderButton = $false
  $r = $d.ShowDialog($dono); $saida = $d.SelectedPath
} else {
  $d = New-Object System.Windows.Forms.OpenFileDialog
  $d.Title = 'Importar XML (Premiere / Final Cut 7 / Zaza Edit)'
  $d.Filter = 'XML ou zip (*.xml;*.zip)|*.xml;*.zip|Todos os arquivos (*.*)|*.*'
  $r = $d.ShowDialog($dono); $saida = $d.FileName
}
$dono.Close()
if ($r -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $saida }
"""


def escolher_nativo(tipo, inicial=""):
    """Diálogo do Windows: tipo 'xml' (arquivo .xml/.zip) ou 'pasta'. Devolve o caminho, "" se cancelou,
    None se não tem diálogo aqui (a página usa o <input type=file>). Janela própria: diálogo do pywebview
    (fica preso na janela do Zaza Edit); plano B (Edge --app): diálogo do Windows pelo PowerShell."""
    if JANELA_PROPRIA[0]:
        try:
            import webview
            if webview.windows:
                w = webview.windows[0]
                fd = getattr(webview, "FileDialog", None)
                if tipo in ("pasta", "saida"):
                    ini = inicial if inicial and os.path.isdir(inicial) else ""
                    r = w.create_file_dialog(fd.FOLDER if fd else webview.FOLDER_DIALOG, directory=ini)
                else:
                    r = w.create_file_dialog(fd.OPEN if fd else webview.OPEN_DIALOG, allow_multiple=False,
                                             file_types=("XML ou zip (*.xml;*.zip)", "Todos os arquivos (*.*)"))
                if not r:
                    return ""
                return str(r[0] if isinstance(r, (list, tuple)) else r)
        except Exception as e:
            registrar(f"diálogo do pywebview: {e!r}")
    if EH_WINDOWS:
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command",
                                PS_ESCOLHER.replace("__TIPO__", tipo if tipo in ("pasta", "saida") else "xml")
                                .replace("__INICIAL__", (inicial if inicial and os.path.isdir(inicial) else "").replace("'", "''"))],
                               capture_output=True, timeout=1800, creationflags=SEM_JANELA)
            if r.returncode == 0:
                return r.stdout.decode("utf-8", "replace").strip().lstrip("\ufeff")
            registrar(f"diálogo do PowerShell: código {r.returncode} {r.stderr.decode('utf-8', 'replace')[-400:]}")
        except Exception as e:
            registrar(f"diálogo do PowerShell: {e!r}")
    return None


def importar_xml_app(arquivo, nome_original=None):
    """(código HTTP, resposta) da importação de um .xml/.zip pra pasta de projetos."""
    ix = _ix()
    try:
        r = ix.importar(arquivo, destino=PASTA_PROJETOS, ao_copiar=_leve_se_video, nome_original=nome_original)
        r["pasta"] = os.path.basename(r["pasta"])
        return 200, r
    except ix.ErroImportar as e:
        return 400, {"ok": False, "erro": str(e)}
    except Exception as e:
        registrar(f"importar XML {arquivo}: {e!r}")
        return 500, {"ok": False, "erro": f"Não consegui importar esse XML ({type(e).__name__}: {e}). Manda o arquivo pro King Bot olhar."}


def receber_arquivo(leitor, tamanho, sufixo):
    """Grava o corpo do POST num temporário (em pedaços) e devolve o caminho; None se veio cortado."""
    fd, tmp = tempfile.mkstemp(prefix="zaza_import_", suffix=sufixo)
    restante = tamanho
    with os.fdopen(fd, "wb") as f:
        while restante > 0:
            b = leitor.read(min(1 << 20, restante))
            if not b:
                break
            f.write(b)
            restante -= len(b)
    if restante > 0:
        os.remove(tmp)
        return None
    return tmp


def extra_importacao(nome):
    """Script pro editor quando o projeto veio de um XML com mídia faltando ou avisos ainda não vistos."""
    try:
        info = _ix().ler_info(pasta_do(nome))
    except Exception:
        info = None
    if not info or not (info.get("faltando") or (info.get("avisos") and not info.get("visto"))):
        return ""
    return EXTRA_IMPORTACAO.replace("__NOME__", js_seguro(nome)).replace("__INFO__", js_seguro(info))


EXTRA_IMPORTACAO = """
<style>
#zx-imp { position: fixed; z-index: 9000; right: 14px; bottom: 14px; width: min(440px, calc(100vw - 28px)); max-height: 70vh; overflow: auto;
  background: #1d1d21; color: #e8e8ed; border: 1px solid #3a3a46; border-left: 3px solid #e8a33d; border-radius: 8px; padding: 12px 14px;
  font: 13px/1.45 system-ui, "Segoe UI", sans-serif; box-shadow: 0 10px 30px rgba(0,0,0,.55); }
#zx-imp.ok { border-left-color: #2d7ff9; }
#zx-imp b { display: block; font-size: 14px; margin-bottom: 4px; padding-right: 22px; }
#zx-imp ul { margin: 6px 0 8px; padding-left: 18px; }
#zx-imp li { margin: 1px 0; word-break: break-word; }
#zx-imp .fraco { color: #8c8c98; }
#zx-imp .bts { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }
#zx-imp button { font: inherit; color: inherit; background: #26262c; border: 1px solid #3a3a46; border-radius: 6px; padding: 6px 11px; cursor: pointer; }
#zx-imp button.pri { background: #2d7ff9; border-color: #2d7ff9; color: #fff; font-weight: 600; }
#zx-imp button:disabled { opacity: .5; cursor: default; }
#zx-imp .fechar { position: absolute; top: 6px; right: 6px; padding: 0 8px; background: transparent; border-color: transparent; font-size: 18px; line-height: 24px; }
#zx-imp .msg { margin-top: 6px; color: #9fd08a; }
#zx-imp .msg.erro { color: #ff6b6b; }
</style>
<script>
/* v7.27 Importar XML: mídia que não veio com o XML + avisos do que não deu pra trazer (app_pc injeta). */
(function () {
  const NOME = __NOME__; let INFO = __INFO__;
  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const d = document.createElement('div'); d.id = 'zx-imp'; document.body.appendChild(d);
  let verAvisos = !(INFO.faltando || []).length;
  function desenhar(msg, erro) {
    const f = INFO.faltando || [], av = INFO.avisos || [];
    d.classList.toggle('ok', !f.length);
    let h = '<button class="fechar" title="Fechar" data-a="fechar">&times;</button>';
    if (f.length) {
      h += `<b>Faltam ${f.length} mídia${f.length > 1 ? 's' : ''} do XML</b><div class="fraco">O projeto abriu sem ${f.length > 1 ? 'elas' : 'ela'}. Aponte a pasta onde ${f.length > 1 ? 'estão' : 'está'} (procura nas subpastas também) que o Zaza Edit copia e liga.</div>`;
      h += '<ul>' + f.slice(0, 8).map((x) => `<li title="${esc(x.caminho)}">${esc(x.procurar)}</li>`).join('') + (f.length > 8 ? `<li class="fraco">+${f.length - 8}</li>` : '') + '</ul>';
    } else {
      h += `<b>Importado de ${esc(INFO.origem || 'XML')}</b>`;
    }
    if (av.length && verAvisos) h += '<div class="fraco">O que não deu pra trazer:</div><ul>' + av.map((x) => `<li>${esc(x)}</li>`).join('') + '</ul>';
    h += '<div class="bts">';
    if (f.length) h += '<button class="pri" data-a="pasta">Procurar na pasta...</button>';
    if (av.length && !verAvisos) h += `<button data-a="avisos">Avisos (${av.length})</button>`;
    if (!f.length) h += '<button data-a="visto">Entendi</button>';
    h += '</div>';
    if (msg) h += `<div class="msg${erro ? ' erro' : ''}">${esc(msg)}</div>`;
    d.innerHTML = h;
  }
  async function salvarAntes() {  // religar recarrega a página: não perde edição
    try {
      if (typeof sujo === 'function' && sujo()) {
        await fetch('/api/salvar/' + encodeURIComponent(NOME), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(P) });
        ultimoBaixado = JSON.stringify(P);
      }
    } catch (e) { }
  }
  function fim(r) {
    if (!r.ok) return desenhar(r.erro || 'Não consegui.', true);
    const ach = (r.achados || []).length;
    INFO.faltando = r.faltando || [];
    if (!ach) return desenhar('Não achei nenhuma delas nessa pasta.', true);
    desenhar(`Achei ${ach}. Abrindo de novo...`);
    setTimeout(() => location.reload(), 600);
  }
  function pelaPagina() {  // sem diálogo do Windows (ou ele falhou): a pasta vem pelo navegador e só os arquivos certos sobem
    const inp = document.createElement('input'); inp.type = 'file'; inp.webkitdirectory = true; inp.multiple = true;
    inp.onchange = async () => {
      const quer = new Set((INFO.faltando || []).map((x) => x.procurar.toLowerCase()));
      const arqs = [...inp.files].filter((f) => quer.has(f.name.toLowerCase()));
      if (!arqs.length) return desenhar('Não achei nenhuma delas nessa pasta.', true);
      await salvarAntes();
      let r = { ok: true, achados: [], faltando: INFO.faltando };
      for (let i = 0; i < arqs.length; i++) {
        desenhar(`Copiando ${i + 1}/${arqs.length}: ${arqs[i].name}...`);
        try { r = await (await fetch('/api/religar-arquivo/' + encodeURIComponent(NOME) + '/' + encodeURIComponent(arqs[i].name), { method: 'POST', body: arqs[i] })).json(); }
        catch (e) { r = { ok: false, erro: 'Erro no envio de ' + arqs[i].name }; }
        if (!r.ok) return desenhar(r.erro, true);
      }
      r.achados = arqs.map((f) => f.name); fim(r);
    };
    inp.click();
  }
  d.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-a]'); if (!b) return;
    const a = b.dataset.a;
    if (a === 'fechar') return d.remove();
    if (a === 'avisos') { verAvisos = true; return desenhar(); }
    if (a === 'visto') { fetch('/api/importacao-visto/' + encodeURIComponent(NOME), { method: 'POST' }).catch(() => {}); return d.remove(); }
    if (a === 'pasta') {
      b.disabled = true;
      let r = {};
      try { r = await (await fetch('/api/escolher?tipo=pasta')).json(); } catch (err) { r = {}; }
      if (r.ok && r.caminho) {
        await salvarAntes();
        desenhar('Procurando e copiando (vídeo grande demora)...');
        try { fim(await (await fetch('/api/religar/' + encodeURIComponent(NOME), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pasta: r.caminho }) })).json()); }
        catch (err) { desenhar('Não consegui copiar.', true); }
      } else if (r.ok) { desenhar(); }  // cancelou
      else pelaPagina();
    }
  });
  desenhar();
})();
</script>
"""


# ------------------------------------------------------------------ git

def sincronizar_git():
    if not os.path.isdir(REPO_PROJETOS):
        return {"ok": False, "erro": "Pasta editor-video-projetos não encontrada."}
    try:
        r_pull = subprocess.run(
            ["git", "-C", REPO_PROJETOS, "pull", "--rebase", "origin", "main"],
            capture_output=True, text=True, timeout=30
        )
        subprocess.run(["git", "-C", REPO_PROJETOS, "add", "-A"], capture_output=True, text=True)
        puladas = desmarcar_grandes(REPO_PROJETOS)
        tem_mudanca = subprocess.run(["git", "-C", REPO_PROJETOS, "diff", "--cached", "--quiet"]).returncode != 0
        pushed = False
        if tem_mudanca:
            subprocess.run(
                ["git", "-C", REPO_PROJETOS, "commit", "-m", "Atualização pelo Editor PC"],
                capture_output=True, text=True
            )
            r_push = subprocess.run(
                ["git", "-C", REPO_PROJETOS, "push", "origin", "main"],
                capture_output=True, text=True, timeout=30
            )
            if r_push.returncode != 0:
                return {"ok": False, "erro": r_push.stderr.strip() or "Erro no git push"}
            pushed = True
        return {
            "ok": r_pull.returncode == 0,
            "pull": r_pull.stdout.strip(),
            "pushed": pushed,
            "puladas": puladas,
            "erro": r_pull.stderr.strip() if r_pull.returncode != 0 else ""
        }
    except Exception as e:
        return {"ok": False, "erro": str(e)}


# ------------------------------------------------------------------ atualização pelo GitHub (igual ao Zaza AI)
# A pasta do editor no PC é um clone do repo público zaza-delas/editor-video. "Procurar atualizações"
# busca o main do GitHub; se a VERSAO de lá for maior, troca os arquivos pelos de lá e reinicia o app na
# mesma porta (a janela só recarrega). Os projetos ficam em outra pasta (editor-video-projetos): não mexe.

SEM_JANELA = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: git sem piscar console no Windows


def git(*args, timeout=60, repo=RAIZ):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=timeout,
                          creationflags=SEM_JANELA)


def num_versao(txt):
    return tuple(int(x) for x in re.findall(r"\d+", txt or "0"))


def versao_local():
    try:
        return open(os.path.join(AQUI, "VERSAO"), encoding="utf-8").read().strip()
    except OSError:
        return "0"


def procurar_atualizacao():
    """{ok, local, remota, nova}. Só busca, não troca nada."""
    if not os.path.isdir(os.path.join(RAIZ, ".git")):
        return {"ok": False, "erro": "A pasta do editor não é um clone do GitHub (falta a pasta .git)."}
    try:
        r = git("fetch", "-q", "origin", "main")
        if r.returncode != 0:
            return {"ok": False, "erro": "Sem acesso ao GitHub: " + (r.stderr.strip() or "git fetch falhou")}
        rem = git("show", "origin/main:motor/VERSAO").stdout.strip() or "0"
    except Exception as e:  # git não instalado, sem internet...
        return {"ok": False, "erro": str(e)}
    loc = versao_local()
    return {"ok": True, "local": loc, "remota": rem, "nova": num_versao(rem) > num_versao(loc)}


def aplicar_atualizacao():
    info = procurar_atualizacao()
    if not info.get("ok") or not info.get("nova"):
        return info
    # o que foi mexido à mão nesta pasta vai pra um stash (dá pra recuperar com git stash list), depois fica igual ao GitHub
    git("stash", "push", "-u", "-q", "-m", f"antes da v{info['remota']}")
    r = git("checkout", "-q", "-f", "-B", "main", "origin/main")
    if r.returncode != 0:
        return {"ok": False, "erro": "Não consegui trocar os arquivos: " + r.stderr.strip()}
    info["atualizado"] = True
    return info


def reiniciar(porta):
    """Sobe de novo o próprio app (código novo) na mesma porta.
    Edge --app: a janela é do Edge e continua aberta (a página só recarrega), então o novo sobe sem janela.
    Janela própria (v7.27): a janela é deste processo e morre junto; o novo abre a janela dele na tela inicial."""
    os.environ["EDITOR_PORTA"] = str(porta)
    if JANELA_PROPRIA[0]:
        os.environ.pop("EDITOR_SEM_JANELA", None)
        os.environ["EDITOR_ABRIR"] = "inicio"
    else:
        os.environ["EDITOR_SEM_JANELA"] = "1"
    time.sleep(0.8)  # deixa a resposta chegar na página
    if EH_WINDOWS:  # Windows não tem exec de verdade: abre o novo e fecha este (a porta fica livre)
        subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=RAIZ)
        os._exit(0)
    os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])


# ------------------------------------------------------------------ injeção na página do editor

def js_seguro(obj):
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


EXTRA_EDITOR = """
<script>
/* Tela inicial (app_pc): botão voltar + mídia da pasta do projeto. Não altera o editor_modelo.html. */
(function () {
  const NOME = %(nome)s, ARQUIVOS = %(midias)s;
  // Mídias importadas pela página precisam ser gravadas em projetos/<nome>/midia/.
  // Sem este callback, só a URL blob existia na sessão e o projeto reabria com faixas vazias.
  window.kbEnviarMidia = async (arquivo, caminho, nomeMidia) => {
    const nomeArq = String(caminho || '').split('/').pop();
    if (!nomeArq) throw new Error('Nome de arquivo inválido');
    const r = await fetch('/api/midia/' + encodeURIComponent(NOME) + '/' + encodeURIComponent(nomeArq), {
      method: 'POST', body: arquivo
    });
    let res = {};
    try { res = await r.json(); } catch (e) { }
    if (!r.ok || !res.ok) throw new Error(res.erro || ('HTTP ' + r.status));
    if (res.nome && res.nome !== nomeMidia) throw new Error('O servidor salvou com outro nome (' + res.nome + '). Reimporte a mídia para evitar referência quebrada.');
    if (P.midia && P.midia[nomeMidia] != null) P.midia[nomeMidia] = 'midia/' + (res.arquivo || nomeArq);
    return res;
  };
  setInterval(() => fetch('/api/vivo').catch(() => {}), 20000);  // app fecha sozinho quando a janela fecha
  // v7.27 janela própria: fechar a janela não roda o beforeunload, então o app precisa saber se tem edição não salva
  window.__zazaProjeto = NOME;  // o "Sim, salvar" do fechar usa
  const fetchOriginal = window.fetch;  // Salvar (botão/Ctrl+S) gravou no disco: deixa de contar como edição pendente
  window.fetch = function (u, o) {
    const pr = fetchOriginal.apply(this, arguments);
    try {
      if (typeof u === 'string' && u.indexOf('/api/salvar/') === 0 && o && typeof o.body === 'string') {
        const corpo = o.body;
        pr.then((r) => { if (r.ok) ultimoBaixado = corpo; }).catch(() => {});
      }
    } catch (e) { }
    return pr;
  };
  let sujoAvisado = null;
  setInterval(() => {
    let s = false;
    try { s = !!(NOME && typeof sujo === 'function' && sujo()); } catch (e) { }
    if (s !== sujoAvisado) { sujoAvisado = s; fetch('/api/sujo?v=' + (s ? 1 : 0)).catch(() => { sujoAvisado = null; }); }
  }, 1000);
  const pr = document.querySelector('.pr-badge');  // Zaza Edit: o ícone dele no lugar do "Pr"
  if (pr) { const im = document.createElement('img'); im.src = '/logo.png'; im.alt = 'Zaza Edit'; im.style.cssText = 'width:22px;height:22px;border-radius:5px'; pr.replaceWith(im); }
  // botão direito: nada do menu do navegador (fora de campo de texto); o menu do Zaza Edit entra na fase 2
  document.addEventListener('contextmenu', (e) => { if (!e.target.closest('input, textarea, [contenteditable]')) e.preventDefault(); });
  const voltar = document.getElementById('bt-menu');
  if (voltar) {
    voltar.hidden = false;
    voltar.title = 'Voltar pra tela inicial';
    voltar.onclick = async () => {
      try {
        if (NOME && typeof sujo === 'function' && sujo()) {  // salva antes de sair, igual ao botão Salvar
          await fetch('/api/salvar/' + encodeURIComponent(NOME), { method: 'POST',
            headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(P) });
          ultimoBaixado = JSON.stringify(P);
        }
      } catch (e) { }
      location.href = '/inicio';
    };
  }
  (async function () {
    // v7.36: carrega a biblioteca 4 de cada vez e mostra cada arquivo assim que chega (antes era um por um e o
    // painel só atualizava no fim: projeto importado de XML abria só com o bruto). Arquivo que trava não segura a fila.
    let novos = 0, redesenho = null;
    const mostrar = () => {
      if (redesenho) return;
      redesenho = setTimeout(() => { redesenho = null; try { if (abaSons === 'midia' || abaSons === 'audio') sons(); desenharTimeline(); } catch (e) { } }, 250);
    };
    const um = async (it) => {
      try {
        const base = it.arquivo.replace(/\\.[^.]+$/, '');
        const arqDe = (v) => String((v && typeof v === 'object') ? (v.arquivo || '') : (v || '')).split('/').pop();  // mídia do OmeTV vem como {arquivo, empilhar}
        let nome = Object.keys(P.midia || {}).find(k => arqDe(P.midia[k]) === it.arquivo);
        if (!nome && M[base]) return;           // já veio com cópia leve (midias.json)
        if (nome && M[nome]) return;
        if (!nome) nome = nomeLivre(it.arquivo);
        await registrarMidia(nome, it.url, it.tipo, 'midia/' + it.arquivo, it.duracao);  // v7.53: duração já vem do app
        if (it.escala) for (const el of [els[nome], elsS[nome]]) if (el) el._empK = it.escala;  // cópia leve: recorte do OmeTV em escala
        novos++; mostrar();
      } catch (e) { console.error('mídia', it.arquivo, e); }
    };
    const fila = ARQUIVOS.slice();
    await Promise.all(Array.from({ length: Math.min(4, fila.length) }, async () => { while (fila.length) await um(fila.shift()); }));
    if (novos) {
      if (!isFinite(pxs)) { try { ajustarTimeline(); } catch (e) { } }
      tudo();
    }
    if (ARQUIVOS.some(a => a.preparando)) aviso('Preparando a cópia leve do vídeo (deixa a edição rápida). Na próxima vez que abrir já vem rápido.');
  })();
})();
</script>
"""


# ------------------------------------------------------------------ servidor

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=RAIZ, **kwargs)

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _arquivo(self, caminho, nome_download=None):
        """Manda um arquivo com suporte a Range; nome_download força o navegador a baixar o arquivo."""
        tam = os.path.getsize(caminho)
        tipo = mimetypes.guess_type(caminho)[0] or "application/octet-stream"
        ini, fim, code = 0, tam - 1, 200
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                if a == "":
                    ini = max(0, tam - int(b))
                else:
                    ini = int(a)
                    fim = min(int(b), tam - 1) if b else tam - 1
                if ini > fim or ini >= tam:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{tam}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
            except ValueError:
                ini, fim, code = 0, tam - 1, 200
        self.send_response(code)
        self.send_header("Content-Type", tipo)
        if nome_download:
            seguro = re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.basename(nome_download))
            self.send_header("Content-Disposition", f'attachment; filename="{seguro}"')
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {ini}-{fim}/{tam}")
        self.send_header("Content-Length", str(fim - ini + 1))
        self.end_headers()
        try:
            with open(caminho, "rb") as f:
                f.seek(ini)
                restante = fim - ini + 1
                while restante > 0:
                    b = f.read(min(1 << 20, restante))
                    if not b:
                        break
                    self.wfile.write(b)
                    restante -= len(b)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _menu(self):
        SUJO[0] = False  # página nova: a tela inicial não tem edição pendente
        arq = os.path.join(AQUI, "inicio.html")
        if not os.path.isfile(arq):
            return self._json(500, {"ok": False, "erro": "Faltou o motor/inicio.html"})
        with open(arq, "r", encoding="utf-8") as f:
            self._html(f.read())

    def _editor(self, proj_nome):
        SUJO[0] = False  # página nova (a própria página avisa quando ficar com edição não salva)
        modelo = os.path.join(AQUI, "editor_modelo.html")
        css_path = os.path.join(AQUI, "estilo.css")
        with open(modelo, "r", encoding="utf-8") as f:
            html = f.read()
        css = ""
        if os.path.isfile(css_path):
            with open(css_path, "r", encoding="utf-8") as f:
                css = f.read()
        dados = {"projeto": {"titulo": "Novo Projeto", "trechos": [], "legendas": [], "sfx": [], "sobre": [], "estilo": {}}, "midias": {}}
        pasta = pasta_do(proj_nome)
        try:
            with open(os.path.join(pasta, "projeto.json"), "r", encoding="utf-8") as f:
                dados["projeto"] = json.load(f)
        except Exception:
            pass
        md_path = os.path.join(pasta, "midias.json")
        if os.path.isfile(md_path):
            try:
                with open(md_path, "r", encoding="utf-8") as f:
                    dados["midias"] = json.load(f)
            except Exception:
                pass
        dados["pc_projeto"] = proj_nome
        titulo = "Zaza Edit - " + proj_nome.replace("_", " ")
        html = html.replace("__TITULO__", titulo)
        html = html.replace("/*__CSS_QUADRO__*/", css).replace("/*ESTILO*/", css).replace("{{CSS}}", css)
        html = html.replace("/*__DADOS__*/null", js_seguro(dados))
        extra = EXTRA_EDITOR % {"nome": js_seguro(proj_nome), "midias": js_seguro(listar_midias(proj_nome))}
        extra += extra_importacao(proj_nome)  # v7.27: mídia que faltou ao importar o XML
        antes, sep, depois = html.rpartition("</body>")
        html = (antes + extra + sep + depois) if sep else (html + extra)
        self._html(html)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            proj = qs.get("projeto", [""])[0]
            if nome_valido(proj) and os.path.isfile(os.path.join(pasta_do(proj), "projeto.json")):
                return self._editor(proj)
            return self._menu()

        if path == "/inicio":
            return self._menu()

        if path == "/api/escolher":  # v7.27: diálogo do Windows (xml/zip ou pasta)
            cam = escolher_nativo(qs.get("tipo", ["xml"])[0], qs.get("inicial", [""])[0])
            if cam is None:
                return self._json(200, {"ok": False, "sem_dialogo": True})
            return self._json(200, {"ok": True, "caminho": cam})

        if path == "/api/exportar-pasta":  # v7.40: pasta padrão de saída da exportação
            return self._json(200, {"ok": True, "pasta": pasta_saida_padrao()})

        if path.startswith("/api/importacao/"):  # v7.27: avisos e mídia faltando de um projeto importado
            nome = urllib.parse.unquote(path[len("/api/importacao/"):]).strip("/")
            info = _ix().ler_info(pasta_do(nome)) if nome_valido(nome) else None
            return self._json(200 if info else 404, {"ok": bool(info), "info": info})

        if path.startswith("/api/capa/"):  # miniatura do projeto na tela inicial
            nome = urllib.parse.unquote(path[len("/api/capa/"):]).strip("/")
            jpg = capa_projeto(nome) if nome_valido(nome) else None
            if jpg:
                return self._arquivo(jpg)
            return self._json(404, {"ok": False})

        if path == "/api/projetos":
            return self._json(200, {"ok": True, "projetos": listar_projetos()})

        if path.startswith("/api/exportacao/"):
            partes = path.strip("/").split("/")
            if len(partes) not in (3, 4, 5):
                return self._json(400, {"ok": False, "erro": "Pedido de exportação inválido"})
            job_id = partes[2]
            if not re.fullmatch(r"[0-9a-f]{32}", job_id):
                return self._json(404, {"ok": False, "erro": "Exportação não encontrada"})
            with _TRAVA_EXPORTACOES:
                estado = dict(_EXPORTACOES.get(job_id) or {})
            if not estado:
                return self._json(404, {"ok": False, "erro": "Exportação não encontrada"})
            if len(partes) == 5 and partes[3] == "pacotes":  # v7.49: tabela de pacotes do vídeo (WebCodecs na página)
                t = trabalho_gpu(job_id)
                info = t.pacotes(urllib.parse.unquote(partes[4])) if t else None
                return self._json(200, {"ok": bool(info), "info": info})
            if len(partes) == 5 and partes[3] == "texto":  # v7.49: PNG da camada de textos (export pela placa)
                t = trabalho_gpu(job_id)
                cam = t.png(partes[4]) if t else None
                if cam:
                    return self._arquivo(cam)
                return self._json(404, {"ok": False, "erro": "Texto não encontrado"})
            if len(partes) == 4 and partes[3] == "arquivo":
                cam = estado.get("arquivo")
                if estado.get("status") != "concluido" or not cam or not os.path.isfile(cam):
                    return self._json(409, {"ok": False, "erro": "O vídeo ainda não está pronto"})
                return self._arquivo(cam, estado.get("nome_arquivo") or "video.mp4")
            publico = {k: v for k, v in estado.items() if k not in ("arquivo",)}
            return self._json(200, publico)

        if path == "/logo.png":
            png = os.path.join(RAIZ, "zaza_edit_B.png")
            if os.path.isfile(png):
                return self._arquivo(png)

        if path == "/favicon.ico":  # ícone do Zaza Edit na janela e na barra de tarefas
            ico = os.path.join(RAIZ, "zaza_edit_B.ico")
            if os.path.isfile(ico):
                return self._arquivo(ico)

        if path == "/api/vivo":
            ULTIMO_VIVO[0] = time.time()
            return self._json(200, {"ok": True})

        if path == "/api/sujo":  # v7.27: a página avisa se tem edição não salva (a janela própria pergunta antes de fechar)
            SUJO[0] = qs.get("v", ["0"])[0] == "1"
            return self._json(200, {"ok": True})

        if path == "/api/versao":
            return self._json(200, procurar_atualizacao())

        if path.startswith("/api/projeto/"):
            nome = urllib.parse.unquote(path[len("/api/projeto/"):]).strip("/")
            pasta = pasta_do(nome) if nome_valido(nome) else ""
            pj_path = os.path.join(pasta, "projeto.json")
            if not pasta or not os.path.isfile(pj_path):
                return self._json(404, {"ok": False, "erro": "Projeto não encontrado"})
            with open(pj_path, "r", encoding="utf-8") as f:
                projeto = json.load(f)
            midias = {}
            md_path = os.path.join(pasta, "midias.json")
            if os.path.isfile(md_path):
                with open(md_path, "r", encoding="utf-8") as f:
                    midias = json.load(f)
            return self._json(200, {"ok": True, "projeto": projeto, "midias": midias})

        if path.startswith("/pm/"):  # /pm/<projeto>/<arquivo>: mídia da pasta do projeto
            partes = path[len("/pm/"):].split("/")
            if len(partes) == 2:
                nome, arq = (urllib.parse.unquote(x) for x in partes)
                if nome_valido(nome) and nome_valido(arq):
                    cam = os.path.join(pasta_do(nome), "midia", arq)
                    if os.path.isfile(cam):
                        return self._arquivo(cam)
            return self._json(404, {"ok": False, "erro": "Mídia não encontrada"})

        if path.startswith("/pl/"):  # /pl/<chave>.mp4: cópia leve pra prévia
            arq = os.path.basename(urllib.parse.unquote(path[len("/pl/"):]))
            cam = os.path.join(PASTA_LEVE, arq)
            if re.fullmatch(r"[0-9a-f]{20}\.mp4", arq) and os.path.isfile(cam):
                return self._arquivo(cam)
            return self._json(404, {"ok": False, "erro": "Cópia leve não encontrada"})

        if path.startswith("/pa/"):  # /pa/<projeto>/<arquivo>?faixa=N: só a faixa N de áudio (prévia do som separado)
            partes = path[len("/pa/"):].split("/")
            try:
                faixa = int(qs.get("faixa", ["0"])[0])
            except ValueError:
                faixa = -1
            if len(partes) == 2 and 0 <= faixa < 16:
                nome, arq = (urllib.parse.unquote(x) for x in partes)
                if nome_valido(nome) and nome_valido(arq):
                    cam = os.path.join(pasta_do(nome), "midia", arq)
                    if os.path.isfile(cam):
                        wav = faixa_de_audio(cam, faixa)
                        if wav:
                            return self._arquivo(wav)
            return self._json(404, {"ok": False, "erro": "Faixa não encontrada"})

        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", 0))

        if path.startswith("/api/midia/"):  # corpo = o arquivo em si (não lê tudo na memória)
            partes = path[len("/api/midia/"):].split("/")
            if len(partes) == 2:
                nome, arq = (urllib.parse.unquote(x) for x in partes)
                if nome_valido(nome) and arq:
                    code, obj = guardar_midia(nome, os.path.basename(arq), self.rfile, length)
                    return self._json(code, obj)
            return self._json(400, {"ok": False, "erro": "Pedido inválido"})

        if path.startswith("/api/importar-arquivo/"):  # v7.27: XML/zip arrastado ou escolhido pela página (corpo = o arquivo)
            nome_arq = os.path.basename(urllib.parse.unquote(path[len("/api/importar-arquivo/"):]).replace("\\", "/"))
            ext = os.path.splitext(nome_arq)[1].lower()
            if ext not in (".xml", ".zip"):
                return self._json(400, {"ok": False, "erro": "Escolha um arquivo .xml (ou o .zip que o Zaza Edit gera)."})
            tmp = receber_arquivo(self.rfile, length, ext)
            if not tmp:
                return self._json(400, {"ok": False, "erro": "O envio foi cortado no meio."})
            try:
                code, obj = importar_xml_app(tmp, nome_original=nome_arq)
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return self._json(code, obj)

        if path.startswith("/api/religar-arquivo/"):  # v7.27: mídia faltando que veio pela página (corpo = o arquivo)
            partes = path[len("/api/religar-arquivo/"):].split("/")
            if len(partes) == 2:
                nome, arq = (urllib.parse.unquote(x) for x in partes)
                if nome_valido(nome) and nome_valido(arq):
                    tmp = receber_arquivo(self.rfile, length, os.path.splitext(arq)[1])
                    if not tmp:
                        return self._json(400, {"ok": False, "erro": "O envio foi cortado no meio."})
                    pasta_tmp = tempfile.mkdtemp(prefix="zaza_religar_")
                    try:
                        cam = os.path.join(pasta_tmp, arq)
                        os.replace(tmp, cam)
                        ix = _ix()
                        return self._json(200, ix.religar(pasta_do(nome), arquivos=[cam], ao_copiar=_leve_se_video))
                    except Exception as e:
                        return self._json(400, {"ok": False, "erro": str(e)})
                    finally:
                        import shutil
                        shutil.rmtree(pasta_tmp, ignore_errors=True)
                        if os.path.exists(tmp):
                            os.remove(tmp)
            return self._json(400, {"ok": False, "erro": "Pedido inválido"})

        if path.startswith("/api/exportacao/") and path.strip("/").split("/")[-1] in ("quadros", "h264", "recomecar", "fim", "cancelar"):
            # v7.49: export pela placa de vídeo (corpo dos quadros vai direto pro ffmpeg, sem ler tudo na memória)
            partes = path.strip("/").split("/")
            t = trabalho_gpu(partes[2]) if len(partes) == 4 else None
            if not t:
                self.rfile.read(length) if 0 < length < (1 << 16) else None
                self.close_connection = True
                return self._json(404, {"ok": False, "erro": "Exportação não encontrada"})
            if partes[3] == "quadros":
                qs_q = urllib.parse.parse_qs(parsed.query)
                try:
                    de, ger = int(qs_q.get("de", ["-1"])[0]), int(qs_q.get("ger", ["0"])[0])
                except ValueError:
                    de, ger = -1, 0
                code, obj = t.receber(de, self.rfile, length, ger)
                return self._json(code, obj)
            if partes[3] == "h264":   # v7.50: vídeo já codificado na página (placa de vídeo)
                qs_q = urllib.parse.parse_qs(parsed.query)
                try:
                    de, n, ger = (int(qs_q.get(k, [d])[0]) for k, d in (("de", "-1"), ("n", "0"), ("ger", "0")))
                except ValueError:
                    de, n, ger = -1, 0, 0
                code, obj = t.receber_h264(de, n, self.rfile, length, ger, (qs_q.get("cod") or [""])[0][:120])
                return self._json(code, obj)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            if partes[3] == "fim":
                try:
                    info = json.loads(raw.decode("utf-8") or "{}")
                except Exception:
                    info = None
                code, obj = t.pedir_fim(info)
                return self._json(code, obj)
            if partes[3] == "recomecar":
                try:
                    motivo = json.loads(raw.decode("utf-8") or "{}").get("motivo")
                except Exception:
                    motivo = None
                code, obj = t.recomecar(str(motivo or ""))
                return self._json(code, obj)
            try:
                erro = json.loads(raw.decode("utf-8") or "{}").get("erro")
            except Exception:
                erro = None
            t.cancelar(str(erro) if erro else None)
            return self._json(200, {"ok": True})

        raw = self.rfile.read(length) if length > 0 else b"{}"

        if path == "/api/novo":
            try:
                d = json.loads(raw.decode("utf-8"))
            except Exception:
                return self._json(400, {"ok": False, "erro": "Pedido inválido"})
            code, obj = criar_projeto(d.get("nome"), d.get("formato"))
            return self._json(code, obj)

        if path.startswith("/api/exportacao/") and path.rstrip("/").endswith("/pasta"):
            job_id = path.strip("/").split("/")[2]
            with _TRAVA_EXPORTACOES:
                estado = dict(_EXPORTACOES.get(job_id) or {})
            cam = estado.get("arquivo")
            if not cam or not os.path.isfile(cam):
                return self._json(404, {"ok": False, "erro": "Arquivo não encontrado"})
            try:
                if os.name == "nt":
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(cam)])
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", "-R", cam])
                else:
                    subprocess.Popen(["xdg-open", os.path.dirname(cam)])
            except Exception as e:
                return self._json(500, {"ok": False, "erro": str(e)[-300:]})
            return self._json(200, {"ok": True})

        if path.startswith("/api/exportar/"):
            nome = urllib.parse.unquote(path[len("/api/exportar/"):]).strip("/")
            if not nome_valido(nome) or not os.path.isfile(os.path.join(pasta_do(nome), "projeto.json")):
                return self._json(404, {"ok": False, "erro": "Projeto não encontrado"})
            try:
                opcoes = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                opcoes = {}
            rascunho = bool(opcoes.get("rascunho"))
            gpu = opcoes.get("modo") == "gpu"   # v7.49: "Rápido (placa de vídeo)", experimental
            tipo = opcoes.get("tipo", "mp4")
            qualidade = opcoes.get("qualidade", "padrao")
            resolucao = str(opcoes.get("resolucao") or "projeto").lower().rstrip("p").replace("4k", "2160")
            pasta_saida = str(opcoes.get("pasta_saida") or "").strip()
            if pasta_saida:
                if not os.path.isabs(pasta_saida):
                    return self._json(400, {"ok": False, "erro": "A pasta de saída precisa ser um caminho completo (ex.: C:\\Users\\...)."})
                try:
                    os.makedirs(pasta_saida, exist_ok=True)
                except OSError as e:
                    return self._json(400, {"ok": False, "erro": f"Não consegui usar a pasta {pasta_saida}: {e.strerror or e}"})
                if not os.access(pasta_saida, os.W_OK):
                    return self._json(400, {"ok": False, "erro": f"Sem permissão pra salvar em {pasta_saida}."})
            if tipo not in ("mp4", "video", "audio", "legendas", "xml"):
                return self._json(400, {"ok": False, "erro": "Tipo de exportação inválido."})
            if qualidade not in ("padrao", "alta", "compacta"):
                return self._json(400, {"ok": False, "erro": "Qualidade de exportação inválida."})
            if resolucao not in RESOLUCOES_EXPORT:
                return self._json(400, {"ok": False, "erro": "Resolução de exportação inválida (use 2160, 1080, 720 ou 480)."})
            if gpu and tipo not in ("mp4", "video"):
                return self._json(400, {"ok": False, "erro": "O modo rápido (placa de vídeo) só exporta vídeo (MP4)."})
            motivo_placa = None if gpu else (str(opcoes.get("motivo_placa") or "").strip()[:900] or None)  # v7.51
            for x in list(_EXPORTACOES.values()):  # v7.49: export pela placa largado (página recarregada/fechada) não segura o projeto
                tg = trabalho_gpu(x.get("id")) if x.get("gpu") and x.get("nome") == nome and x.get("status") == "renderizando" else None
                if tg and tg.t_quadros and time.time() - tg.ultimo > 20:
                    tg.cancelar("parou de receber quadros (outra exportação começou no lugar)")
            with _TRAVA_EXPORTACOES:
                ativos = [x for x in _EXPORTACOES.values() if x.get("nome") == nome and x.get("status") in ("na_fila", "renderizando")]
                if ativos:
                    ativo = ativos[0]
                    mesma_opcao = (ativo.get("tipo", "mp4") == tipo and ativo.get("qualidade", "padrao") == qualidade
                                   and ativo.get("resolucao", "projeto") == resolucao and bool(ativo.get("gpu")) == gpu)
                    if mesma_opcao:
                        return self._json(409, {"ok": False, "erro": "Já existe uma exportação com estas opções em andamento", "id": ativo.get("id")})
                    return self._json(409, {"ok": False, "erro": "Já existe uma exportação deste projeto com outras opções. Aguarde ela terminar antes de iniciar outra."})
                job_id = uuid.uuid4().hex
                _EXPORTACOES[job_id] = {"id": job_id, "nome": nome, "status": "na_fila",
                                        "mensagem": "Exportação na fila", "rascunho": rascunho,
                                        "tipo": tipo, "qualidade": qualidade, "resolucao": resolucao, "criado": time.time()}
                if gpu:
                    _EXPORTACOES[job_id]["gpu"] = {"fase": "preparando"}
                    _EXPORTACOES[job_id]["modo"] = "gpu"
            extra = {"pasta_saida": pasta_saida} if pasta_saida else {}
            if resolucao != "projeto":
                extra["resolucao"] = resolucao
            if tipo == "xml" and opcoes.get("balanco") in ("aninhado", "sem"):   # v7.46: movimento do mascote no Premiere
                extra["balanco"] = opcoes["balanco"]
            if motivo_placa and tipo in ("mp4", "video"):
                extra["motivo_placa"] = motivo_placa
            if gpu:
                extra.pop("balanco", None)
                iniciar_exportacao_gpu(nome, job_id, tipo, qualidade, **extra)
                return self._json(202, {"ok": True, "id": job_id, "status": "na_fila", "modo": "gpu"})
            threading.Thread(target=executar_exportacao, args=(nome, job_id, rascunho, tipo, qualidade),
                             kwargs=extra, daemon=True).start()
            return self._json(202, {"ok": True, "id": job_id, "status": "na_fila"})

        if path.startswith("/api/salvar/"):
            nome = urllib.parse.unquote(path[len("/api/salvar/"):]).strip("/")
            if not nome_valido(nome):
                return self._json(400, {"ok": False, "erro": "Nome de projeto inválido"})
            pasta = pasta_do(nome)
            os.makedirs(pasta, exist_ok=True)
            pj_path = os.path.join(pasta, "projeto.json")
            try:
                data = json.loads(raw.decode("utf-8"))
                with _trava:
                    with open(pj_path, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                return self._json(200, {"ok": True})
            except Exception as e:
                return self._json(400, {"ok": False, "erro": str(e)})

        if path.startswith("/api/renomear/"):
            nome = urllib.parse.unquote(path[len("/api/renomear/"):]).strip("/")
            try:
                novo = json.loads(raw.decode("utf-8")).get("nome", "")
            except Exception:
                novo = ""
            code, obj = renomear_projeto(nome, novo) if nome_valido(nome) else (400, {"ok": False, "erro": "Nome inválido"})
            return self._json(code, obj)

        if path.startswith("/api/apagar/"):
            nome = urllib.parse.unquote(path[len("/api/apagar/"):]).strip("/")
            code, obj = apagar_projeto(nome) if nome_valido(nome) else (400, {"ok": False, "erro": "Nome inválido"})
            return self._json(code, obj)

        if path == "/api/importar":  # v7.27: {"caminho": ".../sequencia.xml" ou ".zip"} (veio do diálogo do Windows)
            try:
                cam = json.loads(raw.decode("utf-8")).get("caminho") or ""
            except Exception:
                cam = ""
            if not cam or not os.path.isfile(cam):
                return self._json(400, {"ok": False, "erro": "Arquivo não encontrado."})
            code, obj = importar_xml_app(cam)
            return self._json(code, obj)

        if path.startswith("/api/religar/"):  # v7.27: {"pasta": "..."}: procura a mídia que faltou e copia pro projeto
            nome = urllib.parse.unquote(path[len("/api/religar/"):]).strip("/")
            try:
                pasta = json.loads(raw.decode("utf-8")).get("pasta") or ""
            except Exception:
                pasta = ""
            if not nome_valido(nome) or not pasta:
                return self._json(400, {"ok": False, "erro": "Pedido inválido"})
            ix = _ix()
            try:
                return self._json(200, ix.religar(pasta_do(nome), pasta, ao_copiar=_leve_se_video))
            except ix.ErroImportar as e:
                return self._json(400, {"ok": False, "erro": str(e)})
            except Exception as e:
                registrar(f"religar {nome}: {e!r}")
                return self._json(500, {"ok": False, "erro": f"Não consegui copiar: {e}"})

        if path.startswith("/api/importacao-visto/"):  # v7.27: "Entendi" nos avisos (não mostra mais ao abrir)
            nome = urllib.parse.unquote(path[len("/api/importacao-visto/"):]).strip("/")
            cam = os.path.join(pasta_do(nome), "importar.json") if nome_valido(nome) else ""
            if cam and os.path.isfile(cam):
                with _trava:
                    with open(cam, encoding="utf-8") as f:
                        info = json.load(f)
                    info["visto"] = True
                    with open(cam, "w", encoding="utf-8") as f:
                        json.dump(info, f, ensure_ascii=False, indent=2)
            return self._json(200, {"ok": True})

        if path == "/api/sincronizar":
            return self._json(200, sincronizar_git())

        if path == "/api/atualizar":
            res = aplicar_atualizacao()
            self._json(200, res)
            if res.get("atualizado"):
                threading.Thread(target=reiniciar, args=(self.server.server_address[1],), daemon=True).start()
            return

        return self._json(404, {"ok": False, "erro": "Rota não encontrada"})

    def log_message(self, format, *args):
        pass


class Servidor(socketserver.ThreadingTCPServer):
    daemon_threads = True      # vídeo e página pedem várias coisas ao mesmo tempo
    allow_reuse_address = True


# v7.52: o export pela placa desenha na própria janela; o Chromium freia (timers, render) janela escondida, minimizada
# ou coberta. Estes flags desligam o freio (WebView2 lê a variável; no Edge vão na linha de comando).
FLAGS_SEM_FREIO = ["--disable-features=ElasticOverscroll,CalculateNativeWinOcclusion,IntensiveWakeUpThrottling",
                   "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
                   "--disable-renderer-backgrounding"]


def abrir_janela(url):
    """Plano B (como até a v7.26): Edge/Chrome em modo app. A janela é do Edge, então o Windows agrupa e fixa como Edge."""
    for exe in [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]:
        if os.path.isfile(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=1440,900"] + FLAGS_SEM_FREIO)
            return
    webbrowser.open(url)


# ------------------------------------------------------------------ programa normal no Windows (v7.25)
# Pedido do Zaza: abrir como programa, sem terminal. O atalho "Zaza Edit" (área de trabalho e menu Iniciar)
# roda o pythonw.exe (Python sem console). No plano B (Edge --app) não tem como fechar o servidor junto da janela,
# então as páginas avisam que estão vivas (/api/vivo) e o app se fecha sozinho quando ninguém avisa mais.

ULTIMO_VIVO = [time.time()]
SEM_AVISO_FECHA = 180  # s; aba minimizada só roda timer 1x por minuto no Chrome/Edge
SUJO = [False]           # a página do editor avisa (/api/sujo) se tem edição não salva
JANELA_PROPRIA = [False]  # True quando a janela é a do pywebview (deste processo)

PASTA_APP = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "ZazaEdit")
ARQ_LOG = os.path.join(PASTA_APP, "app.log")
_trava_log = threading.Lock()


def log(*a):
    if sys.stdout:  # pythonw.exe não tem stdout
        try:
            print(*a, flush=True)
        except Exception:
            pass


def registrar(msg):
    """Diário do app em %LOCALAPPDATA%\\ZazaEdit\\app.log (pythonw não tem console; é por aqui que dá pra ver o que houve)."""
    log(msg)
    try:
        with _trava_log:
            os.makedirs(PASTA_APP, exist_ok=True)
            modo = "w" if os.path.isfile(ARQ_LOG) and os.path.getsize(ARQ_LOG) > 256 * 1024 else "a"
            with open(ARQ_LOG, modo, encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg).rstrip() + "\n")
    except Exception:
        pass


def vigia_fechar():
    while True:
        time.sleep(15)
        if time.time() - ULTIMO_VIVO[0] > SEM_AVISO_FECHA:
            os._exit(0)


# ------------------------------------------------------------------ janela própria (v7.27)
# Pedido do Zaza: fixado na barra de tarefas aparecia o ícone e o nome do Edge ("Edge Browser"), porque a janela
# era do processo do Edge. Agora a janela é deste processo (pywebview + WebView2, que já vem no Windows 11) e o
# processo, a janela e os atalhos levam o mesmo AppUserModelID: o Windows agrupa e fixa como "Zaza Edit", com o
# ícone dele, e clicar no fixado roda o pythonw app_pc.py. Na primeira vez o app instala o pywebview sozinho
# (pip do mesmo Python, sem terminal). Se não der (sem internet, erro, sem WebView2), cai no Edge --app como antes.

APP_ID = "ZazaDelas.ZazaEdit"
ICO = os.path.join(RAIZ, "zaza_edit_B.ico")
PASTA_WEBVIEW = os.path.join(PASTA_APP, "WebView2")       # cache/localStorage da janela própria
PYWEBVIEW_PACOTE = "pywebview==6.2.1"  # versão lida com este código (usa winforms/edgechromium dela)
MARCA_FALHOU = os.path.join(PASTA_APP, "janela-propria-falhou.txt")
REPETIR_INSTALACAO = 6 * 3600  # s; sem internet não tenta o pip a cada abertura
ESPERA_CARREGAR = 45  # s; janela própria que não carrega a página nesse tempo (WebView2 quebrado) cai no Edge

# System.AppUserModel.* (propkey.h): fmtid {9F4C2855-...}, pid 2 RelaunchCommand, 3 RelaunchIconResource,
# 4 RelaunchDisplayNameResource, 5 ID
FMTID_APPUSERMODEL = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"
IID_IPROPERTYSTORE = "{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}"
PID_COMANDO, PID_ICONE, PID_NOME, PID_ID = 2, 3, 4, 5


class _GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


class _PROPVARIANT(ctypes.Structure):  # só o caso texto (VT_LPWSTR); 24 bytes no Windows 64 bits
    _fields_ = [("vt", ctypes.c_uint16), ("r1", ctypes.c_uint16), ("r2", ctypes.c_uint16), ("r3", ctypes.c_uint16),
                ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]


def _guid(txt):
    return _GUID.from_buffer_copy(uuid.UUID(txt).bytes_le)


def _props_appid(alvo, pares):
    """Grava textos System.AppUserModel.* no IPropertyStore de um atalho .lnk (alvo = caminho) ou de uma janela
    (alvo = hwnd). pares = [(pid, texto)]. Levanta OSError se o Windows recusar."""
    from ctypes import wintypes
    ctypes.windll.ole32.CoInitializeEx(None, 2)  # STA; se a thread já tem COM, só segue
    shell32 = ctypes.windll.shell32
    iid, pps = _guid(IID_IPROPERTYSTORE), ctypes.c_void_p()
    if isinstance(alvo, str):
        f = shell32.SHGetPropertyStoreFromParsingName
        f.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
        f.restype = ctypes.c_long
        hr = f(alvo, None, 2, ctypes.byref(iid), ctypes.byref(pps))  # 2 = GPS_READWRITE
    else:
        f = shell32.SHGetPropertyStoreForWindow
        f.argtypes = [wintypes.HWND, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
        f.restype = ctypes.c_long
        hr = f(alvo, ctypes.byref(iid), ctypes.byref(pps))
    if hr < 0 or not pps.value:
        raise OSError(f"sem property store (0x{hr & 0xFFFFFFFF:08X})")
    tabela = ctypes.cast(pps, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]  # vtable do IPropertyStore
    Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(tabela[2])
    SetValue = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PROPERTYKEY),
                                  ctypes.POINTER(_PROPVARIANT))(tabela[6])
    Commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(tabela[7])
    try:
        for pid, texto in pares:
            buf = ctypes.create_unicode_buffer(texto)
            pv = _PROPVARIANT()
            pv.vt, pv.p = 31, ctypes.addressof(buf)  # 31 = VT_LPWSTR (o Windows copia o texto)
            chave = _PROPERTYKEY(_guid(FMTID_APPUSERMODEL), pid)
            hr = SetValue(pps, ctypes.byref(chave), ctypes.byref(pv))
            if hr < 0:
                raise OSError(f"SetValue pid {pid} (0x{hr & 0xFFFFFFFF:08X})")
        hr = Commit(pps)
        if hr < 0 and isinstance(alvo, str):  # no atalho o Commit é o que grava o arquivo
            raise OSError(f"Commit (0x{hr & 0xFFFFFFFF:08X})")
    finally:
        Release(pps)


def definir_appid_processo():
    """Antes de qualquer janela: as janelas deste processo agrupam como Zaza Edit, não como Python."""
    try:
        from ctypes import wintypes
        f = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        f.argtypes, f.restype = [wintypes.LPCWSTR], ctypes.c_long
        hr = f(APP_ID)
        if hr < 0:
            registrar(f"SetCurrentProcessExplicitAppUserModelID falhou (0x{hr & 0xFFFFFFFF:08X})")
    except Exception as e:
        registrar(f"AppUserModelID do processo: {e!r}")


def exe_sem_console():
    exe = sys.executable
    pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return pw if os.path.isfile(pw) else exe


def comando_relancar():
    return f'"{exe_sem_console()}" "{os.path.abspath(__file__)}"'


def _caixa(hwnd, texto, botoes):
    """MessageBox do Windows com o título Zaza Edit. Devolve o botão (6 Sim, 7 Não, 2 Cancelar, 1 OK)."""
    from ctypes import wintypes
    f = ctypes.windll.user32.MessageBoxW
    f.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    f.restype = ctypes.c_int
    return f(hwnd or None, texto, "Zaza Edit", botoes)


def com_aviso_preparando(trabalho):
    """Roda trabalho() numa thread e, enquanto isso, mostra uma janelinha "Preparando..." (tkinter, se tiver)."""
    res = {}

    def alvo():
        try:
            res["v"] = trabalho()
        except Exception as e:
            registrar(f"preparando: {e!r}")

    t = threading.Thread(target=alvo, daemon=True)
    t.start()
    try:
        import tkinter as tk
    except Exception:  # Python sem tkinter: a janelinha sai pelo PowerShell (WinForms), que todo Windows tem
        proc = _aviso_powershell() if EH_WINDOWS else None
        t.join()
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        return res.get("v")
    try:
        raiz = tk.Tk()
        raiz.title("Zaza Edit")
        try:
            raiz.iconbitmap(ICO)
        except Exception:
            pass
        raiz.resizable(False, False)
        raiz.configure(bg="#121215")
        tk.Label(raiz, text="Preparando a janela do Zaza Edit...\nSó na primeira vez (pode levar 1 ou 2 minutos).",
                 bg="#121215", fg="#e8e8ea", font=("Segoe UI", 11), padx=32, pady=24, justify="center").pack()
        raiz.update_idletasks()
        w, h = raiz.winfo_reqwidth(), raiz.winfo_reqheight()
        raiz.geometry(f"+{(raiz.winfo_screenwidth() - w) // 2}+{(raiz.winfo_screenheight() - h) // 2}")
        raiz.protocol("WM_DELETE_WINDOW", lambda: None)  # fechar a janelinha não interrompe a instalação

        def olhar():
            if t.is_alive():
                raiz.after(300, olhar)
            else:
                raiz.destroy()

        olhar()
        raiz.mainloop()
    except Exception as e:  # sem tkinter / sem tela: só espera
        log(f"sem aviso de preparando: {e!r}")
    t.join()
    return res.get("v")


def _aviso_powershell():
    ico = f"$f.Icon=New-Object Drawing.Icon('{ICO}');" if os.path.isfile(ICO) else ""
    ps = ("Add-Type -AssemblyName System.Windows.Forms;Add-Type -AssemblyName System.Drawing;"
          "$f=New-Object Windows.Forms.Form;$f.Text='Zaza Edit';$f.Width=470;$f.Height=150;"
          "$f.StartPosition='CenterScreen';$f.FormBorderStyle='FixedDialog';$f.MaximizeBox=$false;$f.MinimizeBox=$false;"
          "$f.ControlBox=$false;$f.TopMost=$true;$f.BackColor=[Drawing.Color]::FromArgb(18,18,21);" + ico +
          "$l=New-Object Windows.Forms.Label;$l.Dock='Fill';$l.TextAlign='MiddleCenter';"
          "$l.ForeColor=[Drawing.Color]::FromArgb(232,232,234);$l.Font=New-Object Drawing.Font('Segoe UI',11);"
          "$l.Text='Preparando a janela do Zaza Edit...'+[Environment]::NewLine+'Só na primeira vez (pode levar 1 ou 2 minutos).';"
          "$f.Controls.Add($l);[Windows.Forms.Application]::Run($f)")
    try:
        return subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=SEM_JANELA)
    except Exception as e:
        log(f"sem aviso de preparando: {e!r}")
        return None


def _importar_pywebview():
    try:
        import webview
        return webview
    except Exception as e:
        log(f"pywebview não carregou: {e!r}")
        return None


def _instalar_pywebview():
    """pip install do pywebview no mesmo Python do app (python.exe com CREATE_NO_WINDOW: sem terminal na tela)."""
    pasta = os.path.dirname(sys.executable)
    py = next((c for c in (os.path.join(pasta, n) for n in ("python.exe", "python3", "python")) if os.path.isfile(c)),
              sys.executable)
    cmd = [py, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--no-warn-script-location",
           PYWEBVIEW_PACOTE]
    amb = dict(os.environ, PYTHONIOENCODING="utf-8", PIP_NO_INPUT="1")

    def roda(c):
        r = subprocess.run(c, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                           env=amb, creationflags=SEM_JANELA)
        return r.returncode, (r.stdout or "") + (r.stderr or "")

    try:
        code, out = roda(cmd)
        if code != 0 and "No module named pip" in out:
            roda([py, "-m", "ensurepip", "--upgrade"])
            code, out = roda(cmd)
        if code != 0 and any(x in out for x in ("Permission", "Access is denied", "Acesso negado", "WinError 5")):
            code, out = roda(cmd + ["--user"])
        registrar(f"pip install {PYWEBVIEW_PACOTE}: código {code}\n{out[-2000:]}")
        return code == 0
    except Exception as e:
        registrar(f"pip install {PYWEBVIEW_PACOTE} falhou: {e!r}")
        return False


def carregar_pywebview():
    """O módulo webview, instalando na primeira vez. None = usar o Edge --app."""
    wv = _importar_pywebview()
    if wv is not None or not EH_WINDOWS:
        return wv
    try:
        if time.time() - os.path.getmtime(MARCA_FALHOU) < REPETIR_INSTALACAO:
            return None  # falhou há pouco (sem internet?): não segura a abertura de novo
    except OSError:
        pass
    registrar("pywebview não instalado: instalando (só na primeira vez)")
    if com_aviso_preparando(_instalar_pywebview):
        importlib.invalidate_caches()
        for k in [k for k in sys.modules if k == "webview" or k.startswith("webview.")]:
            del sys.modules[k]
        try:
            import site
            us = site.getusersitepackages()
            if os.path.isdir(us) and us not in sys.path:
                site.addsitedir(us)
        except Exception:
            pass
        wv = _importar_pywebview()
    try:
        os.makedirs(PASTA_APP, exist_ok=True)
        if wv is None:
            with open(MARCA_FALHOU, "w", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " pip ou import do pywebview falhou (ver app.log)\n")
        elif os.path.isfile(MARCA_FALHOU):
            os.remove(MARCA_FALHOU)
    except OSError:
        pass
    return wv


def _sem_zoom(win):
    """Ctrl + roda do mouse e Ctrl +/-/0 não dão zoom na página (o pywebview 6 deixa o zoom do WebView2 ligado)."""
    try:
        from System import Func, Type
        form = win.native

        def faz():
            try:
                form.webview.CoreWebView2.Settings.IsZoomControlEnabled = False
            except Exception as e:
                registrar(f"zoom: {e!r}")

        form.Invoke(Func[Type](faz))
    except Exception as e:
        registrar(f"zoom: {e!r}")


ESPERA_SALVAR_FECHAR = 12  # segundos que o X espera o salvar antes de oferecer fechar sem salvar
JS_SALVAR_AO_FECHAR = """(function () {
  try {
    if (typeof P === 'undefined' || !window.__zazaProjeto) return -2;
    var x = new XMLHttpRequest();
    x.open('POST', '/api/salvar/' + encodeURIComponent(window.__zazaProjeto), false);
    x.setRequestHeader('Content-Type', 'application/json');
    x.send(JSON.stringify(P));
    if (x.status === 200) { try { ultimoBaixado = JSON.stringify(P); } catch (e) { } }
    return x.status;
  } catch (e) { return -1; }
})()"""


def abrir_janela_propria(url):
    """Abre a janela do Zaza Edit (pywebview/WebView2) e só volta quando ela fecha.
    True = a janela abriu e já fechou (é hora de desligar). False = não deu: usar o Edge --app."""
    if not EH_WINDOWS or os.environ.get("EDITOR_JANELA", "").lower() == "edge":
        return False
    webview = carregar_pywebview()
    if webview is None:
        return False
    try:
        from webview.platforms import winforms as wf  # carrega o .NET (pythonnet) e procura o WebView2
        if not getattr(wf, "is_chromium", False):  # sem WebView2 o pywebview cairia no Internet Explorer: não
            registrar("WebView2 não encontrado: abrindo pelo Edge --app")
            return False
    except Exception as e:
        registrar(f"pywebview/.NET não carregou: {e!r}")
        return False
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True  # Baixar projeto: abre o "Salvar como" (sem isso o pywebview cancela)
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    except Exception as e:
        registrar(f"settings do pywebview: {e!r}")

    st = {"carregou": False, "falhou": False, "zoom": False, "salvando": False}
    win = webview.create_window(
        "Zaza Edit", url, width=1440, height=900, min_size=(1000, 620), maximized=True,
        background_color="#121215",  # fundo da tela inicial: sem clarão branco ao abrir
        text_select=True,    # o pywebview tira a seleção de texto da página toda se ficar False
        draggable=True,      # e bloqueia arrastar <img>/<a> (miniaturas da mídia pra timeline)
        zoomable=False)

    def hwnd():
        try:
            return int(win.native.Handle.ToInt64())
        except Exception:
            return 0

    def antes_de_mostrar():  # thread da janela, antes de ela aparecer: o botão já nasce como Zaza Edit
        try:
            pares = [(PID_ID, APP_ID), (PID_COMANDO, comando_relancar()), (PID_NOME, "Zaza Edit")]
            if os.path.isfile(ICO):
                pares.insert(1, (PID_ICONE, ICO + ",0"))
            _props_appid(hwnd(), pares)
        except Exception as e:
            registrar(f"AppUserModelID da janela: {e!r}")

    def carregou():  # a cada página carregada (tela inicial, editor)
        st["carregou"] = True
        if not st["zoom"]:
            st["zoom"] = True
            _sem_zoom(win)
        try:
            t = win.evaluate_js("document.title")
            win.set_title(t if isinstance(t, str) and t.strip() and not t.startswith("__") else "Zaza Edit")
        except Exception:
            pass

    def fechar_ja():  # v7.37: se a janela não fechar (página travada), desliga o app mesmo assim
        threading.Timer(6, lambda: os._exit(0)).start()
        try:
            win.destroy()
        except Exception:
            os._exit(0)

    def salvar_e_fechar():
        # v7.37: a página travada (vídeo de 53 min) segurava o salvar pra sempre e o X nunca fechava. Agora espera
        # ESPERA_SALVAR_FECHAR s; sem resposta, pergunta se fecha sem salvar.
        res = {}

        def tentar():
            try:
                res["r"] = win.evaluate_js(JS_SALVAR_AO_FECHAR)
            except Exception as e:
                res["r"] = repr(e)
        t = threading.Thread(target=tentar, daemon=True)
        t.start()
        t.join(ESPERA_SALVAR_FECHAR)
        r = res.get("r", "sem resposta")
        if r == 200:
            SUJO[0] = False
            return fechar_ja()
        registrar(f"salvar ao fechar: {r!r}")
        if _caixa(0, "Não consegui salvar o projeto (o editor não respondeu).\n\nFechar mesmo assim, sem salvar?", 0x4 | 0x30 | 0x40000) == 6:
            SUJO[0] = False
            return fechar_ja()
        st["salvando"] = False

    def fechando():  # thread da janela; False cancela o fechamento
        if not SUJO[0] or st["falhou"]:
            return True
        if st["salvando"]:
            return False
        r = _caixa(hwnd(), "Salvar as mudanças do projeto antes de fechar?", 0x3 | 0x30)  # Sim/Não/Cancelar
        if r == 6:  # Sim: salva pela página (não dá pra esperar a página aqui) e fecha depois
            st["salvando"] = True
            threading.Thread(target=salvar_e_fechar, daemon=True).start()
            return False
        return r == 7  # Não fecha sem salvar; Cancelar/X continua aberto

    def vigia_carregar():  # WebView2 que não sobe deixa a janela em branco: fecha e vai pelo Edge
        if not win.events.loaded.wait(ESPERA_CARREGAR):
            st["falhou"] = True
            registrar(f"a janela própria não carregou em {ESPERA_CARREGAR} s: abrindo pelo Edge --app")
            try:
                win.destroy()
            except Exception:
                pass

    win.events.before_show += antes_de_mostrar
    win.events.loaded += carregou
    win.events.closing += fechando
    threading.Thread(target=vigia_carregar, daemon=True).start()
    JANELA_PROPRIA[0] = True
    try:
        from importlib.metadata import version
        ver = version("pywebview")
    except Exception:
        ver = "?"
    if not os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"):  # vale por cima do que o pywebview põe (inclui o dele)
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = " ".join(FLAGS_SEM_FREIO)
    registrar(f"abrindo a janela própria (pywebview {ver}) em {url}")
    try:
        webview.start(gui="edgechromium", private_mode=False, storage_path=PASTA_WEBVIEW,
                      icon=ICO if os.path.isfile(ICO) else None)
    except Exception as e:
        registrar(f"a janela própria deu erro: {e!r}")
        if not st["carregou"]:
            st["falhou"] = True
    if st["falhou"]:
        JANELA_PROPRIA[0] = False
        return False
    return True


def criar_atalhos():
    """Cria/atualiza o atalho 'Zaza Edit' (pythonw, sem terminal, com o ícone) na área de trabalho e no menu Iniciar,
    com o AppUserModelID do app (v7.27): é por ele que o Windows fixa na barra como Zaza Edit e sabe como reabrir."""
    if not EH_WINDOWS:
        return
    exe = exe_sem_console()
    script = os.path.abspath(__file__)
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
          "$s=New-Object -ComObject WScript.Shell;"
          "foreach($d in @([Environment]::GetFolderPath('Desktop'),(Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs'))){"
          "$l=$s.CreateShortcut((Join-Path $d 'Zaza Edit.lnk'));"
          f"$l.TargetPath='{exe}';$l.Arguments='\"{script}\"';$l.WorkingDirectory='{RAIZ}';"
          + (f"$l.IconLocation='{ICO}';" if os.path.isfile(ICO) else "")
          + "$l.Description='Zaza Edit: editor de vídeo';$l.Save();Write-Output $l.FullName}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, timeout=30, creationflags=SEM_JANELA)
    except Exception as e:
        registrar(f"atalhos: {e!r}")
        return
    linhas = r.stdout.decode("utf-8", "replace").replace("\ufeff", "").splitlines()
    caminhos = [x.strip() for x in linhas if x.strip().lower().endswith(".lnk")]
    ok = 0
    for cam in caminhos:
        try:
            if os.path.isfile(cam):
                _props_appid(cam, [(PID_ID, APP_ID)])
                ok += 1
        except Exception as e:
            registrar(f"AppUserModelID no atalho {cam}: {e!r}")
    if ok < 2:
        registrar(f"atalhos com AppUserModelID: {ok} de {len(caminhos)} (powershell {r.returncode}: "
                  f"{r.stderr.decode('utf-8', 'replace')[-500:]})")


def puxar_projetos():
    """Ao abrir: traz do GitHub os projetos que os agentes do King Bot subiram (só puxa; enviar é no Sincronizar)."""
    if os.path.isdir(os.path.join(REPO_PROJETOS, ".git")):
        try:
            git("pull", "-q", "--rebase", "--autostash", "origin", "main", timeout=120, repo=REPO_PROJETOS)
        except Exception:
            pass


def main():
    if EH_WINDOWS:
        definir_appid_processo()
    porta = int(os.environ.get("EDITOR_PORTA") or 0)  # reinício depois de atualizar: mesma porta
    for _ in range(20):
        try:
            httpd = Servidor(("127.0.0.1", porta), Handler)
            break
        except OSError:  # a porta antiga ainda está fechando
            time.sleep(0.25)
    else:
        httpd = Servidor(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    abrir = os.environ.pop("EDITOR_ABRIR", "").lstrip("/")  # reinício da janela própria: volta na tela inicial
    log(f"Editor PC rodando em {url}")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    threading.Thread(target=criar_atalhos, daemon=True).start()
    threading.Thread(target=puxar_projetos, daemon=True).start()
    if os.environ.get("EDITOR_SEM_JANELA") != "1":
        if abrir_janela_propria(url + abrir):
            os._exit(0)  # a janela fechou: o app desliga na hora (sem esperar os 3 min do plano B)
        abrir_janela(url + abrir)
    ULTIMO_VIVO[0] = time.time()  # a instalação do pywebview pode ter levado minutos
    if not os.environ.get("EDITOR_NAO_FECHA"):
        threading.Thread(target=vigia_fechar, daemon=True).start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
