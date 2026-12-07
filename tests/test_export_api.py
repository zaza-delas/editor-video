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

            def fake_export(nome, job_id, rascunho=False):
                out = app_data / "exportacoes" / f"{nome}.mp4"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"fake-mp4-content")
                app_pc.estado_exportacao(
                    job_id,
                    status="concluido",
                    mensagem="Exportação pronta",
                    arquivo=str(out),
                    nome_arquivo=out.name,
                    tamanho=out.stat().st_size,
                )

            with patch.object(app_pc, "PASTA_PROJETOS", str(projects)), \
                 patch.object(app_pc, "PASTA_APP", str(app_data)), \
                 patch.object(app_pc, "executar_exportacao", fake_export):
                server = app_pc.Servidor(("127.0.0.1", 0), app_pc.Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = f"http://127.0.0.1:{server.server_address[1]}"
                try:
                    req = Request(
                        base + "/api/exportar/demo",
                        data=b'{"rascunho": false}',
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
                    self.assertNotIn("arquivo", state)

                    with urlopen(base + "/api/exportacao/" + job_id + "/arquivo", timeout=5) as response:
                        self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
                        self.assertEqual(response.read(), b"fake-mp4-content")
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)
            app_pc._EXPORTACOES.clear()


if __name__ == "__main__":
    unittest.main()
