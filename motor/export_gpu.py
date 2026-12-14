"""Exportar pela placa de vídeo (v7.49; v7.50: codifica na página, padrão do export): do jeito do CapCut.

A página do editor desenha cada quadro com o mesmo motor da prévia (canvas 2D + shader WebGL), agora na
resolução da exportação e com o vídeo original (não a cópia leve), e manda os quadros pra cá. Aqui eles entram
num ffmpeg por pipe (NVENC na placa NVIDIA; libx264 se não tiver ou se a placa falhar). O som sai do caminho de
sempre do render.py (mixagem, ducking, volume no alvo), só a parte do áudio, e no fim os dois se juntam.

Conversa com a página (app_pc.py faz as rotas):
  POST /api/exportar/<nome> {"modo": "gpu", ...}       -> cria o trabalho (prepara textos, som e codificador)
  GET  /api/exportacao/<id>                            -> estado; quando gpu.fase == "quadros", a página começa
  GET  /api/exportacao/<id>/texto/<n>                  -> PNG da camada de textos n (o mesmo do render.py)
  POST /api/exportacao/<id>/h264?de=N&n=K&cod=...      -> v7.50: corpo = H.264 (Annex B) dos quadros N..N+K-1, já
                                                          codificado na página (WebCodecs, placa de vídeo); só vai pro arquivo
  POST /api/exportacao/<id>/quadros?de=N               -> plano B: quadros RGBA crus (W*H*4 bytes cada), em ordem
  POST /api/exportacao/<id>/recomecar {"motivo": ...}  -> a página trocou de codificador: joga fora o que veio e volta pro 0
  POST /api/exportacao/<id>/fim                        -> mandou todos: fecha o vídeo, junta o som
  POST /api/exportacao/<id>/cancelar {"erro": "..."}   -> cancela (com erro: falhou com essa mensagem)
"""
import copy
import importlib.util
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse

AQUI = os.path.dirname(os.path.abspath(__file__))
TRABALHOS = {}               # id -> Trabalho
SEM_QUADRO = 180.0           # a página parou de mandar quadros por isso: desiste (página fechada/travada)
FAIXA_PREPARAR, FAIXA_QUADROS = 4.0, 94.0   # barra: 0-4 preparando, 4-94 quadros, 94-100 juntando


class Cancelado(Exception):
    pass


def carregar_motor(job_id):
    spec = importlib.util.spec_from_file_location("zaza_render_gpu_" + job_id, os.path.join(AQUI, "render.py"))
    motor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(motor)
    return motor


def ler_textos(lista):
    """ffconcat do render.desenhar_textos -> ([(inicio, fim, n)], [png]). Mesmo tempo que o concat do ffmpeg usa."""
    pngs, itens, t, atual = [], [], 0.0, None
    if not lista:
        return [], []
    with open(lista, encoding="utf-8") as f:
        linhas = [x.strip() for x in f if x.strip()]
    for x in linhas[1:]:
        if x.startswith("file "):
            cam = x[5:].strip().strip("'").replace("'\\''", "'")
            if cam not in pngs:
                pngs.append(cam)
            atual = pngs.index(cam)
        elif x.startswith("duration ") and atual is not None:
            d = float(x.split()[1])
            itens.append((round(t, 6), round(t + d, 6), atual))
            t += d
    return itens, pngs


