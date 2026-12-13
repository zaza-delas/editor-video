import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))
import app_pc
import render


class TamanhoSaidaTests(unittest.TestCase):
    def test_lado_menor_vira_a_resolucao_e_mantem_a_proporcao(self):
        vertical = {"formato": {"largura": 1080, "altura": 1920}}
        horizontal = {"formato": {"largura": 1920, "altura": 1080}}
        self.assertIsNone(render.tamanho_saida(vertical, None))
        self.assertIsNone(render.tamanho_saida(vertical, "projeto"))
        self.assertIsNone(render.tamanho_saida(vertical, "1080"))  # a do projeto: não escala
        self.assertEqual(render.tamanho_saida(vertical, "720"), (720, 1280))
        self.assertEqual(render.tamanho_saida(vertical, "480"), (480, 854))  # sempre par (853,3 -> 854)
        self.assertEqual(render.tamanho_saida(vertical, "2160"), (2160, 3840))
        self.assertEqual(render.tamanho_saida(horizontal, "720p"), (1280, 720))
        self.assertEqual(render.tamanho_saida({"formato": {"largura": 1080, "altura": 1350}}, "720"), (720, 900))
        with self.assertRaises(render.ErroProjeto):
            render.tamanho_saida(vertical, "360")

    def test_filtro_de_escala_so_quando_muda(self):
        self.assertEqual(render.escala_saida({"_saida_wh": None}, "v0", "vf"), "[v0]null[vf]")
        self.assertEqual(render.escala_saida({"_saida_wh": (720, 1280)}, "v0", "vf"),
                         "[v0]scale=720:1280:flags=lanczos,setsar=1[vf]")


class ResolucaoApiTests(unittest.TestCase):
    def test_api_passa_a_resolucao_e_recusa_invalida(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            projects = root / "projects"
            (projects / "demo").mkdir(parents=True)
            (projects / "demo" / "projeto.json").write_text(json.dumps({"nome": "demo"}), encoding="utf-8")
            recebidas = []

            def fake_export(nome, job_id, rascunho=False, tipo="mp4", qualidade="padrao", pasta_saida=None, resolucao=None):
                recebidas.append((tipo, qualidade, resolucao))
                app_pc.estado_exportacao(job_id, status="concluido", mensagem="pronto", tipo=tipo,
                                         qualidade=qualidade, resolucao=resolucao or "projeto")

            app_pc._EXPORTACOES.clear()
            with patch.object(app_pc, "PASTA_PROJETOS", str(projects)), patch.object(app_pc, "PASTA_APP", str(root / "app")), \
                    patch.object(app_pc, "executar_exportacao", fake_export):
                server = app_pc.Servidor(("127.0.0.1", 0), app_pc.Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = f"http://127.0.0.1:{server.server_address[1]}"

                def postar(opcoes):
                    req = Request(base + "/api/exportar/demo", data=json.dumps(opcoes).encode("utf-8"),
                                  headers={"Content-Type": "application/json"}, method="POST")
                    try:
                        with urlopen(req, timeout=5) as r:
                            return r.status, json.loads(r.read())
                    except HTTPError as e:
                        return e.code, json.loads(e.read())

                def esperar(job):
                    for _ in range(50):
                        with urlopen(base + "/api/exportacao/" + job, timeout=5) as r:
                            st = json.loads(r.read())
                        if st["status"] == "concluido":
                            return st
                        time.sleep(0.02)
                    return st
                try:
                    st, r = postar({"tipo": "mp4", "resolucao": "720"})
                    self.assertEqual(st, 202)
                    self.assertEqual(esperar(r["id"])["resolucao"], "720")
                    st, r = postar({"tipo": "mp4"})
                    self.assertEqual(st, 202)
                    self.assertEqual(esperar(r["id"])["resolucao"], "projeto")
                    st, r = postar({"tipo": "mp4", "resolucao": "360"})
                    self.assertEqual(st, 400)
                    self.assertEqual(recebidas, [("mp4", "padrao", "720"), ("mp4", "padrao", None)])
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)
            app_pc._EXPORTACOES.clear()


if __name__ == "__main__":
    unittest.main()
