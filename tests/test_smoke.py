import ast
import importlib
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOTOR = ROOT / "motor"


class PythonSmokeTests(unittest.TestCase):
    def test_all_python_files_parse(self):
        arquivos = sorted(MOTOR.rglob("*.py"))
        self.assertTrue(arquivos, "Nenhum arquivo Python encontrado em motor/")
        for arquivo in arquivos:
            with self.subTest(arquivo=str(arquivo.relative_to(ROOT))):
                ast.parse(arquivo.read_text(encoding="utf-8"), filename=str(arquivo))

    def test_core_modules_import(self):
        import sys
        sys.path.insert(0, str(MOTOR))
        for modulo in ("efeitos", "render", "premiere", "importar_xml", "editor"):
            with self.subTest(modulo=modulo):
                importlib.import_module(modulo)


class JavaScriptSmokeTests(unittest.TestCase):
    def test_inline_scripts_have_valid_syntax(self):
        html = (MOTOR / "editor_modelo.html").read_text(encoding="utf-8")
        scripts = re.findall(r"<script\\b[^>]*>(.*?)</script\\s*>", html, flags=re.I | re.S)
        scripts = [script.strip() for script in scripts if script.strip()]
        self.assertTrue(scripts, "Nenhum script inline encontrado em editor_modelo.html")

        with tempfile.TemporaryDirectory() as pasta:
            for indice, script in enumerate(scripts):
                arquivo = Path(pasta) / f"script_{indice}.js"
                arquivo.write_text(script, encoding="utf-8")
                with self.subTest(script=indice):
                    resultado = subprocess.run(
                        ["node", "--check", str(arquivo)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(
                        resultado.returncode,
                        0,
                        resultado.stderr or resultado.stdout,
                    )


if __name__ == "__main__":
    unittest.main()
