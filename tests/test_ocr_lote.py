"""Lectura de varias fotos con OCR (una foto que falla no pierde las demás), detalle técnico de
los errores de Tesseract, y la autoprueba que usa el CI para no publicar un .exe cuyo OCR no
puede leer."""
import os
import pathlib
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import ocr_import  # noqa: E402
from db import FilaImport  # noqa: E402


def fila(nombre):
    return FilaImport(nombre=nombre, contacto="1")


class TestExtraerVarias(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(ocr_import, "_registrar")
        self.registros = patcher.start()
        self.addCleanup(patcher.stop)

    def test_una_foto_que_falla_no_pierde_las_demas(self):
        def extraer(path):
            if path == "rota.jpg":
                raise ValueError("cannot identify image file")
            return [fila(path.upper())]

        vistas = []
        with mock.patch.object(ocr_import, "extraer_candidatos", extraer), mock.patch.object(
            ocr_import, "hubo_fallback_idioma", return_value=False
        ):
            r = ocr_import.extraer_varias(["a.jpg", "rota.jpg", "c.jpg"], despues_de_cada=vistas.append)
        self.assertEqual([c.nombre for c in r.candidatos], ["A.JPG", "C.JPG"])
        self.assertEqual([n for n, _ in r.fallidas], ["rota.jpg"])
        self.assertIn("cannot identify", r.fallidas[0][1])
        # También se avisa para la foto que falló (la app borra las temporales del celular).
        self.assertEqual(vistas, ["a.jpg", "rota.jpg", "c.jpg"])

    def test_un_error_sin_mensaje_igual_deja_un_motivo_legible(self):
        with mock.patch.object(ocr_import, "extraer_candidatos", side_effect=OSError()):
            r = ocr_import.extraer_varias(["x.jpg"])
        self.assertEqual(r.fallidas, [("x.jpg", "OSError")])

    def test_todas_fallan_queda_todo_en_fallidas(self):
        with mock.patch.object(ocr_import, "extraer_candidatos", side_effect=OSError("no existe")):
            r = ocr_import.extraer_varias(["x.jpg", "y.jpg"])
        self.assertEqual(r.candidatos, [])
        self.assertEqual([n for n, _ in r.fallidas], ["x.jpg", "y.jpg"])

    def test_tesseract_no_disponible_corta_el_lote(self):
        # Es un problema de la instalación, igual para todas las fotos: no se sigue intentando.
        llamadas = []

        def extraer(path):
            llamadas.append(path)
            raise ocr_import.TesseractNoDisponible("sin idiomas")

        vistas = []
        with mock.patch.object(ocr_import, "extraer_candidatos", extraer):
            with self.assertRaises(ocr_import.TesseractNoDisponible):
                ocr_import.extraer_varias(["a.jpg", "b.jpg"], despues_de_cada=vistas.append)
        self.assertEqual(llamadas, ["a.jpg"])
        self.assertEqual(vistas, ["a.jpg"])

    def test_el_aviso_de_idioma_vale_para_todo_el_lote(self):
        # Antes sólo se miraba la última foto: si la primera había caído en inglés y la segunda
        # no, el aviso se perdía.
        estados = iter([True, False])
        with mock.patch.object(ocr_import, "extraer_candidatos", return_value=[]), mock.patch.object(
            ocr_import, "hubo_fallback_idioma", side_effect=lambda: next(estados)
        ):
            r = ocr_import.extraer_varias(["a.jpg", "b.jpg"])
        self.assertTrue(r.hubo_fallback_idioma)

    def test_sin_fallas_ni_avisos(self):
        with mock.patch.object(ocr_import, "extraer_candidatos", return_value=[fila("A")]), mock.patch.object(
            ocr_import, "hubo_fallback_idioma", return_value=False
        ):
            r = ocr_import.extraer_varias(["a.jpg"])
        self.assertEqual(len(r.candidatos), 1)
        self.assertEqual(r.fallidas, [])
        self.assertFalse(r.hubo_fallback_idioma)


class FakePytesseract:
    """Tesseract simulado: `fallos` es la lista de excepciones a lanzar, una por llamada a
    image_to_data (None = esa llamada anda)."""

    Output = types.SimpleNamespace(DICT="dict")

    class TesseractNotFoundError(Exception):
        pass

    def __init__(self, fallos=()):
        self.fallos = list(fallos)
        self.llamadas = []
        self.pytesseract = types.SimpleNamespace(tesseract_cmd="")

    def image_to_data(self, img, lang=None, config="", output_type=None, timeout=0):
        self.llamadas.append(lang)
        fallo = self.fallos.pop(0) if self.fallos else None
        if fallo is not None:
            raise fallo
        return {"text": []}

    def get_languages(self, config=""):
        return ["spa", "eng"]


def con_fake(fake):
    return mock.patch.object(ocr_import, "_requerir_pytesseract", return_value=fake)


class TestDetalleDeErrores(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(ocr_import, "_registrar")
        self.registros = patcher.start()
        self.addCleanup(patcher.stop)
        from PIL import Image

        self.img = Image.new("L", (10, 10))

    def test_si_no_carga_ningun_idioma_el_mensaje_trae_el_detalle_y_queda_en_el_log(self):
        error = RuntimeError("Error opening data file X/spa.traineddata Failed loading language 'spa'")
        fake = FakePytesseract([error, error])
        with con_fake(fake), self.assertRaises(ocr_import.TesseractNoDisponible) as ctx:
            ocr_import._extraer_palabras(self.img)
        self.assertIn("Detalle técnico:", str(ctx.exception))
        self.assertIn("Error opening data file", str(ctx.exception))
        textos = [c.args[0] for c in self.registros.call_args_list]
        self.assertEqual(len(textos), 2, textos)  # el fallo con español y el del idioma por defecto
        self.assertTrue(all("Error opening data file" in t for t in textos))

    def test_si_solo_falla_el_espanol_se_avisa_y_se_deja_rastro(self):
        fake = FakePytesseract([RuntimeError("no abre spa"), None])
        with con_fake(fake):
            ocr_import._extraer_palabras(self.img)
        self.assertTrue(ocr_import.hubo_fallback_idioma())
        self.assertEqual(fake.llamadas, ["spa", None])
        self.assertEqual(self.registros.call_count, 1)
        self.assertIn("no abre spa", self.registros.call_args.args[0])

    def test_si_anda_con_espanol_no_se_registra_nada(self):
        with con_fake(FakePytesseract()):
            ocr_import._extraer_palabras(self.img)
        self.assertFalse(ocr_import.hubo_fallback_idioma())
        self.registros.assert_not_called()


class TestAutoprueba(unittest.TestCase):
    def test_anda(self):
        with con_fake(FakePytesseract()):
            ok, detalle = ocr_import.autoprueba()
        self.assertTrue(ok, detalle)
        self.assertIn("spa", detalle)

    def test_falla_si_no_puede_leer_con_espanol_aunque_el_ingles_andaria(self):
        # La app cae en inglés sin avisar fuerte: la autoprueba tiene que ser estricta.
        fake = FakePytesseract([RuntimeError("Failed loading language 'spa'")])
        with con_fake(fake):
            ok, detalle = ocr_import.autoprueba()
        self.assertFalse(ok)
        self.assertIn("Failed loading language 'spa'", detalle)
        self.assertEqual(fake.llamadas, ["spa"])  # no reintenta con otro idioma

    def test_falla_si_no_esta_el_programa(self):
        fake = FakePytesseract([FakePytesseract.TesseractNotFoundError("tesseract is not installed")])
        with con_fake(fake):
            ok, detalle = ocr_import.autoprueba()
        self.assertFalse(ok)
        self.assertIn("tesseract is not installed", detalle)

    def test_falla_si_falta_pytesseract(self):
        with mock.patch.object(
            ocr_import, "_requerir_pytesseract", side_effect=ocr_import.TesseractNoDisponible("falta la librería")
        ):
            ok, detalle = ocr_import.autoprueba()
        self.assertFalse(ok)
        self.assertIn("falta la librería", detalle)


class TestAutopruebaDesdeElPrograma(unittest.TestCase):
    """`GestorClientes.exe --autoprueba-ocr archivo`: la usa el workflow de GitHub."""

    def setUp(self):
        import main

        self.main = main
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def correr(self, resultado):
        salida = self.dir / "salida.txt"
        with mock.patch.object(ocr_import, "autoprueba", return_value=resultado):
            codigo = self.main.autoprueba_ocr(["GestorClientes.exe", "--autoprueba-ocr", str(salida)])
        return codigo, salida.read_text(encoding="utf-8")

    def test_ok_sale_con_cero_y_lo_escribe(self):
        codigo, texto = self.correr((True, "todo bien"))
        self.assertEqual(codigo, 0)
        self.assertEqual(texto.splitlines(), ["OK", "todo bien"])

    def test_fallo_sale_con_uno_y_dice_por_que(self):
        codigo, texto = self.correr((False, "sin idiomas"))
        self.assertEqual(codigo, 1)
        self.assertEqual(texto.splitlines(), ["FALLO", "sin idiomas"])

    def test_si_la_autoprueba_revienta_sale_con_uno_igual(self):
        salida = self.dir / "salida.txt"
        with mock.patch.object(ocr_import, "autoprueba", side_effect=RuntimeError("boom")):
            codigo = self.main.autoprueba_ocr(["x", "--autoprueba-ocr", str(salida)])
        self.assertEqual(codigo, 1)
        self.assertIn("boom", salida.read_text(encoding="utf-8"))

    def test_no_abre_ventanas_ni_toca_la_base(self):
        with mock.patch.object(ocr_import, "autoprueba", return_value=(True, "x")), mock.patch.object(
            self.main.db, "init_db"
        ) as init_db, mock.patch.object(self.main, "App") as app:
            self.main.autoprueba_ocr(["x", "--autoprueba-ocr", str(self.dir / "s.txt")])
        init_db.assert_not_called()
        app.assert_not_called()


class TestTrabajoOcrEnLaApp(unittest.TestCase):
    """El método real de la ventana (App._trabajo_ocr), sin abrir ninguna ventana: se le pasa un
    "self" de mentira con las piezas que usa."""

    def setUp(self):
        from ui.app import App

        self.App = App
        self.eventos = []
        self.borradas = []
        yo = types.SimpleNamespace()
        yo._agendar_en_ui = lambda callback: callback()
        yo._on_ocr_error = lambda titulo, mensaje: self.eventos.append(("error", titulo, mensaje))
        yo._on_ocr_listo = lambda cands, fallback, fallidas=(): self.eventos.append(
            ("listo", [c.nombre for c in cands], fallback, list(fallidas))
        )
        yo._borrar_si_es_foto_pendiente = self.borradas.append
        self.yo = yo
        patcher = mock.patch.object(ocr_import, "_registrar")
        patcher.start()
        self.addCleanup(patcher.stop)

    def correr(self, paths, extraer):
        with mock.patch.object(ocr_import, "extraer_candidatos", extraer), mock.patch.object(
            ocr_import, "hubo_fallback_idioma", return_value=False
        ):
            self.App._trabajo_ocr(self.yo, paths)

    def test_con_una_foto_rota_se_muestran_las_demas_y_se_avisa_de_la_rota(self):
        def extraer(path):
            if path.endswith("rota.jpg"):
                raise ValueError("cannot identify image file")
            return [fila(path)]

        self.correr(["/x/a.jpg", "/x/rota.jpg", "/x/c.jpg"], extraer)
        (evento,) = self.eventos
        self.assertEqual(evento[0], "listo")
        self.assertEqual(evento[1], ["/x/a.jpg", "/x/c.jpg"])
        self.assertEqual([n for n, _ in evento[3]], ["rota.jpg"])
        self.assertEqual(self.borradas.count("/x/rota.jpg"), 2)  # ya se limpiaban 2 veces: inofensivo

    def test_si_ninguna_se_puede_leer_se_muestra_el_error_de_la_primera(self):
        def extraer(path):
            raise ValueError("archivo corrupto")

        self.correr(["/x/a.jpg", "/x/b.jpg"], extraer)
        (evento,) = self.eventos
        self.assertEqual(evento[:2], ("error", "Error al procesar la imagen"))
        self.assertIn("a.jpg", evento[2])
        self.assertIn("archivo corrupto", evento[2])
        self.assertIn("1 foto(s) más", evento[2])

    def test_con_una_sola_foto_rota_no_habla_de_otras(self):
        def extraer(path):
            raise ValueError("archivo corrupto")

        self.correr(["/x/a.jpg"], extraer)
        self.assertNotIn("más", self.eventos[0][2])

    def test_tesseract_sin_idiomas_va_como_error_de_tesseract(self):
        def extraer(path):
            raise ocr_import.TesseractNoDisponible("sin idiomas\n\nDetalle técnico: X")

        self.correr(["/x/a.jpg", "/x/b.jpg"], extraer)
        (evento,) = self.eventos
        self.assertEqual(evento[:2], ("error", "Tesseract no disponible"))
        self.assertIn("Detalle técnico: X", evento[2])

    def test_foto_sin_pacientes_abre_la_revision_vacia_como_siempre(self):
        self.correr(["/x/a.jpg"], lambda path: [])
        self.assertEqual(self.eventos, [("listo", [], False, [])])


def tesseract_real_con_espanol():
    if not shutil.which("tesseract"):
        return False
    try:
        import pytesseract

        return "spa" in pytesseract.get_languages(config="")
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(tesseract_real_con_espanol(), "no hay un Tesseract real con español instalado")
class TestAutopruebaConTesseractReal(unittest.TestCase):
    """Contra el programa de verdad (se saltea sola donde no hay uno). Es la prueba que sí
    detecta una instalación de idiomas rota; el workflow la repite con el .exe empaquetado."""

    def test_anda_con_la_instalacion_normal(self):
        with mock.patch.object(ocr_import, "_registrar"):
            ok, detalle = ocr_import.autoprueba()
        self.assertTrue(ok, detalle)

    def test_detecta_una_carpeta_de_idiomas_vacia(self):
        vacia = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, vacia, ignore_errors=True)
        previo = os.environ.get("TESSDATA_PREFIX")
        os.environ["TESSDATA_PREFIX"] = vacia
        try:
            ok, detalle = ocr_import.autoprueba()
        finally:
            if previo is None:
                os.environ.pop("TESSDATA_PREFIX", None)
            else:
                os.environ["TESSDATA_PREFIX"] = previo
        self.assertFalse(ok)
        self.assertIn("español", detalle)


if __name__ == "__main__":
    unittest.main()
