"""v7.48: agrupar estilo CapCut (itens de qualquer faixa e de qualquer tempo andam juntos)."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))
NODE = shutil.which("node")

import editor  # noqa: E402


def trecho(source, inicio, fim):
    a = source.index(inicio)
    return source[a:source.index(fim, a)]


class GrupoNoProjetoTests(unittest.TestCase):
    def test_limpo_mantem_o_campo_grupo(self):
        p = {"nome": "x", "trechos": [{"midia": "a", "de": 0, "ate": 1, "grupo": "g1"}],
             "sobre": [{"midia": "a", "em": 2, "de": 0, "ate": 1, "grupo": "g1"}],
             "legendas": [{"de": 3, "ate": 4, "pt": "oi", "grupo": "g1"}], "sfx": [], "estilo": {}}
        limpo = editor.limpo(p)
        self.assertEqual(limpo["trechos"][0]["grupo"], "g1")
        self.assertEqual(limpo["sobre"][0]["grupo"], "g1")
        self.assertEqual(limpo["legendas"][0]["grupo"], "g1")

    def test_pagina_tem_os_atalhos(self):
        s = (ROOT / "motor" / "editor_modelo.html").read_text(encoding="utf-8")
        self.assertIn("teclas: ['Ctrl+G']", s)
        self.assertIn("teclas: ['Ctrl+Shift+G']", s)
        self.assertIn("C('agrupar')", s)


@unittest.skipUnless(NODE, "Node.js é preciso pra testar a lógica do grupo")
class GrupoNaPaginaTests(unittest.TestCase):
    def test_grupo_anda_junto_e_v1_encosta(self):
        s = (ROOT / "motor" / "editor_modelo.html").read_text(encoding="utf-8")
        ajuda = trecho(s, "let mista = [], mistaDe = null;", "const podeAgrupar")
        tempo = trecho(s, "function velDe(o)", "// v7.33: a sequência vai até o fim")
        grupo = trecho(s, "function intervaloEm(Q, L0, s)", "function aplicarArraste(dt)")
        script = r"""
const FPS = 30, M = {a: {tipo: 'video', duracao: 60}, foto: {tipo: 'imagem'}};
let P, T = 0, pxs = 100, guiaT = null, textoAtual = null, sel = null, multi = [], arr = null;
const r3 = n => Math.round(n * 1000) / 1000, q = s => Math.round(s * FPS) / FPS;
const clone = o => JSON.parse(JSON.stringify(o));
const LISTA = { trecho: () => P.trechos, legenda: () => P.legendas, sfx: () => P.sfx, sobre: () => P.sobre, efeito: () => P.efeitos || [] };
const durSfx = o => o.duracao || 1;
function durSobre(o) { return (M[o.midia] || {}).tipo === 'imagem' || o.ate == null ? (o.duracao || 2) : (o.ate - (o.de || 0)) / velDe(o); }
function iv(tipo, o) { return tipo === 'legenda' || tipo === 'efeito' ? [o.de, o.ate] : tipo === 'sfx' ? [o.em, o.em + durSfx(o)] : [o.em, o.em + durSobre(o)]; }
function ima(t, pts) { const lim = 8 / pxs; let m = null; for (const p of pts) if (Math.abs(p - t) < lim && (m == null || Math.abs(p - t) < Math.abs(m - t))) m = p; return m; }
const desenharTimeline = () => {}, props = () => {}, aviso = () => {}, itemPistaBloqueada = () => false;
""" + tempo + ajuda + grupo + r"""
const ok = (c, msg) => { if (!c) throw new Error(msg); };
const base = () => ({
  trechos: [{midia: 'a', de: 0, ate: 3}, {midia: 'a', de: 4, ate: 7}, {midia: 'a', de: 8, ate: 11}],
  sobre: [{midia: 'a', em: 1, de: 30, ate: 32, grupo: 'g'}, {midia: 'foto', em: 5, duracao: 2, pista: 1, grupo: 'g'}],
  legendas: [{de: 2, ate: 3, pt: 'fora'}, {de: 8, ate: 9, pt: 'dentro', grupo: 'g'}],
  sfx: [{midia: 'a', em: 4, duracao: 1}], estilo: {}
});
P = base();
// clicar no texto do grupo seleciona o grupo todo (faixas diferentes = seleção mista)
definirSelecao(comGrupos([{tipo: 'legenda', i: 1}]), {tipo: 'legenda', i: 1});
ok(selecionados().length === 3 && mista.length === 3, 'clique no membro não pegou o grupo: ' + JSON.stringify(selecionados()));
// arrastar +2 s: os três andam 2 s, o resto fica
arr = {base: clone(P), grupo: selecionados().map(x => ({...x})), tipo: 'legenda', i: 1};
arrasteGrupo(2);
ok(P.sobre[0].em === 3 && P.sobre[1].em === 7 && P.legendas[1].de === 10 && P.legendas[1].ate === 11, 'grupo não andou junto ' + JSON.stringify(P));
ok(P.legendas[0].de === 2 && P.sfx[0].em === 4 && !P.trechos.some(t => t.antes), 'item de fora do grupo andou');
// não passa de 0 s
arrasteGrupo(-50);
ok(Math.abs(P.sobre[0].em) < 1e-9 && P.legendas[1].de === 7, 'grupo passou do começo: ' + P.sobre[0].em);
// trecho do V1 no grupo: anda junto e não entra em cima de trecho de fora (encosta)
P = base(); P.trechos[2].grupo = 'h'; P.legendas[0].grupo = 'h';
definirSelecao(comGrupos([{tipo: 'trecho', i: 2}]), {tipo: 'trecho', i: 2});
arr = {base: clone(P), grupo: selecionados().map(x => ({...x})), tipo: 'trecho', i: 2};
arrasteGrupo(1.5);
ok(P.trechos[2].antes === 1.5 && P.legendas[0].de === 3.5, 'V1 do grupo não andou: ' + JSON.stringify(P.trechos));
arrasteGrupo(-2);
ok(!P.trechos[2].antes && P.legendas[0].de === 2 && arr.encostou, 'V1 do grupo entrou em cima do trecho de fora');
// grupo com um item só deixa de ser grupo
P = base(); P.legendas.splice(1, 1); P.sobre.splice(1, 1); limparGrupos();
ok(!P.sobre[0].grupo, 'grupo de um item ficou');
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "grupo.js"
            path.write_text(script, encoding="utf-8")
            r = subprocess.run([NODE, str(path)], text=True, capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()
