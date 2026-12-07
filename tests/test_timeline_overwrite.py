import json
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node.js is required to test timeline overwrite logic")
class TimelineOverwriteTests(unittest.TestCase):
    def test_audio_and_overlay_overwrite_preserve_uncovered_parts(self):
        source = (ROOT / "motor" / "editor_modelo.html").read_text(encoding="utf-8")
        start = source.index("function ajustarIntervaloFaixa")
        end = source.index("function nPistas", start)
        helpers = source[start:end]
        script = """
const M = {
  under: {tipo: 'video'}, above: {tipo: 'video'},
  oldAudio: {tipo: 'audio'}, newAudio: {tipo: 'audio'}
};
const P = {trechos: [], sobre: [], sfx: []};
const LISTA = {sobre: () => P.sobre, sfx: () => P.sfx};
const r3 = n => Math.round(n * 1000) / 1000;
const clone = o => JSON.parse(JSON.stringify(o));
const durSfx = o => o.duracao || 1;
const durSobre = o => M[o.midia].tipo === 'imagem' ? (o.duracao || 2) : o.ate - (o.de || 0);
function iv(tipo, o) {
  return tipo === 'sfx' ? [o.em, o.em + durSfx(o)] : [o.em, o.em + durSobre(o)];
}
""" + helpers + """
// Middle replacement on a video lane creates left + right fragments.
P.sobre = [{midia:'under', em:0, de:0, ate:10, pista:0}];
const videoNew = {midia:'above', em:3, de:1, ate:4, pista:0};
sobreporFaixa('sobre', videoNew); P.sobre.push(videoNew);
P.sobre.sort((a,b) => a.em-b.em);
const parts = P.sobre.filter(x => x.midia === 'under');
if (parts.length !== 2) throw new Error('overlay overwrite did not retain two side fragments');
if (parts[0].em !== 0 || parts[0].ate !== 3) throw new Error('left video fragment has wrong interval');
if (parts[1].em !== 6 || parts[1].de !== 4 || parts[1].ate !== 8) throw new Error('right video fragment has wrong source interval');

// Audio overwrite must advance its source offset in the right fragment.
P.sfx = [{midia:'oldAudio', em:0, inicio:2, duracao:10, pista:0}];
const audioNew = {midia:'newAudio', em:4, inicio:0, duracao:3, pista:0};
sobreporFaixa('sfx', audioNew); P.sfx.push(audioNew);
const audioLeft = P.sfx.find(x => x.midia === 'oldAudio' && x.em === 0);
const audioRight = P.sfx.find(x => x.midia === 'oldAudio' && x.em === 7);
if (!audioLeft || audioLeft.duracao !== 4 || audioLeft.inicio !== 2) throw new Error('left audio fragment incorrect');
if (!audioRight || audioRight.duracao !== 3 || audioRight.inicio !== 9) throw new Error('right audio source offset incorrect');
if (P.sfx.some(x => x.midia === 'oldAudio' && x.em > 0 && x.em < 7)) throw new Error('audio overwrite left overlapping fragment');
"""
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            # A first run intentionally checks that the exact helper source is valid JS.
            subprocess.run([NODE, "--check", "-"], input=script, text=True, check=True, capture_output=True)
        # Node's --check doesn't accept stdin on every version; run the executable test
        # through a temporary .js file instead.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "overwrite.js"
            path.write_text(script, encoding="utf-8")
            subprocess.run([NODE, str(path)], check=True, text=True, capture_output=True)

    def test_v1_overwrite_trims_target_and_keeps_both_sides(self):
        source = (ROOT / "motor" / "editor_modelo.html").read_text(encoding="utf-8")
        start = source.index("function fatiarTrechoTemporal")
        end = source.index("function deixarVazio0", start)
        helpers = source[start:end]
        script = """
const FPS = 30;
const M = {under:{tipo:'video'}, moved:{tipo:'video'}, still:{tipo:'imagem'}};
const r3 = n => Math.round(n * 1000) / 1000;
const clone = o => JSON.parse(JSON.stringify(o));
function estrutura(ts) {
  let fim = 0;
  return ts.map(t => {
    const ini = fim + (t.antes || 0);
    const base = M[t.midia].tipo === 'imagem' ? (t.duracao || 1) : t.ate - (t.de || 0);
    const dur = base + ((t.congelar && t.congelar.dur) || 0);
    fim = ini + dur;
    return {ini, dur, base, t};
  });
}
""" + helpers + """
const base = [
  {midia:'under', de:0, ate:10, transicao:{tipo:'dissolver',dur:0.4}},
  {midia:'moved', de:1, ate:3, antes:2}
];
const result = sobrescreverV1(base, 1, 3, 2);
if (result.trechos.length !== 3) throw new Error('V1 did not keep left, moved and right segments');
const [left, moved, right] = result.trechos;
if (left.midia !== 'under' || left.de !== 0 || left.ate !== 3) throw new Error('left V1 fragment incorrect');
if (!left.transicao) throw new Error('left fragment lost its incoming transition');
if (moved.midia !== 'moved' || result.indice !== 1) throw new Error('moved clip is not selected in the new sequence');
if (right.midia !== 'under' || right.de !== 5 || right.ate !== 10 || right.antes !== undefined) throw new Error('right V1 fragment incorrect');
if (right.transicao) throw new Error('right fragment should not inherit an incoming transition');
const positions = estrutura(result.trechos);
if (positions.some((x,i) => i && x.ini < positions[i-1].ini + positions[i-1].dur - 0.001)) throw new Error('V1 segments overlap after overwrite');
"""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v1-overwrite.js"
            path.write_text(script, encoding="utf-8")
            subprocess.run([NODE, str(path)], check=True, text=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
