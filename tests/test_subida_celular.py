"""Subida por celular: que la app sepa (y le avise al usuario) si el celular llegó a la PC."""
import queue
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import photo_server
from ui import subida_celular_popup as popup_mod

_REGISTRAR_REAL = photo_server._registrar  # antes de que setUp lo reemplace


class ServidorVisitasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cola = queue.Queue()
        self.servidor = photo_server.PhotoServer(Path(self.tmp.name), self.cola)
        patcher = mock.patch.object(photo_server, "_registrar")
        self.log = patcher.start()
        self.addCleanup(patcher.stop)
        _, self.puerto = self.servidor.iniciar()
        self.addCleanup(self.servidor.detener)
        self.base = f"http://127.0.0.1:{self.puerto}"

    def test_sin_visitas_al_arrancar(self):
        self.assertEqual(self.servidor.visitas.estado(), (0, None))

    def test_abrir_la_pagina_cuenta_como_visita(self):
        with urllib.request.urlopen(self.base + "/", timeout=5) as r:
            self.assertEqual(r.status, 200)
        cantidad, ip = self.servidor.visitas.estado()
        self.assertEqual(cantidad, 1)
        self.assertEqual(ip, "127.0.0.1")
        self.assertTrue(any("abrió la página" in c.args[0] for c in self.log.call_args_list))

    def test_pedidos_que_no_son_la_pagina_no_cuentan(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/favicon.ico", timeout=5)
        self.assertEqual(ctx.exception.code, 404)
        self.assertEqual(self.servidor.visitas.estado()[0], 0)

    def test_subir_foto_queda_en_el_log(self):
        boundary = "xyz"
        cuerpo = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"foto\"; filename=\"a.jpg\"\r\n"
            f"Content-Type: image/jpeg\r\n\r\n"
        ).encode() + b"\xff\xd8datos\xff\xd9" + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            self.base + "/upload",
            data=cuerpo,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
        self.assertEqual(self.cola.qsize(), 1)
        self.assertTrue(any("llegó una foto" in c.args[0] for c in self.log.call_args_list))


    def test_fallo_del_log_no_rompe_nada(self):
        with mock.patch("db._log_diagnostico", side_effect=RuntimeError("disco lleno")):
            self.assertIsNone(_REGISTRAR_REAL("hola"))


class TextoEstadoTest(unittest.TestCase):
    def test_esperando(self):
        self.assertEqual(popup_mod.texto_estado(0, None, 3), popup_mod.TEXTO_ESPERANDO)

    def test_ayuda_despues_de_esperar(self):
        t = popup_mod.texto_estado(0, None, popup_mod.SEGUNDOS_ANTES_DE_AYUDA)
        self.assertEqual(t, popup_mod.TEXTO_AYUDA)
        self.assertIn("VPN", t)

    def test_conectado_gana_aunque_haya_pasado_el_tiempo(self):
        t = popup_mod.texto_estado(2, "192.168.1.50", 999)
        self.assertIn("se conectó", t)
        self.assertIn("192.168.1.50", t)


class PopupEstadoTest(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        try:
            import qrcode  # noqa: F401
            self.root = tk.Tk()
        except ImportError:
            self.skipTest("falta qrcode")
        except tk.TclError:
            self.skipTest("sin display disponible para probar Tkinter")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def test_pasa_de_esperando_a_ayuda_a_conectado(self):
        ahora = [100.0]
        visitas = [(0, None)]
        p = popup_mod.SubidaCelularPopup(
            self.root, "192.168.1.9", 8000, on_desactivar=lambda: None,
            estado=lambda: visitas[0], reloj=lambda: ahora[0],
        )
        self.assertEqual(p.estado_label.cget("text"), popup_mod.TEXTO_ESPERANDO)

        ahora[0] += popup_mod.SEGUNDOS_ANTES_DE_AYUDA + 1
        p._actualizar_estado()
        self.assertEqual(p.estado_label.cget("text"), popup_mod.TEXTO_AYUDA)

        visitas[0] = (1, "192.168.1.50")
        p._actualizar_estado()
        self.assertIn("se conectó", p.estado_label.cget("text"))
        p._desactivar()

    def test_sin_estado_no_muestra_aviso_y_cerrar_no_falla(self):
        p = popup_mod.SubidaCelularPopup(self.root, "192.168.1.9", 8000, on_desactivar=lambda: None)
        self.assertFalse(p.estado_label.winfo_manager())
        p._cerrar()

    def test_si_el_estado_falla_la_ventana_sigue_viva(self):
        def roto():
            raise RuntimeError("x")

        p = popup_mod.SubidaCelularPopup(
            self.root, "192.168.1.9", 8000, on_desactivar=lambda: None, estado=roto
        )
        self.assertTrue(p.winfo_exists())
        p._desactivar()


if __name__ == "__main__":
    unittest.main()
