import time
import tkinter as tk

from PIL import ImageTk

# Cuánto esperamos a que el celular abra la página antes de mostrar la lista de cosas a revisar.
SEGUNDOS_ANTES_DE_AYUDA = 20

TEXTO_ESPERANDO = "Esperando que el celular abra la dirección…"
TEXTO_AYUDA = (
    "Todavía no llegó nada desde el celular. Revisá:\n"
    "• Que esté en el mismo WiFi que la PC (no en datos móviles ni red de invitados).\n"
    "• Que NO tenga una VPN activa (el ícono de llave arriba, junto al WiFi): apagala.\n"
    "• Escribí la dirección a mano en el navegador, en vez de escanear el QR."
)


def texto_estado(visitas: int, ultima_ip, segundos_esperando: float) -> str:
    """Qué mostrarle al usuario según si el celular ya llegó a la PC."""
    if visitas > 0:
        donde = f" ({ultima_ip})" if ultima_ip else ""
        return f"✓ El celular se conectó{donde}. Ya podés elegir o sacar la foto."
    if segundos_esperando >= SEGUNDOS_ANTES_DE_AYUDA:
        return TEXTO_AYUDA
    return TEXTO_ESPERANDO


class SubidaCelularPopup(tk.Toplevel):
    """Muestra el QR y la URL para subir una foto desde el celular. Cerrar esta ventana (X)
    NO apaga el servidor — solo el botón "Desactivar" lo hace, así el usuario puede cerrar el
    QR y seguir sacando/subiendo fotos sin tener que dejarlo abierto en pantalla."""

    def __init__(self, master, ip: str, puerto: int, on_desactivar, estado=None, reloj=time.monotonic):
        """`estado`: función que devuelve (cantidad_de_visitas, ultima_ip); si es None no se
        muestra el aviso de conexión. `reloj` se puede reemplazar en las pruebas."""
        super().__init__(master)
        self.on_desactivar = on_desactivar
        self._estado = estado
        self._reloj = reloj
        self._inicio = reloj()
        self._after_id = None

        self.title("Subir foto desde el celular")
        self.resizable(False, False)
        self.transient(master)

        url = f"http://{ip}:{puerto}"

        tk.Label(
            self,
            text="Escaneá este código con la cámara del celular\n(tiene que estar en el mismo WiFi):",
            justify="center",
        ).pack(padx=16, pady=(16, 8))

        import qrcode

        qr_img = qrcode.make(url).resize((260, 260))
        self._qr_photo = ImageTk.PhotoImage(qr_img)  # referencia guardada para que no se pierda por GC
        tk.Label(self, image=self._qr_photo).pack(padx=16, pady=8)

        url_var = tk.StringVar(value=url)
        entry = tk.Entry(self, textvariable=url_var, justify="center", state="readonly", width=30)
        entry.pack(padx=16, pady=(0, 4))
        tk.Label(self, text="(o escribí esa dirección en el navegador del celular a mano)", fg="gray30").pack(
            padx=16, pady=(0, 6)
        )
        tk.Label(
            self,
            text="Si en el celular se queda cargando: fijate que esté en el mismo WiFi que la PC "
            "(no en datos ni en la red de invitados) y que no tenga una VPN activa.",
            fg="gray30",
            wraplength=300,
            justify="center",
        ).pack(padx=16, pady=(0, 12))

        self.estado_label = tk.Label(self, text="", wraplength=300, justify="left", fg="gray20")
        if estado is not None:
            self.estado_label.pack(padx=16, pady=(0, 12))
            self._actualizar_estado()

        tk.Button(self, text="Desactivar", command=self._desactivar, width=16).pack(pady=(0, 16))
        self.protocol("WM_DELETE_WINDOW", self._cerrar)

    def _actualizar_estado(self):
        """Consulta cada segundo si el celular ya abrió la página y actualiza el aviso."""
        self._after_id = None
        try:
            visitas, ultima_ip = self._estado()
        except Exception:  # noqa: BLE001 - el aviso es secundario, nunca debe romper la ventana
            return
        espera = self._reloj() - self._inicio
        self.estado_label.configure(
            text=texto_estado(visitas, ultima_ip, espera),
            fg="#1b7a2f" if visitas > 0 else "gray20",
        )
        self._after_id = self.after(1000, self._actualizar_estado)

    def _cancelar_timer(self):
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _cerrar(self):
        self._cancelar_timer()
        self.destroy()

    def _desactivar(self):
        self._cancelar_timer()
        self.destroy()
        self.on_desactivar()
