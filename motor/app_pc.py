#!/usr/bin/env python3
"""Servidor local do Editor de Vídeo para PC (estilo Premiere) com sync no GitHub.

v2 (tela inicial): ao abrir, mostra o menu (inicio.html) com projetos recentes e "Novo projeto"
(nome + formato + arquivos). O editor continua sendo o editor_modelo.html, sem nenhuma alteração:
abre em /?projeto=<nome>.
"""
import http.server
import sys
import json
import mimetypes
import os
import re
import socketserver
import subprocess
import threading
import time
import unicodedata
import urllib.parse
import webbrowser

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
PASTA_PROJETOS = os.path.normpath(os.path.join(RAIZ, "..", "editor-video-projetos", "projetos"))
REPO_PROJETOS = os.path.normpath(os.path.join(RAIZ, "..", "editor-video-projetos"))

EXT_VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
EXT_AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
EXT_IMAGEM = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
FORMATOS = {"vertical": (1080, 1920), "horizontal": (1920, 1080)}

_trava = threading.Lock()


# ------------------------------------------------------------------ nomes e pastas

def nome_seguro(txt, limite=40):
    """Nome de projeto/arquivo: sem acento, só letras, números, _ e - (mesma regra da página)."""
    s = unicodedata.normalize("NFD", str(txt or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_")
    return s[:limite]


def nome_valido(nome):
    """Nome vindo da URL: nada de caminho, nada de .. (protege as pastas fora dos projetos)."""
    return bool(nome) and nome not in (".", "..") and os.path.basename(nome) == nome and "\\" not in nome


def pasta_do(nome):
    return os.path.join(PASTA_PROJETOS, nome)


def tipo_da(ext):
    ext = ext.lower()
    if ext in EXT_VIDEO:
        return "video"
    if ext in EXT_AUDIO:
        return "audio"
    if ext in EXT_IMAGEM:
        return "imagem"
    return None


LIMITE_GITHUB = 95 * 1000 * 1000  # o GitHub recusa arquivo > 100 MB; o LEIA-ME já usa 95 MB como teto


def desmarcar_grandes(repo):
    """Tira do commit os arquivos acima de 95 MB (ficam só no PC), pra um vídeo grande não
    travar o Sincronizar. Os menores continuam indo pro GitHub, como já era. Devolve os nomes."""
    r = subprocess.run(["git", "-C", repo, "diff", "--cached", "--name-only", "-z"],
                       capture_output=True, text=True)
    puladas = []
    for rel in [x for x in r.stdout.split("\0") if x]:
        cam = os.path.join(repo, rel)
        if os.path.isfile(cam) and os.path.getsize(cam) > LIMITE_GITHUB:
            subprocess.run(["git", "-C", repo, "reset", "-q", "HEAD", "--", rel], capture_output=True)
            puladas.append(rel)
    return puladas


def listar_midias(nome):
    """Arquivos da pasta midia/ do projeto, pra página registrar na biblioteca."""
    pasta = os.path.join(pasta_do(nome), "midia")
    out = []
    if os.path.isdir(pasta):
        for arq in sorted(os.listdir(pasta)):
            t = tipo_da(os.path.splitext(arq)[1])
            if t and os.path.isfile(os.path.join(pasta, arq)):
                out.append({"arquivo": arq, "tipo": t,
                            "url": "/pm/" + urllib.parse.quote(nome) + "/" + urllib.parse.quote(arq)})
    return out


def listar_projetos():
    """Projetos que existem na pasta (mais recente primeiro). A pasta é a fonte da verdade."""
    if not os.path.isdir(PASTA_PROJETOS):
        return []
    out = []
    for nome in os.listdir(PASTA_PROJETOS):
        pj = os.path.join(PASTA_PROJETOS, nome, "projeto.json")
        if not os.path.isfile(pj):
            continue
        mt = os.path.getmtime(pj)
        info = {"nome": nome, "mtime": mt, "quando": time.strftime("%d/%m %H:%M", time.localtime(mt)),
                "formato": "vertical", "trechos": 0, "midias": 0}
        try:
            with open(pj, "r", encoding="utf-8") as f:
                p = json.load(f)
            fm = p.get("formato") or {}
            if (fm.get("largura") or 1080) > (fm.get("altura") or 1920):
                info["formato"] = "horizontal"
            info["trechos"] = len(p.get("trechos") or [])
            info["midias"] = len(p.get("midia") or {})
        except Exception:
            pass
        out.append(info)
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def criar_projeto(nome_bruto, formato):
    nome = nome_seguro(nome_bruto)
    if not nome:
        return 400, {"ok": False, "erro": "Dá um nome pro projeto (letras e números)."}
    if formato not in FORMATOS:
        return 400, {"ok": False, "erro": "Formato inválido."}
    pasta = pasta_do(nome)
    if os.path.exists(pasta):
        return 409, {"ok": False, "erro": f"Já existe um projeto chamado {nome}."}
    w, h = FORMATOS[formato]
    projeto = {"nome": nome, "formato": {"largura": w, "altura": h, "fps": 30}, "midia": {},
               "trechos": [], "legendas": [], "sfx": [], "sobre": [], "estilo": {}}
    if formato == "horizontal":  # mesma legenda que a página põe quando troca pra horizontal
        projeto["estilo"] = {"legenda": {"y": 900, "largura": 1500}}
    os.makedirs(os.path.join(pasta, "midia"), exist_ok=True)
    with open(os.path.join(pasta, "projeto.json"), "w", encoding="utf-8") as f:
        json.dump(projeto, f, ensure_ascii=False, indent=2)
    return 200, {"ok": True, "nome": nome}


def guardar_midia(nome, arquivo_original, leitor, tamanho):
    """Grava o arquivo em projetos/<nome>/midia/ (em pedaços, aguenta vídeo grande) e põe no projeto.json."""
    pasta = pasta_do(nome)
    pj = os.path.join(pasta, "projeto.json")
    if not os.path.isfile(pj):
        return 404, {"ok": False, "erro": "Projeto não encontrado."}
    stem, ext = os.path.splitext(arquivo_original)
    ext = ext.lower()
    if not tipo_da(ext):
        return 400, {"ok": False, "erro": f"{arquivo_original}: não é vídeo, áudio nem imagem."}
    base = nome_seguro(stem, 30) or "midia"
    os.makedirs(os.path.join(pasta, "midia"), exist_ok=True)
    with _trava:
        with open(pj, "r", encoding="utf-8") as f:
            p = json.load(f)
        p.setdefault("midia", {})
        n, k = base, 2
        while n in p["midia"] or os.path.exists(os.path.join(pasta, "midia", n + ext)):
            n = f"{base}_{k}"
            k += 1
        arq = n + ext
        destino = os.path.join(pasta, "midia", arq)
        open(destino + ".enviando", "wb").close()  # reserva o nome
    tmp = destino + ".enviando"
    restante = tamanho
    with open(tmp, "wb") as f:
        while restante > 0:
            b = leitor.read(min(1 << 20, restante))
            if not b:
                break
            f.write(b)
            restante -= len(b)
    if restante > 0:
        os.remove(tmp)
        return 400, {"ok": False, "erro": "O envio foi cortado no meio."}
    os.replace(tmp, destino)
    with _trava:
        with open(pj, "r", encoding="utf-8") as f:
            p = json.load(f)
        p.setdefault("midia", {})[n] = "midia/" + arq
        with open(pj, "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False, indent=2)
    return 200, {"ok": True, "nome": n, "arquivo": arq, "tipo": tipo_da(ext)}


# ------------------------------------------------------------------ git

def sincronizar_git():
    if not os.path.isdir(REPO_PROJETOS):
        return {"ok": False, "erro": "Pasta editor-video-projetos não encontrada."}
    try:
        r_pull = subprocess.run(
            ["git", "-C", REPO_PROJETOS, "pull", "--rebase", "origin", "main"],
            capture_output=True, text=True, timeout=30
        )
        subprocess.run(["git", "-C", REPO_PROJETOS, "add", "-A"], capture_output=True, text=True)
        puladas = desmarcar_grandes(REPO_PROJETOS)
        tem_mudanca = subprocess.run(["git", "-C", REPO_PROJETOS, "diff", "--cached", "--quiet"]).returncode != 0
        pushed = False
        if tem_mudanca:
            subprocess.run(
                ["git", "-C", REPO_PROJETOS, "commit", "-m", "Atualização pelo Editor PC"],
                capture_output=True, text=True
            )
            r_push = subprocess.run(
                ["git", "-C", REPO_PROJETOS, "push", "origin", "main"],
                capture_output=True, text=True, timeout=30
            )
            if r_push.returncode != 0:
                return {"ok": False, "erro": r_push.stderr.strip() or "Erro no git push"}
            pushed = True
        return {
            "ok": r_pull.returncode == 0,
            "pull": r_pull.stdout.strip(),
            "pushed": pushed,
            "puladas": puladas,
            "erro": r_pull.stderr.strip() if r_pull.returncode != 0 else ""
        }
    except Exception as e:
        return {"ok": False, "erro": str(e)}


# ------------------------------------------------------------------ atualização pelo GitHub (igual ao Zaza AI)
# A pasta do editor no PC é um clone do repo público zaza-delas/editor-video. "Procurar atualizações"
# busca o main do GitHub; se a VERSAO de lá for maior, troca os arquivos pelos de lá e reinicia o app na
# mesma porta (a janela só recarrega). Os projetos ficam em outra pasta (editor-video-projetos): não mexe.

SEM_JANELA = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: git sem piscar console no Windows


def git(*args, timeout=60, repo=RAIZ):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=timeout,
                          creationflags=SEM_JANELA)


def num_versao(txt):
    return tuple(int(x) for x in re.findall(r"\d+", txt or "0"))


def versao_local():
    try:
        return open(os.path.join(AQUI, "VERSAO"), encoding="utf-8").read().strip()
    except OSError:
        return "0"


def procurar_atualizacao():
    """{ok, local, remota, nova}. Só busca, não troca nada."""
    if not os.path.isdir(os.path.join(RAIZ, ".git")):
        return {"ok": False, "erro": "A pasta do editor não é um clone do GitHub (falta a pasta .git)."}
    try:
        r = git("fetch", "-q", "origin", "main")
        if r.returncode != 0:
            return {"ok": False, "erro": "Sem acesso ao GitHub: " + (r.stderr.strip() or "git fetch falhou")}
        rem = git("show", "origin/main:motor/VERSAO").stdout.strip() or "0"
    except Exception as e:  # git não instalado, sem internet...
        return {"ok": False, "erro": str(e)}
    loc = versao_local()
    return {"ok": True, "local": loc, "remota": rem, "nova": num_versao(rem) > num_versao(loc)}


def aplicar_atualizacao():
    info = procurar_atualizacao()
    if not info.get("ok") or not info.get("nova"):
        return info
    # o que foi mexido à mão nesta pasta vai pra um stash (dá pra recuperar com git stash list), depois fica igual ao GitHub
    git("stash", "push", "-u", "-q", "-m", f"antes da v{info['remota']}")
    r = git("checkout", "-q", "-f", "-B", "main", "origin/main")
    if r.returncode != 0:
        return {"ok": False, "erro": "Não consegui trocar os arquivos: " + r.stderr.strip()}
    info["atualizado"] = True
    return info


def reiniciar(porta):
    """Sobe de novo o próprio app (código novo) na mesma porta, sem abrir outra janela."""
    os.environ["EDITOR_SEM_JANELA"] = "1"
    os.environ["EDITOR_PORTA"] = str(porta)
    time.sleep(0.8)  # deixa a resposta chegar na página
    if os.name == "nt":  # Windows não tem exec de verdade: abre o novo e fecha este (a porta fica livre)
        subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=RAIZ)
        os._exit(0)
    os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])


