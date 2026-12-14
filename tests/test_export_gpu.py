"""v7.49: exportar pela placa de vídeo (fase 1, experimental). Testa o lado do app sem navegador: o trabalho
prepara som e codificador, recebe quadros crus (também fora de ordem), fecha o vídeo e junta o som."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))
FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")

import app_pc  # noqa: E402
import export_gpu  # noqa: E402


def _req(base, caminho, corpo=None, metodo="POST"):
    dados = corpo if isinstance(corpo, (bytes, bytearray)) else (json.dumps(corpo).encode() if corpo is not None else None)
    r = Request(base + caminho, data=dados, method=metodo)
    try:
        with urlopen(r, timeout=60) as resp:
            return resp.status, json.loads(resp.read())
    except HTTPError as e:
        return e.code, json.loads(e.read())


class PaginaTests(unittest.TestCase):
    def test_placa_e_o_padrao_sem_escolha_de_modo(self):
        s = (ROOT / "motor" / "editor_modelo.html").read_text(encoding="utf-8")
        self.assertNotIn("data-g=\"modo\"", s)
        self.assertIn("const comPlaca = () => !soCPU()", s)
        self.assertIn("return exportarAgora(true, motivo);", s)   # placa falhou: vai sozinho pelo processador (v7.51: com o motivo)
        self.assertIn("motivo_placa: expAtual.motivoPlaca", s)
        self.assertIn('class="prog-aviso"', s)
        self.assertIn("EXP.vigia = setInterval(", s)
        self.assertIn("static MAX = 8;", s)   # v7.53: decodificadores abertos no máximo
        self.assertIn("this.ligar();", s)   # v7.52: página travada se denuncia em 1 min
        a = (ROOT / "motor" / "app_pc.py").read_text(encoding="utf-8")
        self.assertIn('os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]', a)
        self.assertIn("async function codificadoresDaPagina(", s)
        self.assertIn("new VideoFrame(cv,", s)
        self.assertIn("async function exportarPelaPlaca(", s)
        self.assertIn("class FluxoExp", s)
        self.assertIn("data-ac=\"cancelar\"", s)

    def test_ler_textos_igual_ao_concat(self):
        with tempfile.TemporaryDirectory() as tmp:
            lista = Path(tmp) / "t.ffconcat"
            lista.write_text("ffconcat version 1.0\nfile '/x/a.png'\nduration 1.5\nfile '/x/b.png'\nduration 0.5\n"
                             "file '/x/a.png'\nduration 2\nfile '/x/a.png'\n", encoding="utf-8")
            itens, pngs = export_gpu.ler_textos(str(lista))
            self.assertEqual(pngs, ["/x/a.png", "/x/b.png"])
            self.assertEqual(itens, [(0.0, 1.5, 0), (1.5, 2.0, 1), (2.0, 4.0, 0)])


@unittest.skipUnless(FFMPEG, "precisa do ffmpeg")
class TrabalhoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        proj = self.tmp / "proj" / "demo"
        (proj / "midia").mkdir(parents=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=2", "-f", "lavfi",
                        "-i", "sine=f=440:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                        str(proj / "midia" / "a.mp4")], check=True)
        (proj / "projeto.json").write_text(json.dumps({
            "nome": "demo", "formato": {"largura": 160, "altura": 90, "fps": 10},
            "midia": {"a": "midia/a.mp4"}, "trechos": [{"midia": "a", "de": 0, "ate": 1.5}],
            "legendas": [], "sfx": [], "sobre": [], "estilo": {}}), encoding="utf-8")
        app_pc._EXPORTACOES.clear()
        self.patches = [patch.object(app_pc, "PASTA_PROJETOS", str(self.tmp / "proj")),
                        patch.object(app_pc, "PASTA_APP", str(self.tmp / "app")),
                        patch.object(app_pc, "ARQ_LOG", str(self.tmp / "app" / "app.log"))]
        for p in self.patches:
            p.start()
        self.server = app_pc.Servidor(("127.0.0.1", 0), app_pc.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _esperar(self, job, cond, prazo=60):
        fim = time.time() + prazo
        while time.time() < fim:
            _, st = _req(self.base, "/api/exportacao/" + job, metodo="GET")
            if cond(st):
                return st
            time.sleep(0.2)
        self.fail("prazo: " + json.dumps(st)[:500])

    def _diario(self):
        cam = self.tmp / "app" / "app.log"
        return cam.read_text(encoding="utf-8") if cam.exists() else ""

    def test_v751_motivo_da_placa_vai_pro_resumo_e_app_log(self):
        # a placa falha (a página manda o motivo no /cancelar): fica no app.log
        code, r = _req(self.base, "/api/exportar/demo", {"tipo": "mp4", "modo": "gpu", "pasta_saida": str(self.tmp / "saida")})
        job = r["id"]
        self._esperar(job, lambda s: (s.get("gpu") or {}).get("fase") == "quadros" or s.get("status") == "falhou")
        _req(self.base, f"/api/exportacao/{job}/cancelar", {"erro": "a página não conseguiu desenhar os quadros: TESTE-X [quadro 0 de 15]"})
        st = self._esperar(job, lambda s: s.get("status") == "falhou")
        self.assertIn("TESTE-X", st["erro"])
        self.assertIn("TESTE-X", self._diario())
        self.assertIn("exportar pela placa de vídeo", self._diario())   # o resumo da tentativa também fica lá
        # o processador recebe o motivo: aparece no topo do resumo do fim e no app.log
        code, r = _req(self.base, "/api/exportar/demo", {"tipo": "mp4", "pasta_saida": str(self.tmp / "saida"),
                                                         "motivo_placa": "TESTE-Y sem codificador"})
        self.assertEqual(code, 202, r)
        st = self._esperar(r["id"], lambda s: s.get("status") in ("concluido", "falhou"), prazo=120)
        self.assertEqual(st["status"], "concluido", st.get("erro"))
        self.assertTrue(st["resumo"].startswith("placa de vídeo não deu, foi pelo processador: TESTE-Y"), st["resumo"])
        self.assertEqual(st.get("motivo_placa"), "TESTE-Y sem codificador")
        self.assertIn("TESTE-Y", self._diario())

    def test_so_video_ou_mp4(self):
        code, r = _req(self.base, "/api/exportar/demo", {"tipo": "audio", "modo": "gpu"})
        self.assertEqual(code, 400)

    def test_exporta_de_ponta_a_ponta_com_quadros_fora_de_ordem(self):
        code, r = _req(self.base, "/api/exportar/demo", {"tipo": "mp4", "modo": "gpu",
                                                         "pasta_saida": str(self.tmp / "saida")})
        self.assertEqual(code, 202, r)
        job = r["id"]
        st = self._esperar(job, lambda s: (s.get("gpu") or {}).get("fase") == "quadros" or s.get("status") == "falhou")
        g = st["gpu"]
        self.assertEqual((g["W"], g["H"], g["F"], g["nq"]), (160, 90, 10, 15))
        self.assertIn("pacotes", g["midias"]["a"])
        _, pac = _req(self.base, g["midias"]["a"]["pacotes"], metodo="GET")
        self.assertTrue(pac["ok"])
        self.assertTrue(pac["info"]["codec"].startswith("avc1."))
        q = 160 * 90 * 4
        quadro = lambda n: bytes([n * 15 % 256, 80, 200, 255]) * (160 * 90)
        # 2º pacote chega antes do 1º: o app espera a vez dele
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("b", _req(self.base, f"/api/exportacao/{job}/quadros?de=5",
                                                                      b"".join(quadro(n) for n in range(5, 15)))))
        t.start()
        time.sleep(0.5)
        code, r1 = _req(self.base, f"/api/exportacao/{job}/quadros?de=0", b"".join(quadro(n) for n in range(5)))
        t.join(30)
        self.assertEqual(r1.get("feitos"), 5, r1)
        self.assertEqual(res["b"][1].get("feitos"), 15, res)
        code, r = _req(self.base, f"/api/exportacao/{job}/quadros?de=0", b"x" * (q - 1))
        self.assertEqual(code, 400)  # tamanho que não fecha quadro
        code, r = _req(self.base, f"/api/exportacao/{job}/fim", {})
        self.assertTrue(r["ok"], r)
        st = self._esperar(job, lambda s: s.get("status") in ("concluido", "falhou"))
        self.assertEqual(st["status"], "concluido", st.get("erro"))
        saida = app_pc._EXPORTACOES[job]["arquivo"]
        pr = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                             "stream=codec_type,nb_read_frames,width,height", "-of", "json", saida],
                            capture_output=True, text=True)
        streams = json.loads(pr.stdout)["streams"]
        v = [s for s in streams if s["codec_type"] == "video"][0]
        self.assertEqual((v["width"], v["height"], int(v["nb_read_frames"])), (160, 90, 15))
        self.assertTrue(any(s["codec_type"] == "audio" for s in streams))

    def test_h264_da_pagina_com_recomecar(self):
        code, r = _req(self.base, "/api/exportar/demo", {"tipo": "mp4", "modo": "gpu",
                                                         "pasta_saida": str(self.tmp / "saida")})
        job = r["id"]
        self._esperar(job, lambda s: (s.get("gpu") or {}).get("fase") == "quadros")
        h264 = self.tmp / "p.h264"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=1.5", "-c:v", "libx264", "-bf", "0",
                        "-pix_fmt", "yuv420p", "-bsf:v", "h264_mp4toannexb", "-f", "h264", str(h264)], check=True)
        dados = h264.read_bytes()
        # um pedaço, depois o codificador "cai": recomeça do 0 e manda tudo em dois pacotes (o 2º chega antes)
        code, r = _req(self.base, f"/api/exportacao/{job}/h264?de=0&n=3&cod=teste", dados[:1000])
        self.assertEqual(r.get("feitos"), 3, r)
        code, r = _req(self.base, f"/api/exportacao/{job}/recomecar", {"motivo": "teste"})
        self.assertEqual(r.get("ger"), 1, r)
        meio = len(dados) // 2
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("b", _req(self.base, f"/api/exportacao/{job}/h264?de=7&n=8&ger=1", dados[meio:])))
        t.start()
        time.sleep(0.4)
        code, r1 = _req(self.base, f"/api/exportacao/{job}/h264?de=0&n=7&ger=1&cod=placa", dados[:meio])
        t.join(30)
        self.assertEqual(res["b"][1].get("feitos"), 15, res)
        code, r = _req(self.base, f"/api/exportacao/{job}/fim", {"cor": {"matrix": "bt709", "primaries": "bt709", "transfer": "bt709", "fullRange": False}})
        self.assertTrue(r["ok"], r)
        st = self._esperar(job, lambda s: s.get("status") in ("concluido", "falhou"))
        self.assertEqual(st["status"], "concluido", st.get("erro"))
        self.assertIn("codificando na página: placa", st.get("resumo", ""))
        saida = app_pc._EXPORTACOES[job]["arquivo"]
        pr = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                             "stream=codec_type,nb_read_frames,color_space", "-of", "json", saida], capture_output=True, text=True)
        v = [x for x in json.loads(pr.stdout)["streams"] if x["codec_type"] == "video"][0]
        self.assertEqual(int(v["nb_read_frames"]), 15)
        self.assertEqual(v.get("color_space"), "bt709")

    def test_bsf_cor(self):
        self.assertEqual(export_gpu.bsf_cor({"matrix": "smpte170m", "primaries": "bt709", "transfer": "iec61966-2-1", "fullRange": True}),
                         "h264_metadata=matrix_coefficients=6:colour_primaries=1:transfer_characteristics=13:video_full_range_flag=1")
        self.assertIn("matrix_coefficients=1", export_gpu.bsf_cor(None))

    def test_cancelar(self):
        code, r = _req(self.base, "/api/exportar/demo", {"tipo": "video", "modo": "gpu",
                                                         "pasta_saida": str(self.tmp / "saida")})
        job = r["id"]
        self._esperar(job, lambda s: (s.get("gpu") or {}).get("fase") == "quadros")
        _req(self.base, f"/api/exportacao/{job}/cancelar", {})
        st = self._esperar(job, lambda s: s.get("status") != "renderizando")
        self.assertEqual(st["status"], "cancelado")
        code, r = _req(self.base, f"/api/exportacao/{job}/quadros?de=0", bytes(160 * 90 * 4))
        self.assertTrue(r.get("cancelado"), r)
        self.assertFalse(list((self.tmp / "saida").glob("*.mp4")))


@unittest.skipUnless(FFMPEG, "precisa do ffmpeg")
class SomTests(unittest.TestCase):
    def test_montar_so_audio_nao_tem_video(self):
        import render
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "a.mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=2", "-f", "lavfi",
                            "-i", "sine=f=440:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", a], check=True)
            pj = os.path.join(tmp, "projeto.json")
            with open(pj, "w", encoding="utf-8") as f:
                json.dump({"formato": {"largura": 160, "altura": 90, "fps": 10}, "midia": {"a": a},
                           "trechos": [{"midia": "a", "de": 0, "ate": 1, "transicao": {"tipo": "dissolver"}},
                                       {"midia": "a", "de": 1, "ate": 2, "transicao": {"tipo": "dissolver"}}],
                           "sobre": [{"midia": "a", "em": 0.5, "de": 0, "ate": 1, "largura": 80, "balanco": 1}],
                           "legendas": [{"de": 0, "ate": 1, "pt": "oi"}], "efeitos": [{"tipo": "flash", "de": 0.2, "ate": 0.5}]}, f)
            p = render.ler_projeto(pj)
            entradas, filtros = render.montar(p, None, False, so_audio=True)
            texto = ";".join(filtros)
            self.assertIn("[af]", texto)
            self.assertNotIn("[vf]", texto)
            self.assertNotIn(":v]", texto)
            self.assertIn("concat=n=2:v=0:a=1", texto)
            self.assertIn("[sa0]", texto)  # som do clipe por cima continua
            saida = os.path.join(tmp, "som.mkv")
            cmd = ["ffmpeg", "-y", "-v", "error"]
            for e in entradas:
                cmd += e
            cmd += ["-filter_complex", texto, "-map", "[af]"] + (["-map", "[efx]"] if p.get("_duck") else []) + ["-c:a", "pcm_f32le", "-t", "2", saida]
            subprocess.run(cmd, check=True)
            self.assertGreater(os.path.getsize(saida), 1000)


if __name__ == "__main__":
    unittest.main()
