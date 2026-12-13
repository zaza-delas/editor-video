"""v7.46 ("trava em 63%"): nenhum ffmpeg do export fica parado sem fim.

O vigia de render._executar mata o ffmpeg que passa SEM_SINAL segundos sem andar (quadro, tempo, tamanho) e quem
chamou refaz sem a placa de vídeo / um por vez, com aviso na barra. Aqui o "ffmpeg que trava" é de verdade:
um ffmpeg lendo um FIFO que para de receber dados (0% de CPU, igual ao PC do Zaza), ou um ffmpeg falso que
trava só quando o comando tem h264_nvenc (simula o NVENC preso) e roda o ffmpeg de verdade no resto.
"""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))
import render  # noqa: E402

TEM_FFMPEG = shutil.which("ffmpeg") is not None
POSIX = os.name == "posix"

FALSO = r'''#!PYTHON
# ffmpeg falso: trava (sem escrever nada, 0% CPU) se o comando bater com TRAVA_SE e ainda não travou
# VEZES vezes; senão vira o ffmpeg de verdade.
import os, sys, time
cont = os.environ["FALSO_CONT"]
n = int(open(cont).read() or 0) if os.path.exists(cont) else 0
if os.environ["TRAVA_SE"] in " ".join(sys.argv[1:]) and n < int(os.environ.get("VEZES", "99")):
    open(cont, "w").write(str(n + 1))
    if os.environ.get("ANDA_ANTES"):
        print("frame=1\nout_time_us=33000\ntotal_size=10\nprogress=continue", flush=True)
    time.sleep(3600)
os.execvp(os.environ["FFMPEG_REAL"], ["ffmpeg"] + sys.argv[1:])
'''


def cor(saida, dur=0.6, extra=()):
    return ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *extra, "-f", "lavfi",
            "-i", f"color=c=red:s=320x180:r=30:d={dur}", "-c:v", "libx264", "-preset", "ultrafast", saida]