# ------------------------------------------------------------------ injeção na página do editor

def js_seguro(obj):
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


EXTRA_EDITOR = """
<script>
/* Tela inicial (app_pc): botão voltar + mídia da pasta do projeto. Não altera o editor_modelo.html. */
(function () {
  const NOME = %(nome)s, ARQUIVOS = %(midias)s;
  const voltar = document.getElementById('bt-menu');
  if (voltar) {
    voltar.hidden = false;
    voltar.title = 'Voltar pra tela inicial';
    voltar.onclick = async () => {
      try {
        if (NOME && typeof sujo === 'function' && sujo()) {  // salva antes de sair, igual ao botão Salvar
          await fetch('/api/salvar/' + encodeURIComponent(NOME), { method: 'POST',
            headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(P) });
          ultimoBaixado = JSON.stringify(P);
        }
      } catch (e) { }
      location.href = '/inicio';
    };
  }
  (async function () {
    let novos = 0;
    for (const it of ARQUIVOS) {
      try {
        const base = it.arquivo.replace(/\\.[^.]+$/, '');
        const arqDe = (v) => String((v && typeof v === 'object') ? (v.arquivo || '') : (v || '')).split('/').pop();  // mídia do OmeTV vem como {arquivo, empilhar}
        let nome = Object.keys(P.midia || {}).find(k => arqDe(P.midia[k]) === it.arquivo);
        if (!nome && M[base]) continue;           // já veio com cópia leve (midias.json)
        if (nome && M[nome]) continue;
        if (!nome) nome = nomeLivre(it.arquivo);
        await registrarMidia(nome, it.url, it.tipo, 'midia/' + it.arquivo);
        novos++;
      } catch (e) { console.error('mídia', it.arquivo, e); }
    }
    if (novos) { abaSons = ARQUIVOS.some(a => a.tipo !== 'audio') ? 'clipes' : 'sons'; tudo(); }
  })();
})();
</script>
"""


