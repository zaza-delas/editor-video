import sys
import unittest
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

    def test_spring_transition_uses_custom_in_and_out_durations(self):
        default = efeitos.escala_mola("mola", "mola", 2.0, 30)
        custom = efeitos.escala_mola("mola", "mola", 2.0, 30, 0.6, 0.9)
        self.assertNotEqual(default, custom)
        self.assertIn("0.2500", custom)
        self.assertIn("1.1000", custom)


if __name__ == "__main__":
    unittest.main()
