"""v7.40: movimento do clipe por cima. A borda que o clipe toca nunca entra no quadro (mascote cortado embaixo)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "motor"))
import efeitos as FX  # noqa: E402

W, H, F = 1920, 1080, 30


def cantos(o, x0, y0, w, h, dur, T):
    pl = FX.plano_sobre(o, W, H, x0, y0, w, h, 1.0, dur)
    s, th, dx, dy = FX.valores_sobre(o, pl, F, dur, T)
    Px, Py = pl["P"]
    Cx, Cy = pl["Cv"]
    g = pl["g"]
    out = []
    for X, Y in ((x0, y0), (x0 + w, y0), (x0, y0 + h), (x0 + w, y0 + h)):
        qx, qy = Cx + g * (X - Cx) - Px, Cy + g * (Y - Cy) - Py
        out.append((Px + dx + s * (math.cos(th) * qx - math.sin(th) * qy), Py + dy + s * (math.sin(th) * qx + math.cos(th) * qy)))
    return out


class TestSobreMovimento(unittest.TestCase):
    def varrer(self, o, x0, y0, w, h, dur=4.0):
        for n in range(int(dur * F)):
            c = cantos(o, x0, y0, w, h, dur, n / F)
            if y0 + h >= H - 1:
                self.assertGreaterEqual(min(c[2][1], c[3][1]), H - 1e-6, f"borda de baixo subiu em t={n / F}")
            if x0 <= 1:
                self.assertLessEqual(max(c[0][0], c[2][0]), 1e-6, f"borda esquerda entrou em t={n / F}")
            if x0 + w >= W - 1:
                self.assertGreaterEqual(min(c[1][0], c[3][0]), W - 1e-6, f"borda direita entrou em t={n / F}")

    def test_mascote_canto(self):
        for o in ({"movimento": {"tipo": "aproximar", "forca": 0.12}}, {"movimento": {"tipo": "afastar", "forca": 0.3}},
                  {"balanco": 3}, {"balanco": 1, "movimento": {"tipo": "aproximar"}, "entrada": "mola", "saida": "mola"},
                  {"balanco": 2, "ancora": "centro"}, {"balanco": 1, "entrada": "desfoque", "saida": "desfoque"}):
            self.varrer(o, 1920 - 712, 240, 772, 840)   # cortado à direita, encostado embaixo
            self.varrer(o, -80, 240, 772, 840)          # cortado à esquerda
            self.varrer(o, 600, 300, 700, 780)          # passa da borda de baixo

    def test_sem_campos_caminho_antigo(self):
        self.assertFalse(FX.sobre_anima({"entrada": "mola", "saida": "sumir"}))
        self.assertTrue(FX.sobre_anima({"ancora": "baixo"}))
        self.assertTrue(FX.sobre_anima({"saida": "desfoque"}))

    def test_tela_canto_par(self):
        pl = FX.plano_sobre({"balanco": 1}, W, H, 1208.3, 239.7, 772, 840, 1.0, 3.0)
        rx0, ry0, Wc, Hc = pl["tela"]
        self.assertEqual((rx0 % 2, ry0 % 2, Wc % 2, Hc % 2), (0, 0, 0, 0))


if __name__ == "__main__":
    unittest.main()