@unittest.skipUnless(TEM_FFMPEG and POSIX, "precisa de ffmpeg e FIFO (Linux/mac)")
class VigiaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.antes = (render.PARALELO, render.PROGRESSO, dict(render._PROG), dict(render._GPU), render.SEM_SINAL,
                      render.gpu_ok)
        render._PROG.update(a=0.0, b=1.0, ult=0.0, etapa="", aviso="")
        render.log = lambda *a: None

    def tearDown(self):
        render.PARALELO, render.PROGRESSO = self.antes[0], self.antes[1]
        render._PROG.clear()
        render._PROG.update(self.antes[2])
        render._GPU.clear()
        render._GPU.update(self.antes[3])
        render.SEM_SINAL = self.antes[4]
        render.gpu_ok = self.antes[5]
        shutil.rmtree(self.tmp, ignore_errors=True)

    def falso(self, trava_se, vezes=99, anda_antes=False):
        cam = os.path.join(self.tmp, "ffmpeg")
        with open(cam, "w") as f:
            f.write(FALSO.replace("PYTHON", sys.executable))
        os.chmod(cam, os.stat(cam).st_mode | stat.S_IEXEC)
        os.environ.update(FALSO_CONT=os.path.join(self.tmp, "cont"), TRAVA_SE=trava_se, VEZES=str(vezes),
                          FFMPEG_REAL=shutil.which("ffmpeg"))
        if anda_antes:
            os.environ["ANDA_ANTES"] = "1"
        else:
            os.environ.pop("ANDA_ANTES", None)
        return cam

    def test_ffmpeg_que_para_no_meio_e_morto(self):
        """ffmpeg de verdade lendo um FIFO: recebe 10 quadros e o escritor some sem fechar -> para com 0% CPU."""
        fifo = os.path.join(self.tmp, "entrada.yuv")
        os.mkfifo(fifo)
        quadro = b"\x80" * (64 * 36 * 3 // 2)

        def escritor():
            with open(fifo, "wb") as f:
                for _ in range(10):
                    f.write(quadro)
                f.flush()
                time.sleep(30)  # segura o FIFO aberto sem mandar mais nada

        threading.Thread(target=escritor, daemon=True).start()
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p",
               "-s", "64x36", "-r", "30", "-i", fifo, "-c:v", "libx264", "-preset", "ultrafast",
               os.path.join(self.tmp, "saida.mkv")]
        t0 = time.time()
        rc = render._executar(cmd, None, limite=2)
        self.assertEqual(rc, render.RC_PARADO)
        self.assertLess(time.time() - t0, 15)

    def test_ffmpeg_lento_que_anda_nao_e_morto(self):
        """-re: 4 s de vídeo em tempo real (anda devagar, mas anda) com prazo de 1,5 s: tem que terminar."""
        saida = os.path.join(self.tmp, "lento.mp4")
        visto = []
        rc = render._executar(cor(saida, 4, extra=("-re",)), lambda s: visto.append(s), limite=1.5)
        self.assertEqual(rc, 0)
        self.assertGreater(os.path.getsize(saida), 0)
        self.assertTrue(visto and max(visto) > 3)

    def test_nvenc_travado_refaz_na_cpu_e_avisa(self):
        """Placa 'travada': o comando com h264_nvenc não anda; é morto, refeito na CPU, e a barra avisa."""
        falso = self.falso("h264_nvenc", anda_antes=True)
        render.SEM_SINAL = 2
        render._GPU["ok"] = True
        render.gpu_ok = lambda: render._GPU["ok"]
        etapas = []
        render.PROGRESSO = lambda pct, et: etapas.append(et)
        render.etapa(0.0, 1.0, "Aplicando efeitos")
        saida = os.path.join(self.tmp, "x.mp4")
        cmd = cor(saida)
        cmd[0] = falso
        t0 = time.time()
        rc = render.com_plano_b(cmd, None)
        self.assertEqual(rc, 0)
        self.assertGreater(os.path.getsize(saida), 0)
        self.assertFalse(render._GPU["ok"])
        self.assertLess(time.time() - t0, 30)
        self.assertTrue(any("1 passo travou e foi refeito" in e for e in etapas), etapas)

    def test_rodar_varios_refaz_um_por_vez_o_que_travou(self):
        """3 juntos, um trava duas vezes (sem placa): os outros terminam, ele é refeito sozinho e sai."""
        falso = self.falso("trava_este", vezes=1)
        render.SEM_SINAL = 2
        render.PARALELO = 3
        render._GPU["ok"] = False
        render.gpu_ok = lambda: False
        etapas = []
        render.PROGRESSO = lambda pct, et: etapas.append((pct, et))
        render.etapa(0.2, 0.6, "Aplicando efeitos")
        saidas = [os.path.join(self.tmp, n) for n in ("a.mp4", "trava_este.mp4", "c.mp4")]
        tarefas = []
        for i, s in enumerate(saidas):
            c = cor(s)
            c[0] = falso
            tarefas.append((c, 0.6, f"falhou {i}"))
        t0 = time.time()
        render.rodar_varios(tarefas, "Aplicando efeitos")
        self.assertLess(time.time() - t0, 40)
        for s in saidas:
            self.assertGreater(os.path.getsize(s), 0, s)
        self.assertTrue(any("1 passo travou e foi refeito" in e for _, e in etapas), etapas)
        self.assertTrue(all(e.count(" · ") <= 1 for _, e in etapas), etapas)  # aviso curto, sem empilhar
        pcts = [p for p, _ in etapas]
        self.assertEqual(pcts, sorted(pcts))  # a barra nunca volta
        self.assertAlmostEqual(pcts[-1], 60.0, places=1)

    def test_travado_sempre_vira_erro_claro(self):
        """Se nem sozinho e sem placa anda, o export para com erro (nunca fica parado pra sempre)."""
        falso = self.falso("sempre_trava")
        render.SEM_SINAL = 1.5
        render.PARALELO = 2
        render._GPU["ok"] = False
        render.gpu_ok = lambda: False
        c = cor(os.path.join(self.tmp, "sempre_trava.mp4"))
        c[0] = falso
        t0 = time.time()
        with self.assertRaises(render.ErroProjeto) as ctx:
            render.rodar_varios([(c, 0.6, "janela X")], "Aplicando efeitos")
        self.assertIn("travou", str(ctx.exception))
        self.assertLess(time.time() - t0, 20)

    def _programa(self, corpo):
        cam = os.path.join(self.tmp, "prog")
        with open(cam, "w") as f:
            f.write(f"#!{sys.executable}\nimport time\n{corpo}\n")
        os.chmod(cam, os.stat(cam).st_mode | stat.S_IEXEC)
        return cam

    def test_gastando_processador_sem_andar_espera_mais_mas_tem_fim(self):
        """Sem quadro novo mas com processador trabalhando (PC lento antes do 1º quadro): não mata no prazo curto;
        laço sem fim (processador 100% e nada anda) morre no prazo longo (VEZES_COM_CPU x)."""
        prog = self._programa("t0 = time.time()\nwhile time.time() - t0 < 7: pass\n")  # 7 s gastando CPU e sai
        self.assertEqual(render._executar([prog], None, limite=3), 0)
        laco = self._programa("while True: pass")
        t0 = time.time()
        self.assertEqual(render._executar([laco], None, limite=0.5), render.RC_PARADO)
        self.assertLess(time.time() - t0, 0.5 * render.VEZES_COM_CPU + 5)

    def test_ffmpeg_nao_espera_teclado(self):
        """stdin fechado: um ffmpeg que leria do teclado (pipe:0) termina na hora em vez de esperar."""
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "gray",
               "-s", "16x16", "-i", "pipe:0", "-f", "null", "-"]
        t0 = time.time()
        render._executar(cmd, None, limite=5)
        self.assertLess(time.time() - t0, 5)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(TEM_FFMPEG, "precisa de ffmpeg")
