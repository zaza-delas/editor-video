import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))
import render


class SubtitleExportTests(unittest.TestCase):
    def test_bilingual_srt_uses_ordered_times_and_utf8(self):
        project = {
            "estilo": {"legenda": {}},
            "legendas": [
                {"de": 2.125, "ate": 4.4, "en": "Good morning", "pt": "Bom dia"},
                {"de": 0.5, "ate": 1.25, "pt": "Olá"},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "legendas.srt"
            count = render.gerar_legendas_srt(project, str(output))
            content = output.read_text(encoding="utf-8")
        self.assertEqual(count, 2)
        self.assertIn("00:00:00,500 --> 00:00:01,250\nOlá", content)
        self.assertIn("00:00:02,125 --> 00:00:04,400\nGood morning\nBom dia", content)
        self.assertLess(content.index("Olá"), content.index("Good morning"))

    def test_srt_respects_disabled_and_hidden_caption_tracks(self):
        project = {
            "estilo": {"legenda": {}},
            "legendas": [
                {"de": 0, "ate": 1, "pt": "Visível"},
                {"de": 1, "ate": 2, "pt": "Desativada", "desativado": True},
                {"de": 2, "ate": 3, "pt": "Faixa oculta", "pista": 1},
            ],
            "pistas": {"legenda": {"1": {"oculta": True}}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "legendas.srt"
            count = render.gerar_legendas_srt(project, str(output))
            content = output.read_text(encoding="utf-8")
        self.assertEqual(count, 1)
        self.assertIn("Visível", content)
        self.assertNotIn("Desativada", content)
        self.assertNotIn("Faixa oculta", content)


if __name__ == "__main__":
    unittest.main()
