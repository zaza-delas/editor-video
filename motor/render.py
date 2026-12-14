#!/usr/bin/env python3
"""Motor de render do editor do Zaza.

Lê um projeto.json (formato em LEIA-ME.md) e gera o vídeo final com ffmpeg.
Legendas e balão são desenhados com o mesmo CSS do editor (estilo.css) pelo
Chromium, viram PNG transparente e entram por cima do vídeo.

Uso:
  python3 render.py projeto.json                 # vídeo final (1080x1920)
  python3 render.py projeto.json --rascunho      # rápido, 540x960, pra conferir
  python3 render.py projeto.json --info          # só mostra a linha do tempo
  python3 render.py projeto.json --quadros 1.2 5 # depois do render, tira JPGs nesses tempos
  python3 render.py projeto.json --saida x.mp4
  python3 render.py projeto.json --xml           # XML pro Premiere (pasta <nome>_premiere + zip), sem renderizar
"""
import argparse
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import efeitos as FX  # noqa: E402  (v7.23: efeitos e transições)

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
FONTE = os.path.join(RAIZ, "fontes", "Montserrat.ttf")
CSS = os.path.join(AQUI, "estilo.css")
IMAGENS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

# Windows (v7.19): saída em UTF-8 mesmo quando o terminal/agente lê por pipe (cp1252 quebrava com emoji)
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def ff_caminho(c):
    """Caminho pra lista ffconcat: barra normal funciona no ffmpeg do Windows e do Linux."""
    return os.path.abspath(c).replace("\\", "/")


def ff_filtro_caminho(c):
    """Caminho dentro de um filtro (ex.: arnndn=m=...): no Windows o 'C:' precisa de escape."""
    return ff_caminho(c).replace(":", "\\:")


def abrir_navegador(pw):
    """Chromium do servidor; no PC usa o Chrome (ou Edge) instalado; senão o do Playwright."""
    if os.path.exists("/usr/bin/chromium"):
        return pw.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
    for canal in ("chrome", "msedge", None):
        try:
            return pw.chromium.launch(channel=canal) if canal else pw.chromium.launch()
        except Exception as e:
            ultimo = e
    raise ErroProjeto(f"não achei navegador pra desenhar a legenda (instale o Chrome ou rode: playwright install chromium): {ultimo}")

# chave do projeto.json -> variável CSS
VARS_LEGENDA = {
    "y": "--leg-y", "largura": "--leg-largura", "tam_en": "--tam-en", "tam_pt": "--tam-pt",
    "cor_en": "--cor-en", "cor_pt": "--cor-pt", "contorno_en": "--contorno-en",
    "contorno_pt": "--contorno-pt", "espaco": "--leg-espaco",
    "fonte_en": "--fonte-en", "fonte_pt": "--fonte-pt", "x": "--leg-x", "peso_en": "--peso-en",
}
VARS_BALAO = {
    "y": "--balao-y", "largura": "--balao-largura", "tam": "--balao-tam",
    "fundo": "--balao-fundo", "cor": "--balao-cor", "fonte": "--balao-fonte",
}
SEM_PX = {"cor_en", "cor_pt", "fundo", "cor", "peso_en"}


class ErroProjeto(Exception):
    pass


def pista_cfg(p, tipo, pista=0):
    """Configuração persistente da faixa; aceita chaves numéricas antigas e strings JSON."""
    todas = p.get("pistas") or {}
    tipo_cfg = todas.get(tipo) or {}
    return tipo_cfg.get(str(pista), tipo_cfg.get(pista, {})) or {}


def pista_oculta(p, tipo, pista=0):
    return bool(pista_cfg(p, tipo, pista).get("oculta"))


def pista_bloqueada(p, tipo, pista=0):
    return bool(pista_cfg(p, tipo, pista).get("bloqueada"))


def pista_muda(p, tipo, pista=0):
    return bool(pista_cfg(p, tipo, pista).get("muda"))


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- progresso (barra da exportação)
# O app define PROGRESSO = função(porcentagem 0-100, etapa). Cada parte do render ocupa uma faixa da barra;
# o ffmpeg conta quanto do vídeo já fez (-progress) e a barra anda dentro da faixa. Nunca volta pra trás.
PROGRESSO = None
_PROG = {"a": 0.0, "b": 1.0, "ult": 0.0, "etapa": ""}


def etapa(a, b, nome):
    _PROG.update(a=a, b=b, etapa=nome + _PROG.get("aviso", ""))
    avancar(0.0)


def faixa_atual():
    return _PROG["a"], _PROG["b"]


def sub_etapa(pai, i0, i1, nome):
    a, b = pai
    etapa(a + (b - a) * i0, a + (b - a) * i1, nome)


def avancar(frac):
    a, b = _PROG["a"], _PROG["b"]
    v = max(_PROG["ult"], min(b, a + (b - a) * max(0.0, min(1.0, frac))))
    _PROG["ult"] = v
    if PROGRESSO:
        try:
            PROGRESSO(round(v * 100, 1), _PROG["etapa"])
        except Exception:
            pass


# ---------------------------------------------------------------- vigia do ffmpeg (v7.46, "trava em 63%")
# Nenhum ffmpeg do export pode ficar parado sem fim: todos rodam com -progress (o ffmpeg escreve um bloco a cada
# meio segundo) e um vigia olha se o trabalho anda (quadros, tempo, tamanho do arquivo) e se o processo gasta
# processador. Parado (nada anda E processador parado, como no PC do Zaza: 0%) por SEM_SINAL segundos, ou nada
# andando por VEZES_COM_CPU x SEM_SINAL mesmo gastando processador (laço sem fim): o ffmpeg é morto e volta RC_PARADO; quem
# chamou refaz sem a placa de vídeo / um por vez e avisa na barra. ZAZA_RENDER_SEM_SINAL muda o prazo (testes).
try:
    SEM_SINAL = max(1.0, float(os.environ.get("ZAZA_RENDER_SEM_SINAL", "150")))
except ValueError:
    SEM_SINAL = 150.0
VEZES_COM_CPU = 8          # gastando processador sem andar: espera 8x mais (150 s -> 20 min). PC lento de verdade
                           # (4K, preset medium) gasta processador um tempo antes do 1º quadro sair, e isso não é trava
RC_PARADO = -9009          # returncode de "parou sem sinal de vida e foi morto pelo vigia"
CHAVES_SINAL = ("frame=", "out_time_us=", "total_size=")  # o que conta como andar
_PARADOS = []              # (o que, comando) de cada ffmpeg morto pelo vigia neste render (resumo / testes)


def avisar(texto):
    """Um ffmpeg travou e vai ser refeito: `texto` (o detalhe) vai pro log e a barra ganha um aviso curto que
    conta quantas vezes ("· 1 passo travou e foi refeito"), no lugar do aviso anterior de trava."""
    log(texto)
    n = _PROG.get("travas", 0) + 1
    _PROG["travas"] = n
    antigo = _PROG.get("aviso", "")
    novo = _PROG.get("aviso_mem", "") + (" · 1 passo travou e foi refeito" if n == 1 else
                                         f" · {n} passos travaram e foram refeitos")
    _PROG["aviso"] = novo
    et = _PROG.get("etapa", "")
    if antigo and et.endswith(antigo):
        et = et[:-len(antigo)]
    _PROG["etapa"] = et + novo
    avancar(0.0)