# ------------------------------------------------------------------ servidor

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=RAIZ, **kwargs)

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _arquivo(self, caminho):
        """Manda um arquivo com suporte a Range (sem isso o vídeo não deixa pular pra frente)."""
        tam = os.path.getsize(caminho)
        tipo = mimetypes.guess_type(caminho)[0] or "application/octet-stream"
        ini, fim, code = 0, tam - 1, 200
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                if a == "":
                    ini = max(0, tam - int(b))
                else:
                    ini = int(a)
                    fim = min(int(b), tam - 1) if b else tam - 1
                if ini > fim or ini >= tam:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{tam}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
            except ValueError:
                ini, fim, code = 0, tam - 1, 200
        self.send_response(code)
        self.send_header("Content-Type", tipo)
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {ini}-{fim}/{tam}")
        self.send_header("Content-Length", str(fim - ini + 1))
        self.end_headers()
        try:
            with open(caminho, "rb") as f:
                f.seek(ini)
                restante = fim - ini + 1
                while restante > 0:
                    b = f.read(min(1 << 20, restante))
                    if not b:
                        break
                    self.wfile.write(b)
                    restante -= len(b)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _menu(self):
        arq = os.path.join(AQUI, "inicio.html")
        if not os.path.isfile(arq):
            return self._json(500, {"ok": False, "erro": "Faltou o motor/inicio.html"})
        with open(arq, "r", encoding="utf-8") as f:
            self._html(f.read())

    def _editor(self, proj_nome):
        modelo = os.path.join(AQUI, "editor_modelo.html")
        css_path = os.path.join(AQUI, "estilo.css")
        with open(modelo, "r", encoding="utf-8") as f:
            html = f.read()
        css = ""
        if os.path.isfile(css_path):
            with open(css_path, "r", encoding="utf-8") as f:
                css = f.read()
        dados = {"projeto": {"titulo": "Novo Projeto", "trechos": [], "legendas": [], "sfx": [], "sobre": [], "estilo": {}}, "midias": {}}
        pasta = pasta_do(proj_nome)
        try:
            with open(os.path.join(pasta, "projeto.json"), "r", encoding="utf-8") as f:
                dados["projeto"] = json.load(f)
        except Exception:
            pass
        md_path = os.path.join(pasta, "midias.json")
        if os.path.isfile(md_path):
            try:
                with open(md_path, "r", encoding="utf-8") as f:
                    dados["midias"] = json.load(f)
            except Exception:
                pass
        dados["pc_projeto"] = proj_nome
        titulo = "Editor - " + proj_nome.replace("_", " ")
        html = html.replace("__TITULO__", titulo)
        html = html.replace("/*__CSS_QUADRO__*/", css).replace("/*ESTILO*/", css).replace("{{CSS}}", css)
        html = html.replace("/*__DADOS__*/null", js_seguro(dados))
        extra = EXTRA_EDITOR % {"nome": js_seguro(proj_nome), "midias": js_seguro(listar_midias(proj_nome))}
        antes, sep, depois = html.rpartition("</body>")
        html = (antes + extra + sep + depois) if sep else (html + extra)
        self._html(html)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            proj = qs.get("projeto", [""])[0]
            if nome_valido(proj) and os.path.isfile(os.path.join(pasta_do(proj), "projeto.json")):
                return self._editor(proj)
            return self._menu()

        if path == "/inicio":
            return self._menu()

        if path == "/api/projetos":
            return self._json(200, {"ok": True, "projetos": listar_projetos()})

        if path == "/api/versao":
            return self._json(200, procurar_atualizacao())

        if path.startswith("/api/projeto/"):
            nome = urllib.parse.unquote(path[len("/api/projeto/"):]).strip("/")
            pasta = pasta_do(nome) if nome_valido(nome) else ""
            pj_path = os.path.join(pasta, "projeto.json")
            if not pasta or not os.path.isfile(pj_path):
                return self._json(404, {"ok": False, "erro": "Projeto não encontrado"})
            with open(pj_path, "r", encoding="utf-8") as f:
                projeto = json.load(f)
            midias = {}
            md_path = os.path.join(pasta, "midias.json")
            if os.path.isfile(md_path):
                with open(md_path, "r", encoding="utf-8") as f:
                    midias = json.load(f)
            return self._json(200, {"ok": True, "projeto": projeto, "midias": midias})

        if path.startswith("/pm/"):  # /pm/<projeto>/<arquivo>: mídia da pasta do projeto
            partes = path[len("/pm/"):].split("/")
            if len(partes) == 2:
                nome, arq = (urllib.parse.unquote(x) for x in partes)
                if nome_valido(nome) and nome_valido(arq):
                    cam = os.path.join(pasta_do(nome), "midia", arq)
                    if os.path.isfile(cam):
                        return self._arquivo(cam)
            return self._json(404, {"ok": False, "erro": "Mídia não encontrada"})

        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", 0))

        if path.startswith("/api/midia/"):  # corpo = o arquivo em si (não lê tudo na memória)
            partes = path[len("/api/midia/"):].split("/")
            if len(partes) == 2:
                nome, arq = (urllib.parse.unquote(x) for x in partes)
                if nome_valido(nome) and arq:
                    code, obj = guardar_midia(nome, os.path.basename(arq), self.rfile, length)
                    return self._json(code, obj)
            return self._json(400, {"ok": False, "erro": "Pedido inválido"})

        raw = self.rfile.read(length) if length > 0 else b"{}"

        if path == "/api/novo":
            try:
                d = json.loads(raw.decode("utf-8"))
            except Exception:
                return self._json(400, {"ok": False, "erro": "Pedido inválido"})
            code, obj = criar_projeto(d.get("nome"), d.get("formato"))
            return self._json(code, obj)

        if path.startswith("/api/salvar/"):
            nome = urllib.parse.unquote(path[len("/api/salvar/"):]).strip("/")
            if not nome_valido(nome):
                return self._json(400, {"ok": False, "erro": "Nome de projeto inválido"})
            pasta = pasta_do(nome)
            os.makedirs(pasta, exist_ok=True)
            pj_path = os.path.join(pasta, "projeto.json")
            try:
                data = json.loads(raw.decode("utf-8"))
                with _trava:
                    with open(pj_path, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                return self._json(200, {"ok": True})
            except Exception as e:
                return self._json(400, {"ok": False, "erro": str(e)})

        if path == "/api/sincronizar":
            return self._json(200, sincronizar_git())

        if path == "/api/atualizar":
            res = aplicar_atualizacao()
            self._json(200, res)
            if res.get("atualizado"):
                threading.Thread(target=reiniciar, args=(self.server.server_address[1],), daemon=True).start()
            return

        return self._json(404, {"ok": False, "erro": "Rota não encontrada"})

    def log_message(self, format, *args):
        pass


class Servidor(socketserver.ThreadingTCPServer):
    daemon_threads = True      # vídeo e página pedem várias coisas ao mesmo tempo
    allow_reuse_address = True


def abrir_janela(url):
    for exe in [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]:
        if os.path.isfile(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=1440,900"])
            return
    webbrowser.open(url)


def main():
    porta = int(os.environ.get("EDITOR_PORTA") or 0)  # reinício depois de atualizar: mesma porta
    for _ in range(20):
        try:
            httpd = Servidor(("127.0.0.1", porta), Handler)
            break
        except OSError:  # a porta antiga ainda está fechando
            time.sleep(0.25)
    else:
        httpd = Servidor(("127.0.0.1", 0), Handler)
    with httpd:
        port = httpd.server_address[1]
        url = f"http://127.0.0.1:{port}/"
        print(f"Editor PC rodando em {url}", flush=True)
        if os.environ.get("EDITOR_SEM_JANELA") != "1":
            threading.Timer(0.5, abrir_janela, args=[url]).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
