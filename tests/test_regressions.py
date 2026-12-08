import shutil
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))

import editor
import render
import efeitos


class TrackSettingsRegressionTests(unittest.TestCase):
    def test_track_helpers_default_to_visible_unlocked_and_unmuted(self):
        project = {}
        self.assertFalse(render.pista_oculta(project, "sobre", 0))
        self.assertFalse(render.pista_bloqueada(project, "sobre", 0))
        self.assertFalse(render.pista_muda(project, "sfx", 0))

    def test_track_helpers_read_string_and_integer_lane_keys(self):
        project = {"pistas": {
            "sobre": {"2": {"oculta": True, "bloqueada": True}},
            "sfx": {3: {"muda": True}},
        }}
        self.assertTrue(render.pista_oculta(project, "sobre", 2))
        self.assertTrue(render.pista_bloqueada(project, "sobre", 2))
        self.assertTrue(render.pista_muda(project, "sfx", 3))
        self.assertFalse(render.pista_oculta(project, "sfx", 3))

    def test_html_textos_respects_hidden_text_and_balloon_tracks(self):
        project = {
            "formato": {"fps": 30},
            "estilo": {},
            "legendas": [
                {"de": 0, "ate": 1, "pt": "texto visível", "pista": 0},
                {"de": 0, "ate": 1, "pt": "texto oculto", "pista": 2},
            ],
            "balao": {"texto": "balão oculto", "de": 0, "ate": 1},
            "pistas": {
                "legenda": {"2": {"oculta": True}},
                "balao": {"0": {"oculta": True}},
            },
        }
        itens = render.html_textos(project)
        html = "".join(item[2] for item in itens)
        self.assertIn("texto visível", html)
        self.assertNotIn("texto oculto", html)
        self.assertNotIn("balão oculto", html)

    def test_clean_project_keeps_track_settings_and_nested_timing(self):
        project = {
            "nome": "teste",
            "pistas": {"sobre": {"1": {"oculta": True, "bloqueada": True}}},
            "sobre": [{
                "midia": "video",
                "entrada": "mola",
                "durEntrada": 0.45,
                "saida": "sumir",
                "durSaida": 0.8,
                "_runtime_cache": "não exportar",
            }],
        }
        cleaned = editor.limpo(project)
        self.assertEqual(cleaned["pistas"], project["pistas"])
        self.assertEqual(cleaned["sobre"][0]["durEntrada"], 0.45)
        self.assertEqual(cleaned["sobre"][0]["durSaida"], 0.8)
        self.assertNotIn("_runtime_cache", cleaned["sobre"][0])


    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required for render smoke test")
    def test_render_engine_exports_a_short_synthetic_project(self):
        def chunk(kind, data):
            return (struct.pack(">I", len(data)) + kind + data
                    + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

        width = height = 96
        scanline = b"\x00" + bytes([190, 40, 30]) * width
        raw = scanline * height
        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw))
               + chunk(b"IEND", b""))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "midia"
            media.mkdir()
            (media / "still.png").write_bytes(png)
            project_path = root / "projeto.json"
            project_path.write_text(
                __import__("json").dumps({
                    "nome": "render_smoke",
                    "formato": {"largura": 320, "altura": 320, "fps": 15, "lufs": -14},
                    "midia": {"still": "midia/still.png"},
                    "trechos": [{"midia": "still", "duracao": 1.0}],
                    "legendas": [], "sfx": [], "sobre": [], "estilo": {},
                }),
                encoding="utf-8",
            )
            projeto = render.ler_projeto(str(project_path))
            saida = root / "resultado.mp4"
            render.render(projeto, str(saida), True)
            self.assertTrue(saida.is_file())
            self.assertGreater(saida.stat().st_size, 1000)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required for render smoke test")
    def test_sequence_lasts_until_last_overlay_after_v1_ends(self):
        """v7.33: clipe por cima depois do fim do V1 entra no MP4 (base preta), não some."""
        def chunk(kind, data):
            return (struct.pack(">I", len(data)) + kind + data
                    + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
        width = height = 64
        raw = (b"\x00" + bytes([30, 200, 60]) * width) * height
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "still.png").write_bytes(png)
            project_path = root / "projeto.json"
            project_path.write_text(__import__("json").dumps({
                "nome": "cauda", "formato": {"largura": 160, "altura": 160, "fps": 15, "lufs": -14},
                "midia": {"still": "still.png"},
                "trechos": [{"midia": "still", "duracao": 1.0}],
                "legendas": [], "sfx": [], "estilo": {},
                "sobre": [{"midia": "still", "duracao": 1.0, "em": 1.5}],
            }), encoding="utf-8")
            projeto = render.ler_projeto(str(project_path))
            saida = root / "resultado.mp4"
            render.render(projeto, str(saida), True)
            dur = float(__import__("subprocess").run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(saida)],
                capture_output=True, text=True).stdout.strip())
            self.assertAlmostEqual(dur, 2.5, delta=0.15)

    def test_spring_transition_uses_custom_in_and_out_durations(self):
        default = efeitos.escala_mola("mola", "mola", 2.0, 30)
        custom = efeitos.escala_mola("mola", "mola", 2.0, 30, 0.6, 0.9)
        self.assertNotEqual(default, custom)
        self.assertIn("0.2500", custom)
        self.assertIn("1.1000", custom)


if __name__ == "__main__":
    unittest.main()