def _tempo_cpu(pr):
    """Segundos de processador que o processo já gastou (None se não deu pra medir)."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            c, e, k, u = (wintypes.FILETIME() for _ in range(4))
            h = wintypes.HANDLE(int(pr._handle))
            if ctypes.windll.kernel32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
                v = lambda ft: (ft.dwHighDateTime << 32 | ft.dwLowDateTime) / 1e7
                return v(k) + v(u)
            return None
        with open(f"/proc/{pr.pid}/stat", encoding="ascii") as f:
            campos = f.read().rsplit(")", 1)[1].split()
        return (int(campos[11]) + int(campos[12])) / os.sysconf("SC_CLK_TCK")
    except Exception:
        return None


def _executar(cmd, segundos=None, stderr=None, limite=None):
    """Roda um ffmpeg. segundos(s) recebe quanto do vídeo ele já fez (lido do -progress); None = sem barra.
    v7.46: sempre com -progress e o vigia: sem andar por `limite` s (padrão SEM_SINAL) é morto -> RC_PARADO.
    stdin fechado (-nostdin + DEVNULL): ffmpeg nunca fica esperando tecla."""
    import threading
    limite = SEM_SINAL if limite is None else limite
    c = cmd[:1] + ["-nostdin", "-progress", "pipe:1", "-nostats"] + [x for x in cmd[1:] if x not in ("-stats", "-nostdin")]
    estado = {"sinal": time.monotonic(), "vistos": {}}

    pr = subprocess.Popen(c, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr,
                          text=True, encoding="utf-8", errors="replace")

    def ler():  # numa thread: o for no pipe bloqueia, e o vigia precisa olhar o relógio enquanto isso
        try:
            for linha in pr.stdout:
                for k in CHAVES_SINAL:
                    if linha.startswith(k):
                        v = linha.strip()
                        if estado["vistos"].get(k) != v:
                            estado["vistos"][k] = v
                            estado["sinal"] = time.monotonic()
                        break
                if segundos is not None and linha.startswith("out_time_us="):
                    try:
                        segundos(int(linha.split("=", 1)[1]) / 1e6)
                    except ValueError:
                        pass
        except (OSError, ValueError):
            pass

    leitor = threading.Thread(target=ler, daemon=True)
    leitor.start()
    parado = False
    cpu_ult, cpu_sinal = None, time.monotonic()
    try:
        while True:
            try:
                rc = pr.wait(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                pass
            agora = time.monotonic()
            cpu = _tempo_cpu(pr)
            if cpu is not None and (cpu_ult is None or cpu - cpu_ult > 0.25):  # gastou 1/4 s de processador: vivo
                if cpu_ult is not None:
                    cpu_sinal = agora
                cpu_ult = cpu
            sem_andar = agora - estado["sinal"]
            if sem_andar > limite * VEZES_COM_CPU or (sem_andar > limite and agora - cpu_sinal > limite):
                parado = True
                pr.kill()
                rc = pr.wait()
                break
    except BaseException:
        pr.kill()
        pr.wait()
        raise
    finally:
        leitor.join(timeout=5)
        try:
            pr.stdout.close()
        except OSError:
            pass
    if parado:
        _PARADOS.append(cmd)
        # o resumo do fim (app_pc) pega linhas com "placa de vídeo"/"falhou": diz qual passo e se era no NVENC
        log(f"ffmpeg parado {limite:.0f}s sem sinal de vida (placa de vídeo: {'sim' if 'h264_nvenc' in cmd else 'não'}; "
            f"saída {os.path.basename(str(cmd[-1]))}): falhou, morto pelo vigia")
        return RC_PARADO
    return rc


def ffmpeg_rodar(cmd, dur=None, gpu=True):
    """Roda o ffmpeg. Com dur (segundos de vídeo que ele vai gerar), lê o -progress e anda a barra. Devolve o returncode.
    v7.42: na placa NVIDIA codifica pelo NVENC; se der erro, refaz na CPU (com_plano_b). gpu=False: só CPU."""
    if not dur or dur <= 0 or PROGRESSO is None:
        return com_plano_b(cmd, None, gpu)
    return com_plano_b(cmd, lambda s: avancar(s / dur), gpu)


# ---------------------------------------------------------------- quanto do processador usar (v7.42)
# O motor nasceu na máquina dos agentes (2 núcleos e 2 GB pra todos): um ffmpeg por vez, 2 threads cada.
# No PC do Zaza isso deixava quase todo o processador parado e 1 min de vídeo levava 10+ min.
# Agora: máquina pequena continua igual; máquina com folga roda vários pré-renders juntos e solta as threads.

def _maquina_pequena():
    forcado = os.environ.get("ZAZA_RENDER_PEQUENO")  # "1" ou "0" força (testes)
    if forcado in ("0", "1"):
        return forcado == "1"
    try:  # agentes: Linux com limite de memória (cgroup v2) de até 3 GB
        with open("/sys/fs/cgroup/memory.max", encoding="utf-8") as f:
            v = f.read().strip()
        return v != "max" and int(v) <= 3 * 1024 ** 3
    except (OSError, ValueError):
        return False


NUCLEOS = os.cpu_count() or 2
PEQUENA = _maquina_pequena() or NUCLEOS <= 2
try:
    PARALELO = max(1, int(os.environ["ZAZA_RENDER_PARALELO"]))
except (KeyError, ValueError):
    PARALELO = 1 if PEQUENA else max(1, min(6, NUCLEOS // 2))
FT = "2" if PEQUENA else str(NUCLEOS)                                  # threads de um ffmpeg sozinho
FT_PAR = "2" if PEQUENA else str(max(2, NUCLEOS // max(1, PARALELO)))  # threads de cada um quando vários rodam juntos
X264_T = "2" if PEQUENA else "0"                                       # 0 = o x264 escolhe (todos os núcleos)


def memoria_livre():
    """RAM livre em bytes (None se não deu pra medir). v7.44: com a RAM cheia (jogo/navegador abertos) o Windows
    joga tudo pro disco e o export para (Zaza, 08/12: 99% de memória, 1 h parado em 63%)."""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return int(m.ullAvailPhys)
            return None
        with open("/proc/meminfo", encoding="utf-8") as f:
            for linha in f:
                if linha.startswith("MemAvailable:"):
                    return int(linha.split()[1]) * 1024
    except Exception:
        return None
    return None


MB_POR_FFMPEG = 350 * 1024 ** 2  # um pré-render 1080p usa ~250 MB (medido); folga pro Windows


def quantos_juntos():
    """Quantos ffmpeg rodam juntos agora: PARALELO, menos se a RAM livre não dá (deixa ~600 MB pro sistema)."""
    n = PARALELO
    livre = memoria_livre()
    if livre is not None and not PEQUENA:
        n = max(1, min(n, int((livre - 600 * 1024 ** 2) // MB_POR_FFMPEG)))
    return n


# ---------------------------------------------------------------- placa de vídeo (v7.42)
# O pesado (borrado, zoom, cor) é filtro do ffmpeg e roda na CPU; a placa NVIDIA (NVENC) assume a parte de
# codificar o vídeo. Testada uma vez por render; qualquer ffmpeg que falhar com ela é refeito na CPU, e daí
# em diante o render inteiro segue na CPU. Desligar: ZAZA_RENDER_GPU=0.
_GPU = {"ok": None}


def gpu_ok():
    if _GPU["ok"] is None:
        _GPU["ok"] = False
        if not PEQUENA and os.environ.get("ZAZA_RENDER_GPU") != "0":
            try:
                r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                                    "-i", "color=c=black:s=640x360:r=30:d=0.3", "-c:v", "h264_nvenc", "-f", "null", "-"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
                _GPU["ok"] = r.returncode == 0
                if not _GPU["ok"]:   # v7.50: o motivo vai pro resumo (ex.: ffmpeg sem nvenc, driver velho)
                    _GPU["erro"] = " ".join(r.stderr.decode("utf-8", "replace").split())[-300:] or f"código {r.returncode}"
            except (OSError, subprocess.SubprocessError):
                pass
        log("placa de vídeo (NVENC): " + ("sim, codificando nela" if _GPU["ok"] else "não, codificando na CPU"))
    return _GPU["ok"]


def com_gpu(cmd):
    """O mesmo comando com o NVENC no lugar do libx264 (qualidade parecida: -cq = o crf), ou None se não tem libx264."""
    if "libx264" not in cmd:
        return None
    i = cmd.index("libx264")
    depois, crf, rapido, j = [], 18.0, False, i + 1
    while j < len(cmd):
        a = cmd[j]
        if a in ("-preset", "-crf", "-x264-params", "-tune", "-threads") and j + 1 < len(cmd):
            if a == "-crf":
                crf = float(cmd[j + 1])
            if a == "-preset":
                rapido = cmd[j + 1] in ("ultrafast", "superfast")
            j += 2
            continue
        depois.append(a)
        j += 1
    enc = ["h264_nvenc", "-preset", "p2" if rapido else "p5", "-tune", "hq", "-rc", "vbr",
           "-cq", str(int(round(crf))), "-b:v", "0"]
    if "-force_key_frames" in depois:  # o corte em pedaços (segment) precisa de quadro-chave de verdade nas marcas
        enc += ["-forced-idr", "1"]
    return cmd[:i] + enc + depois


def com_plano_b(cmd, segundos=None, gpu=True):
    g = com_gpu(cmd) if gpu and gpu_ok() else None
    if g:
        rc = _executar(g, segundos)
        if rc == 0:
            return 0
        if _GPU["ok"]:
            _GPU["ok"] = False
            if rc == RC_PARADO:
                avisar("um passo travou na placa de vídeo (NVENC); refazendo e seguindo na CPU")
            else:
                log("a placa de vídeo falhou nesse passo; refazendo e seguindo na CPU")
    return _executar(cmd, segundos)


def ffmpeg_simples(cmd, oque, stderr=None):
    """ffmpeg curto sem barra (áudio, imagem, juntar): com o vigia; parado ou com erro vira ErroProjeto claro."""
    rc = _executar(cmd, None, stderr=stderr)
    if rc == RC_PARADO:  # tenta mais uma vez antes de desistir
        avisar("um passo travou; tentando de novo")
        rc = _executar(cmd, None, stderr=stderr)
        if rc == RC_PARADO:
            raise ErroProjeto(f"o ffmpeg travou ({oque}): ficou {SEM_SINAL:.0f}s sem andar, duas vezes")
    if rc != 0:
        raise ErroProjeto(f"ffmpeg falhou ({oque})")


def rodar_varios(tarefas, nome):
    """Roda vários ffmpeg independentes, até PARALELO ao mesmo tempo (1 na máquina pequena = um por vez, como antes).
    tarefas: lista de (cmd, dur, msg_erro). A barra anda pela soma do que cada um já fez."""
    import concurrent.futures as cf
    import threading
    if not tarefas:
        return
    soma = sum(max(1e-3, d or 0) for _, d, _ in tarefas)
    feito = [0.0] * len(tarefas)
    prontos = [0]
    trava = threading.Lock()

    def andou(i, s):
        with trava:
            feito[i] = min(max(1e-3, tarefas[i][1] or 0), s)
            _PROG["etapa"] = f"{nome} ({prontos[0]} de {len(tarefas)})" + _PROG.get("aviso", "")
            avancar(sum(feito) / soma)

    def um(i):
        cmd, dur, _ = tarefas[i]
        rc = com_plano_b(cmd, None if PROGRESSO is None or not dur else (lambda s: andou(i, s)))
        if rc == 0:
            with trava:
                prontos[0] += 1
            andou(i, 1e9)
        return rc

    # NVENC de GeForce aceita poucas codificações ao mesmo tempo (3 a 8, conforme o driver): com a placa, até 3 juntas
    n = quantos_juntos()
    if n < PARALELO:
        log(f"memória livre baixa: {n} por vez em vez de {PARALELO}")
    parados = []
    with cf.ThreadPoolExecutor(max_workers=min(n, 3) if gpu_ok() else n) as ex:
        futuros = {ex.submit(um, i): i for i in range(len(tarefas))}
        for fu in cf.as_completed(futuros):
            rc = fu.result()
            if rc == RC_PARADO:  # v7.46: travou (na placa e na CPU): fica pra depois, sozinho
                parados.append(futuros[fu])
            elif rc != 0:
                for outro in futuros:
                    outro.cancel()
                raise ErroProjeto(tarefas[futuros[fu]][2])
    if parados:
        # refaz o que travou um por vez e sem a placa de vídeo (nada mais disputando processador/memória/NVENC)
        _GPU["ok"] = False
        avisar(f"{len(parados)} parte(s) travaram; refazendo uma por vez, sem a placa de vídeo")
        for i in sorted(parados):
            cmd, dur, msg = tarefas[i]
            rc = _executar(cmd, None if PROGRESSO is None or not dur else (lambda s, i=i: andou(i, s)))
            if rc == RC_PARADO:
                raise ErroProjeto(f"{msg}: o ffmpeg travou ({SEM_SINAL:.0f}s sem andar), mesmo sozinho e sem a placa de vídeo")
            if rc != 0:
                raise ErroProjeto(msg)
            with trava:
                prontos[0] += 1
            andou(i, 1e9)


# ---------------------------------------------------------------- leitura

def ler_projeto(caminho):
    with open(caminho, encoding="utf-8") as f:
        p = json.load(f)
    base = os.path.dirname(os.path.abspath(caminho))
    fmt = {"largura": 1080, "altura": 1920, "fps": 30, "lufs": -14}
    fmt.update(p.get("formato", {}))
    p["formato"] = fmt
    midia, layout = {}, {}
    for nome, rel in p.get("midia", {}).items():
        if isinstance(rel, dict):  # {"arquivo": ..., "empilhar": [{x,y,w,h}, ...]}
            if rel.get("empilhar"):
                for r_ in rel["empilhar"]:
                    if not all(k in r_ for k in ("x", "y", "w", "h")):
                        raise ErroProjeto(f"midia '{nome}': cada recorte de 'empilhar' precisa de x, y, w, h")
                layout[nome] = rel["empilhar"]
            rel = rel.get("arquivo", "")
        cam = rel if os.path.isabs(rel) else os.path.join(base, rel)
        if not os.path.exists(cam):
            raise ErroProjeto(f"midia '{nome}' não existe: {cam}")
        midia[nome] = cam
    p["_midia"] = midia
    p["_layout"] = layout
    p["_base"] = base
    validar(p)
    return p


def sondar(cam):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration",
         "-of", "json", cam], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
        stdin=subprocess.DEVNULL, timeout=120).stdout
    j = json.loads(out)
    tipos = [s["codec_type"] for s in j.get("streams", [])]
    dur = float(j.get("format", {}).get("duration") or 0)
    vs = [s for s in j.get("streams", []) if s["codec_type"] == "video" and s.get("width")]
    larg, alt = (vs[0]["width"], vs[0]["height"]) if vs else (0, 0)
    return {"audios": tipos.count("audio"), "video": "video" in tipos, "duracao": dur, "largura": larg, "altura": alt}


def vel_de(o):
    """v7.46: velocidade do clipe (1 = normal, 0.5 = metade, 2 = dobro). Imagem ignora."""
    try:
        v = float(o.get("velocidade", 1) or 1)
    except (TypeError, ValueError):
        return 1.0
    return v if 0.05 <= v <= 20 else 1.0


def _atempo(v):
    """atempo aceita 0,5 a 2 por passo: encadeia pra velocidades fora disso."""
    passos = []
    while v > 2.0:
        passos.append(2.0)
        v /= 2.0
    while v < 0.5:
        passos.append(0.5)
        v /= 0.5
    passos.append(v)
    return ",".join(f"atempo={x:.6f}" for x in passos)


def retemporizar(p, tmp, so_audio=False):
    """v7.46: clipe com velocidade (do Premiere: Speed/Duration) vira um arquivo já na velocidade nova, só com o
    pedaço usado (vídeo com setpts, cada faixa de áudio com atempo, sem mudar o tom), e o trecho passa a apontar
    pra ele com de=0. O resto do render (transições, efeitos, pedaços) não precisa saber de velocidade.
    `interpolar`: true = quadros intermediários calculados (como o Optical Flow), senão repete quadros.
    so_audio (v7.49, export pela placa): o vídeo sai minúsculo e sem interpolar (só o som importa)."""
    F = p["formato"]["fps"]
    feitos = {}
    n = 0
    for lista in (p["trechos"], p.get("sobre", [])):
        for o in lista:
            v = vel_de(o)
            if o.get("_imagem") or abs(v - 1) < 1e-4 or o.get("ate") is None:
                continue
            cam = p["_midia"][o["midia"]]
            de, ate = float(o.get("de", 0) or 0), float(o["ate"])
            chave = (cam, round(de, 4), round(ate, 4), round(v, 5), bool(o.get("interpolar")))
            if chave not in feitos:
                info = o.get("_info") or sondar(cam)
                saida = os.path.join(tmp, f"vel_{len(feitos):03d}.mkv")
                fv = f"setpts=(PTS-STARTPTS)/{v:.6f}"
                if so_audio:
                    fv += f",fps={F},scale=16:16"
                elif o.get("interpolar") and v < 1:
                    fv += f",minterpolate=fps={F}:mi_mode=mci:mc_mode=aobmc:vsbmc=1"
                else:
                    fv += f",fps={F}"
                fil = [f"[0:v:0]{fv},format=yuv420p[v]"]
                mapas = ["-map", "[v]"]
                for k in range(info.get("audios", 0)):
                    fil.append(f"[0:a:{k}]asetpts=PTS-STARTPTS,{_atempo(v)}[a{k}]")
                    mapas += ["-map", f"[a{k}]"]
                cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{de:.4f}", "-t", f"{ate - de:.4f}", "-i", cam,
                       "-filter_complex", ";".join(fil)] + mapas + [
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-c:a", "pcm_s16le", "-ar", "48000", saida]
                if ffmpeg_rodar(cmd, (ate - de) / v) != 0:
                    raise ErroProjeto(f"não consegui mudar a velocidade de '{o['midia']}' ({v * 100:.0f}%)")
                nome = f"_vel{len(feitos)}"
                p["_midia"][nome] = saida
                feitos[chave] = (nome, (ate - de) / v)
                n += 1
            nome, dur = feitos[chave]
            o["midia"], o["de"], o["ate"] = nome, 0.0, round(dur, 6)
            o.pop("velocidade", None)
            o.pop("_info", None)
    if n:
        log(f"velocidade: {n} clipe(s) refeito(s) na velocidade nova")
        validar(p)
    return n


def validar(p):
    if not p.get("trechos"):
        raise ErroProjeto("projeto sem trechos")
    sond = {}
    for i, t in enumerate(p["trechos"]):
        nome = t.get("midia")
        if nome not in p["_midia"]:
            raise ErroProjeto(f"trecho {i}: midia '{nome}' não está em 'midia'")
        cam = p["_midia"][nome]
        if cam not in sond:
            sond[cam] = sondar(cam)
        info = sond[cam]
        t["_info"] = info
        img = os.path.splitext(cam)[1].lower() in IMAGENS
        t["_imagem"] = img
        if img:
            t.setdefault("de", 0)
            if "duracao" not in t and "ate" not in t:
                raise ErroProjeto(f"trecho {i}: imagem precisa de 'duracao'")
            t["_dur"] = float(t.get("duracao", t.get("ate", 0) - t.get("de", 0)))
        else:
            de, ate = float(t["de"]), float(t["ate"])
            if ate <= de:
                raise ErroProjeto(f"trecho {i}: 'ate' ({ate}) tem que ser maior que 'de' ({de})")
            if info["duracao"] and ate > info["duracao"] + 0.05:
                log(f"aviso: trecho {i} vai até {ate}s mas '{nome}' tem {info['duracao']:.2f}s (completa congelando o último quadro)")
            t["_dur"] = (ate - de) / vel_de(t)   # v7.46: velocidade (0.5 = câmera lenta: o trecho dura o dobro)
        cg = t.get("congelar") or {}
        t["_cong"] = max(0.0, float(cg.get("dur", 0) or 0)) if cg else 0.0
        for f in t.get("faixas", []):
            if f.get("faixa", 0) >= info["audios"]:
                raise ErroProjeto(f"trecho {i}: faixa {f.get('faixa')} não existe ('{nome}' tem {info['audios']} faixa(s) de áudio)")
    # duração de cada trecho em quadros inteiros: vídeo e áudio do trecho com o mesmo tamanho,
    # senão a diferença (até meio quadro por corte) soma e o áudio escorrega do vídeo com muitos cortes
    F = p["formato"]["fps"]
    for t in p["trechos"]:
        t["_src"] = max(1, round(t["_dur"] * F)) / F       # o que sai do arquivo
        t["_cong"] = round(t["_cong"] * F) / F              # congelado no fim (v7.23)
        t["_dur"] = t["_src"] + t["_cong"]                  # o que ocupa no vídeo final
    total = 0.0
    for t in p["trechos"]:
        t["_antes"] = round(max(0.0, float(t.get("antes", 0) or 0)) * F) / F  # vazio (preto e mudo) antes do trecho, v7.25
        total += t["_antes"]
        t["_ini"] = total
        total += t["_dur"]
    p["_total"] = total
    ant = None
    for i, l in enumerate(p.get("legendas", [])):
        if l["ate"] <= l["de"]:
            raise ErroProjeto(f"legenda {i}: 'ate' tem que ser maior que 'de'")
        if l["de"] > total:
            log(f"aviso: legenda {i} começa em {l['de']}s, depois do fim do vídeo ({total:.2f}s)")
        if ant and l["de"] < ant["ate"] - 0.001 and l.get("pista", 0) == ant.get("pista", 0):
            log(f"aviso: legenda {i} começa antes da anterior acabar ({l['de']} < {ant['ate']})")
        ant = l
    for i, s in enumerate(p.get("sfx", [])):
        if s.get("midia") not in p["_midia"]:
            raise ErroProjeto(f"sfx {i}: midia '{s.get('midia')}' não está em 'midia'")
    for i, o in enumerate(p.get("sobre", [])):
        if o.get("midia") not in p["_midia"]:
            raise ErroProjeto(f"sobre {i}: midia '{o.get('midia')}' não está em 'midia'")
        cam = p["_midia"][o["midia"]]
        if cam not in sond:
            sond[cam] = sondar(cam)
        o["_info"] = sond[cam]
        o["_imagem"] = os.path.splitext(cam)[1].lower() in IMAGENS
        o["_dur"] = float(o.get("duracao", 2)) if o["_imagem"] else (float(o["ate"]) - float(o.get("de", 0))) / vel_de(o)
        if o["_dur"] <= 0:
            raise ErroProjeto(f"sobre {i}: duração tem que ser maior que zero")
    # v7.33: a sequência vai até o fim do último item de qualquer faixa (como CapCut/Premiere), não só do V1.
    # Depois do V1 a base é preta e muda (cauda) e o que está por cima continua aparecendo.
    fim = total
    for o in p.get("sobre", []):
        if not o.get("desativado"):
            fim = max(fim, float(o.get("em", 0)) + o["_dur"])
    for l in p.get("legendas", []):
        if not l.get("desativado"):
            fim = max(fim, float(l["ate"]))
    for f in p.get("efeitos", []) or []:
        if not f.get("desativado"):
            fim = max(fim, float(f.get("ate", 0)))
    for s in p.get("sfx", []):
        if not s.get("desativado") and s.get("duracao"):
            fim = max(fim, float(s.get("em", 0)) + float(s["duracao"]))
    b = p.get("balao")
    if b and b.get("texto") and not b.get("desativado"):
        fim = max(fim, float(b.get("ate", 3.5)))
    fim = round(fim * F) / F
    p["_cauda"] = max(0.0, fim - total) if fim - total > 1 / F / 2 else 0.0
    p["_total"] = total + p["_cauda"]
    m = p.get("musica")
    if m and m.get("midia") not in p["_midia"]:
        raise ErroProjeto(f"musica: midia '{m.get('midia')}' não está em 'midia'")


def info(p):
    log(f"duração final: {p['_total']:.2f}s  ({p['formato']['largura']}x{p['formato']['altura']} {p['formato']['fps']}fps)")
    for i, t in enumerate(p["trechos"]):
        extra = []
        if t.get("encaixe"):
            extra.append(t["encaixe"])
        if t.get("mudo"):
            extra.append("mudo")
        if t.get("zoom"):
            extra.append(f"zoom {t['zoom']}")
        if t.get("_cong"):
            extra.append(f"congela {t['_cong']:.2f}s")
        if (t.get("transicao") or {}).get("tipo"):
            extra.append(f"transição {t['transicao']['tipo']}")
        fxs = FX.fx_ativos(t.get("fx"))
        if fxs:
            extra.append("fx " + ",".join(e["tipo"] + ("(tela)" if e.get("area") == "tela" else "") for e in fxs))
        orig = f"{t.get('de', 0):.2f}–{t.get('de', 0) + t['_src'] * vel_de(t):.2f}"
        if abs(vel_de(t) - 1) > 1e-4:
            extra.append(f"velocidade {vel_de(t) * 100:.0f}%")
        log(f"  trecho {i}: {t['midia']} {orig}  ->  final {t['_ini']:.2f}–{t['_ini'] + t['_dur']:.2f}  {' '.join(extra)}")
    log(f"  {len(p.get('legendas', []))} legendas, {len(p.get('sfx', []))} sfx, balão: {'sim' if p.get('balao') else 'não'}")


# ---------------------------------------------------------------- textos

def css_vars(estilo, mapa):
    partes = []
    for k, v in (estilo or {}).items():
        if k in mapa:
            if k.startswith("fonte"):
                val = "'" + str(v).replace('"', '').replace("'", "") + "'"
            else:
                val = v if (k in SEM_PX or isinstance(v, str)) else f"{v}px"
            partes.append(f"{mapa[k]}:{val}")
    return ";".join(partes)


def _palavras_html(texto, vis, meio):
    """Texto com cada palavra num span: as `vis` primeiras aparecem, a seguinte meio-visível se `meio`."""
    out = []
    for i, w in enumerate(texto.split(" ")):
        if i < vis:
            st = ""
        elif i == vis and meio:
            st = ' style="opacity:.45;filter:blur(2px)"'
        else:
            st = ' style="opacity:0"'
        out.append(f"<span{st}>{html.escape(w)}</span>")
    return " ".join(out)


def animar_palavras(de, ate, linhas, embrulho, F):
    """linhas = [(classe, texto)]. Devolve [(ini, fim, html)]: palavras surgindo uma a uma (v7.23).
    Espalha nos primeiros 70% do item, no máximo 0,35 s por palavra; cada palavra passa por meio-visível."""
    n = max((len(t.split(" ")) for _, t in linhas), default=0)
    if n <= 1:
        corpo = "".join(html.escape(t) if c == "_b" else f'<div class="{c}">{html.escape(t)}</div>' for c, t in linhas)
        return [(de, ate, embrulho(corpo))]
    passo = min(0.35, 0.7 * (ate - de) / n)
    meio = min(0.06, passo / 2) if passo >= 2 / F else 0
    itens = []
    for s_ in range(n):
        t0 = de + s_ * passo
        fim = de + (s_ + 1) * passo if s_ < n - 1 else ate
        def corpo(meia):
            partes = []
            for c, t in linhas:
                nl = len(t.split(" "))
                vis = math.ceil(s_ * nl / n) if s_ else 0
                vis_prox = math.ceil((s_ + 1) * nl / n)
                miolo = _palavras_html(t, vis, vis_prox > vis) if meia else _palavras_html(t, vis_prox, False)
                partes.append(miolo if c == "_b" else f'<div class="{c}">{miolo}</div>')
            return embrulho("".join(partes))
        if meio:
            itens.append((t0, t0 + meio, corpo(True)))
            itens.append((t0 + meio, fim, corpo(False)))
        else:
            itens.append((t0, fim, corpo(False)))
    return itens


def html_textos(p):
    """Devolve [(inicio, fim, html_do_item)] para cada legenda e balão."""
    est = p.get("estilo", {})
    F = p["formato"]["fps"]
    itens = []
    for l in p.get("legendas", []):
        if l.get("desativado") or pista_oculta(p, "legenda", l.get("pista", 0)):
            continue
        st = css_vars({**est.get("legenda", {}), **l.get("estilo", {})}, VARS_LEGENDA)
        lin = []
        so_pt = {**est.get("legenda", {}), **l.get("estilo", {})}.get("so_pt")
        if so_pt:  # fala já em português: só a amarela (sem tradução, vale o original)
            t = l.get("pt") or l.get("en")
            if t:
                lin.append(("pt", t))
        else:
            if l.get("en"):
                lin.append(("en", l["en"]))
            if l.get("pt"):
                lin.append(("pt", l["pt"]))
        cls = "legenda livre" if {**est.get("legenda", {}), **l.get("estilo", {})}.get("livre") else "legenda"
        emb = lambda corpo, st=st, cls=cls: f'<div class="{cls}" style="{st}">{corpo}</div>'
        if (l.get("animar") or est.get("legenda", {}).get("animar")) == "palavra":  # "nenhum" no item desliga
            itens += animar_palavras(float(l["de"]), float(l["ate"]), lin, emb, F)
        else:
            itens.append((l["de"], l["ate"], emb("".join(f'<div class="{c}">{html.escape(t)}</div>' for c, t in lin))))
    b = p.get("balao")
    if b and b.get("texto") and not b.get("desativado") and not pista_oculta(p, "balao", 0):
        st = css_vars({**est.get("balao", {}), **b.get("estilo", {})}, VARS_BALAO)
        cls = "balao quebra" if b.get("quebra") else "balao"
        if (b.get("animar") or est.get("balao", {}).get("animar")) == "palavra":
            # o balão tem fundo: a caixa nasce inteira e as palavras aparecem dentro dela
            itens += animar_palavras(float(b.get("de", 0)), float(b.get("ate", 3.5)), [("_b", b["texto"])],
                                     lambda corpo, st=st, cls=cls: f'<div class="{cls}" style="{st}">{corpo}</div>', F)
        else:
            itens.append((b.get("de", 0), b.get("ate", 3.5), f'<div class="{cls}" style="{st}">{html.escape(b["texto"])}</div>'))
    return itens



def _tempo_srt(segundos):
    """Converte segundos em HH:MM:SS,mmm, arredondados ao milissegundo."""
    ms = max(0, int(round(float(segundos) * 1000)))
    horas, ms = divmod(ms, 3_600_000)
    minutos, ms = divmod(ms, 60_000)
    segundos, ms = divmod(ms, 1_000)
    return f"{horas:02d}:{minutos:02d}:{segundos:02d},{ms:03d}"


def gerar_legendas_srt(p, saida):
    """Exporta as legendas visíveis do projeto como SRT UTF-8, sem queimar o texto no vídeo."""
    estilo_geral = (p.get("estilo") or {}).get("legenda") or {}
    itens = []
    for legenda in p.get("legendas", []):
        if legenda.get("desativado") or pista_oculta(p, "legenda", legenda.get("pista", 0)):
            continue
        estilo = {**estilo_geral, **(legenda.get("estilo") or {})}
        linhas = []
        if estilo.get("so_pt"):
            texto = legenda.get("pt") or legenda.get("en")
            if texto:
                linhas.append(str(texto))
        else:
            if legenda.get("en"):
                linhas.append(str(legenda["en"]))
            if legenda.get("pt"):
                linhas.append(str(legenda["pt"]))
        texto = "\n".join(
            linha.replace("\r\n", "\n").replace("\r", "\n").strip()
            for linha in linhas if linha.strip()
        ).strip()
        try:
            inicio, fim = float(legenda["de"]), float(legenda["ate"])
        except (KeyError, TypeError, ValueError):
            continue
        if not texto or not math.isfinite(inicio) or not math.isfinite(fim) or fim <= inicio:
            continue
        itens.append((inicio, fim, texto))
    itens.sort(key=lambda item: (item[0], item[1]))
    with open(saida, "w", encoding="utf-8", newline="\n") as arquivo:
        for indice, (inicio, fim, texto) in enumerate(itens, 1):
            arquivo.write(f"{indice}\n{_tempo_srt(inicio)} --> {_tempo_srt(fim)}\n{texto}\n\n")
    return len(itens)

def desenhar_textos(p, pasta):
    """Desenha a camada de textos como UMA sequência de PNGs (um por intervalo em que
    o conjunto de textos visíveis não muda) e devolve o caminho de uma lista ffconcat,
    ou None se não tem texto. Uma camada só = um overlay só no ffmpeg (bem mais rápido)."""
    itens = html_textos(p)
    if not itens:
        return None
    from playwright.sync_api import sync_playwright
    W, H, F = p["formato"]["largura"], p["formato"]["altura"], p["formato"]["fps"]
    total = p["_total"]
    q = lambda t: round(round(float(t) * F) / F, 6)  # alinha no quadro
    pontos = sorted({0.0, q(total)} | {min(q(i), q(total)) for i, _, _ in itens} | {min(q(f), q(total)) for _, f, _ in itens})
    css = open(CSS, encoding="utf-8").read()
    pasta_f = os.path.join(RAIZ, "fontes")
    fontes_css = open(os.path.join(pasta_f, "fontes.css"), encoding="utf-8").read().replace('url("', 'url("' + Path(pasta_f).as_uri() + '/')
    fontes_css += '@font-face { font-family: "Noto Color Emoji"; src: local("Noto Color Emoji"); }\n'
    lista = ["ffconcat version 1.0"]
    cache = {}
    with sync_playwright() as pw:
        nav = abrir_navegador(pw)
        pg = nav.new_page(viewport={"width": W, "height": H})
        # documento em arquivo (file://) pra ele poder carregar as fontes locais; só o miolo muda por quadro
        doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>
{fontes_css}
html,body {{ margin:0; background: transparent; }}
{css}
.quadro {{ width:{W}px; height:{H}px; }}
</style></head><body><div class="quadro" id="q"></div></body></html>"""
        cam_doc = os.path.join(pasta, "textos.html")
        with open(cam_doc, "w", encoding="utf-8") as f:
            f.write(doc)
        pg.goto(Path(cam_doc).resolve().as_uri())
        faltou = pg.evaluate("""async () => {
            const faces = [...document.fonts];
            await Promise.all(faces.map(f => f.load().catch(() => null)));
            return faces.filter(f => f.status !== 'loaded').map(f => f.family + ' ' + f.weight);
        }""")
        if faltou:
            log("aviso: fontes que não carregaram: " + ", ".join(faltou))
        for n_int, (a, b) in enumerate(zip(pontos, pontos[1:])):
            avancar(n_int / max(1, len(pontos) - 1))
            if b - a <= 0:
                continue
            meio = (a + b) / 2
            corpo = "".join(h for i, f, h in itens if q(i) <= meio < q(f))
            if corpo not in cache:
                png = os.path.join(pasta, f"textos_{len(cache):03d}.png")
                pg.evaluate("async (h) => { document.getElementById('q').innerHTML = h; await document.fonts.ready; await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }", corpo)
                pg.screenshot(path=png, omit_background=True, clip={"x": 0, "y": 0, "width": W, "height": H})
                cache[corpo] = png
            lista.append(f"file '{ff_caminho(cache[corpo])}'")
            lista.append(f"duration {b - a:.6f}")
        nav.close()
    lista.append(f"file '{ff_caminho(cache[corpo])}'")  # o concat ignora a duração do último
    cam = os.path.join(pasta, "textos.ffconcat")
    with open(cam, "w", encoding="utf-8") as f:
        f.write("\n".join(lista) + "\n")
    log(f"camada de textos: {len(cache)} imagens, {len(pontos) - 1} intervalos")
    return cam


