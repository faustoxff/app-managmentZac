import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

import db
from ui.app import App


def autoprueba_ocr(args: list[str]) -> int:
    """`GestorClientes.exe --autoprueba-ocr [archivo]`: comprueba que el OCR del programa puede
    leer (corre Tesseract de verdad) y sale con código 0 si anda o 1 si no, SIN abrir ninguna
    ventana ni tocar la base de datos. El resultado se escribe en `archivo` (el .exe es "sin
    consola", no tiene dónde imprimir). Lo usa el workflow de GitHub después de generar el .exe:
    si el OCR empaquetado no puede leer, el build falla y no se publica nada."""
    destino = None
    i = args.index("--autoprueba-ocr") + 1
    if i < len(args) and not args[i].startswith("--"):
        destino = Path(args[i])
    try:
        import ocr_import

        ok, detalle = ocr_import.autoprueba()
    except Exception as exc:  # noqa: BLE001 - la autoprueba nunca debe quedar colgada ni sin resultado
        ok, detalle = False, f"La autoprueba falló sin controlar: {exc!r}"
    texto = ("OK" if ok else "FALLO") + "\n" + detalle + "\n"
    if destino is not None:
        try:
            destino.write_text(texto, encoding="utf-8")
        except OSError:
            pass
    else:
        print(texto)
    return 0 if ok else 1


def main():
    try:
        db.init_db()
    except Exception as exc:  # noqa: BLE001 - una DB corrupta/bloqueada no debe crashear con
        # un traceback crudo al arrancar: en este punto todavía no existe ninguna ventana de
        # Tkinter, así que armamos una mínima solo para poder mostrar el messagebox.
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "Error al iniciar",
            f"No se pudo abrir la base de datos:\n{exc}",
        )
        root.destroy()
        return

    app = App()
    app.mainloop()


if __name__ == "__main__":
    if "--autoprueba-ocr" in sys.argv:
        sys.exit(autoprueba_ocr(sys.argv))
    main()