def fps_de(cam):
    """Quadros por segundo do vídeo (pra página pedir o quadro certo no seek)."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=avg_frame_rate,r_frame_rate", "-of", "default=nw=1", cam],
                           capture_output=True, text=True, timeout=30)
        for linha in r.stdout.splitlines():
            k, _, v = linha.partition("=")
            a, _, b = v.partition("/")
            if float(b or 1) and float(a) > 0:
                return float(a) / float(b or 1)
    except Exception:
        pass
    return 0.0


def info_decodificar(cam):
    """Tabela dos pacotes do vídeo pra página decodificar ela mesma (WebCodecs), em sequência, sem seek:
    {codec, desc (avcC em hex), w, h, pts, pos, tam, chave} na ordem de decodificação. None se não der
    (só H.264 por enquanto; o resto vai pelo seek do <video>)."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_data", cam],
                           capture_output=True, text=True, timeout=60)
        st, hexa, em_extra = {}, [], False
        for linha in r.stdout.splitlines():
            if linha.startswith("extradata="):
                em_extra = True
                continue
            if em_extra:
                if len(linha) > 10 and linha[8] == ":":
                    hexa.append(linha[10:49].replace(" ", ""))
                    continue
                em_extra = False
            k, _, v = linha.partition("=")
            st[k] = v
        if st.get("codec_name") != "h264" or not hexa:
            return None
        desc = "".join(hexa)
        if len(desc) < 8 or desc[:2] != "01":   # precisa ser avcC (mp4/mov); Annex B (ts/mkv cru) fica pro seek
            return None
        codec = "avc1." + desc[2:8]
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "packet=pts_time,dts_time,size,pos,flags", "-of", "compact=p=0", cam],
                           capture_output=True, text=True, timeout=600)
        pts, pos, tam, chave = [], [], [], []
        for linha in r.stdout.splitlines():
            d = dict(x.split("=", 1) for x in linha.split("|") if "=" in x)
            try:
                pt = float(d.get("pts_time") if d.get("pts_time") not in (None, "N/A") else d.get("dts_time"))
                pos.append(int(d["pos"]))
                tam.append(int(d["size"]))
            except (KeyError, TypeError, ValueError):
                return None   # sem posição/tempo (arquivo estranho): seek
            pts.append(round(pt, 6))
            chave.append(1 if "K" in d.get("flags", "") else 0)
        if not pts or not any(chave):
            return None
        return {"codec": codec, "desc": desc, "w": int(st.get("width") or 0), "h": int(st.get("height") or 0),
                "pts": pts, "pos": pos, "tam": tam, "chave": chave}
    except Exception:
        return None


_FFPROBE_JUNTOS = threading.Semaphore(3)