# ---------------------------------------------------------------- ffmpeg

def empilhar_filtro(recortes, W, H, rot):
    """Filtro que recorta cada região e empilha uma embaixo da outra em W x H (sem rótulos de entrada/saída)."""
    n = len(recortes)
    if n == 1:
        c = recortes[0]
        return f"crop={c['w']}:{c['h']}:{c['x']}:{c['y']},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
    alturas = [H // n] * n
    alturas[-1] = H - sum(alturas[:-1])
    partes = [f"split={n}" + "".join(f"[{rot}s{i}]" for i in range(n))]
    for i, c in enumerate(recortes):
        partes.append(f"[{rot}s{i}]crop={c['w']}:{c['h']}:{c['x']}:{c['y']},"
                      f"scale={W}:{alturas[i]}:force_original_aspect_ratio=increase,crop={W}:{alturas[i]}[{rot}c{i}]")
    partes.append("".join(f"[{rot}c{i}]" for i in range(n)) + f"vstack=inputs={n},setsar=1")
    return ";".join(partes)


def par(n):
    n = int(math.ceil(n))
    return n + (n % 2)


MODELO_RUIDO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "modelos", "cb.rnnn")
# realçar voz: tira o grave embolado, abre a presença e o brilho, segura a dinâmica (como o "Enhance voice")
REALCE_VOZ = ("highpass=f=80,equalizer=f=250:t=q:w=1:g=-2,equalizer=f=3200:t=q:w=1.2:g=4,"
              "equalizer=f=9000:t=h:w=1:g=2,acompressor=threshold=0.1:ratio=3:attack=5:release=90:makeup=1.6,deesser=i=0.3")


