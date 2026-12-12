"""Chequeo de actualizaciones. La API de GitHub sin autenticar permite 60 consultas por hora POR
IP; con la IP compartida de algunos proveedores se agota y "Buscar actualización" fallaba con
"HTTP Error 403: rate limit exceeded", dejando al usuario sin poder actualizar. Ahora se
pregunta primero por la web (sin ese límite) y la API queda de respaldo.

Se prueba contra un GitHub falso (servidor HTTP local), sin tocar internet."""
import http.server
import json
import os
import pathlib
import socket
import sys
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import updater  # noqa: E402
import version  # noqa: E402

REPO = "dueno/repo"


class GitHubFalso:
    """Respuestas configurables. `latest`/`exe` = (código, destino de la redirección);
    `api` = (código, cuerpo JSON)."""

    def __init__(self):
        self.latest = (302, f"/{REPO}/releases/tag/v9.9.9")
        self.exe = (302, "/almacenamiento/GestorClientes.exe")
        self.api = (200, {"tag_name": "v9.9.9", "assets": [
            {"name": "GestorClientes.exe", "size": 123, "browser_download_url": "http://x/api.exe"}
        ]})
        self.pedidos = []

        falso = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def responder(self, codigo, location=None, cuerpo=None):
                self.send_response(codigo)
                if location:
                    self.send_header("Location", location)
                if cuerpo is not None:
                    datos = json.dumps(cuerpo).encode()
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(datos)))
                self.end_headers()
                if cuerpo is not None and self.command != "HEAD":
                    self.wfile.write(datos)

            def atender(self):
                falso.pedidos.append(f"{self.command} {self.path}")
                if self.path == f"/{REPO}/releases/latest":
                    return self.responder(falso.latest[0], falso.latest[1])
                if self.path.startswith(f"/{REPO}/releases/download/"):
                    return self.responder(falso.exe[0], falso.exe[1] if falso.exe[0] < 400 else None)
                if self.path == f"/api/repos/{REPO}/releases/latest":
                    return self.responder(falso.api[0], cuerpo=falso.api[1])
                return self.responder(404)

            do_GET = do_HEAD = atender

        self.servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.puerto = self.servidor.server_address[1]
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    def cerrar(self):
        self.servidor.shutdown()
        self.servidor.server_close()

    @property
    def web(self):
        return f"http://127.0.0.1:{self.puerto}"

    def toco_la_api(self):
        return any("/api/" in p for p in self.pedidos)


class BaseConsulta(unittest.TestCase):
    def setUp(self):
        self.gh = GitHubFalso()
        self.addCleanup(self.gh.cerrar)
        previos = (updater.REPO, updater.WEB_BASE, updater.API_BASE, version.__version__)
        updater.REPO, updater.WEB_BASE, updater.API_BASE = REPO, self.gh.web, f"{self.gh.web}/api"
        version.__version__ = "1.0.0"
        # En algunos entornos hay un proxy configurado: el servidor local no tiene que pasar por él.
        no_proxy = os.environ.get("NO_PROXY"), os.environ.get("no_proxy")
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

        def restaurar():
            updater.REPO, updater.WEB_BASE, updater.API_BASE, version.__version__ = previos
            for clave, valor in zip(("NO_PROXY", "no_proxy"), no_proxy):
                if valor is None:
                    os.environ.pop(clave, None)
                else:
                    os.environ[clave] = valor

        self.addCleanup(restaurar)


class TestConsultaPorLaWeb(BaseConsulta):
    def test_hay_version_nueva_y_no_se_usa_la_api(self):
        r = updater.verificar_actualizacion()
        self.assertEqual(r.version_nueva, "v9.9.9")
        self.assertEqual(r.url_descarga, f"{self.gh.web}/{REPO}/releases/download/v9.9.9/GestorClientes.exe")
        self.assertEqual(r.tamano, 0)  # la descarga lo toma del Content-Length del servidor
        self.assertFalse(self.gh.toco_la_api(), self.gh.pedidos)

    def test_el_incidente_la_api_con_limite_agotado_no_impide_actualizar(self):
        self.gh.api = (403, {"message": "API rate limit exceeded for 1.2.3.4."})
        r = updater.verificar_actualizacion()
        self.assertEqual(r.version_nueva, "v9.9.9")
        self.assertFalse(self.gh.toco_la_api())

    def test_ya_esta_al_dia(self):
        version.__version__ = "9.9.9"
        self.assertIsNone(updater.verificar_actualizacion())
        # Ni siquiera pregunta por el .exe, y no gasta ninguna consulta de la API.
        self.assertFalse(any("/download/" in p for p in self.gh.pedidos))
        self.assertFalse(self.gh.toco_la_api())

    def test_la_version_mas_nueva_se_compara_como_numero_no_como_texto(self):
        self.gh.latest = (302, f"/{REPO}/releases/tag/v1.4.10")
        version.__version__ = "1.4.9"
        self.assertEqual(updater.verificar_actualizacion().version_nueva, "v1.4.10")

    def test_una_version_vieja_publicada_no_es_una_actualizacion(self):
        self.gh.latest = (302, f"/{REPO}/releases/tag/v0.9.0")
        self.assertIsNone(updater.verificar_actualizacion())

    def test_release_sin_el_exe_todavia_no_se_ofrece(self):
        self.gh.exe = (404, None)  # el release se crea antes de terminar de subir el .exe
        self.assertIsNone(updater.verificar_actualizacion())
        self.assertFalse(self.gh.toco_la_api())


class TestRespaldoConLaApi(BaseConsulta):
    def test_si_la_web_falla_se_usa_la_api(self):
        self.gh.latest = (500, None)
        r = updater.verificar_actualizacion()
        self.assertEqual(r.version_nueva, "v9.9.9")
        self.assertEqual(r.url_descarga, "http://x/api.exe")
        self.assertEqual(r.tamano, 123)
        self.assertTrue(self.gh.toco_la_api())

    def test_si_la_web_redirige_a_algo_raro_se_usa_la_api(self):
        self.gh.latest = (302, f"/{REPO}/releases")  # es lo que pasa si no hay ningún release
        self.gh.api = (200, {"tag_name": "v9.9.9", "assets": []})
        self.assertIsNone(updater.verificar_actualizacion())  # release sin .exe
        self.assertTrue(self.gh.toco_la_api())

    def test_si_todo_falla_el_mensaje_trae_los_dos_motivos(self):
        self.gh.latest = (500, None)
        self.gh.api = (403, {"message": "API rate limit exceeded"})
        with self.assertRaises(updater.NoSePudoComprobar) as ctx:
            updater.verificar_actualizacion()
        mensaje = str(ctx.exception)
        self.assertIn("403", mensaje)  # lo que ve el usuario en "Detalle técnico"
        self.assertIn("web", mensaje)

    def test_sin_internet(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        puerto_cerrado = s.getsockname()[1]
        s.close()
        updater.WEB_BASE = f"http://127.0.0.1:{puerto_cerrado}"
        updater.API_BASE = f"http://127.0.0.1:{puerto_cerrado}/api"
        with self.assertRaises(updater.NoSePudoComprobar):
            updater.verificar_actualizacion()


if __name__ == "__main__":
    unittest.main()