class Trabalho:
    def __init__(self, job_id, nome, pasta_proj, saida, tipo, qualidade, resolucao, estado, log_app=None, diario=None):
        self.id, self.nome, self.pasta, self.saida = job_id, nome, pasta_proj, saida
        self.diario = diario          # v7.51: função(linha) que grava no app.log (resumo e motivo de falha ficam lá)
        self.tipo, self.qualidade, self.resolucao = tipo, qualidade, resolucao
        self.estado = estado          # função(**campos) que atualiza o estado público (app_pc.estado_exportacao)
        self.log_app = log_app
        self.tmp = tempfile.mkdtemp(prefix="zaza_gpu_")
        self.cond = threading.Condition()
        self.feitos = 0               # quadros já escritos no ffmpeg
        self.ger = 0                  # sobe quando o codificador recomeça (pacotes da vez anterior são jogados fora)
        self.nq = 0
        self.ffmpeg = None
        self.err = None
        self.na_placa = False
        self.fim_pedido = False
        self.acabou = False
        self.cancelado = None         # None, "" (cancelou) ou mensagem de erro
        self.ultimo = time.time()
        self.audio_wav = None
        self.audio_erro = None
        self.audio_thread = None
        self.resumo = []
        self.pngs = []
        self.cams = {}                # nome da mídia -> arquivo (pra tabela de pacotes)
        self._pacotes = {}
        self.t0 = time.time()
        self.t_quadros = None
        self.cor = None               # colorSpace que o VideoEncoder da página disse (matrix/primaries/transfer/fullRange)
        self.modo = None              # v7.50: "h264" (página codificou) ou "cru" (quadros RGBA pro ffmpeg daqui)
        self.h264 = None              # arquivo aberto do H.264 que vem da página
        self.cod = ""                 # quem codificou (o que a página disse)
        self._tab_n, self._tab_max = 0, (0.0, "")

    # ---------------------------------------------------------------- estado
    def log(self, *a):
        linha = " ".join(str(x) for x in a)
        if self.log_app:
            try:
                self.log_app(linha)
            except Exception:
                pass

    def anotar(self, linha):
        if self.diario:
            try:
                self.diario(f"placa {self.id[:8]}: {linha}")
            except Exception:
                pass

    def resumir(self, linha):
        self.anotar(linha)
        self.resumo.append(linha)
        self.estado(resumo="\n".join(self.resumo[-12:]))

    def andar(self, pct, msg=None):
        campos = {"progresso": round(min(99.0, pct), 1)}
        if msg:
            campos["mensagem"] = msg
        self.estado(**campos)

    # ---------------------------------------------------------------- 1) preparar
    def preparar(self):
        try:
            self._preparar()
        except Cancelado:
            self._limpar()
        except Exception as e:
            self.falhar(f"{e}")

    def _preparar(self):
        self.estado(status="renderizando", progresso=0, mensagem="Lendo o projeto", inicio=time.time(),
                    gpu={"fase": "preparando"})
        motor = self.motor = carregar_motor(self.id)
        motor.log = self.log
        motor.PROGRESSO = None
        p = motor.ler_projeto(os.path.join(self.pasta, "projeto.json"))
        self.p = p
        F = p["formato"]["fps"]
        W, H = p["formato"]["largura"], p["formato"]["altura"]
        wh = motor.tamanho_saida(p, self.resolucao)
        if wh:
            W, H = wh
        total = p["_total"]
        # o render corta com -r F -t total: sai um quadro pra cada 1/F que começa antes do fim
        self.nq = nq = max(1, int(math.ceil(total * F - 1e-6)))
        self.W, self.H, self.F, self.total = W, H, F, total
        self.resumir(f"exportar pela placa de vídeo (experimental): {W}x{H}, {nq} quadros")

        # som em paralelo (o vídeo não espera por ele)
        if self.tipo == "mp4":
            self.audio_thread = threading.Thread(target=self._fazer_audio, args=(copy.deepcopy(p),), daemon=True)
            self.audio_thread.start()

        # vídeos originais da pasta do projeto (a página troca a cópia leve por eles enquanto exporta)
        midias = {}
        pasta_midia = os.path.normcase(os.path.abspath(os.path.join(self.pasta, "midia")))
        for nome, cam in p["_midia"].items():
            if nome.startswith("_") or os.path.splitext(cam)[1].lower() in motor.IMAGENS:
                continue
            ok = os.path.normcase(os.path.dirname(os.path.abspath(cam))) == pasta_midia
            if ok:
                self.cams[nome] = cam
            midias[nome] = {"url": ("/pm/" + urllib.parse.quote(self.nome) + "/" + urllib.parse.quote(os.path.basename(cam))) if ok else None,
                            "fps": fps_de(cam)}
            if ok:
                midias[nome]["pacotes"] = "/api/exportacao/" + self.id + "/pacotes/" + urllib.parse.quote(nome)

        for nome in list(self.cams):   # tabela de pacotes (WebCodecs) já vai sendo feita enquanto os textos saem
            threading.Thread(target=self.pacotes, args=(nome,), daemon=True).start()

        self.andar(1, "Desenhando os textos")
        t = time.time()
        lista = motor.desenhar_textos(p, self.tmp)
        itens, self.pngs = ler_textos(lista)
        if self.cancelado is not None:
            raise Cancelado()
        self.resumir(f"textos prontos: {len(self.pngs)} imagens ({time.time() - t:.1f}s)")

        base = "/api/exportacao/" + self.id + "/texto/"
        self.t_quadros = time.time()
        self.ultimo = time.time()
        self.estado(gpu={"fase": "quadros", "W": W, "H": H, "F": F, "nq": nq, "total": total,
                         "textos": [[a, b, base + str(n)] for a, b, n in itens], "midias": midias,
                         "placa": True},
                    progresso=FAIXA_PREPARAR, mensagem="Desenhando os quadros")
        threading.Thread(target=self._vigia, daemon=True).start()

    def _cmd_ffmpeg(self, gpu):
        m = self.motor
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats",
               "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{self.W}x{self.H}", "-r", str(self.F), "-i", "pipe:0",
               # quadros do navegador são RGB (BT.709, como ele mostrou o vídeo); volta pra YUV na mesma conta
               "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
               "-c:v", "libx264", *m.encode_final(self.p, False, self.qualidade), "-pix_fmt", "yuv420p",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
               "-r", str(self.F), os.path.join(self.tmp, "video.mkv")]
        if gpu:
            g = m.com_gpu(cmd)
            if g:
                return g
        return cmd

    def _abrir_ffmpeg(self, primeira=False):
        gpu = self.motor.gpu_ok() if primeira else False
        self.na_placa = bool(gpu)
        cmd = self._cmd_ffmpeg(gpu)
        self.err = open(os.path.join(self.tmp, "ffmpeg_err.txt"), "w+b")
        self.ffmpeg = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self.err)
        self.resumir("plano B: quadros crus, codificando na " + ("placa de vídeo (NVENC do ffmpeg)" if gpu else "CPU (libx264)"))
        if primeira and not gpu and self.motor._GPU.get("erro"):
            self.resumir("NVENC do ffmpeg: " + self.motor._GPU["erro"][-160:])

    def _erro_ffmpeg(self):
        try:
            self.err.flush()
            self.err.seek(0)
            return self.err.read().decode("utf-8", "replace")[-600:]
        except Exception:
            return ""

    # ---------------------------------------------------------------- som (só o áudio do render.py)
    def _fazer_audio(self, p):
        try:
            m = self.motor
            t = time.time()
            pasta = os.path.join(self.tmp, "som")
            os.makedirs(pasta, exist_ok=True)
            p["_tmp"] = pasta
            if any(abs(m.vel_de(o) - 1) > 1e-4 for o in list(p["trechos"]) + list(p.get("sobre", []))):
                m.retemporizar(p, pasta, so_audio=True)
            entradas, filtros = m.montar(p, None, False, so_audio=True)
            script = os.path.join(pasta, "grafo_som.txt")
            with open(script, "w", encoding="utf-8") as f:
                f.write(";\n".join(filtros))
            bruto = os.path.join(pasta, "som_bruto.mkv")
            cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-filter_complex_threads", "2"]
            for e in entradas:
                cmd += e
            cmd += ["-filter_complex_script", script, "-map", "[af]"] + (["-map", "[efx]"] if p.get("_duck") else []) + [
                    "-c:a", "pcm_f32le", "-t", f"{p['_total']:.3f}", bruto]
            m.ffmpeg_simples(cmd, "montar o som")
            self.audio_wav = m.audio_final(p, bruto, pasta)
            self.resumir(f"som pronto ({time.time() - t:.1f}s)")
        except Exception as e:
            self.audio_erro = str(e) or repr(e)

    # ---------------------------------------------------------------- 2) quadros
    def receber(self, de, leitor, tamanho, ger=0):
        """Escreve no ffmpeg os quadros que chegaram (de = número do primeiro; ger = vez do codificador que a
        página conhece). Devolve (código http, json)."""
        q = self.W * self.H * 4
        if tamanho <= 0 or tamanho % q:
            return 400, {"ok": False, "erro": f"pacote de quadros com tamanho errado ({tamanho} bytes)"}
        n = tamanho // q
        with self.cond:
            if self.ffmpeg is None and self.cancelado is None:
                self.modo = "cru"
                self._abrir_ffmpeg(primeira=True)
            prazo = time.time() + 60
            while self.feitos != de and self.cancelado is None and ger == self.ger:   # chegam fora de ordem às vezes: espera a vez
                if de < self.feitos:
                    _descartar(leitor, tamanho)
                    return 200, {"ok": True, "feitos": self.feitos, "repetido": True}
                if time.time() > prazo:
                    _descartar(leitor, tamanho)
                    return 409, {"ok": False, "erro": f"esperava o quadro {self.feitos}, veio {de}"}
                self.cond.wait(1.0)
            if self.cancelado is not None:
                _descartar(leitor, tamanho)
                return 200, {"ok": False, "cancelado": True}
            if ger != self.ger:   # pacote de antes do recomeço
                _descartar(leitor, tamanho)
                return 200, {"ok": True, "velho": True}
            try:
                falta = tamanho
                while falta > 0:
                    b = leitor.read(min(4 << 20, falta))
                    if not b:
                        raise ConnectionError("o envio dos quadros foi cortado no meio")
                    self.ffmpeg.stdin.write(b)
                    falta -= len(b)
            except (BrokenPipeError, OSError, ValueError) as e:
                if isinstance(e, ConnectionError):
                    return 400, {"ok": False, "erro": str(e)}
                # o codificador caiu: na placa, recomeça do zero na CPU; na CPU, desiste
                msg = self._erro_ffmpeg()
                if self.na_placa:
                    self.log("NVENC falhou no export pela placa; recomeçando na CPU: " + msg)
                    self.resumir("a placa de vídeo (NVENC) falhou; recomeçou na CPU")
                    self.motor._GPU["ok"] = False
                    try:
                        self.ffmpeg.kill()
                    except Exception:
                        pass
                    self._abrir_ffmpeg()
                    self.feitos = 0
                    self.ger += 1
                    self.cond.notify_all()
                    _descartar(leitor, falta)
                    return 200, {"ok": False, "recomecar": 0, "ger": self.ger}
                self.falhar("o codificador (ffmpeg) parou: " + msg)
                return 200, {"ok": False, "cancelado": True, "erro": msg}
            self.feitos += n
            self.ultimo = time.time()
            self.cond.notify_all()
        feitos = self.feitos
        dec = time.time() - (self.t_quadros or self.t0)
        ritmo = feitos / dec if dec > 0 else 0
        self.andar(FAIXA_PREPARAR + (FAIXA_QUADROS - FAIXA_PREPARAR) * feitos / max(1, self.nq),
                   f"Desenhando os quadros ({feitos} de {self.nq}, {ritmo:.1f} por segundo)")
        return 200, {"ok": True, "feitos": feitos}

    def receber_h264(self, de, n, leitor, tamanho, ger=0, cod=""):
        """v7.50: H.264 que a página codificou (quadros de..de+n-1). Só grava no arquivo, na ordem."""
        if tamanho <= 0 or n <= 0:
            return 400, {"ok": False, "erro": "pacote de vídeo vazio"}
        with self.cond:
            prazo = time.time() + 60
            while self.feitos != de and self.cancelado is None and ger == self.ger:
                if de < self.feitos:
                    _descartar(leitor, tamanho)
                    return 200, {"ok": True, "feitos": self.feitos, "repetido": True}
                if time.time() > prazo:
                    _descartar(leitor, tamanho)
                    return 409, {"ok": False, "erro": f"esperava o quadro {self.feitos}, veio {de}"}
                self.cond.wait(1.0)
            if self.cancelado is not None:
                _descartar(leitor, tamanho)
                return 200, {"ok": False, "cancelado": True}
            if ger != self.ger:
                _descartar(leitor, tamanho)
                return 200, {"ok": True, "velho": True}
            if self.modo != "h264":
                self.modo = "h264"
                self.h264 = open(os.path.join(self.tmp, "video.h264"), "wb")
                self.cod = cod or "navegador"
                self.resumir(f"codificando na página: {self.cod} (1º pacote {time.time() - self.t0:.0f}s depois do início)")
            falta = tamanho
            while falta > 0:
                b = leitor.read(min(4 << 20, falta))
                if not b:
                    return 400, {"ok": False, "erro": "o envio do vídeo foi cortado no meio"}
                self.h264.write(b)
                falta -= len(b)
            self.feitos += n
            self.ultimo = time.time()
            self.cond.notify_all()
        feitos = self.feitos
        dec = time.time() - (self.t_quadros or self.t0)
        ritmo = feitos / dec if dec > 0 else 0
        self.andar(FAIXA_PREPARAR + (FAIXA_QUADROS - FAIXA_PREPARAR) * feitos / max(1, self.nq),
                   f"Desenhando os quadros ({feitos} de {self.nq}, {ritmo:.1f} por segundo)")
        return 200, {"ok": True, "feitos": feitos}

    def recomecar(self, motivo=""):
        """A página trocou de codificador (ex.: o da placa falhou no meio): volta pro quadro 0."""
        with self.cond:
            self._parar_ffmpeg()
            self.ffmpeg = None
            if self.h264:
                try:
                    self.h264.close()
                except Exception:
                    pass
                self.h264 = None
            self.modo = None
            self.feitos = 0
            self.ger += 1
            self.ultimo = time.time()
            self.cond.notify_all()
        if motivo:
            self.resumir("recomeçou do zero: " + str(motivo)[:200])
        return 200, {"ok": True, "ger": self.ger}

    def _vigia(self):
        while not self.acabou and self.cancelado is None and not self.fim_pedido:
            time.sleep(2)
            if time.time() - self.ultimo > SEM_QUADRO and not self.fim_pedido:
                self.falhar(f"a página parou de mandar quadros por {SEM_QUADRO:.0f}s (janela fechada ou travada); "
                            "exporte de novo ou use o modo normal")
                return

    # ---------------------------------------------------------------- 3) fim
    def pedir_fim(self, info=None):
        """info (da página): {ms: {seek, desenho, textos, leitura, envio}, modo, avisos} pro resumo do fim."""
        if isinstance(info, dict):
            ms = info.get("ms") or {}
            if ms:
                self.resumir("página: " + ", ".join(f"{k} {float(v) / 1000:.1f}s" for k, v in ms.items()))
            if info.get("modo"):
                self.resumir("vídeos lidos por " + str(info["modo"])[:200])
            for a in (info.get("avisos") or [])[:4]:
                self.resumir("aviso: " + str(a)[:200])
        if isinstance(info, dict) and isinstance(info.get("cor"), dict):
            self.cor = info["cor"]
        with self.cond:
            if self.fim_pedido:
                return 200, {"ok": True}
            if self.feitos < self.nq:
                return 409, {"ok": False, "erro": f"faltam quadros: {self.feitos} de {self.nq}"}
            self.fim_pedido = True
        threading.Thread(target=self._terminar, daemon=True).start()
        return 200, {"ok": True}

    def _terminar(self):
        try:
            dur_q = time.time() - (self.t_quadros or self.t0)
            self.andar(FAIXA_QUADROS, "Fechando o vídeo")
            video = os.path.join(self.tmp, "video.mkv")
            if self.modo == "h264":
                video = self._fechar_h264()
            else:
                self.ffmpeg.stdin.close()
                rc = self.ffmpeg.wait()
                if rc != 0:
                    raise RuntimeError("o codificador (ffmpeg) falhou no fim: " + self._erro_ffmpeg())
            self.resumir(f"quadros: {self.nq} em {dur_q:.1f}s ({self.nq / max(dur_q, 1e-3):.1f} por segundo)")
            m = self.motor
            if self.tipo == "mp4":
                if self.audio_thread:
                    self.andar(96, "Terminando o som")
                    while self.audio_thread.is_alive():
                        if self.cancelado is not None:
                            raise Cancelado()
                        self.audio_thread.join(0.5)
                if self.audio_erro or not self.audio_wav:
                    raise RuntimeError("o som não saiu: " + (self.audio_erro or "?"))
                self.andar(98, "Juntando vídeo e som")
                m.ffmpeg_simples(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", video, "-i", self.audio_wav,
                                  "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                                  "-t", f"{self.total:.3f}", "-movflags", "+faststart", self.saida], "juntar vídeo e som")
            else:
                m.ffmpeg_simples(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", video, "-map", "0:v",
                                  "-c:v", "copy", "-movflags", "+faststart", self.saida], "salvar o vídeo")
            if not os.path.isfile(self.saida) or os.path.getsize(self.saida) <= 0:
                raise RuntimeError("a exportação terminou sem gerar um arquivo")
            self.resumir(f"pronto em {time.time() - self.t0:.1f}s")
            self.acabou = True
            self.estado(status="concluido", progresso=100, mensagem="Exportação pronta", arquivo=self.saida,
                        pasta=os.path.dirname(self.saida), fim=time.time(), nome_arquivo=os.path.basename(self.saida),
                        tamanho=os.path.getsize(self.saida), gpu={"fase": "pronto"})
        except Cancelado:
            pass
        except Exception as e:
            self.falhar(str(e))
        finally:
            self._limpar()

    def _fechar_h264(self):
        """H.264 cru da página -> video.mkv (sem recodificar), com as cores que o codificador da página disse usar."""
        self.h264.close()
        bruto = os.path.join(self.tmp, "video.h264")
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-fflags", "+genpts", "-framerate", str(self.F),
               "-f", "h264", "-i", bruto, "-map", "0:v", "-c:v", "copy"]
        cmd += ["-bsf:v", bsf_cor(self.cor)]
        video = os.path.join(self.tmp, "video.mkv")
        try:
            self.motor.ffmpeg_simples(cmd + [video], "fechar o vídeo")
        except Exception:
            # quadros B sem tempo (o mkv recusa): o mp4 aceita
            video = os.path.join(self.tmp, "video_b.mp4")
            self.motor.ffmpeg_simples(cmd + [video], "fechar o vídeo (mp4)")
            self.resumir("aviso: o codificador mandou quadros B; fechado em mp4")
        try:
            os.remove(bruto)
        except OSError:
            pass
        return video

    # ---------------------------------------------------------------- cancelar / falhar
    def cancelar(self, erro=None):
        if self.acabou or self.cancelado is not None:
            return
        self.cancelado = erro or ""
        self.anotar("parou: " + (erro or "cancelado por você"))
        with self.cond:
            self.cond.notify_all()
        if erro:
            self.estado(status="falhou", mensagem="Falha na exportação", erro=erro[:1800], fim=time.time(),
                        gpu={"fase": "parou"})
        else:
            self.estado(status="cancelado", mensagem="Exportação cancelada", fim=time.time(), gpu={"fase": "parou"})
        self._parar_ffmpeg()
        if not self.fim_pedido:
            self._limpar()

    def falhar(self, erro):
        if self.acabou:
            return
        self.anotar("falhou: " + str(erro))
        if self.cancelado is None:
            self.cancelado = erro
            with self.cond:
                self.cond.notify_all()
        self.acabou = True
        self.estado(status="falhou", mensagem="Falha na exportação", erro=str(erro)[:1800], fim=time.time(),
                    gpu={"fase": "parou"})
        self._parar_ffmpeg()
        if not self.fim_pedido:
            self._limpar()

    def _parar_ffmpeg(self):
        pr = self.ffmpeg
        if pr and pr.poll() is None:
            try:
                pr.kill()
                pr.wait(timeout=10)
            except Exception:
                pass

    def _limpar(self):
        if os.environ.get("KINGBOT_GUARDAR_TMP"):
            return
        # os PNGs dos textos ainda podem estar sendo pedidos: apaga um pouco depois
        def apagar():
            time.sleep(5)
            try:
                if self.err:
                    self.err.close()
            except Exception:
                pass
            shutil.rmtree(self.tmp, ignore_errors=True)
        threading.Thread(target=apagar, daemon=True).start()

    def pacotes(self, nome):
        """Tabela de pacotes (info_decodificar) da mídia, guardada depois da 1ª vez."""
        cam = self.cams.get(nome)
        if not cam:
            return None
        with self.cond:
            if nome not in self._pacotes:
                self._pacotes[nome] = threading.Event()
                fazer = True
            else:
                fazer = False
            ev = self._pacotes[nome]
        if fazer:
            with _FFPROBE_JUNTOS:   # v7.52: 120+ vídeos = 120+ ffprobe de uma vez disputando o disco; 3 por vez
                t = time.time()
                info = self._pacotes[nome + "\0"] = info_decodificar(cam)
            try:
                mb = os.path.getsize(cam) / 1e6
            except OSError:
                mb = 0
            # v7.52: quanto demorou ler as tabelas (uma linha no fim; vídeo lento ou sem tabela ganha a dele)
            dur = time.time() - t
            with self.cond:
                self._tab_n += 1
                self._tab_max = max(self._tab_max, (dur, nome))
                todos = self._tab_n == len(self.cams)
            if dur > 10 or not info:
                self.resumir(f"tabela de {nome}: {len(info['pts']) if info else 0} pacotes, {mb:.0f} MB, {dur:.1f}s"
                             + ("" if info else " (sem tabela: vai por seek)"))
            if todos:
                self.resumir(f"tabelas dos vídeos: {self._tab_n} prontas {time.time() - self.t0:.0f}s depois do início "
                             f"(mais lenta: {self._tab_max[1]}, {self._tab_max[0]:.1f}s)")
            ev.set()
        ev.wait(600)
        return self._pacotes.get(nome + "\0")

    def png(self, n):
        try:
            cam = self.pngs[int(n)]
        except (ValueError, IndexError):
            return None
        return cam if os.path.isfile(cam) else None