def tratar_voz(o):
    """Filtros de "reduzir_ruido" (0-1, força do RNNoise) e "realcar_voz" de um trecho ou clipe por cima.
    Vazio quando não tem nada. Vai depois do aresample=48000 (o RNNoise trabalha em 48 kHz)."""
    f = []
    nr = float(o.get("reduzir_ruido") or 0)
    if nr > 0:
        if os.path.exists(MODELO_RUIDO):
            # o arnndn devolve tudo 480 amostras (10 ms) atrasado: corta pra voz ficar colada na boca
            f.append(f"arnndn=m='{ff_filtro_caminho(MODELO_RUIDO)}':mix={min(nr, 1):.2f},atrim=start_sample=480,asetpts=PTS-STARTPTS")
        else:
            f.append(f"afftdn=nr={6 + 14 * min(nr, 1):.0f}:nf=-40:tn=1")
    if o.get("realcar_voz"):
        f.append(REALCE_VOZ)
    return ",".join(f) + "," if f else ""


def bandas(p, t, H):
    """[(y, altura)] de cada câmera do trecho empilhado, ou None."""
    lay = p["_layout"].get(t["midia"])
    if not lay or len(lay) < 2:
        return None
    n = len(lay)
    alt = [H // n] * n
    alt[-1] = H - sum(alt[:-1])
    ys = [sum(alt[:i]) for i in range(n)]
    return list(zip(ys, alt))


def fonte_mono():
    return os.path.join(RAIZ, "fontes", FX.FONTE_MONO)


def dims_reais(cam, info):
    """(largura, altura) como o ffmpeg entrega o vídeo (vídeo de celular gravado em pé vem girado no arquivo)."""
    w, h = info.get("largura") or 16, info.get("altura") or 9
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream_tags=rotate:stream_side_data=rotation", "-of", "json", cam],
                             capture_output=True, text=True, encoding="utf-8", errors="replace",
                             stdin=subprocess.DEVNULL, timeout=60).stdout
        j = json.loads(out or "{}").get("streams", [{}])[0]
        r = j.get("tags", {}).get("rotate") or next((d.get("rotation") for d in j.get("side_data_list", []) if "rotation" in d), 0)
        if abs(int(float(r or 0))) % 180 == 90:
            w, h = h, w
    except Exception:
        pass
    return w, h


def separar_fx(lista, moldura):
    """(fx da cena, fx da tela). Sem moldura a área não faz diferença: vai tudo na tela."""
    itens = FX.fx_ativos(lista)
    if not moldura:
        return [], itens
    return ([e for e in itens if e.get("area", "cena") != "tela"], [e for e in itens if e.get("area", "cena") == "tela"])


def _linear(chaves, i, T):
    """Expressão (em T) que liga os valores chaves[k][i] em linha reta entre os tempos chaves[k][0]."""
    ch = sorted(chaves, key=lambda c: c[0])
    expr = f"{float(ch[-1][i]):.6f}"
    for a, b in reversed(list(zip(ch, ch[1:]))):
        ta, tb, va, vb = float(a[0]), float(b[0]), float(a[i]), float(b[i])
        seg = f"({va:.6f}+({vb - va:.6f})*(({T})-{ta:.4f})/{max(tb - ta, 1e-4):.4f})" if tb > ta else f"{vb:.6f}"
        expr = f"if(lt({T},{tb:.4f}),{seg},{expr})"
    return f"if(lt({T},{float(ch[0][0]):.4f}),{float(ch[0][i]):.6f},{expr})"


def cena_p(t, t0=0.0):
    """v7.46: zoom DENTRO da moldura (borrado/conter), o efeito Transform do Premiere em cima do clipe de 86%.
    zoom_cena: {"zoom": 1.3, "x": 0.5, "y": 0.35, "chaves": [[seg, zoom, x, y], ...]} (x/y = ponto que fica
    parado, fração da imagem; chaves = tempos no trecho, em linha reta como os keyframes do Premiere).
    Devolve os parâmetros do geo() ou None."""
    zc = t.get("zoom_cena")
    if isinstance(zc, (int, float)):
        zc = {"zoom": zc}
    if not isinstance(zc, dict):
        return None
    ch = [c for c in (zc.get("chaves") or []) if isinstance(c, (list, tuple)) and len(c) >= 4]
    T = f"(T+{t0:.4f})"
    if len(ch) >= 2:
        return {"s": _linear(ch, 1, T), "px": f"({_linear(ch, 2, T)})", "py": f"({_linear(ch, 3, T)})"}
    z = float(zc.get("zoom", 1) or 1)
    x, y = float(zc.get("x", 0.5)), float(zc.get("y", 0.5))
    if abs(z - 1) < 1e-4:
        return None
    return {"s": f"{z:.5f}", "px": round(x, 4), "py": round(y, 4)}


