import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen
from unittest.mock import patch

import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motor"))
import app_pc


class ExportApiTests(unittest.TestCase):
    def test_export_job_status_and_mp4_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            projects = root / "projects"
            project = projects / "demo"
            project.mkdir(parents=True)
            (project / "projeto.json").write_text(json.dumps({"nome": "demo"}), encoding="utf-8")
            app_data = root / "app-data"
            app_pc._EXPORTACOES.clear()

            recebidas = []

            def fake_export(nome, job_id, rascunho=False, tipo="mp4", qualidade="padrao"):
                recebidas.append((tipo, qualidade))
                sufixo = {"mp4": ".mp4", "video": "_video.mp4", "audio": "_audio.m4a", "legendas": ".srt"}[tipo]
                out = app_data / "exportacoes" / (nome + sufixo)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"fake-export-content")
                app_pc.estado_exportacao(
                    job_id,
                    status="concluido",
                    mensagem="Exportação pronta",
                    arquivo=str(out),
                    nome_arquivo=out.name,
                    tamanho=out.stat().st_size,
                    tipo=tipo,
                    qualidade=qualidade,
                )

            with patch.object(app_pc, "PASTA_PROJETOS", str(projects)), \
                 patch.object(app_pc, "PASTA_APP", str(app_data)), \
                 patch.object(app_pc, "executar_exportacao", fake_export):
                server = app_pc.Servidor(("127.0.0.1", 0), app_pc.Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = f"http://127.0.0.1:{server.server_address[1]}"
                try:
                    for tipo, qualidade, nome_arquivo in (
                        ("mp4", "padrao", "demo.mp4"),
                        ("audio", "compacta", "demo_audio.m4a"),
                    ):
                        req = Request(
                            base + "/api/exportar/demo",
                            data=json.dumps({"rascunho": False, "tipo": tipo, "qualidade": qualidade}).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urlopen(req, timeout=5) as response:
                            self.assertEqual(response.status, 202)
                            started = json.loads(response.read())
                        job_id = started["id"]
                        self.assertEqual(len(job_id), 32)

                        state = None
                        for _ in range(50):
                            with urlopen(base + "/api/exportacao/" + job_id, timeout=5) as response:
                                state = json.loads(response.read())
                            if state["status"] == "concluido":
                                break
                            time.sleep(0.02)
                        self.assertEqual(state["status"], "concluido")
                        self.assertEqual(state["tipo"], tipo)
                        self.assertEqual(state["qualidade"], qualidade)
                        self.assertNotIn("arquivo", state)

                        with urlopen(base + "/api/exportacao/" + job_id + "/arquivo", timeout=5) as response:
                            self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
                            self.assertIn(nome_arquivo, response.headers.get("Content-Disposition", ""))
                            self.assertEqual(response.read(), b"fake-export-content")
                    self.assertEqual(recebidas, [("mp4", "padrao"), ("audio", "compacta")])
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)
            app_pc._EXPORTACOES.clear()


if __name__ == "__main__":
    unittest.main()
