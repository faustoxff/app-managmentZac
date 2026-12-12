"""Fotos giradas. Los celulares guardan la foto "de costado" con una etiqueta EXIF que dice cómo
girarla; si no se aplica, el OCR lee la planilla de costado y devuelve basura ("IS IS", "ES SS",
filas sin teléfono). Además, si la etiqueta falta, la página se endereza probando orientaciones."""
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

import ocr_import  # noqa: E402


def imagen_asimetrica():
    """Blanca con un cuadrado negro arriba a la izquierda: se nota si quedó girada."""
    img = Image.new("L", (60, 40), 255)
    ImageDraw.Draw(img).rectangle((0, 0, 5, 5), fill=0)
    return img


def arriba_a_la_izquierda(img):
    return img.getpixel((1, 1)) == 0 and img.size == (60, 40)


class TestOrientacionExif(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        patcher = mock.patch.object(ocr_import, "_registrar")
        self.registros = patcher.start()
        self.addCleanup(patcher.stop)

    def guardar(self, img, etiqueta):
        ruta = self.dir / "foto.png"  # PNG: sin pérdida, así se puede comparar pixel a pixel
        exif = Image.Exif()
        if etiqueta is not None:
            exif[0x0112] = etiqueta
        img.save(ruta, exif=exif)
        return ruta

    def test_aplica_la_etiqueta_del_celular(self):
        original = imagen_asimetrica()
        # Cómo queda guardada la foto según la etiqueta: 6 = hay que girarla 90° en sentido horario
        # para verla derecha, 8 = antihorario, 3 = 180°.
        casos = {
            6: original.transpose(Image.ROTATE_90),
            8: original.transpose(Image.ROTATE_270),
            3: original.transpose(Image.ROTATE_180),
        }
        for etiqueta, guardada in casos.items():
            with self.subTest(etiqueta=etiqueta):
                ruta = self.guardar(guardada, etiqueta)
                derecha = ocr_import._aplicar_orientacion_exif(Image.open(ruta))
                self.assertTrue(arriba_a_la_izquierda(derecha.convert("L")))
        self.registros.assert_called()  # deja constancia en el log

    def test_sin_etiqueta_o_etiqueta_normal_no_toca_nada(self):
        for etiqueta in (None, 1):
            with self.subTest(etiqueta=etiqueta):
                ruta = self.guardar(imagen_asimetrica(), etiqueta)
                self.registros.reset_mock()
                derecha = ocr_import._aplicar_orientacion_exif(Image.open(ruta))
                self.assertTrue(arriba_a_la_izquierda(derecha.convert("L")))
                self.registros.assert_not_called()

    def test_preprocesar_aplica_la_etiqueta_antes_de_todo(self):
        ruta = self.guardar(imagen_asimetrica().transpose(Image.ROTATE_90), 6)
        vista = {}

        def espiar(img):
            vista["img"] = img.copy()
            return img

        with mock.patch.object(ocr_import, "_enderezar_pagina", espiar), mock.patch.object(
            ocr_import, "_deskew", lambda img: img
        ):
            ocr_import.preprocesar_imagen(str(ruta))
        self.assertTrue(arriba_a_la_izquierda(vista["img"]))


class TestEnderezarPagina(unittest.TestCase):
    """Con un "puntaje" simulado: sólo la página con el cuadrado arriba a la izquierda lee bien."""

    def setUp(self):
        self.llamadas = 0
        patcher = mock.patch.object(ocr_import, "_registrar")
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(ocr_import, "_requerir_pytesseract", return_value=object())
        patcher.start()
        self.addCleanup(patcher.stop)

    def con_puntaje(self, funcion):
        def puntaje(_pytesseract, img):
            self.llamadas += 1
            return funcion(img)

        return mock.patch.object(ocr_import, "_palabras_seguras", puntaje)

    def test_una_pagina_derecha_no_se_prueba_de_mas(self):
        with self.con_puntaje(lambda img: 40 if arriba_a_la_izquierda(img) else 0):
            r = ocr_import._enderezar_pagina(imagen_asimetrica())
        self.assertTrue(arriba_a_la_izquierda(r))
        self.assertEqual(self.llamadas, 1)  # el caso normal no paga las otras 3 lecturas

    def test_endereza_90_180_270(self):
        for grados in (90, 180, 270):
            with self.subTest(grados=grados), self.con_puntaje(
                lambda img: 40 if arriba_a_la_izquierda(img) else 0
            ):
                girada = imagen_asimetrica().rotate(grados, expand=True, fillcolor=255)
                self.assertFalse(arriba_a_la_izquierda(girada))
                self.assertTrue(arriba_a_la_izquierda(ocr_import._enderezar_pagina(girada)))

    def test_una_pagina_con_poco_texto_no_se_gira(self):
        # Poco texto en cualquier orientación: no hay evidencia, se deja como está.
        original = imagen_asimetrica()
        with self.con_puntaje(lambda img: 3):
            r = ocr_import._enderezar_pagina(original)
        self.assertIs(r, original)

    def test_una_mejora_chica_no_alcanza_para_girar(self):
        # Lee 12 palabras así como está; girada lee 15: no es una mejora clara (hace falta el doble).
        original = imagen_asimetrica()
        with self.con_puntaje(lambda img: 12 if arriba_a_la_izquierda(img) else 15):
            r = ocr_import._enderezar_pagina(original)
        self.assertIs(r, original)

    def test_si_tesseract_falla_deja_la_foto_como_esta(self):
        original = imagen_asimetrica()

        def falla(_pytesseract, img):
            raise RuntimeError("tesseract no anda")

        with mock.patch.object(ocr_import, "_palabras_seguras", falla):
            self.assertIs(ocr_import._enderezar_pagina(original), original)

    def test_si_falta_tesseract_deja_la_foto_como_esta(self):
        original = imagen_asimetrica()
        with mock.patch.object(
            ocr_import, "_requerir_pytesseract", side_effect=ocr_import.TesseractNoDisponible("falta")
        ):
            self.assertIs(ocr_import._enderezar_pagina(original), original)


class TestPalabrasSeguras(unittest.TestCase):
    def test_cuenta_solo_palabras_de_3_letras_con_confianza_alta(self):
        class Fake:
            Output = type("O", (), {"DICT": "dict"})

            def image_to_data(self, img, **kw):
                return {
                    "text": ["GARCIA", "JU", "2235551234", "PEDRO", "", "LOPEZ", "ROTO"],
                    "conf": ["96", "95", "96", "40", "-1", "70.5", "abc"],
                }

        # GARCIA (96) y LOPEZ (70.5) cuentan; JU es muy corta, el teléfono no tiene letras,
        # PEDRO tiene confianza baja, y los vacíos o ilegibles se ignoran.
        self.assertEqual(ocr_import._palabras_seguras(Fake(), Image.new("L", (10, 10))), 2)


def tesseract_real_con_espanol():
    if not shutil.which("tesseract"):
        return False
    try:
        import pytesseract

        return "spa" in pytesseract.get_languages(config="")
    except Exception:  # noqa: BLE001
        return False


def planilla_de_prueba():
    """Una página de texto inventado, parecida a una planilla de turnos."""
    try:
        fuente = ImageFont.load_default(size=30)
    except TypeError:  # Pillow viejo: no hay fuente escalable
        return None
    img = Image.new("L", (1100, 700), 255)
    d = ImageDraw.Draw(img)
    d.text((40, 20), "TURNOS ASIGNADOS Profesional PRUEBA", font=fuente, fill=0)
    filas = [
        ("GARCIA JUAN PEDRO", "2235551234"),
        ("LOPEZ MARIA ELENA", "2234447788"),
        ("FERNANDEZ CARLOS ALBERTO", "2236669900"),
        ("MARTINEZ ANA LAURA", "2231112233"),
        ("RODRIGUEZ PABLO DANIEL", "2238889911"),
        ("SANCHEZ LUCIA BEATRIZ", "2237773344"),
    ]
    for i, (nombre, tel) in enumerate(filas):
        d.text((40, 110 + i * 90), nombre, font=fuente, fill=0)
        d.text((700, 110 + i * 90), tel, font=fuente, fill=0)
    return img, filas


@unittest.skipUnless(tesseract_real_con_espanol(), "no hay un Tesseract real con español instalado")
class TestFotosGiradasConTesseractReal(unittest.TestCase):
    """De punta a punta contra el programa de verdad: la misma planilla derecha, de costado con
    etiqueta de celular, y girada sin etiqueta tiene que dar los mismos pacientes."""

    @classmethod
    def setUpClass(cls):
        armada = planilla_de_prueba()
        if armada is None:
            raise unittest.SkipTest("Pillow sin fuente escalable")
        cls.pagina, cls.filas = armada
        cls.dir = pathlib.Path(tempfile.mkdtemp())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def setUp(self):
        patcher = mock.patch.object(ocr_import, "_registrar")
        patcher.start()
        self.addCleanup(patcher.stop)

    def leer(self, img, etiqueta=None, nombre="foto"):
        ruta = self.dir / f"{nombre}.jpg"
        exif = Image.Exif()
        if etiqueta is not None:
            exif[0x0112] = etiqueta
        img.convert("RGB").save(ruta, "JPEG", quality=92, exif=exif)
        return {(c.nombre, c.contacto) for c in ocr_import.extraer_candidatos(str(ruta))}

    def assert_lee_la_planilla(self, leidos):
        for nombre, tel in self.filas:
            self.assertIn((nombre, tel), leidos, f"no leyó {nombre} {tel}")

    def test_derecha(self):
        self.assert_lee_la_planilla(self.leer(self.pagina, nombre="derecha"))

    def test_de_costado_con_etiqueta_de_celular(self):
        # Píxeles girados 90° antihorario + etiqueta 6 ("girar 90° horario"): la foto de un celular.
        girada = self.pagina.rotate(90, expand=True, fillcolor=255)
        self.assert_lee_la_planilla(self.leer(girada, etiqueta=6, nombre="exif6"))

    def test_sin_etiqueta_girada_90_180_270(self):
        for grados in (90, 180, 270):
            with self.subTest(grados=grados):
                girada = self.pagina.rotate(grados, expand=True, fillcolor=255)
                self.assert_lee_la_planilla(self.leer(girada, nombre=f"sin_{grados}"))


if __name__ == "__main__":
    unittest.main()