def video_trecho(p, t, entrada, out, W, H, F, rascunho, dur, rot, extras=True, zoom_fixo=None, t0=0.0):
    """Filtros do vídeo de um trecho: recorte/empilhar, zoom+foco, encaixe, espelhar, cor e (extras)
    movimento, balanço e o que vem junto do congelar, e por fim os efeitos `fx` (v7.27). Sai em [out] com `dur` s.
    zoom_fixo: escala constante por cima (sobra de transição: estado do movimento na ponta).
    t0: tempo do clipe no 1º quadro (sobra de transição cruzada: negativo no B, perto do fim no A)."""
    f = []
    k_ = min(W, H) / 1080
    z = float(t.get("zoom", 1) or 1)
    foco = t.get("foco") or {}
    fx_, fy_ = float(foco.get("x", 0.5)), float(foco.get("y", 0.5))
    cw, ch = par(W * z), par(H * z)
    cobrir = (f"scale={cw}:{ch}:force_original_aspect_ratio=increase,"
              f"crop={W}:{H}:'{fx_:.4f}*(iw-{W})':'{fy_:.4f}*(ih-{H})'")
    pre = f"{entrada}setpts=PTS-STARTPTS,fps={F}"
    if t["midia"] in p["_layout"]:  # bruto do OmeTV: recorta as câmeras e empilha em pé, só neste trecho
        f.append(f"{pre},{empilhar_filtro(p['_layout'][t['midia']], W, H, f'e{rot}')}[emp{rot}]")
        pre = f"[emp{rot}]null"
    enc = t.get("encaixe", "cobrir")
    acab = FX.filtro_cor(t.get("cor")) + ("hflip," if t.get("espelhar") else "")
    fx_cena, fx_tela = separar_fx(t.get("fx"), enc in ("borrado", "conter"))
    if fx_cena:  # v7.27: efeito só na imagem do clipe (o fundo borrado/faixas pretas fica limpo)
        # cor e espelhar vão em cada lado (mesmo resultado no fundo); o efeito vem depois da cor, como na página
        ac_cena, acab = acab, ""
        pre += f",tpad=stop_mode=clone:stop_duration={dur:.3f}"  # no congelado o efeito continua animando
        if t["midia"] in p["_layout"]:
            iw, ih = W, H
        else:
            iw, ih = dims_reais(p["_midia"][t["midia"]], t["_info"])
        bw, bh = (par(W * z), par(H * z)) if enc == "borrado" else (W, H)
        fw = max(2, min(int(round(bh * iw / ih)), bw) // 2 * 2)
        fh = max(2, min(int(round(bw * ih / iw)), bh) // 2 * 2)
        cena = FX.cadeia_fx(f"{out}_c0", f"{out}_c1", fx_cena, fw, fh, F, k_, t0, t.get("_dur", dur), p.get("_tmp"), fonte_mono())
    fim_ = f"setsar=1,{acab}format=yuv420p,tpad=stop_mode=clone:stop_duration={dur:.3f},trim=duration={dur:.3f}"
    base = f"{out}_b"
    cz = cena_p(t, t0) if enc in ("borrado", "conter") else None   # v7.46: zoom dentro da moldura

    def zoom_dentro(rin, rout):
        if not cz:
            return [f"[{rin}]null[{rout}]"]
        return FX.geo(rin, rout, F, -1.0, dur + 10.0, **cz)
    if enc == "borrado" and fx_cena:
        f.append(f"{pre},split[bg{rot}][fg{rot}]")
        f.append(f"[bg{rot}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma={20 if rascunho else 40},eq=brightness=-0.08,{ac_cena}format=yuv420p[bgb{rot}]")
        f.append(f"[fg{rot}]scale={fw}:{fh},setsar=1,{ac_cena}format=yuv420p[{out}_cz]")
        f += zoom_dentro(f"{out}_cz", f"{out}_c0")
        f += cena
        f.append(f"[bgb{rot}][{out}_c1]overlay=(W-w)/2:(H-h)/2,{fim_}[{base}]")
    elif enc == "conter" and fx_cena:
        f.append(f"{pre},scale={fw}:{fh},setsar=1,{ac_cena}format=yuv420p[{out}_cz]")
        f += zoom_dentro(f"{out}_cz", f"{out}_c0")
        f += cena
        f.append(f"[{out}_c1]pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,{fim_}[{base}]")
    elif enc == "borrado":
        f.append(f"{pre},split[bg{rot}][fg{rot}]")
        f.append(f"[bg{rot}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma={20 if rascunho else 40},eq=brightness=-0.08[bgb{rot}]")
        f.append(f"[fg{rot}]scale={par(W * z)}:{par(H * z)}:force_original_aspect_ratio=decrease[fgs{rot}]")
        f += zoom_dentro(f"fgs{rot}", f"fgz{rot}")
        f.append(f"[bgb{rot}][fgz{rot}]overlay=(W-w)/2:(H-h)/2,{fim_}[{base}]")
    elif enc == "conter" and cz:
        f.append(f"{pre},scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1[cs{rot}]")
        f += zoom_dentro(f"cs{rot}", f"csz{rot}")
        f.append(f"[csz{rot}]pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,{fim_}[{base}]")
    else:
        esc = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black"
               if enc == "conter" else cobrir)
        f.append(f"{pre},{esc},{fim_}[{base}]")
    atual = base
    passos = []  # (função(rin, rout, px, py), por câmera?)
    if zoom_fixo and abs(zoom_fixo - 1) > 1e-4:
        passos.append((lambda a, b, px, py, s_=zoom_fixo: FX.geo(a, b, F, 0, dur, s=f"{s_:.5f}", px=px, py=py), True,
                       lambda px, py, s_=zoom_fixo: {"s": f"{s_:.5f}", "px": px, "py": py}))
    if extras:
        mv = t.get("movimento") or {}
        if mv.get("tipo") in ("aproximar", "afastar"):
            fo = float(mv.get("forca", 0.08) or 0.08)
            de_, ate_ = (1.0, 1 + fo) if mv["tipo"] == "aproximar" else (1 + fo, 1.0)
            passos.append((lambda a, b, px, py, d=de_, e=ate_: FX.movimento(a, b, F, 0, dur, d, e, px, py,
                                                                          fim=t.get("_src", dur)), True,
                           lambda px, py, d=de_, e=ate_: FX.movimento_p(0, dur, d, e, px, py, fim=t.get("_src", dur))))
        bal = float(t.get("balanco", 0) or 0)
        if bal > 0:
            passos.append((lambda a, b, px, py, g=bal: FX.balanco(a, b, F, 0, dur, g, k_), True,
                           lambda px, py, g=bal: FX.balanco_p(g, k_)))
        cg = t.get("congelar") or {}
        src = t.get("_src", dur)
        if t.get("_cong"):
            ap = float(cg.get("aproximar", 0) or 0)
            if ap > 0:
                passos.append((lambda a, b, px, py, ap=ap: FX.movimento(a, b, F, src, dur, 1.0, 1 + ap, px, py), True))
            if cg.get("flash"):
                passos.append((lambda a, b, px, py: FX.lampejo(a, b, F, W, H, src, 0.0, 0.25, 0.9), False))
    vin = float((t.get("cor") or {}).get("vinheta") or 0)
    if vin > 1e-3:  # vinheta (v7.26) por último, no quadro inteiro do trecho
        passos.append((lambda a, b, px, py, v=vin: FX.vinheta(a, b, F, W, H, dur, v), False))
    # v7.43: zoom fixo + movimento + balanço (mesma janela, 0 a dur) viram um perspective só
    juntos = []
    for ps in passos:
        if len(ps) > 2 and juntos and len(juntos[-1]) > 2:
            juntos[-1] = juntos[-1] + (ps[2],)
        else:
            juntos.append(ps)
    passos = []
    for ps in juntos:
        if len(ps) > 3:
            gps = ps[2:]
            passos.append((lambda a, b, px, py, gps=gps: FX.geo_cadeia(a, b, F, 0, dur, [g(px, py) for g in gps]), True))
        else:
            passos.append(ps[:2])
    bs = bandas(p, t, H)
    for j, (fn, por_cam) in enumerate(passos):
        prox = f"{out}_p{j}"
        if por_cam and bs:
            cur = atual
            for i, (y0, hb) in enumerate(bs):
                nxt = prox if i == len(bs) - 1 else f"{prox}_c{i}"
                f += FX.regiao(cur, nxt, 0, y0, W, hb, lambda a, b, fn=fn: fn(a, b, fx_, 0.5))
                cur = nxt
        else:
            f += fn(atual, prox, fx_, fy_)
        atual = prox
    if fx_tela:  # v7.27: efeitos no quadro inteiro do trecho, depois da cor/vinheta e do movimento
        f += FX.cadeia_fx(atual, f"{out}_fx", fx_tela, W, H, F, k_, t0, t.get("_dur", dur), p.get("_tmp"), fonte_mono())
        atual = f"{out}_fx"
    f.append(f"[{atual}]null[{out}]")
    return f


def rodar_grafo(entradas, filtros, saida_args, oque, dur=None, gpu=True):
    script = os.path.join(tempfile.gettempdir(), f"grafo_{os.getpid()}_{time.time_ns()}.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write(";\n".join(filtros))
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-filter_complex_threads", FT]
    for e in entradas:
        cmd += e
    rc = ffmpeg_rodar(cmd + ["-filter_complex_script", script] + saida_args, dur, gpu)
    if rc == RC_PARADO:  # v7.46: travou (na placa e na CPU): mais uma vez, já sem a placa
        avisar(f"a parte '{oque}' travou; tentando de novo sem a placa de vídeo")
        rc = ffmpeg_rodar(cmd + ["-filter_complex_script", script] + saida_args, dur, False)
        if rc == RC_PARADO:
            raise ErroProjeto(f"o ffmpeg travou ({oque}): ficou {SEM_SINAL:.0f}s sem andar, duas vezes")
    os.remove(script)
    if rc != 0:
        raise ErroProjeto(f"ffmpeg falhou ({oque})")


def janela_transicao(p, k):
    """(tipo, dur, corte, início, fim) da transição que entra no trecho k, ou None. Tempo final."""
    F = p["formato"]["fps"]
    tr = p["trechos"]
    t = tr[k]
    cfg = t.get("transicao") or {}
    tipo = cfg.get("tipo")
    if not tipo or tipo not in FX.DUR_TRANSICAO:
        return None
    vertical = p["formato"]["altura"] > p["formato"]["largura"]
    dur = float(cfg.get("dur") or FX.DUR_TRANSICAO[tipo][1 if vertical else 0])
    if t.get("_antes"):  # tem vazio antes: não há corte colado; a transição fica guardada e volta se o buraco fechar
        return None
    if k == 0:
        if tipo != "escurecer":
            return None
        dur = min(dur, t["_dur"])
        return tipo, dur, 0.0, 0.0, dur
    ant = tr[k - 1]
    dur = max(2 / F, min(dur, 0.9 * min(ant["_dur"], t["_dur"])))
    dur = round(dur * F / 2) * 2 / F  # número par de quadros: metade de cada lado
    c = t["_ini"]
    return tipo, dur, c, c - dur / 2, c + dur / 2


def janela_efeito(e):
    tipo = e.get("tipo")
    a = float(e.get("de", 0))
    b = float(e.get("ate", a + (0.5 if tipo == "tremida" else 1.0)))
    return a, b


def dentro(jan, a, b):
    return jan is None or (a >= jan[0] - 1e-6 and b <= jan[1] + 1e-6)


def transicoes(p, entradas, filtros, atual, W, H, F, rascunho, off=0.0, jan=None):
    """Transição entrando em cada trecho ("transicao": {"tipo", "dur"}), no tempo final.
    dissolver/chicote: A e B com sobra do arquivo (como no Premiere) viram um clipe que cobre o corte.
    jan/off: só as que cabem na janela (a, b), com o tempo contado a partir de off."""
    k_ = min(W, H) / 1080
    tr = p["trechos"]
    for k, t in enumerate(tr):
        jt = janela_transicao(p, k)
        if not jt or not dentro(jan, jt[3], jt[4]):
            continue
        tipo, dur, c, _, _ = jt
        c -= off
        prox = f"tr{k}"
        if k == 0:
            filtros += FX.trans_escurecer(atual, prox, F, W, H, 0.0, dur, primeiro=True)
            atual = prox
            continue
        ant = tr[k - 1]
        h = dur / 2
        if tipo == "zoom":
            filtros += FX.trans_zoom(atual, prox, F, c, dur)
        elif tipo == "escurecer":
            filtros += FX.trans_escurecer(atual, prox, F, W, H, c, dur)
        elif tipo == "flash":
            filtros += FX.trans_flash(atual, prox, F, W, H, c, dur)
        elif tipo == "glitch":
            filtros += FX.trans_glitch(atual, prox, F, c, dur, k=k_, semente=k)
        elif tipo == "desfoque":
            filtros += FX.trans_desfoque(atual, prox, F, c, dur, k_)
        elif tipo in FX.CRUZADAS:
            # a transição sai pronta num arquivo à parte (2 decodificadores a menos no grafo grande: memória)
            ent_x, fil_x = (entradas, filtros) if not p.get("_tmp") else ([], [])
            lados = []
            for lado, tt in (("a", ant), ("b", t)):
                cam = p["_midia"][tt["midia"]]
                idx = len(ent_x)
                rot = f"x{k}{lado}"
                mv = tt.get("movimento") or {}
                zf = None
                if mv.get("tipo") in ("aproximar", "afastar"):  # estado do movimento na ponta que encosta no corte
                    fo = float(mv.get("forca", 0.08) or 0.08)
                    no_fim = (lado == "a")
                    zf = (1 + fo) if (mv["tipo"] == "aproximar") == no_fim else 1.0
                pad_ini = 0.0
                if tt["_imagem"]:
                    ent_x.append(["-loop", "1", "-framerate", str(F), "-t", f"{dur:.3f}", "-i", cam])
                elif lado == "a":
                    if tt.get("_cong"):  # A congelado: a sobra é o próprio quadro parado
                        ini_a = float(tt["de"]) + tt["_src"] - 1 / F
                        ent_x.append(["-threads", "1", "-ss", f"{ini_a:.3f}", "-t", f"{1 / F:.3f}", "-i", cam])
                    else:
                        ini_a = float(tt["de"]) + tt["_src"] - h
                        ent_x.append(["-threads", "1", "-ss", f"{ini_a:.3f}", "-t", f"{dur:.3f}", "-i", cam])
                else:
                    ini_b = float(tt["de"]) - h
                    if ini_b < 0:
                        pad_ini, ini_b = -ini_b, 0.0
                    ent_x.append(["-threads", "1", "-ss", f"{ini_b:.3f}", "-t", f"{dur - pad_ini:.3f}", "-i", cam])
                ent = f"[{idx}:v]"
                if pad_ini > 0:
                    fil_x.append(f"{ent}setpts=PTS-STARTPTS,fps={F},tpad=start_mode=clone:start_duration={pad_ini:.3f}[{rot}pi]")
                    ent = f"[{rot}pi]"
                fil_x += video_trecho(p, tt, ent, f"{rot}v", W, H, F, rascunho, dur, rot, extras=False, zoom_fixo=zf,
                                      t0=(tt["_dur"] - h) if lado == "a" else -h)
                fil_x.append(f"[{rot}v]settb=AVTB,fps={F},format=yuv420p[{rot}]")
                lados.append(rot)
            fil_x += FX.trans_cruzada(lados[0], lados[1], f"{prox}x", tipo, dur, W, H, F, k_)
            if p.get("_tmp"):
                arq = os.path.join(p["_tmp"], f"transicao_{k:03d}.mkv")
                fil_x.append(f"[{prox}x]format=yuv420p[vf]")
                # v7.46: era o passo parado em 63% no PC do Zaza (sem barra, sem prazo, no NVENC). Agora: nome na
                # barra, vigia, e sempre na CPU (são ~10 quadros: abrir a sessão do NVENC custa mais que codificar)
                if PROGRESSO is not None:
                    _PROG["etapa"] = f"Aplicando efeitos (preparando a transição do clipe {k + 1})" + _PROG.get("aviso", "")
                    avancar(0.0)
                rodar_grafo(ent_x, fil_x, ["-map", "[vf]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24" if rascunho else "12",
                                           "-threads", FT, "-pix_fmt", "yuv420p", "-r", str(F), "-t", f"{dur:.4f}", arq],
                            f"transição do trecho {k}", gpu=False)
                idx = len(entradas)
                entradas.append(["-i", arq])
                filtros.append(f"[{idx}:v]setpts=PTS-STARTPTS+{c - h:.4f}/TB[{prox}y]")
            else:
                filtros.append(f"[{prox}x]setpts=PTS-STARTPTS+{c - h:.4f}/TB[{prox}y]")
            filtros.append(f"[{atual}][{prox}y]overlay=eof_action=pass:repeatlast=0:"
                           f"enable='between(t,{c - h - 0.4 / F:.4f},{c + h - 0.6 / F:.4f})'[{prox}]")
        else:
            continue
        atual = prox
    return atual


def trecho_em(p, tempo):
    for t in p["trechos"]:
        if t["_ini"] - 1e-6 <= tempo < t["_ini"] + t["_dur"]:
            return t
    return p["trechos"][-1]


def efeitos_ativos(p):
    """Lista "efeitos" que vale + (v7.27) os `fx` com area "tela" dos clipes por cima, como camada no tempo do clipe."""
    lst = [e for e in p.get("efeitos", []) if not e.get("desativado") and not pista_oculta(p, "efeito", e.get("pista", 0))]
    for o in p.get("sobre", []):
        if o.get("desativado") or pista_oculta(p, "sobre", o.get("pista", 0)) or "_dur" not in o:
            continue
        for e in FX.fx_ativos(o.get("fx")):
            if e.get("area", "cena") == "tela":
                em = float(o.get("em", 0))
                lst.append({**e, "de": em, "ate": em + o["_dur"]})
    return sorted((e for e in lst if janela_efeito(e)[1] > janela_efeito(e)[0]), key=lambda e: float(e.get("de", 0)))


def efeitos_linha(p, entradas, filtros, atual, W, H, F, off=0.0, jan=None):
    """Lista "efeitos" (tempo final): punch, crash, tremida, destaque, flash e (v7.27) os tipos de `fx`.
    jan/off: como em transicoes."""
    k_ = min(W, H) / 1080
    n_tot = round(((jan[1] - jan[0]) if jan else p["_total"]) * F)
    for j, e in enumerate(efeitos_ativos(p)):
        tipo = e.get("tipo")
        a_abs, b_abs = janela_efeito(e)
        if not dentro(jan, a_abs, b_abs):
            continue
        a, b = a_abs - off, b_abs - off
        x, y = float(e.get("x", 0.5)), float(e.get("y", 0.42 if tipo in ("punch", "crash") else 0.45))
        prox = f"ef{j}"
        # câmera de um trecho empilhado: o efeito fica preso na faixa dela
        reg = None
        if e.get("camera") is not None:
            bs = bandas(p, trecho_em(p, a_abs), H)
            ci = int(e["camera"])
            if bs and 0 <= ci < len(bs):
                reg = bs[ci]
        def aplicar(fn, x=x, y=y):
            if reg:
                y0, hb = reg
                py = min(1.0, max(0.0, (y * H - y0) / hb))
                return FX.regiao(atual, prox, 0, y0, W, hb, lambda r1, r2: fn(r1, r2, x, py, W, hb))
            return fn(atual, prox, x, y, W, H)
        if tipo == "punch":
            filtros += aplicar(lambda r1, r2, px, py, w, h: FX.punch(r1, r2, F, a, b, float(e.get("zoom", 1.2)), px, py))
        elif tipo == "crash":
            filtros += aplicar(lambda r1, r2, px, py, w, h: FX.crash(r1, r2, F, a, b, float(e.get("zoom", 1.5)), px, py,
                                                                      int(e.get("quadros", 3)), k_))
        elif tipo == "tremida":
            filtros += aplicar(lambda r1, r2, px, py, w, h: FX.tremida(r1, r2, F, a, b - a, float(e.get("forca", 1)), k_))
        elif tipo == "flash":
            sobe = min(0.06, (b - a) / 4)
            filtros += FX.lampejo(atual, prox, F, W, H, a + sobe, sobe, b - a - sobe, float(e.get("forca", 0.9)))
        elif tipo in FX.TIPOS_FX:
            # v7.27: o fluxo é partido em antes | durante | depois (por número de quadro) e o efeito vale só no
            # meio, com o tempo dele começando em `de` (barras de cinema entram em de e saem em ate)
            na, nb = max(0, round(a * F)), min(n_tot, round(b * F))
            if nb <= na:
                continue
            i = prox
            filtros.append(f"[{atual}]split=3[{i}s0][{i}s1][{i}s2]")
            segs = []
            if na > 0:
                filtros.append(f"[{i}s0]trim=end_frame={na},setpts=PTS-STARTPTS,setsar=1[{i}p0]")
                segs.append(f"[{i}p0]")
            else:
                filtros.append(f"[{i}s0]nullsink")
            filtros.append(f"[{i}s1]trim=start_frame={na}:end_frame={nb},setpts=PTS-STARTPTS[{i}m]")
            filtros += FX.cadeia_fx(f"{i}m", f"{i}m2", [e], W, H, F, k_, 0.0, b - a, p.get("_tmp"), fonte_mono())
            filtros.append(f"[{i}m2]setsar=1[{i}p1]")
            segs.append(f"[{i}p1]")
            if nb < n_tot:
                filtros.append(f"[{i}s2]trim=start_frame={nb},setpts=PTS-STARTPTS,setsar=1[{i}p2]")
                segs.append(f"[{i}p2]")
            else:
                filtros.append(f"[{i}s2]nullsink")
            filtros.append("".join(segs) + (f"concat=n={len(segs)}:v=1:a=0[{prox}]" if len(segs) > 1 else f"null[{prox}]"))
        elif tipo == "destaque":
            def fn_dest(r1, r2, px, py, w, h):
                png = os.path.join(p["_tmp"], f"destaque_{j}.png")
                cor, alfa = FX.mascara_destaque(w, h, px, py, float(e.get("raio", 0.16)),
                                                float(e.get("escurecer", 0.6)), e.get("anel", True), k_)
                ffmpeg_simples(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                f"color=c=black:s={w}x{h}:d=1,format=rgba", "-vf",
                                f"geq=r='{cor}':g='{cor}':b='{cor}':a='{alfa}'", "-frames:v", "1", png], "máscara do destaque")
                idx = len(entradas)
                entradas.append(["-loop", "1", "-framerate", str(F), "-t", f"{b - a + 0.1:.3f}", "-i", png])
                return FX.destaque(r1, r2, F, w, h, a, b, f"[{idx}:v]", px, py, float(e.get("zoom", 1.15)))
            filtros += aplicar(fn_dest)
        else:
            log(f"aviso: efeito {j} com tipo desconhecido '{tipo}' (pulado)")
            continue
        atual = prox
    return atual


def montar(p, textos, rascunho, so_trecho=None, prontos=None, base_so=False, so_audio=False):
    """Grafo inteiro. so_trecho=k: só o trecho k (vídeo+áudio prontos, pra pré-render).
    prontos=lista ffconcat dos trechos já prontos: entra como uma entrada só, no lugar do concat.
    so_audio (v7.49, export pela placa de vídeo): só a parte do som ([af] e [efx]); o vídeo nem é lido."""
    W, H, F = p["formato"]["largura"], p["formato"]["altura"], p["formato"]["fps"]
    if rascunho:  # tudo em meia resolução desde o começo
        W, H = W // 2, H // 2
    entradas, filtros = [], []
    vs_as = []

    if prontos:
        entradas.append(["-f", "concat", "-safe", "0", "-i", prontos])
        filtros.append("[0:v]setpts=PTS-STARTPTS[vc0]")
        filtros.append("[0:a]asetpts=PTS-STARTPTS,aresample=48000[ac0]")
    for k, t in enumerate(p["trechos"]):
        if prontos or (so_trecho is not None and k != so_trecho):
            continue
        if t.get("_antes") and so_trecho is None:  # buraco do ímã desligado: preto e mudo
            if not so_audio:
                filtros.append(f"color=c=black:s={W}x{H}:r={F}:d={t['_antes']:.4f},format=yuv420p,setsar=1[g{k}v]")
            filtros.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={t['_antes']:.4f},aformat=sample_fmts=fltp:channel_layouts=stereo[g{k}a]")
            vs_as.append(f"[g{k}a]" if so_audio else f"[g{k}v][g{k}a]")
        cam = p["_midia"][t["midia"]]
        dur = t["_dur"]
        idx = len(entradas)
        if t["_imagem"]:
            entradas.append(["-loop", "1", "-framerate", str(F), "-t", f"{dur:.3f}", "-i", cam])
        else:  # lê só o que sai do arquivo; o congelado (v7.23) é o tpad repetindo o último quadro
            entradas.append(["-threads", "1", "-ss", f"{float(t['de']):.3f}", "-t", f"{t['_src']:.3f}", "-i", cam])  # 1 thread por entrada: menos memória
        if not so_audio:
            filtros += video_trecho(p, t, f"[{idx}:v]", f"v{k}", W, H, F, rascunho, dur, f"t{k}")

        info = t["_info"]
        fade = min(0.012, dur / 4)
        bordas = f"afade=t=in:d={fade:.3f},afade=t=out:st={dur - fade:.3f}:d={fade:.3f}"
        if t.get("mudo") or pista_muda(p, "a1", 0) or info["audios"] == 0 or t["_imagem"]:
            filtros.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f}[a{k}]")
        else:
            base = float(t.get("volume", 1.0))  # volume do trecho multiplica o de cada faixa
            faixas = t.get("faixas") or [{"faixa": 0}]
            nomes = []
            for j, fx in enumerate(faixas):
                nm = f"a{k}_{j}"
                filtros.append(f"[{idx}:a:{fx.get('faixa', 0)}]asetpts=PTS-STARTPTS,aresample=48000,"
                               f"aformat=sample_fmts=fltp:channel_layouts=stereo,volume={fx.get('volume', 1.0) * base:.4f}[{nm}]")
                nomes.append(f"[{nm}]")
            mix = "".join(nomes) + (f"amix=inputs={len(nomes)}:normalize=0," if len(nomes) > 1 else "anull,")
            filtros.append(f"{mix}{tratar_voz(t)}apad,atrim=duration={dur:.3f},{bordas}[a{k}]")
        vs_as.append(f"[a{k}]" if so_audio else f"[v{k}][a{k}]")

    if so_trecho is not None:
        filtros.append(f"[v{so_trecho}]null[vf]")
        filtros.append(f"[a{so_trecho}]anull[af]")
        return entradas, filtros
    if so_audio:
        filtros.append("".join(vs_as) + f"concat=n={len(vs_as)}:v=0:a=1[ac0]")
    elif not prontos:
        filtros.append("".join(vs_as) + f"concat=n={len(vs_as)}:v=1:a=1[vc0][ac0]")
    cauda = p.get("_cauda") or 0.0
    if cauda:  # v7.33: depois do fim do V1, preto e mudo até o último item das outras faixas
        if not so_audio:
            filtros.append(f"[vc0]tpad=stop_mode=add:stop_duration={cauda:.4f}:color=black[vc]")
        filtros.append(f"[ac0]apad=pad_dur={cauda:.4f}[ac]")
    else:
        if not so_audio:
            filtros.append("[vc0]null[vc]")
        filtros.append("[ac0]anull[ac]")

    # transições entre trechos (v7.23), depois clipes por cima, efeitos da linha do tempo, granulado e textos
    # base_so: sem transições, efeitos, granulado e textos (render em passadas, v7.23)
    atual = "vc" if base_so or so_audio else transicoes(p, entradas, filtros, "vc", W, H, F, rascunho)
    if pista_oculta(p, "video", 0) and not so_audio:
        filtros.append(f"color=c=black:s={W}x{H}:r={F}:d={p['_total']:.4f},format=yuv420p[vc_oculta]")
        atual = "vc_oculta"

    # clipes por cima (camadas): pista maior fica por cima; texto vai por cima de tudo
    sobre = sorted((o for o in p.get("sobre", []) if not o.get("desativado") and not pista_oculta(p, "sobre", o.get("pista", 0))), key=lambda o: o.get("pista", 0))
    aud_sobre = []
    for j, o in enumerate(sobre):
        cam = p["_midia"][o["midia"]]
        dur, em = o["_dur"], float(o.get("em", 0))
        idx = len(entradas)
        if o.get("_pre") and not so_audio:  # v7.40: clipe com movimento já pronto (transparência + som do clipe)
            entradas.append(["-threads", "1", "-i", o["_pre"]["arq"]])
        elif o["_imagem"]:
            entradas.append(["-loop", "1", "-framerate", str(F), "-t", f"{dur:.3f}", "-i", cam])
        else:
            entradas.append(["-threads", "1", "-ss", f"{float(o.get('de', 0)):.3f}", "-t", f"{dur:.3f}", "-i", cam])
        if so_audio:
            _audio_sobre(p, o, j, idx, dur, em, filtros, aud_sobre)
            continue
        k = W / p["formato"]["largura"]
        larg = par(float(o.get("largura", p["formato"]["largura"])) * k)
        pre = f"[{idx}:v]setpts=PTS-STARTPTS,fps={F}"
        anim = FX.sobre_anima(o) and o.get("metade") not in ("esquerda", "direita", "cima", "baixo")
        pre_cru = pre  # v7.40: o caminho do movimento empilha por conta própria (ou já vem pronto)
        if o["midia"] in p["_layout"] and not anim:
            filtros.append(f"{pre},{empilhar_filtro(p['_layout'][o['midia']], W, H, f'so{j}')}[soe{j}]")
            pre = f"[soe{j}]null"
        acab = FX.filtro_cor(o.get("cor"), sobre=True) + ("hflip," if o.get("espelhar") else "")
        fx_c = [e for e in FX.fx_ativos(o.get("fx")) if e.get("area", "cena") != "tela"]  # v7.27 (tela vira camada)
        kf = min(W, H) / 1080
        fades = []
        d_ent = min(dur, max(0.05, float(o.get("durEntrada", 0.2) or 0.2)))
        d_sai = min(dur, max(0.05, float(o.get("durSaida", 0.2) or 0.2)))
        if o.get("entrada") == "surgir":
            fades.append(f"fade=t=in:st=0:d={d_ent:.3f}:alpha=1")
        if o.get("saida") == "sumir":
            fades.append(f"fade=t=out:st={max(0, dur - d_sai):.3f}:d={d_sai:.3f}:alpha=1")
        fades = "," + ",".join(fades) if fades else ""
        en = f"enable='between(t,{em:.3f},{em + dur:.3f})'"
        metade = o.get("metade")
        if metade in ("esquerda", "direita", "cima", "baixo"):  # tela dividida (v7.23)
            hw, hh = (par(W / 2) if metade in ("esquerda", "direita") else W), (H if metade in ("esquerda", "direita") else par(H / 2))
            ox, oy = {"esquerda": (0, 0), "direita": (W - hw, 0), "cima": (0, 0), "baixo": (0, H - hh)}[metade]
            bx, by = {"esquerda": (W - hw, 0), "direita": (0, 0), "cima": (0, H - hh), "baixo": (0, 0)}[metade]
            if fx_c:
                filtros.append(f"{pre},scale={hw}:{hh}:force_original_aspect_ratio=increase,crop={hw}:{hh},setsar=1,{acab}"
                               f"format=yuv420p[sx{j}c]")
                filtros += FX.cadeia_fx(f"sx{j}c", f"sx{j}d", fx_c, hw, hh, F, kf, 0.0, dur, p.get("_tmp"), fonte_mono())
                filtros.append(f"[sx{j}d]format=yuva420p{fades},setpts=PTS+{em:.3f}/TB[so{j}]")
            else:
                filtros.append(f"{pre},scale={hw}:{hh}:force_original_aspect_ratio=increase,crop={hw}:{hh},setsar=1,{acab}"
                               f"format=yuva420p{fades},setpts=PTS+{em:.3f}/TB[so{j}]")
            filtros.append(f"[{atual}]split[sb{j}a][sb{j}b]")
            filtros.append(f"[sb{j}b]crop={hw}:{hh}:{(W - hw) // 2}:{(H - hh) // 2}[sb{j}c]")
            filtros.append(f"[sb{j}a][sb{j}c]overlay={bx}:{by}:{en}[sb{j}d]")
            filtros.append(f"[sb{j}d][so{j}]overlay={ox}:{oy}:eof_action=pass:{en}[vso{j}]")
        elif FX.sobre_anima(o):  # v7.40: movimento/flutuar/âncora/desfoque (pré-renderizado em pre_render_sobre)
            if o.get("_pre"):
                filtros.append(f"[{idx}:v]setpts=PTS-STARTPTS+{em:.3f}/TB,format=yuva420p[so{j}]")
                rx0, ry0 = o["_pre"]["xy"]
            else:
                fs, rx0, ry0 = filtros_sobre_anim(p, o, f"s{j}", pre_cru, W, H, F)
                filtros += fs
                filtros.append(f"[s{j}fim]setpts=PTS+{em:.3f}/TB[so{j}]")
            filtros.append(f"[{atual}][so{j}]overlay=x={rx0}:y={ry0}:eof_action=pass:{en}[vso{j}]")
        else:
            mola = FX.escala_mola(o.get("entrada"), o.get("saida"), dur, F, o.get("durEntrada", 0.2), o.get("durSaida", 0.2))
            if fx_c:  # efeito no clipe já no tamanho dele; a transparência (PNG) volta depois
                if o["midia"] in p["_layout"]:
                    sh = par(larg * H / W)
                else:
                    iw_, ih_ = dims_reais(cam, o["_info"])
                    sh = par(larg * ih_ / iw_)
                filtros.append(f"{pre},{acab}scale={larg}:{sh},setsar=1,format=yuva420p,split[sx{j}a][sx{j}b]")
                filtros.append(f"[sx{j}b]alphaextract[sx{j}m]")
                filtros.append(f"[sx{j}a]format=yuv420p[sx{j}c]")
                filtros += FX.cadeia_fx(f"sx{j}c", f"sx{j}d", fx_c, larg, sh, F, kf, 0.0, dur, p.get("_tmp"), fonte_mono())
                filtros.append(f"[sx{j}d][sx{j}m]alphamerge[sx{j}e]")
                pre, acab = f"[sx{j}e]null", ""
            if mola:
                esc = f"scale=w='max(2,trunc({larg}*({mola})/2)*2)':h=-2:eval=frame"
            else:
                esc = f"scale={larg}:-2"
            filtros.append(f"{pre},{acab}{esc},format=yuva420p{fades},setpts=PTS+{em:.3f}/TB[so{j}]")
            x0 = float(o.get('x', 0)) * k
            if o["midia"] in p["_layout"]:
                alt0 = larg * H / W
            else:
                iw, ih = o["_info"].get("largura") or 16, o["_info"].get("altura") or 9
                alt0 = larg * ih / iw
            if mola:  # cresce e encolhe em volta do centro do lugar dele
                x = f"{x0 + larg / 2:.1f}-w/2"
                y = f"{float(o['y']) * k + alt0 / 2:.1f}-h/2" if o.get("y") is not None else "(H-h)/2"
            else:
                x = f"{x0:.1f}"
                y = f"{float(o['y']) * k:.1f}" if o.get("y") is not None else "(H-h)/2"
            filtros.append(f"[{atual}][so{j}]overlay=x='{x}':y='{y}':eof_action=pass:{en}[vso{j}]")
        atual = f"vso{j}"
        _audio_sobre(p, o, j, idx, dur, em, filtros, aud_sobre)

    if not base_so and not so_audio:
        atual = efeitos_linha(p, entradas, filtros, atual, W, H, F)
    gr = FX.granulado(atual, "vgr", p.get("granulado"), W, H, F) if not base_so and not so_audio else []
    if gr:
        filtros += gr
        atual = "vgr"

    # textos por cima
    if textos and not so_audio:
        idx = len(entradas)
        entradas.append(["-f", "concat", "-safe", "0", "-i", textos])
        esc_txt = f",scale={W}:{H}" if rascunho else ""
        filtros.append(f"[{idx}:v]fps={F}{esc_txt},format=yuva420p[txt]")
        filtros.append(f"[{atual}][txt]overlay=0:0:eof_action=pass:format=yuv420[vt]")
        atual = "vt"
    if not so_audio:
        filtros.append(f"[{atual}]null[vf]")

    # sfx e música. sfx com "fala": true (áudio de vídeo desvinculado na página, v7.25) entra junto da fala:
    # não abaixa no ducking e conta como voz. "faixa" escolhe a faixa de áudio do arquivo (OmeTV tem 2).
    mixes = ["[ac]"] + aud_sobre
    falas = []
    for j, s in enumerate(x for x in p.get("sfx", []) if not x.get("desativado") and not pista_oculta(p, "sfx", x.get("pista", 0)) and not pista_muda(p, "sfx", x.get("pista", 0))):
        idx = len(entradas)
        ini = float(s.get("inicio", 0) or 0)  # de onde o som começa no arquivo (aparado pela borda esquerda)
        lim = ["-t", f"{float(s['duracao']):.3f}"] if s.get("duracao") else []
        entradas.append((["-ss", f"{ini:.3f}"] if ini else []) + lim + ["-i", p["_midia"][s["midia"]]])
        ms = int(round(float(s["em"]) * 1000))
        fx = int(s.get("faixa", 0) or 0)
        filtros.append(f"[{idx}:a:{fx}]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                       f"{tratar_voz(s)}volume={s.get('volume', 1.0)},adelay={ms}:all=1[s{j}]")
        (falas if s.get("fala") else mixes).append(f"[s{j}]")
    if falas:
        filtros.append("[ac]" + "".join(falas) + f"amix=inputs={len(falas) + 1}:normalize=0:duration=first[acf]")
        mixes[0] = "[acf]"
    m = p.get("musica")
    if m:
        idx = len(entradas)
        entradas.append(["-stream_loop", "-1", "-i", p["_midia"][m["midia"]]])
        tot = p["_total"]
        filtros.append(f"[{idx}:a]atrim=start={float(m.get('de', 0)):.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                       f"aformat=sample_fmts=fltp:channel_layouts=stereo,volume={m.get('volume', 0.15)},"
                       f"atrim=duration={tot:.3f},afade=t=out:st={max(0, tot - 1.0):.3f}:d=1[mus]")
        mixes.append("[mus]")
    if len(mixes) > 1 and p.get("ducking", True):
        # ducking: efeito, música e som dos clipes por cima abaixam sozinhos quando tem fala no vídeo.
        # Aqui só separa: fala sai em [af] e efeitos em [efx]; o sidechain é feito depois, lendo do
        # arquivo (dentro deste grafo grande, com 20+ entradas, ele travava/estourava memória - 10/11).
        filtros.append(f"{mixes[0]}anull[af]")
        filtros.append("".join(mixes[1:]) + f"amix=inputs={len(mixes) - 1}:normalize=0:duration=longest,apad[efx]")
        p["_duck"] = True
    elif len(mixes) > 1:
        filtros.append("".join(mixes) + f"amix=inputs={len(mixes)}:normalize=0:duration=first[af]")
    else:
        filtros.append(f"{mixes[0]}anull[af]")
    return entradas, filtros


def _audio_sobre(p, o, j, idx, dur, em, filtros, aud_sobre):
    """Som de um clipe por cima (entrada idx) no tempo dele, em [sa{j}]."""
    if not (o.get("mudo") or pista_muda(p, "asob", o.get("pista", 0)) or o["_imagem"] or o["_info"]["audios"] == 0):
        fx = (o.get("faixas") or [{"faixa": 0}])[0].get("faixa", 0)
        filtros.append(f"[{idx}:a:{fx}]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                       f"{tratar_voz(o)}atrim=duration={dur:.3f},volume={float(o.get('volume', 1.0)):.4f},adelay={int(round(em * 1000))}:all=1[sa{j}]")
        aud_sobre.append(f"[sa{j}]")


def medir_lufs(cam):
    # v7.46: com o vigia; o texto do loudnorm (stderr) vai pra um arquivo (pipe sem leitor pode encher e travar)
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err:
        ffmpeg_simples(["ffmpeg", "-hide_banner", "-nostats", "-i", cam, "-vn",
                        "-af", "loudnorm=print_format=json", "-f", "null", "-"], "medir o volume", stderr=err)
        err.seek(0)
        texto = err.read()
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", texto, re.S)
    return json.loads(m.group(0)) if m else None


CAMPOS_EFEITO_TRECHO = ("movimento", "balanco", "cor", "espelhar", "congelar", "foco", "fx")


def efeito_no_trecho(t):
    """Trecho com efeito (v7.23) vai pelo pré-render: o grafo grande cabe na memória."""
    return any(t.get(c) for c in CAMPOS_EFEITO_TRECHO)


LIMITE_TRECHOS = 6  # acima disso cada trecho é renderizado sozinho antes (um decodificador por vez)


def filtros_sobre_anim(p, o, r, pre, W, H, F):
    """v7.40: cadeia do clipe por cima com movimento. Entra em `pre` (rótulo do vídeo do clipe, sem o ']' final
    fechado: "[N:v]setpts=...") e sai em [{r}fim], yuva420p com transparência normal, no tamanho da tela de
    trabalho, que vai no quadro em (rx0, ry0). Devolve (filtros, rx0, ry0)."""
    cam = p["_midia"][o["midia"]]
    dur = o["_dur"]
    k = W / p["formato"]["largura"]
    kf = min(W, H) / 1080
    larg = par(float(o.get("largura", p["formato"]["largura"])) * k)
    f = []
    if o["midia"] in p["_layout"]:
        f.append(f"{pre},{empilhar_filtro(p['_layout'][o['midia']], W, H, f'{r}e')}[{r}emp]")
        pre = f"[{r}emp]null"
        sh = par(larg * H / W)
    else:
        iw_, ih_ = dims_reais(cam, o["_info"])
        sh = par(larg * ih_ / iw_)
    acab = FX.filtro_cor(o.get("cor"), sobre=True) + ("hflip," if o.get("espelhar") else "")
    fx_c = [e for e in FX.fx_ativos(o.get("fx")) if e.get("area", "cena") != "tela"]
    fades = []
    if o.get("entrada") == "surgir":
        d_ent = min(dur, max(0.05, float(o.get("durEntrada", 0.2) or 0.2)))
        fades.append(f"fade=t=in:st=0:d={d_ent:.3f}:alpha=1")
    if o.get("saida") == "sumir":
        d_sai = min(dur, max(0.05, float(o.get("durSaida", 0.2) or 0.2)))
        fades.append(f"fade=t=out:st={max(0, dur - d_sai):.3f}:d={d_sai:.3f}:alpha=1")
    fades = "," + ",".join(fades) if fades else ""
    x0 = float(o.get("x", 0)) * k
    y0 = float(o["y"]) * k if o.get("y") is not None else (H - sh) / 2
    pl = FX.plano_sobre(o, W, H, x0, y0, larg, sh, kf, dur)
    rx0, ry0, Wc, Hc = pl["tela"]
    ix, iy = math.floor(x0) - rx0, math.floor(y0) - ry0
    frac = (x0 - math.floor(x0), y0 - math.floor(y0))
    f.append(f"{pre},{acab}scale={larg}:{sh},setsar=1,format=yuva444p{fades}[{r}a]")
    if fx_c:  # efeito no clipe já no tamanho dele; a transparência (PNG) volta depois
        f.append(f"[{r}a]split[{r}xa][{r}xb]")
        f.append(f"[{r}xb]alphaextract[{r}xm]")
        f.append(f"[{r}xa]format=yuv420p[{r}xc]")
        f += FX.cadeia_fx(f"{r}xc", f"{r}xd", fx_c, larg, sh, F, kf, 0.0, dur, p.get("_tmp"), fonte_mono())
        f.append(f"[{r}xd]format=yuv444p[{r}xf];[{r}xf][{r}xm]alphamerge[{r}b]")
    else:
        f.append(f"[{r}a]null[{r}b]")
    f += FX.desfoque_sobre(f"{r}b", f"{r}c", o, F, dur, kf, alfa=True)
    # transparência pré-multiplicada pra girar/escalar/desfocar sem franja de cor na borda do PNG
    f.append(f"[{r}c]premultiply=inplace=1,pad={Wc}:{Hc}:{ix}:{iy}:color=black@0[{r}d]")
    f += FX.desfoque_sobre(f"{r}d", f"{r}e", o, F, dur, kf, alfa=False)
    f += FX.geo_sobre(f"{r}e", f"{r}f", F, o, pl, dur, frac)
    # overlay "premultiplied" do ffmpeg 5 erra o preto em YUV (16 vira 0): volta pra transparência normal
    f.append(f"[{r}f]unpremultiply=inplace=1,format=yuva420p[{r}fim]")
    return f, rx0, ry0


def pre_render_sobre(p, rascunho, tmp):
    """v7.40: cada clipe por cima com movimento sai pronto num arquivo (ffv1 com transparência + o som dele), um
    ffmpeg por clipe. No grafo grande, a cadeia do movimento custava ~26 MB por clipe (tela, perspective, buffers)
    e isso somava com dezenas de mascotes; assim o grafo grande só abre o arquivo, como um clipe comum."""
    F = p["formato"]["fps"]
    W, H = p["formato"]["largura"], p["formato"]["altura"]
    if rascunho:
        W, H = W // 2, H // 2
    lista = [o for o in p.get("sobre", []) if not o.get("desativado") and not pista_oculta(p, "sobre", o.get("pista", 0))
             and FX.sobre_anima(o) and o.get("metade") not in ("esquerda", "direita", "cima", "baixo")]
    t0 = time.time()
    tarefas = []
    for n, o in enumerate(lista):
        cam = p["_midia"][o["midia"]]
        dur = o["_dur"]
        if o["_imagem"]:
            ent = ["-loop", "1", "-framerate", str(F), "-t", f"{dur:.3f}", "-i", cam]
        else:
            ent = ["-threads", "1", "-ss", f"{float(o.get('de', 0)):.3f}", "-t", f"{dur:.3f}", "-i", cam]
        fs, rx0, ry0 = filtros_sobre_anim(p, o, "m", f"[0:v]setpts=PTS-STARTPTS,fps={F}", W, H, F)
        script = os.path.join(tmp, f"sobre_mov_{n:03d}.txt")
        with open(script, "w", encoding="utf-8") as f:
            f.write(";\n".join(fs))
        out = os.path.join(tmp, f"sobre_mov_{n:03d}.mkv")
        cmd = (["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-filter_complex_threads", FT_PAR] + ent +
               ["-filter_complex_script", script, "-map", "[mfim]", "-c:v", "ffv1", "-pix_fmt", "yuva420p", "-r", str(F),
                "-frames:v", str(max(1, int(round(dur * F))))])
        if not o["_imagem"] and o["_info"].get("audios"):
            cmd += ["-map", "0:a?", "-c:a", "pcm_s16le"]
        cmd += [out]
        tarefas.append((cmd, dur, f"ffmpeg falhou no movimento do clipe por cima {o['midia']} em {o.get('em', 0)}s"))
        o["_pre"] = {"arq": out, "xy": (rx0, ry0)}
    rodar_varios(tarefas, "Preparando os clipes por cima")  # v7.42: vários juntos no PC
    if lista:
        log(f"{len(lista)} clipe(s) por cima com movimento prontos ({time.time() - t0:.1f}s)")


def pre_render_trechos(p, rascunho, tmp):
    """Com muitos cortes, abrir um decodificador por trecho no mesmo ffmpeg estoura os 2 GB
    (iraniana, 20 cortes, 10/11). Aqui cada trecho sai pronto (recorte, zoom, encaixe, volume,
    faixas) num arquivo intermediário, um de cada vez, e o grafo final lê todos como uma entrada só."""
    F = p["formato"]["fps"]
    lista = ["ffconcat version 1.0"]
    t0 = time.time()
    W, H = p["formato"]["largura"], p["formato"]["altura"]
    if rascunho:
        W, H = W // 2, H // 2
    tarefas = []
    for k, t in enumerate(p["trechos"]):
        if t.get("_antes"):  # buraco: arquivo preto e mudo com o mesmo formato dos trechos
            gap = os.path.join(tmp, f"vazio_{k:03d}.mkv")
            tarefas.append((["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                             "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={F}:d={t['_antes']:.4f}",
                             "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo",
                             "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24" if rascunho else "12", "-threads", FT_PAR,
                             "-pix_fmt", "yuv420p", "-r", str(F), "-g", str(F), "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2",
                             "-t", f"{t['_antes']:.4f}", gap], t["_antes"], f"ffmpeg falhou no vazio antes do trecho {k}"))
            lista += [f"file '{ff_caminho(gap)}'", f"duration {t['_antes']:.6f}"]
        # o grafo de cada trecho é montado aqui, um por vez (os nomes dos filtros vêm de um contador global);
        # só os ffmpeg rodam juntos
        entradas, filtros = montar(p, None, rascunho, so_trecho=k)
        script = os.path.join(tmp, f"trecho_{k:03d}.txt")
        with open(script, "w", encoding="utf-8") as f:
            f.write(";\n".join(filtros))
        out = os.path.join(tmp, f"trecho_{k:03d}.mkv")
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-filter_complex_threads", FT_PAR]
        for e in entradas:
            cmd += e
        cmd += ["-filter_complex_script", script, "-map", "[vf]", "-map", "[af]",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24" if rascunho else "12", "-threads", FT_PAR,
                "-pix_fmt", "yuv420p", "-r", str(F), "-g", str(F),
                "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2", "-t", f"{t['_dur']:.3f}", out]
        tarefas.append((cmd, t["_dur"], f"ffmpeg falhou no pré-render do trecho {k}"))
        lista += [f"file '{ff_caminho(out)}'", f"duration {t['_dur']:.6f}"]
    rodar_varios(tarefas, "Preparando os clipes")  # v7.42: no PC, vários trechos ao mesmo tempo
    cam = os.path.join(tmp, "trechos.ffconcat")
    with open(cam, "w", encoding="utf-8") as f:
        f.write("\n".join(lista) + "\n")
    log(f"{len(p['trechos'])} trechos prontos, {PARALELO} por vez ({time.time() - t0:.1f}s)")
    return cam


def tem_ruido(p):
    """Granulado do projeto ou algum efeito com ruído (granulado, TV, VHS, vigilância, filme antigo) em clipe ou camada."""
    if p.get("granulado") and float(p["granulado"]) > 0:
        return True
    for o in p["trechos"] + [x for x in p.get("sobre", []) if not x.get("desativado")]:
        if any(e["tipo"] in FX.RUIDO_FX for e in FX.fx_ativos(o.get("fx"))):
            return True
    return any(e.get("tipo") in FX.RUIDO_FX for e in efeitos_ativos(p))


def encode_final(p, rascunho, qualidade="padrao"):
    """Codificação final. Padrão preserva o CRF histórico; Alta/Compacta mudam o CRF antes do mux."""
    if qualidade not in ("padrao", "alta", "compacta"):
        raise ErroProjeto("Qualidade de exportação inválida.")
    # Rascunho mantém o comportamento rápido histórico, independentemente do preset escolhido.
    if rascunho:
        if tem_ruido(p):
            return ["-preset", "veryfast", "-threads", X264_T, "-crf", "26"]
        return ["-preset", "ultrafast", "-threads", X264_T, "-x264-params", "rc-lookahead=10", "-crf", "28"]
    if tem_ruido(p):
        crf = {"padrao": "20", "alta": "18", "compacta": "26"}[qualidade]
        return ["-preset", "veryfast", "-threads", X264_T, "-crf", crf]
    if qualidade == "padrao":
        return ["-preset", "ultrafast", "-threads", X264_T, "-x264-params", "rc-lookahead=10", "-crf", "18"]
    crf = {"alta": "16", "compacta": "24"}[qualidade]
    return ["-preset", "medium", "-threads", X264_T, "-crf", crf]

RESOLUCOES = (2160, 1080, 720, 480)  # lado menor do vídeo exportado (4K, 1080p, 720p, 480p)


def tamanho_saida(p, resolucao):
    """(largura, altura) da exportação na resolução pedida (lado menor = resolucao, proporção do projeto, números
    pares), ou None quando é a do projeto (sem escalar). Vertical 1080x1920 em 720 -> 720x1280."""
    if resolucao in (None, "", "projeto"):
        return None
    try:
        alvo = int(str(resolucao).lower().rstrip("p").replace("4k", "2160"))
    except ValueError:
        raise ErroProjeto("Resolução de exportação inválida.")
    if alvo not in RESOLUCOES:
        raise ErroProjeto("Resolução de exportação inválida.")
    W, H = p["formato"]["largura"], p["formato"]["altura"]
    menor = min(W, H)
    if alvo == menor:
        return None
    par = lambda x: max(2, int(round(x / 2.0)) * 2)
    return par(W * alvo / menor), par(H * alvo / menor)


def escala_saida(p, de, para):
    """Filtro que leva o vídeo pronto pra resolução da exportação (só na codificação final: uma compressão só)."""
    wh = p.get("_saida_wh")
    if not wh:
        return f"[{de}]null[{para}]"
    return f"[{de}]scale={wh[0]}:{wh[1]}:flags=lanczos,setsar=1[{para}]"


def passada_unica(p, entradas, filtros, rascunho, tmp, saida, qualidade="padrao"):
    """O grafo inteiro num ffmpeg só (projeto sem efeito de linha do tempo/transição)."""
    script = os.path.join(tmp, "grafo.txt")
    mapa_v = "[vf]"
    if p.get("_saida_wh"):
        filtros = filtros + [escala_saida(p, "vf", "vfr")]
        mapa_v = "[vfr]"
    with open(script, "w", encoding="utf-8") as f:
        f.write(";\n".join(filtros))
    bruto = os.path.join(tmp, "sem_loudnorm.mp4")
    F = p["formato"]["fps"]
    # a máquina dos agentes tem 2 GB pra todos: limita threads e buffers do ffmpeg
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-stats", "-filter_complex_threads", FT]
    for e in entradas:
        cmd += e
    cmd += ["-filter_complex_script", script, "-map", mapa_v, "-map", "[af]"] + (["-map", "[efx]"] if p.get("_duck") else []) + [
            "-c:v", "libx264", *encode_final(p, rascunho, qualidade), "-pix_fmt", "yuv420p", "-r", str(F),
            "-c:a", "pcm_f32le", "-t", f"{p['_total']:.3f}", bruto.replace(".mp4", ".mkv")]
    bruto = bruto.replace(".mp4", ".mkv")
    if ffmpeg_rodar(cmd, p["_total"]) != 0:
        shutil.copy(script, os.path.join(os.path.dirname(os.path.abspath(saida)), "grafo_com_erro.txt"))
        with open(os.path.join(os.path.dirname(os.path.abspath(saida)), "comando_com_erro.json"), "w", encoding="utf-8") as f:
            json.dump(cmd, f)
        raise ErroProjeto("ffmpeg falhou (grafo salvo em grafo_com_erro.txt)")
    return bruto


def janelas_efeitos(p):
    """Janelas (início, fim) do vídeo final que têm transição ou efeito da linha do tempo, já juntas."""
    F = p["formato"]["fps"]
    total = p["_total"]
    js = []
    for k in range(len(p["trechos"])):
        jt = janela_transicao(p, k)
        if jt:
            js.append((jt[3], jt[4]))
    for e in efeitos_ativos(p):
        js.append(janela_efeito(e))
    out = []
    for a, b in sorted(js):
        a = max(0.0, math.floor(a * F - 1) / F)
        b = min(total, math.ceil(b * F + 1) / F)
        if b - a < 1 / F:
            continue
        if out and a <= out[-1][1] + 0.5:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    # cola na ponta se sobrou pedaço menor que meio segundo
    for w in out:
        if w[0] < 0.5:
            w[0] = 0.0
        if total - w[1] < 0.5:
            w[1] = total
    return [(round(a * F) / F, round(b * F) / F) for a, b in out]


def em_passadas(p, textos, rascunho, pre, tmp, janelas, saida, qualidade="padrao"):
    """Render com efeitos em 3 passadas, pra memória não crescer com o número de efeitos (2 GB pra todos):
    1) vídeo base (trechos + clipes por cima) cortado em pedaços exatamente nas pontas das janelas;
    2) cada janela com efeito/transição renderizada sozinha a partir do pedaço dela;
    3) pedaços em sequência + granulado + textos, com o áudio da passada 1."""
    F = p["formato"]["fps"]
    total = p["_total"]
    W, H = p["formato"]["largura"], p["formato"]["altura"]
    if rascunho:
        W, H = W // 2, H // 2
    crf = "24" if rascunho else "12"
    pontas = sorted({x for w in janelas for x in w if 1 / F / 2 < x < total - 1 / F / 2})
    marcas = ",".join(f"{(round(x * F) - 0.1) / F:.6f}" for x in pontas)
    pai = faixa_atual()
    # 1) base
    sub_etapa(pai, 0.0, 0.45, "Montando o vídeo")
    entradas, filtros = montar(p, None, rascunho, prontos=pre, base_so=True)
    audio = os.path.join(tmp, "audio_base.mkv")
    saidas = ["-map", "[vf]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", crf, "-pix_fmt", "yuv420p",
              "-r", str(F), "-t", f"{total:.4f}"]
    if marcas:
        saidas += ["-force_key_frames", marcas, "-f", "segment", "-segment_times", marcas, "-reset_timestamps", "1",
                   "-segment_format", "matroska", os.path.join(tmp, "pedaco_%04d.mkv")]
    else:
        saidas += [os.path.join(tmp, "pedaco_0000.mkv")]
    saidas += ["-map", "[af]"] + (["-map", "[efx]"] if p.get("_duck") else []) + ["-c:a", "pcm_f32le", "-t", f"{total:.4f}", audio]
    rodar_grafo(entradas, filtros, saidas, "passada 1 (vídeo base)", total)
    pedacos = sorted(f for f in os.listdir(tmp) if f.startswith("pedaco_") and f.endswith(".mkv"))
    pontas_todas = [0.0] + pontas + [total]
    if len(pedacos) != len(pontas_todas) - 1:
        raise ErroProjeto(f"passada 1: esperava {len(pontas_todas) - 1} pedaços e saíram {len(pedacos)}")
    arquivos = [os.path.join(tmp, f) for f in pedacos]
    # 2) janelas
    sub_etapa(pai, 0.45, 0.65, "Aplicando efeitos")
    tarefas, trocas = [], []
    for n_j, (a, b) in enumerate(janelas):
        i = min(range(len(pontas_todas) - 1), key=lambda i: abs(pontas_todas[i] - a))
        ent = [["-threads", "1", "-i", arquivos[i]]]
        fil = [f"[0:v]setpts=PTS-STARTPTS,fps={F}[w0]"]
        atual = transicoes(p, ent, fil, "w0", W, H, F, rascunho, off=a, jan=(a, b))
        atual = efeitos_linha(p, ent, fil, atual, W, H, F, off=a, jan=(a, b))
        fil.append(f"[{atual}]format=yuv420p[vf]")
        novo = os.path.join(tmp, f"janela_{i:04d}.mkv")
        script = os.path.join(tmp, f"janela_{i:04d}.txt")
        with open(script, "w", encoding="utf-8") as f:
            f.write(";\n".join(fil))
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-filter_complex_threads", FT_PAR]
        for e in ent:
            cmd += e
        cmd += ["-filter_complex_script", script, "-map", "[vf]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", crf,
                "-threads", FT_PAR, "-pix_fmt", "yuv420p", "-r", str(F), "-t", f"{b - a:.4f}", novo]
        tarefas.append((cmd, b - a, f"ffmpeg falhou (efeitos de {a:.2f}s a {b:.2f}s)"))
        trocas.append((i, novo))
    rodar_varios(tarefas, "Aplicando efeitos")  # v7.42: janelas independentes, várias juntas no PC
    for i, novo in trocas:
        arquivos[i] = novo
    log(f"{len(janelas)} janela(s) com efeito prontas ({time.time() - p.get('_t0', time.time()):.1f}s)")
    # 3) junta + granulado + textos
    sub_etapa(pai, 0.65, 1.0, "Juntando tudo e codificando")
    lista = os.path.join(tmp, "pedacos.ffconcat")
    with open(lista, "w", encoding="utf-8") as f:
        f.write("ffconcat version 1.0\n" + "".join(f"file '{ff_caminho(c)}'\n" for c in arquivos))
    ent = [["-f", "concat", "-safe", "0", "-i", lista], ["-i", audio]]
    fil = [f"[0:v]setpts=N/{F}/TB[v0]"]
    atual = "v0"
    gr = FX.granulado(atual, "vgr", p.get("granulado"), W, H, F)
    if gr:
        fil += gr
        atual = "vgr"
    if textos:
        ent.append(["-f", "concat", "-safe", "0", "-i", textos])
        esc_txt = f",scale={W}:{H}" if rascunho else ""
        fil.append(f"[2:v]fps={F}{esc_txt},format=yuva420p[txt]")
        fil.append(f"[{atual}][txt]overlay=0:0:eof_action=pass:format=yuv420[vt]")
        atual = "vt"
    fil.append(escala_saida(p, atual, "vf"))
    bruto = os.path.join(tmp, "sem_loudnorm.mkv")
    rodar_grafo(ent, fil, ["-map", "[vf]", "-map", "1:a", "-c:v", "libx264", *encode_final(p, rascunho, qualidade), "-pix_fmt", "yuv420p",
                           "-r", str(F), "-c:a", "copy", "-t", f"{total:.3f}", bruto], "passada 3 (junta e textos)", total)
    return bruto


def audio_final(p, bruto, tmp):
    """Som final a partir do bruto (áudio [af] e, com ducking, [efx] na 2ª faixa): ducking + volume no alvo (LUFS)
    com limitador. Devolve o wav pronto pra juntar com o vídeo. (v7.49: separado do render() pro export pela placa.)"""
    alvo = p["formato"]["lufs"]
    fonte = bruto
    if p.get("_duck"):  # fala (faixa 0) abaixa os efeitos (faixa 1) e as duas se juntam
        fonte = os.path.join(tmp, "mix_ducking.wav")
        ffmpeg_simples(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", bruto, "-filter_complex",
                        "[0:a:0]asplit=2[voz][chave];[0:a:1][chave]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=250[efxd];"
                        "[voz][efxd]amix=inputs=2:normalize=0:duration=first[m]", "-map", "[m]", "-c:a", "pcm_f32le", fonte],
                       "abaixar a música na fala")
    avancar(0.2)
    med = medir_lufs(fonte)
    avancar(0.35)
    teto = 10 ** (-2.5 / 20)  # alimiter olha pico de amostra (e o AAC sobe ~0,5): 1 dB de folga pro pico real ficar < -1,5
    ganho = (alvo - float(med["input_i"])) if med and med["input_i"] not in ("-inf", "inf") else 0.0
    wav = os.path.join(tmp, "audio_final.wav")
    for passada in range(3):
        af = (f"volume={ganho:.2f}dB,alimiter=limit={teto:.4f}:attack=5:release=50:level=false,"
              "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo")
        ffmpeg_simples(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", fonte, "-vn", "-af", af,
                        "-c:a", "pcm_f32le", wav], "ajustar o volume")
        m = medir_lufs(wav)
        avancar(0.35 + 0.15 * (passada + 1))
        if not m or m["input_i"] in ("-inf", "inf"):
            break
        erro = alvo - float(m["input_i"])
        if abs(erro) <= 0.3:
            break
        ganho += erro
    return wav