class TransicaoNaCpuTests(unittest.TestCase):
    def test_transicao_cruzada_sai_na_cpu_com_nome_na_barra(self):
        """O passo parado em 63% (pré-render da transição cruzada) roda sempre na CPU, com o nome na barra."""
        import json
        tmp = tempfile.mkdtemp()
        try:
            for nome, c in (("a", "red"), ("b", "blue")):
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={c}:s=320x180:r=30:d=2",
                                "-c:v", "libx264", "-pix_fmt", "yuv420p", os.path.join(tmp, nome + ".mp4")], check=True)
            proj = {"formato": {"largura": 320, "altura": 180, "fps": 30},
                    "midia": {"a": "a.mp4", "b": "b.mp4"},
                    "trechos": [{"midia": "a", "de": 0, "ate": 1.5}, {"midia": "b", "de": 0.3, "ate": 1.8, "transicao": {"tipo": "chicote"}}]}
            cam = os.path.join(tmp, "projeto.json")
            with open(cam, "w") as f:
                json.dump(proj, f)
            p = render.ler_projeto(cam)
            p["_tmp"] = tmp
            chamadas, etapas = [], []
            antes = (render.rodar_grafo, render.PROGRESSO, dict(render._PROG))
            render.rodar_grafo = lambda *a, **k: chamadas.append((a, k))
            render.PROGRESSO = lambda pct, et: etapas.append(et)
            try:
                render._PROG.update(a=0.0, b=1.0, ult=0.0, etapa="Aplicando efeitos", aviso="")
                render.transicoes(p, [], [], "vc", 320, 180, 30, False)
            finally:
                render.rodar_grafo, render.PROGRESSO = antes[0], antes[1]
                render._PROG.clear()
                render._PROG.update(antes[2])
            self.assertEqual(len(chamadas), 1)
            self.assertIs(chamadas[0][1].get("gpu"), False)
            self.assertTrue(any("transição" in e for e in etapas), etapas)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
