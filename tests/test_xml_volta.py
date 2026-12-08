"""v7.38: XML exportado pelo Zaza Edit e importado de volta não perde valores (projeto guardado no XML)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))

import importar_xml  # noqa: E402
import premiere  # noqa: E402


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
class XmlVoltaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="xmlvolta_")
        m = os.path.join(self.tmp, "proj", "midia")
        os.makedirs(m)
        for nome, cor in (("a", "red"), ("b", "blue")):
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={cor}:s=320x180:r=30:d=3",
                            "-f", "lavfi", "-i", "sine=f=440:d=3", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", os.path.join(m, f"{nome}.mp4")], check=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=green:s=100x100", "-frames:v", "1",
                        os.path.join(m, "logo.png")], check=True)
        self.proj = {
            "nome": "volta", "formato": {"largura": 640, "altura": 360, "fps": 30},
            "midia": {"a": "midia/a.mp4", "b": "midia/b.mp4", "logo": "midia/logo.png"},
            "trechos": [
                {"midia": "a", "de": 0.0, "ate": 1.5, "movimento": {"tipo": "aproximar", "forca": 0.06},
                 "cor": {"contraste": 1.15, "temperatura": -0.12}, "balanco": {"forca": 0.3}},
                {"midia": "b", "de": 0.5, "ate": 2.0, "espelhar": True, "transicao": {"tipo": "chicote"}},
            ],
            "sobre": [
                {"midia": "logo", "duracao": 1.0, "em": 0.5, "largura": 100, "x": 10, "y": 10, "entrada": "mola", "saida": "sumir"},
                {"midia": "logo", "duracao": 1.0, "em": 2.0, "largura": 80, "x": 0, "y": 0, "desativado": True},
            ],
            "sfx": [], "legendas": [],
            "efeitos": [{"tipo": "tremida", "de": 0.2, "ate": 0.6, "forca": 0.8}],
            "granulado": 0.2,
        }
        with open(os.path.join(self.tmp, "proj", "projeto.json"), "w", encoding="utf-8") as f:
            json.dump(self.proj, f)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _exportar(self):
        premiere.exportar(os.path.join(self.tmp, "proj", "projeto.json"), relativo=True, zipar=True)
        return os.path.join(self.tmp, "proj", "volta_premiere.zip"), os.path.join(self.tmp, "proj", "volta_premiere", "volta.xml")

    def test_volta_igual(self):
        arq_zip, _ = self._exportar()
        dest = os.path.join(self.tmp, "projetos")
        os.makedirs(dest)
        r = importar_xml.importar(arq_zip, destino=dest)
        self.assertTrue(r["restaurado"])
        self.assertEqual(r["avisos"], [])
        with open(os.path.join(r["pasta"], "projeto.json"), encoding="utf-8") as f:
            p = json.load(f)
        for k in ("trechos", "sobre", "efeitos", "granulado"):
            self.assertEqual(p[k], self.proj[k], k)

    def test_xml_sem_projeto_guardado_continua_importando(self):
        _, arq_xml = self._exportar()
        with open(arq_xml, encoding="utf-8") as f:
            x = f.read()
        i = x.index("<!--" + premiere.MARCA_PROJETO)
        x = x[:i] + x[x.index("-->", i) + 3:]
        with open(arq_xml, "w", encoding="utf-8") as f:
            f.write(x)
        dest = os.path.join(self.tmp, "projetos")
        os.makedirs(dest)
        r = importar_xml.importar(arq_xml, destino=dest)
        self.assertFalse(r["restaurado"])
        self.assertEqual(r["resumo"]["trechos"], 2)


if __name__ == "__main__":
    unittest.main()