def render(p, saida, rascunho, qualidade="padrao", resolucao=None):
    if qualidade not in ("padrao", "alta", "compacta"):
        raise ErroProjeto("Qualidade de exportação inválida.")
    # resolução da exportação (app do PC): o vídeo é montado no tamanho do projeto e só a codificação final escala
    p["_saida_wh"] = None if rascunho else tamanho_saida(p, resolucao)
    t0 = time.time()
    if p["_saida_wh"]:
        log(f"resolução da exportação: {p['_saida_wh'][0]}x{p['_saida_wh'][1]} (projeto {p['formato']['largura']}x{p['formato']['altura']})")
    tmp = tempfile.mkdtemp(prefix="render_")
    _PROG.update(a=0.0, b=1.0, ult=0.0, etapa="")
    _GPU["ok"] = None  # testa a placa de novo a cada render (driver pode ter mudado)
    _PARADOS.clear()
    p["_t0"] = t0
    try:
        p["_tmp"] = tmp
        livre = memoria_livre()
        log(f"processador: {NUCLEOS} núcleos, {PARALELO} por vez" + (" (máquina pequena)" if PEQUENA else "")
            + (f"; memória livre {livre / 1024 ** 3:.1f} GB" if livre is not None else ""))
        _PROG.update(aviso="", aviso_mem="", travas=0)
        if livre is not None and not PEQUENA and livre < 1.5 * 1024 ** 3:
            _PROG["aviso"] = _PROG["aviso_mem"] = " · pouca memória livre: feche jogos e navegadores pra ir mais rápido"
        gpu_ok()
        if any(abs(vel_de(o) - 1) > 1e-4 for o in list(p["trechos"]) + list(p.get("sobre", []))):
            etapa(0.0, 0.02, "Mudando a velocidade dos clipes")
            retemporizar(p, tmp)
        etapa(0.0, 0.08, "Desenhando os textos")
        textos = desenhar_textos(p, tmp)
        log(f"textos prontos ({time.time() - t0:.1f}s)")
        pre = None
        inicio = 0.08
        if len(p["trechos"]) > LIMITE_TRECHOS or any(efeito_no_trecho(t) for t in p["trechos"]):
            etapa(0.08, 0.40, "Preparando os clipes")
            pre = pre_render_trechos(p, rascunho, tmp)
            inicio = 0.40
        etapa(inicio, inicio + 0.04, "Preparando os clipes por cima")
        pre_render_sobre(p, rascunho, tmp)  # v7.40
        inicio += 0.04
        etapa(inicio, 0.92, "Montando o vídeo")
        janelas = janelas_efeitos(p)
        if janelas:
            bruto = em_passadas(p, textos, rascunho, pre, tmp, janelas, saida, qualidade)
            entradas = None
        else:
            entradas, filtros = montar(p, textos, rascunho, prontos=pre)
        F = p["formato"]["fps"]
        if entradas is not None:
            bruto = passada_unica(p, entradas, filtros, rascunho, tmp, saida, qualidade)
        log(f"vídeo montado ({time.time() - t0:.1f}s)")
        etapa(0.92, 1.0, "Ajustando o volume")

        # volume final: ganho fixo + limitador de pico, medido e corrigido. O loudnorm "linear" do ffmpeg
        # cai sozinho no modo dinâmico quando o pico ou a faixa dinâmica não deixam, e aí entregava
        # -16,4 em vez de -14 (iraniana, 10/11). Aqui: ganho = alvo - medido, limita em -1,5 dBTP,
        # mede de novo e completa o que o limitador comeu (até 3 passadas, só o áudio).
        wav = audio_final(p, bruto, tmp)
        cmd2 = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", bruto, "-i", wav, "-map", "0:v", "-map", "1:a",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", saida]
        etapa(0.97, 1.0, "Finalizando o arquivo")
        ffmpeg_simples(cmd2, "juntar vídeo e áudio")
        avancar(0.6)
        fim = medir_lufs(saida)
        avancar(1.0)
        log(f"pronto: {saida}  ({time.time() - t0:.1f}s, {fim['input_i'] if fim else '?'} LUFS)")
    finally:
        if not os.environ.get("KINGBOT_GUARDAR_TMP"):
            shutil.rmtree(tmp, ignore_errors=True)