_COR = {"matrix": ("matrix_coefficients", {"rgb": 0, "bt709": 1, "bt470bg": 5, "smpte170m": 6, "bt2020-ncl": 9}),
        "primaries": ("colour_primaries", {"bt709": 1, "bt470bg": 5, "smpte170m": 6, "bt2020": 9, "smpte432": 12}),
        "transfer": ("transfer_characteristics", {"bt709": 1, "smpte170m": 6, "iec61966-2-1": 13, "linear": 8,
                                                  "pq": 16, "hlg": 18})}


def bsf_cor(cor):
    """colorSpace do WebCodecs -> h264_metadata (marca no vídeo como as cores foram convertidas). Sem info: BT.709."""
    cor = cor if isinstance(cor, dict) else {}
    partes = []
    for k, (campo, tab) in _COR.items():
        v = tab.get(str(cor.get(k) or "").lower())
        if v is None:
            v = 1   # o navegador converte HD em BT.709 quando não diz nada
        partes.append(f"{campo}={v}")
    full = cor.get("fullRange")
    partes.append("video_full_range_flag=" + ("1" if full else "0"))
    return "h264_metadata=" + ":".join(partes)


def _descartar(leitor, tamanho):
    while tamanho > 0:
        b = leitor.read(min(4 << 20, tamanho))
        if not b:
            break
        tamanho -= len(b)


def iniciar(job_id, nome, pasta_proj, saida, tipo, qualidade, resolucao, estado, log_app=None, diario=None):
    t = Trabalho(job_id, nome, pasta_proj, saida, tipo, qualidade, resolucao, estado, log_app, diario)
    TRABALHOS[job_id] = t
    threading.Thread(target=t.preparar, daemon=True).start()
    return t
