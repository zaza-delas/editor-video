"""v7.42: pré-renders rodam vários ao mesmo tempo no PC (rodar_varios)."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))
import render  # noqa: E402


def cor(saida, dur=0.6):
    return ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
            "-i", f"color=c=red:s=320x180:r=30:d={dur}", "-c:v", "libx264", "-preset", "ultrafast", saida]


class RodarVariosTests(unittest.TestCase):
    def setUp(self):
        self.antes = (render.PARALELO, render.PROGRESSO, dict(render._PROG))

    def tearDown(self):
        render.PARALELO, render.PROGRESSO = self.antes[0], self.antes[1]
        render._PROG.clear()
        render._PROG.update(self.antes[2])

    def test_varios_juntos_saem_todos_e_barra_so_sobe(self):
        serie = []
        render.PROGRESSO = lambda pct, etapa: serie.append((pct, etapa))
        render.PARALELO = 3
        render._PROG.update(a=0.0, b=1.0, ult=0.0, etapa="")  # outro teste pode ter deixado a barra em 100
        render.etapa(0.2, 0.6, "Preparando os clipes")
        with tempfile.TemporaryDirectory() as tmp:
            saidas = [os.path.join(tmp, f"c{i}.mp4") for i in range(5)]
            t0 = time.time()
            render.rodar_varios([(cor(s), 0.6, f"falhou {i}") for i, s in enumerate(saidas)], "Preparando os clipes")
            self.assertLess(time.time() - t0, 60)
            for s in saidas:
                self.assertTrue(os.path.getsize(s) > 0, s)
        pcts = [p for p, _ in serie]
        self.assertTrue(all(a <= b for a, b in zip(pcts, pcts[1:])), pcts)
        self.assertAlmostEqual(pcts[-1], 60.0, places=1)
        self.assertEqual(serie[-1][1], "Preparando os clipes (5 de 5)")

    def test_um_que_falha_vira_erro_do_projeto(self):
        render.PARALELO = 2
        with tempfile.TemporaryDirectory() as tmp:
            ruim = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "quiet", "-i", os.path.join(tmp, "nao_existe.mp4"),
                    os.path.join(tmp, "x.mp4")]
            with self.assertRaises(render.ErroProjeto) as e:
                render.rodar_varios([(cor(os.path.join(tmp, "a.mp4")), 0.6, "a"), (ruim, 0.6, "trecho 1 quebrou")], "x")
            self.assertIn("trecho 1 quebrou", str(e.exception))

    def test_maquina_pequena_forcada_fica_um_por_vez(self):
        import importlib.util
        os.environ["ZAZA_RENDER_PEQUENO"] = "1"
        try:
            spec = importlib.util.spec_from_file_location("render_pequeno", ROOT / "motor" / "render.py")
            r = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(r)
            self.assertTrue(r.PEQUENA)
            self.assertEqual((r.PARALELO, r.FT, r.FT_PAR, r.X264_T), (1, "2", "2", "2"))
        finally:
            del os.environ["ZAZA_RENDER_PEQUENO"]


class PlacaDeVideoTests(unittest.TestCase):
    def tearDown(self):
        render._GPU["ok"] = None

    def test_troca_libx264_pelo_nvenc(self):
        cmd = ["ffmpeg", "-threads", "1", "-i", "a.mp4", "-map", "[vf]", "-c:v", "libx264", "-preset", "ultrafast",
               "-crf", "12", "-threads", "2", "-pix_fmt", "yuv420p", "-force_key_frames", "1.0", "-f", "segment", "x%d.mkv"]
        g = render.com_gpu(cmd)
        self.assertEqual(g[:5], ["ffmpeg", "-threads", "1", "-i", "a.mp4"])  # thread da entrada fica
        self.assertIn("h264_nvenc", g)
        self.assertNotIn("libx264", g)
        self.assertEqual(g[g.index("-cq") + 1], "12")
        self.assertEqual(g[g.index("-preset") + 1], "p2")
        self.assertIn("-forced-idr", g)
        self.assertNotIn("-crf", g)
        self.assertEqual(g[-4:], ["-force_key_frames", "1.0", "-f", "segment", "x%d.mkv"][-4:])
        self.assertIsNone(render.com_gpu(["ffmpeg", "-i", "a", "-c:v", "ffv1", "b.mkv"]))
        fim = render.com_gpu(["ffmpeg", "-i", "a", "-c:v", "libx264", "-preset", "medium", "-threads", "0", "-crf", "16", "b.mkv"])
        self.assertEqual(fim[fim.index("-preset") + 1], "p5")
        self.assertEqual(fim[fim.index("-cq") + 1], "16")

    def test_placa_que_falha_volta_pra_cpu_e_o_arquivo_sai(self):
        # aqui não tem NVIDIA: forçar "tem placa" faz o NVENC falhar de verdade e o plano B tem que salvar
        render._GPU["ok"] = True
        with tempfile.TemporaryDirectory() as tmp:
            s = os.path.join(tmp, "a.mp4")
            self.assertEqual(render.com_plano_b(cor(s)), 0)
            self.assertTrue(os.path.getsize(s) > 0)
        self.assertFalse(render._GPU["ok"])  # e o resto do render segue na CPU

    def test_maquina_pequena_nem_testa_a_placa(self):
        antes = render.PEQUENA
        render.PEQUENA = True
        try:
            render._GPU["ok"] = None
            self.assertFalse(render.gpu_ok())
        finally:
            render.PEQUENA = antes


class MemoriaTests(unittest.TestCase):
    def test_pouca_memoria_roda_menos_juntos(self):
        antes = (render.PARALELO, render.PEQUENA, render.memoria_livre)
        try:
            render.PARALELO, render.PEQUENA = 6, False
            render.memoria_livre = lambda: 1024 ** 3  # 1 GB livre
            self.assertEqual(render.quantos_juntos(), 1)
            render.memoria_livre = lambda: 2 * 1024 ** 3  # (2048 - 600) / 350 = 4
            self.assertEqual(render.quantos_juntos(), 4)
            render.memoria_livre = lambda: 64 * 1024 ** 3
            self.assertEqual(render.quantos_juntos(), 6)
            render.memoria_livre = lambda: None
            self.assertEqual(render.quantos_juntos(), 6)
        finally:
            render.PARALELO, render.PEQUENA, render.memoria_livre = antes

    def test_mede_memoria_aqui(self):
        m = render.memoria_livre()
        self.assertTrue(m is None or m > 0)


if __name__ == "__main__":
    unittest.main()