def quadros(saida, tempos):
    base = os.path.splitext(saida)[0]
    feitos = []
    for t in tempos:
        jpg = f"{base}_quadro_{t:06.2f}.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(t), "-i", saida,
                        "-frames:v", "1", "-q:v", "3", jpg], check=True)
        feitos.append(jpg)
    log("quadros: " + ", ".join(feitos))


def main():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from atualizar import atualizar
    atualizar(__file__)
    ap = argparse.ArgumentParser(description="Render do editor do Zaza")
    ap.add_argument("projeto")
    ap.add_argument("--saida")
    ap.add_argument("--rascunho", action="store_true")
    ap.add_argument("--info", action="store_true")
    ap.add_argument("--quadros", nargs="*", type=float, default=[])
    ap.add_argument("--xml", action="store_true", help="só exporta o XML do Premiere (motor/premiere.py), sem renderizar")
    a = ap.parse_args()
    try:
        p = ler_projeto(a.projeto)
        info(p)
        if a.info:
            return
        if a.xml:
            import premiere
            premiere.exportar(a.projeto)
            return
        nome = p.get("nome") or os.path.splitext(os.path.basename(a.projeto))[0]
        saida = a.saida or os.path.join(p["_base"], f"{nome}{'_rascunho' if a.rascunho else ''}.mp4")
        render(p, saida, a.rascunho)
        if a.quadros:
            quadros(saida, a.quadros)
    except ErroProjeto as e:
        log(f"ERRO: {e}")
        sys.exit(2)


if __name__ == "__main__":
    main()
