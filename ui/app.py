import queue
import threading
import tkinter as tk

import customtkinter as ctk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import config
import db
import version
from fechas import formatear_fecha
from ui.actualizacion_popup import ActualizacionPopup
from ui.api_key_popup import ApiKeyPopup
from ui.backup_popup import BackupPopup
from ui.cliente_form import ClienteForm
from ui.estados import EstadosPopup
from ui.editar_lote_popup import EditarLotePopup
from ui.filtros import FiltrosPopup
from ui.ia_import_popup import IAImportPopup
from ui.mapeo_excel_popup import MapeoColumnasPopup
from ui.ocr_review_popup import OcrReviewPopup
from ui.restaurar_backup_local_popup import RestaurarBackupLocalPopup
from ui.seleccion_teclado import habilitar_shift_flechas
from ui import tema
from ui.resumen_import_popup import ResumenImportPopup
from ui.subida_celular_popup import SubidaCelularPopup


CHEQUEO_Z2_PRIMERO_MS = 60 * 1000
CHEQUEO_Z2_CADA_MS = 3 * 60 * 60 * 1000
CHEQUEO_Z2_REINTENTO_MS = 2 * 60 * 1000


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        # Visible siempre, sin depender de internet ni de entrar a ningún menú — antes la
        # única forma de saber qué versión tenía instalada una PC era abrir "Buscar
        # actualización" (que además necesita conexión), lo que hacía imposible confirmar a
        # distancia si un usuario estaba realmente corriendo la versión nueva después de una
        # actualización o instalación manual.
        self.title(f"Gestor de Contactos — v{version.__version__}")
        self.geometry("1180x640")
        tema.instalar_opciones(self)
        tema.aplicar_tema_ttk(self)
        self.configure(fg_color=tema.FONDO)
        self.minsize(760, 420)

        self.filtros: dict = {}
        self._estado_colores: dict[int, str] = {}
        self.busqueda_rapida = ""
        self._debounce_id = None

        # Estado de "subida por celular": None mientras está apagado.
        self.photo_server = None
        self.cola_fotos: "queue.Queue[str] | None" = None
        self.ocr_popup_activo = None
        self._subida_ip = None
        self._subida_puerto = None
        self._ocr_en_progreso = False

        self._build_menu()
        self._build_toolbar()
        self._build_table()
        self._refrescar()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if db.version_vieja_detectada():
            self.after(500, self._avisar_version_vieja)
        self.bind_all("<Control-a>", self._atajo_nuevo_cliente)
        # Con Bloq Mayús activado, Windows manda el evento como Control-A (mayúscula) en vez
        # de Control-a — el bind es case-sensitive, así que sin esto el atajo no respondía con
        # Bloq Mayús puesto (algo común en esta app, que fuerza nombres en mayúscula).
        self.bind_all("<Control-A>", self._atajo_nuevo_cliente)
        self._chequear_recordatorios()
        # Un minuto después de abrir (para no frenar el arranque) y después cada tanto.
        self.after(CHEQUEO_Z2_PRIMERO_MS, self._chequeo_z2_periodico)

    # ---------- chequeo periódico contra Z2 ----------

    def _chequeo_z2_periodico(self):
        """Baja la copia de Z2 en segundo plano y avisa si hay clientes de Z1 que ya están
        en Z2 y todavía no se le mostraron al usuario. Si Z2 no está configurado o no hay
        internet, no avisa nada y lo vuelve a intentar en el próximo turno."""
        self.after(CHEQUEO_Z2_CADA_MS, self._chequeo_z2_periodico)
        if not config.obtener_z2_read_url().strip():
            return

        def trabajo():
            import z2_sync

            try:
                z2_sync.sincronizar_copia_local()
            except Exception as exc:  # noqa: BLE001 - es un chequeo de fondo, no molesta
                db._log_diagnostico(f"chequeo periódico Z2: no se pudo sincronizar ({exc})")
                return
            try:
                self.after(0, self._avisar_nuevos_en_z2)
            except (tk.TclError, RuntimeError):
                pass  # la app se cerró mientras tanto

        threading.Thread(target=trabajo, daemon=True).start()

    def _actualizar_z2_manual(self):
        """Botón "Actualizar Z2": baja la copia de Z2 ahora mismo (sin esperar el chequeo de
        cada 3 horas), refresca la pestaña Z2 si está abierta y muestra los contactos de Z1
        que ya están en Z2, aunque ya se haya avisado hoy."""
        if not config.obtener_z2_read_url().strip():
            messagebox.showinfo(
                "Z2 sin configurar",
                "Primero configurá la conexión en Configuración > Integración con Z2.",
                parent=self,
            )
            return
        self.actualizar_z2_btn.configure(state="disabled", text="Actualizando...")

        def trabajo():
            import z2_sync

            try:
                z2_sync.sincronizar_copia_local()
                error = None
            except Exception as exc:  # noqa: BLE001 - se muestra al usuario
                error = str(exc)
            try:
                self.after(0, lambda: self._fin_actualizar_z2_manual(error))
            except (tk.TclError, RuntimeError):
                pass  # la app se cerró mientras tanto

        threading.Thread(target=trabajo, daemon=True).start()

    def _fin_actualizar_z2_manual(self, error):
        if not self.winfo_exists():
            return
        self.actualizar_z2_btn.configure(state="normal", text="Actualizar Z2")
        if error:
            messagebox.showerror(
                "No se pudo actualizar",
                f"No se pudo bajar las carpetas de Z2:\n\n{error}\n\n"
                "La copia que ya tenías quedó como estaba.",
                parent=self,
            )
            return
        pestana = getattr(self, "_pestana_z2", None)
        if pestana is not None and pestana.winfo_exists():
            pestana._cargar()
        nuevos = self._nuevos_en_z2()
        if not nuevos:
            messagebox.showinfo(
                "Z2 actualizado",
                "Se actualizó la copia de Z2. No hay contactos nuevos que ya estén en Z2.",
                parent=self,
            )
            return
        from ui.comparacion_z2_popup import ComparacionZ2Popup

        self._aviso_z2 = ComparacionZ2Popup(
            self, coincidencias=nuevos, titulo="Contactos que ya están en Z2", on_cambio=self._refrescar
        )
        config.agregar_z2_avisados([r["cliente"].id for r in nuevos])

    def _nuevos_en_z2(self) -> list[dict]:
        """Coincidencias con Z2 que todavía no se avisaron. Los que se trajeron de Z2 no
        cuentan: es obvio que están ahí."""
        avisados = config.obtener_z2_avisados()
        return [
            r for r in db.comparar_z1_con_z2()
            if r["cliente"].procedencia != "z2" and r["cliente"].id not in avisados
        ]

    def _avisar_nuevos_en_z2(self):
        if not self.winfo_exists():
            return
        # Una vez por día como mucho: los que aparezcan después quedan para el día siguiente
        # (no se marcan como avisados hasta que se muestran).
        hoy = date.today().isoformat()
        if config.obtener_z2_ultimo_aviso() == hoy:
            return
        nuevos = self._nuevos_en_z2()
        if not nuevos:
            return
        # No interrumpir: si hay otra ventana tomando el foco (por ejemplo cargando un
        # cliente) o el aviso anterior sigue abierto, se avisa un rato después.
        abierto = getattr(self, "_aviso_z2", None)
        if self.grab_current() is not None or (abierto is not None and abierto.winfo_exists()):
            self.after(CHEQUEO_Z2_REINTENTO_MS, self._avisar_nuevos_en_z2)
            return
        from ui.comparacion_z2_popup import ComparacionZ2Popup

        self._aviso_z2 = ComparacionZ2Popup(
            self, coincidencias=nuevos, titulo="Contactos que ya están en Z2", on_cambio=self._refrescar
        )
        config.agregar_z2_avisados([r["cliente"].id for r in nuevos])
        config.guardar_z2_ultimo_aviso(hoy)

    def _chequear_recordatorios(self):
        """A partir de las 8am, avisa una vez por día (por cliente) quién tiene recordatorio
        para hoy. Se revisa cada minuto (self.after) en vez de solo al abrir, para que si la
        app ya estaba abierta antes de las 8 el aviso salte igual sin tener que reabrirla."""
        self.after(60_000, self._chequear_recordatorios)
        ahora = datetime.now()
        if ahora.hour < 8:
            return
        hoy = date.today().isoformat()
        avisados = set(config.obtener_recordatorios_avisados_hoy(hoy))
        pendientes = [c for c in db.listar_recordatorios_de_hoy() if c.id not in avisados]
        if not pendientes:
            return
        nombres = "\n".join(f"• {c.nombre}" for c in pendientes)
        plural = "vienen hoy" if len(pendientes) > 1 else "viene hoy"
        messagebox.showinfo("Recordatorio", f"{nombres}\n\n{plural}.", parent=self)
        config.agregar_recordatorios_avisados_hoy(hoy, [c.id for c in pendientes])

    def _on_close(self):
        if self.photo_server is not None:
            try:
                self.photo_server.detener()
            except OSError:
                pass  # no bloqueamos el cierre de la app por un error al apagar el servidor
        if config.obtener_backup_automatico() and config.obtener_neon_connection_string():
            # Backup sincrónico a propósito acá: la ventana se está por cerrar de todos modos,
            # así que no hace falta un hilo aparte — solo que no bloquee más de unos segundos.
            import backup

            try:
                backup.hacer_backup_ahora()
            except Exception:  # noqa: BLE001 - nunca impedimos cerrar la app por esto
                pass
        self.destroy()

    # ---------- construcción de UI ----------

    def _build_menu(self):
        menubar = tk.Menu(self)
        config_menu = tk.Menu(menubar, tearoff=0)
        config_menu.add_command(label="Configurar IA", command=self._cambiar_api_key)
        config_menu.add_command(label="Backup en la nube (Neon)", command=self._abrir_backup)
        config_menu.add_command(
            label="Restaurar backup local (deshacer)", command=self._abrir_restaurar_local
        )
        config_menu.add_command(
            label="Integración con Z2 (carpetas ART)", command=self._abrir_integracion_z2
        )
        menubar.add_cascade(label="Configuración", menu=config_menu)

        # Los clientes que ya tienen carpeta ART en Z2. Es de SOLO CONSULTA: para ver
        # si alguien que tu pap está por cargar le es cliente y ya tiene carpeta, sin
        # tocar nada de Z2 ni de esta base.
        consulta_menu = tk.Menu(menubar, tearoff=0)
        consulta_menu.add_command(
            label="Contactos de Z2 (carpetas ART)", command=self._abrir_pestana_z2
        )
        consulta_menu.add_command(
            label="Importados de Z2", command=self._abrir_importados_z2
        )
        menubar.add_cascade(label="Consulta", menu=consulta_menu)

        ayuda_menu = tk.Menu(menubar, tearoff=0)
        ayuda_menu.add_command(label="Buscar actualización", command=self._buscar_actualizacion)
        ayuda_menu.add_command(label="Ver log de diagnóstico", command=self._ver_log_diagnostico)
        menubar.add_cascade(label="Ayuda", menu=ayuda_menu)

        self.config(menu=menubar)

    def _avisar_version_vieja(self):
        import version

        messagebox.showwarning(
            "Versión vieja del programa",
            f"Estás usando la v{version.__version__}, pero tus datos ya fueron usados por la "
            f"v{db.version_vieja_detectada()}. Esta versión vieja puede desordenar los estados "
            "de los contactos.\n\nCerrá el programa y abrí la versión más nueva "
            "(Ayuda → Buscar actualización, o descargá el .exe de nuevo).",
            parent=self,
        )

    def _abrir_backup(self):
        BackupPopup(self)

    def _abrir_restaurar_local(self):
        RestaurarBackupLocalPopup(self, on_restaurado=self._on_restaurado_local)

    def _abrir_integracion_z2(self):
        from ui.integracion_z2_popup import IntegracionZ2Popup

        IntegracionZ2Popup(self)

    def _abrir_importados_z2(self):
        from ui.pestana_importados_z2 import PestanaImportadosZ2

        existente = getattr(self, "_pestana_importados_z2", None)
        if existente is not None and existente.winfo_exists():
            existente.lift()
            existente._cargar()
            return
        self._pestana_importados_z2 = PestanaImportadosZ2(self)

    def _abrir_pestana_z2(self):
        """Abre la consulta de clientes de Z2. Si ya está abierta, la trae al frente
        en vez de acumular ventanas."""
        from ui.pestana_z2 import PestanaZ2

        existente = getattr(self, "_pestana_z2", None)
        if existente is not None and existente.winfo_exists():
            existente.lift()
            existente.focus_force()
            return

        # Traer un cliente lo carga en la base local, así que al terminar hay que
        # refrescar la tabla principal para que aparezca en la lista.
        self._pestana_z2 = PestanaZ2(self, on_cliente_traido=lambda _id: self._refrescar())

    def _on_restaurado_local(self):
        # Después de pisar clientes.db con un backup local, re-corremos init_db() para que
        # cualquier chequeo de esquema/migración quede consistente contra la versión de la
        # app que está corriendo ahora, igual que en un arranque normal.
        db.init_db()
        self._refrescar()

    def _ver_log_diagnostico(self):
        # Para poder pedirle este archivo a un usuario sin que tenga que navegar carpetas
        # ocultas de Windows (%APPDATA% no se ve por default en el Explorador) — un clic desde
        # acá alcanza para mandarlo por WhatsApp/mail.
        if not db.LOG_PATH.exists():
            messagebox.showinfo(
                "Sin log todavía", "Todavía no se generó ningún log de diagnóstico."
            )
            return
        import os

        if not hasattr(os, "startfile"):
            # os.startfile solo existe en Windows — en desarrollo sobre Linux/Mac mostramos
            # la ruta en vez de fallar.
            messagebox.showinfo("Log de diagnóstico", f"Archivo en:\n{db.LOG_PATH}")
            return
        try:
            os.startfile(db.LOG_PATH)  # abre con el editor de texto default de Windows
        except OSError as exc:
            messagebox.showerror("No se pudo abrir", f"No se pudo abrir el archivo:\n{exc}")

    def _cambiar_api_key(self):
        ApiKeyPopup(self)

    def _buscar_actualizacion(self):
        ActualizacionPopup(self)

    def _build_toolbar(self):
        # Fila 1: acciones sobre los contactos, a la derecha Z2 y exportar.
        barra = ctk.CTkFrame(self, fg_color=tema.PANEL, corner_radius=0)
        barra.pack(fill="x")
        fila1 = ctk.CTkFrame(barra, fg_color="transparent")
        fila1.pack(fill="x", padx=12, pady=(10, 6))
        tema.boton(fila1, "Nuevo contacto", self._nuevo_cliente, primario=True).pack(side="left", padx=(0, 6))
        for texto, comando in (
            ("Editar", self._editar_cliente),
            ("Editar seleccionados", self._editar_seleccionados),
            ("Imprimir seleccionados", self._imprimir),
            ("Estados", self._abrir_estados),
        ):
            tema.boton(fila1, texto, comando).pack(side="left", padx=3)
        tema.boton(fila1, "Borrar", self._borrar_cliente, peligro=True).pack(side="left", padx=3)
        tema.boton(fila1, "Exportar Excel", self._exportar_excel).pack(side="right", padx=3)
        tema.boton(fila1, "Exportar PDF", self._exportar_pdf).pack(side="right", padx=3)
        tema.boton(fila1, "Pestaña Z2", self._abrir_pestana_z2).pack(side="right", padx=3)
        self.actualizar_z2_btn = tema.boton(fila1, "Actualizar Z2", self._actualizar_z2_manual)
        self.actualizar_z2_btn.pack(side="right", padx=3)

        # Fila 2: búsqueda y filtros; a la derecha, las importaciones.
        fila2 = ctk.CTkFrame(barra, fg_color="transparent")
        fila2.pack(fill="x", padx=12, pady=(0, 10))
        self.busqueda_var = tk.StringVar()
        self.busqueda_var.trace_add("write", self._on_busqueda_tecla)
        ctk.CTkLabel(fila2, text="BUSCAR", font=tema.fuente(11, negrita=True), text_color=tema.APAGADO).pack(
            side="left", padx=(0, 8)
        )
        tema.campo(fila2, self.busqueda_var, ancho=260).pack(side="left")
        tema.boton(fila2, "✕", self._limpiar_busqueda, width=32).pack(side="left", padx=(4, 12))
        tema.boton(fila2, "Filtros", self._abrir_filtros).pack(side="left", padx=3)
        self.limpiar_filtro_btn = tema.boton(fila2, "Limpiar filtro", self._limpiar_filtro, state="disabled")
        self.limpiar_filtro_btn.pack(side="left", padx=3)
        # Empaquetados a la derecha en orden inverso al visual.
        for texto, comando in (
            ("Importar con IA", self._importar_ia),
            ("Importar por foto", self._importar_foto),
            ("Importar Excel", self._importar_excel),
        ):
            tema.boton(fila2, texto, comando).pack(side="right", padx=3)
        self.subida_btn = tema.boton(fila2, "Subida por celular", self._toggle_subida_celular)
        self.subida_btn.pack(side="right", padx=3)

        tk.Frame(self, height=1, bg=tema.LINEA).pack(fill="x")

        estado_frame = tk.Frame(self, bg=tema.FONDO)
        estado_frame.pack(fill="x", pady=(6, 4))
        self.filtros_label = tk.Label(
            estado_frame, text="", fg=tema.APAGADO, bg=tema.FONDO, anchor="w", padx=14,
            font=(tema.FAMILIA, 10),
        )
        self.filtros_label.pack(side="left", fill="x", expand=True)
        self.seleccion_label = tk.Label(
            estado_frame, text="", fg=tema.ACENTO_OSCURO, bg=tema.FONDO, anchor="e", padx=14,
            font=(tema.FAMILIA, 10, "bold"),
        )
        self.seleccion_label.pack(side="right")

    # Ancho mínimo y máximo (en píxeles) que puede tomar cada columna al autoajustarse al
    # contenido — sin mínimo, una columna con datos cortos queda ilegiblemente angosta; sin
    # máximo, una sola nota gigante estiraría esa columna a un tamaño absurdo. "notas" tiene un
    # techo más alto a propósito: es la razón por la que se pidió este autoajuste (antes se
    # cortaba con datos largos).
    ANCHOS_COLUMNA = {
        "nombre": (100, 320),
        "contacto": (90, 200),
        "estado": (80, 160),
        "fecha_alta": (90, 160),
        "fecha": (90, 180),
        "recomendado_por": (60, 200),
        "recordatorio": (90, 160),
        "notas": (120, 900),
    }

    def _build_table(self):
        cols = ("nombre", "contacto", "estado", "fecha_alta", "fecha", "recomendado_por", "recordatorio", "notas")
        frame = tk.Frame(self, bg=tema.FONDO)
        frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        # La barra horizontal se empaqueta ANTES que el contenedor de la tabla para que reserve
        # su espacio abajo del todo — el contenedor (fill="both", expand=True) ocupa el resto.
        hsb = ttk.Scrollbar(frame, orient="horizontal")
        hsb.pack(side="bottom", fill="x")

        tree_container = tk.Frame(frame, bg=tema.FONDO)
        tree_container.pack(fill="both", expand=True)

        self.tree = ttk.Treeview(tree_container, columns=cols, show="headings", selectmode="extended")
        self._encabezados_columna = {
            "nombre": "NOMBRE",
            "contacto": "TELÉFONO",
            "estado": "ESTADO",
            "fecha_alta": "ALTA",
            "fecha": "MODIFICACIÓN",
            "recomendado_por": "REC.",
            "recordatorio": "RECORDATORIO",
            "notas": "NOTAS",
        }
        # Clic en un encabezado ordena la tabla por esa columna (alfabético para texto, por
        # fecha para las de fecha); un segundo clic en el mismo invierte el orden. Pisa el
        # agrupado automático por estado mientras esté activo (ver _refrescar).
        self._orden_columna: str | None = None
        self._orden_ascendente = True
        for c, label in self._encabezados_columna.items():
            self.tree.heading(c, text=label, anchor="w", command=lambda col=c: self._ordenar_por_columna(col))
            self.tree.column(c, width=self.ANCHOS_COLUMNA[c][0], anchor="w", stretch=False)

        vsb = ttk.Scrollbar(tree_container, orient="vertical", command=self.tree.yview)
        hsb.configure(command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self._combo_estado_activo: ttk.Combobox | None = None
        self._ultima_celda = None  # (fila_iid, col_index) del último clic, para Ctrl+C
        self.tree.bind("<Button-1>", self._click_tabla)
        self.tree.bind("<Double-1>", self._doble_click_tabla)
        self.tree.bind("<Control-c>", self._copiar_celda)
        self.tree.bind("<<TreeviewSelect>>", self._actualizar_seleccion_label)
        habilitar_shift_flechas(self.tree)

    def _actualizar_seleccion_label(self, event=None):
        n = len(self.tree.selection())
        if n == 0:
            self.seleccion_label.config(text="")
        elif n == 1:
            self.seleccion_label.config(text="1 contacto seleccionado")
        else:
            self.seleccion_label.config(text=f"{n} contactos seleccionados")

    def _autoajustar_columnas(self, clientes):
        """Cada columna se ensancha para que entre el texto más largo que tenga (encabezado
        incluido), dentro de los límites de ANCHOS_COLUMNA — así una nota larga no se corta sin
        tener que agrandar todas las demás columnas a lo bestia."""
        import tkinter.font as tkfont

        # Se mide con la misma letra que usa la tabla (la del tema), no con la de Tk por
        # defecto: si no, una letra más ancha corta textos como "NO CONTESTA".
        fuente_tabla = ttk.Style(self).lookup("Treeview", "font")
        fuente = tkfont.Font(font=fuente_tabla) if fuente_tabla else tkfont.nametofont("TkDefaultFont")
        columnas = self.tree["columns"]
        atributo_por_columna = {
            "nombre": "nombre",
            "contacto": "contacto",
            "estado": "estado_nombre",
            "recomendado_por": "recomendado_por",
            "notas": "notas",
        }
        for col in columnas:
            minimo, maximo = self.ANCHOS_COLUMNA[col]
            ancho = fuente.measure(self._encabezados_columna[col]) + 24  # +padding del heading
            if col in atributo_por_columna:
                for c in clientes:
                    texto = getattr(c, atributo_por_columna[col]) or ""
                    primera_linea = texto.split("\n", 1)[0]  # el ancho no sigue saltos de línea
                    ancho = max(ancho, fuente.measure(primera_linea) + 16)
            elif col in ("fecha_alta", "fecha", "recordatorio"):
                ancho = max(ancho, fuente.measure("31/12/2026") + 16)
            self.tree.column(col, width=max(minimo, min(ancho, maximo)))

    # ---------- búsqueda rápida ----------

    def _on_busqueda_tecla(self, *_args):
        """Debounce: cada tecla cancela el after() pendiente y agenda uno nuevo. Si el usuario
        sigue tipeando, nunca llega a dispararse — recién consulta la DB 300ms después de la
        última tecla, no en cada una."""
        if self._debounce_id is not None:
            self.after_cancel(self._debounce_id)
        self._debounce_id = self.after(300, self._aplicar_busqueda_rapida)

    def _aplicar_busqueda_rapida(self):
        self._debounce_id = None
        self.busqueda_rapida = self.busqueda_var.get().strip()
        self._refrescar()

    def _limpiar_busqueda(self):
        """La cruz limpia y aplica al toque, sin esperar los 300ms del debounce — al vaciar
        el campo a mano no hace falta ese margen, el usuario ya terminó de decidir."""
        if self._debounce_id is not None:
            self.after_cancel(self._debounce_id)
            self._debounce_id = None
        self.busqueda_var.set("")
        self.busqueda_rapida = ""
        self._refrescar()

    # ---------- datos ----------

    def _refrescar(self):
        # La búsqueda rápida, si tiene texto, pisa el texto del popup de Filtros para esta
        # consulta (pero el estado/fecha del popup se siguen respetando). Si está vacía, se
        # vuelve a usar lo que haya quedado cargado en el popup.
        texto_efectivo = self.busqueda_rapida or self.filtros.get("texto")
        clientes = db.listar_clientes(
            estado_id=self.filtros.get("estado_id"),
            fecha_desde=self.filtros.get("fecha_desde"),
            fecha_hasta=self.filtros.get("fecha_hasta"),
            recomendado_por=self.filtros.get("recomendado_por"),
            alta_desde=self.filtros.get("alta_desde"),
            alta_hasta=self.filtros.get("alta_hasta"),
            con_recordatorio=self.filtros.get("con_recordatorio"),
            texto=texto_efectivo,
            agrupar_por_estado=self._hay_filtro_activo(),
        )
        if self._orden_columna:
            clientes = self._ordenar_clientes(clientes, self._orden_columna, self._orden_ascendente)
        self.tree.delete(*self.tree.get_children())
        for c in clientes:
            tag = f"estado_{c.estado_id}"
            self._estado_colores[c.estado_id] = c.estado_color
            self.tree.tag_configure(tag, background=self._suavizar(c.estado_color))
            self.tree.insert(
                "",
                "end",
                iid=str(c.id),
                values=(
                    c.nombre,
                    c.contacto,
                    c.estado_nombre,
                    formatear_fecha(c.fecha_alta),
                    formatear_fecha(c.fecha_actualizacion),
                    c.recomendado_por,
                    formatear_fecha(c.fecha_recordatorio) if c.fecha_recordatorio else "",
                    c.notas,
                ),
                tags=(tag,),
            )
        self._clientes_actuales = clientes
        self._autoajustar_columnas(clientes)
        self._actualizar_label_filtros()
        self._actualizar_seleccion_label()

    @staticmethod
    def _suavizar(hex_color: str) -> str:
        """Mezcla el color del estado con blanco para que el texto siga siendo legible."""
        hex_color = hex_color.lstrip("#")
        if len(hex_color) != 6:
            return "#ffffff"
        r, g, b = (int(hex_color[i : i + 2], 16) for i in (0, 2, 4))
        r, g, b = (int(v + (255 - v) * 0.55) for v in (r, g, b))
        return f"#{r:02x}{g:02x}{b:02x}"

    def _actualizar_label_filtros(self):
        partes = []
        if self.filtros.get("estado_nombre") and self.filtros["estado_nombre"] != "(Todos)":
            partes.append(f"Estado: {self.filtros['estado_nombre']}")
        if self.filtros.get("recomendado_por"):
            partes.append(f"Recomendado por: {self.filtros['recomendado_por']}")
        if self.filtros.get("alta_desde"):
            partes.append(f"Alta desde: {self.filtros['alta_desde']}")
        if self.filtros.get("alta_hasta"):
            partes.append(f"Alta hasta: {self.filtros['alta_hasta']}")
        if self.filtros.get("fecha_desde"):
            partes.append(f"Actualizado desde: {self.filtros['fecha_desde']}")
        if self.filtros.get("fecha_hasta"):
            partes.append(f"Actualizado hasta: {self.filtros['fecha_hasta']}")
        if self.filtros.get("con_recordatorio") is True:
            partes.append("Con recordatorio")
        elif self.filtros.get("con_recordatorio") is False:
            partes.append("Sin recordatorio")
        if self.filtros.get("texto"):
            partes.append(f"Texto: '{self.filtros['texto']}'")
        texto = "Filtros: " + " | ".join(partes) if partes else "Sin filtros aplicados"
        n = len(self._clientes_actuales)
        self.filtros_label.config(text=f"{texto}   ({n} {'contacto' if n == 1 else 'contactos'})")

    def _seleccion_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def _seleccion_ids(self) -> list[int]:
        return [int(i) for i in self.tree.selection()]

    # ---------- edición inline del estado ----------

    def _click_tabla(self, event):
        if self._combo_estado_activo is not None:
            self._combo_estado_activo.destroy()
            self._combo_estado_activo = None

        region = self.tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        columna = self.tree.identify_column(event.x)
        fila_iid = self.tree.identify_row(event.y)
        if not fila_iid:
            return
        col_index = int(columna.replace("#", "")) - 1
        self._ultima_celda = (fila_iid, col_index)  # recordado para Ctrl+C

        if self.tree["columns"][col_index] != "estado":
            return

        self._abrir_editor_estado_inline(fila_iid, columna)

    def _copiar_celda(self, event=None):
        """Ctrl+C copia al portapapeles el valor de la última celda clickeada (ej. para pegar
        un teléfono en WhatsApp o el dialer). No hay edición de celda por pegado — para
        modificar un dato se usa "Editar" (abre el formulario) como ya existía."""
        if not self._ultima_celda:
            return
        fila_iid, col_index = self._ultima_celda
        if not self.tree.exists(fila_iid):
            return
        valores = self.tree.item(fila_iid, "values")
        if col_index >= len(valores):
            return
        self.clipboard_clear()
        self.clipboard_append(str(valores[col_index]))

    def _doble_click_tabla(self, event):
        # Si el doble clic cae sobre la celda de estado, no abrimos el formulario completo:
        # el clic simple ya deja elegir el estado con el dropdown inline.
        columna = self.tree.identify_column(event.x)
        if columna:
            col_index = int(columna.replace("#", "")) - 1
            if self.tree["columns"][col_index] == "estado":
                return
        self._editar_cliente()

    def _abrir_editor_estado_inline(self, fila_iid: str, columna: str):
        bbox = self.tree.bbox(fila_iid, columna)
        if not bbox:
            return
        x, y, w, h = bbox

        cliente_id = int(fila_iid)
        cliente = next((c for c in self._clientes_actuales if c.id == cliente_id), None)
        if not cliente:
            return

        estados = db.listar_estados()
        var = tk.StringVar(value=cliente.estado_nombre)
        combo = ttk.Combobox(
            self.tree, textvariable=var, values=[e.nombre for e in estados], state="readonly"
        )
        combo.place(x=x, y=y, width=w, height=h)
        combo.focus_set()
        self._combo_estado_activo = combo

        def cerrar():
            combo.destroy()
            if self._combo_estado_activo is combo:
                self._combo_estado_activo = None

        def confirmar(event=None):
            nuevo_nombre = var.get()
            cerrar()
            nuevo_estado = next((e for e in estados if e.nombre == nuevo_nombre), None)
            if nuevo_estado and nuevo_estado.id != cliente.estado_id:
                db.cambiar_estado_cliente(cliente_id, nuevo_estado.id)
                self._refrescar()

        # OJO: NO bindear <FocusOut> acá para cerrar — abrir la lista desplegable del propio
        # combobox dispara un FocusOut transitorio (el foco pasa al popup de opciones), así
        # que destruir el widget en ese evento cierra el dropdown antes de que se llegue a ver
        # ninguna opción. El combo se cierra solo al elegir un valor, al tocar Escape, o al
        # hacer clic en otra celda de la tabla (que ya limpia cualquier combo abierto).
        combo.bind("<<ComboboxSelected>>", confirmar)
        combo.bind("<Escape>", lambda e: cerrar())

    # ---------- acciones ----------

    def _nuevo_cliente(self):
        ClienteForm(self, on_saved=self._refrescar)

    def _atajo_nuevo_cliente(self, event):
        # bind_all dispara esto en toda la app, incluidos los Entry/Text de cualquier ventana
        # (por ejemplo, el buscador o los campos del propio formulario de cliente) — Ctrl+A ahí
        # ya tiene su uso normal de Tkinter (ir al inicio de la línea), así que no lo pisamos.
        foco = self.focus_get()
        if isinstance(foco, (tk.Entry, tk.Text, ttk.Combobox)):
            return
        # bind_all también dispara con el foco en cualquier popup modal abierto (Estados,
        # Backup, Filtros, etc.) si el widget enfocado ahí no es un Entry/Text/Combobox (ej.
        # una Treeview o un Button) — sin este chequeo, se abría "Nuevo cliente" encima del
        # popup y le robaba el grab modal, dejándolo roto al cerrar el nuevo formulario.
        if foco is not None and foco.winfo_toplevel() is not self:
            return
        self._nuevo_cliente()
        return "break"

    def _editar_cliente(self):
        cliente_id = self._seleccion_id()
        if not cliente_id:
            messagebox.showinfo("Seleccionar", "Elegí un contacto para editar.")
            return
        cliente = next(c for c in self._clientes_actuales if c.id == cliente_id)
        ClienteForm(self, on_saved=self._refrescar, cliente=cliente)

    def _borrar_cliente(self):
        ids = self._seleccion_ids()
        if not ids:
            messagebox.showinfo("Seleccionar", "Elegí uno o más contactos para borrar.")
            return
        pregunta = (
            "¿Borrar el contacto seleccionado?"
            if len(ids) == 1
            else f"¿Borrar los {len(ids)} contactos seleccionados?"
        )
        if not messagebox.askyesno("Confirmar", pregunta):
            return
        for cliente_id in ids:
            db.eliminar_cliente(cliente_id)
        self._refrescar()

    def _abrir_filtros(self):
        FiltrosPopup(self, self.filtros, on_apply=self._aplicar_filtros)

    def _aplicar_filtros(self, filtros: dict):
        self.filtros = filtros
        self._refrescar()
        self._actualizar_boton_limpiar_filtro()

    def _limpiar_filtro(self):
        self.filtros = {}
        self._refrescar()
        self._actualizar_boton_limpiar_filtro()

    def _hay_filtro_popup_activo(self) -> bool:
        # "estado_nombre" vale "(Todos)" cuando en realidad no hay filtro de estado elegido —
        # se excluye acá para no dejar el botón habilitado sin que haya ningún filtro real.
        return any(
            valor not in (None, "", "(Todos)") for clave, valor in self.filtros.items()
            if clave != "estado_nombre"
        )

    def _hay_filtro_activo(self) -> bool:
        # Además del popup de Filtros, la búsqueda rápida también cuenta como "hay un filtro
        # puesto": buscar por nombre/teléfono igual puede traer varios estados mezclados.
        return self._hay_filtro_popup_activo() or bool(self.busqueda_rapida)

    def _actualizar_boton_limpiar_filtro(self):
        self.limpiar_filtro_btn.configure(state="normal" if self._hay_filtro_popup_activo() else "disabled")

    # ---------- ordenar al clickear un encabezado ----------

    _ATRIBUTO_POR_COLUMNA = {
        "nombre": "nombre",
        "contacto": "contacto",
        "estado": "estado_nombre",
        "fecha_alta": "fecha_alta",
        "fecha": "fecha_actualizacion",
        "recomendado_por": "recomendado_por",
        "recordatorio": "fecha_recordatorio",
        "notas": "notas",
    }

    def _ordenar_clientes(self, clientes: list, columna: str, ascendente: bool) -> list:
        atributo = self._ATRIBUTO_POR_COLUMNA[columna]
        return sorted(clientes, key=lambda c: (getattr(c, atributo) or "").lower(), reverse=not ascendente)

    def _ordenar_por_columna(self, columna: str):
        if self._orden_columna == columna:
            self._orden_ascendente = not self._orden_ascendente
        else:
            self._orden_columna = columna
            self._orden_ascendente = True
        self._actualizar_flechas_orden()
        self._refrescar()

    def _actualizar_flechas_orden(self):
        flecha = " ▲" if self._orden_ascendente else " ▼"
        for col, base in self._encabezados_columna.items():
            texto = base + flecha if col == self._orden_columna else base
            self.tree.heading(col, text=texto)

    def _abrir_estados(self):
        EstadosPopup(self, on_change=self._refrescar)

    def _exportar_excel(self):
        if not self._clientes_actuales:
            messagebox.showinfo("Sin datos", "No hay contactos para exportar en la vista actual.")
            return
        try:
            import excel_import
        except ImportError:
            messagebox.showerror(
                "Falta una dependencia",
                "Para exportar a Excel hace falta instalar openpyxl:\n\npip install openpyxl",
            )
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")], initialfile="contactos.xlsx"
        )
        if not path:
            return
        try:
            excel_import.exportar_excel(path, self._clientes_actuales)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Error al exportar", str(exc))
            return
        messagebox.showinfo("Exportado", f"Se exportaron {len(self._clientes_actuales)} contactos.")

    def _exportar_pdf(self):
        """PDF con solo nombre y teléfono. Igual que "Imprimir seleccionados": si hay contactos
        seleccionados salen esos; si no hay ninguno, todos los de la vista actual."""
        ids_seleccionados = set(self._seleccion_ids())
        if ids_seleccionados:
            clientes = [c for c in self._clientes_actuales if c.id in ids_seleccionados]
        else:
            clientes = self._clientes_actuales

        if not clientes:
            messagebox.showinfo("Sin datos", "No hay contactos para exportar en la vista actual.")
            return

        path = filedialog.asksaveasfilename(
            defaultextension=".pdf", filetypes=[("PDF", "*.pdf")], initialfile="contactos.pdf"
        )
        if not path:
            return
        try:
            import pdf_export

            pdf_export.exportar_pdf(path, clientes)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Error al exportar", str(exc))
            return
        messagebox.showinfo("Exportado", f"Se exportaron {len(clientes)} contactos a PDF.")

    def _imprimir(self):
        ids_seleccionados = set(self._seleccion_ids())
        if ids_seleccionados:
            clientes = [c for c in self._clientes_actuales if c.id in ids_seleccionados]
        else:
            clientes = self._clientes_actuales

        if not clientes:
            messagebox.showinfo("Sin datos", "No hay contactos para imprimir en la vista actual.")
            return

        try:
            import impresion

            impresion.imprimir_clientes(clientes)
        except Exception as exc:  # noqa: BLE001 - no crashear si falla abrir el navegador
            messagebox.showerror("Error al generar la vista de impresión", str(exc))

    def _editar_seleccionados(self):
        ids_seleccionados = set(self._seleccion_ids())
        if not ids_seleccionados:
            messagebox.showinfo("Seleccionar", "Elegí uno o más contactos para editar.")
            return
        clientes = [c for c in self._clientes_actuales if c.id in ids_seleccionados]
        EditarLotePopup(self, clientes, on_guardado=self._refrescar)

    # ---------- Import Excel ----------

    def _importar_excel(self):
        try:
            import excel_import
        except ImportError:
            messagebox.showerror(
                "Falta una dependencia",
                "Para importar Excel hace falta instalar openpyxl:\n\npip install openpyxl",
            )
            return

        path = filedialog.askopenfilename(filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        try:
            headers = excel_import.leer_headers(path)
        except Exception as exc:  # noqa: BLE001 - no crashear ante un .xlsx corrupto/inválido
            messagebox.showerror("Error al leer el Excel", str(exc))
            return
        if not headers:
            messagebox.showwarning(
                "Excel vacío", "El archivo no tiene encabezados en la primera fila."
            )
            return

        MapeoColumnasPopup(self, headers, on_confirmar=lambda mapeo: self._procesar_excel(path, mapeo))

    def _procesar_excel(self, path: str, mapeo: dict):
        import excel_import

        try:
            filas = excel_import.parsear_filas(path, mapeo)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Error al importar", str(exc))
            return

        resultado = db.procesar_lote(filas)
        self._refrescar()
        ResumenImportPopup(self, resultado, on_cerrar=self._refrescar)

    # ---------- Import por foto (OCR) ----------

    def _importar_foto(self):
        try:
            import ocr_import  # noqa: F401 - solo para chequear que la dependencia está
        except ImportError:
            messagebox.showerror(
                "Falta una dependencia",
                "Para importar por foto hace falta instalar pytesseract y Pillow:\n\n"
                "pip install pytesseract Pillow",
            )
            return

        paths = filedialog.askopenfilenames(
            filetypes=[("Imágenes", "*.jpg *.jpeg *.png"), ("Todos los archivos", "*.*")]
        )
        if not paths:
            return

        self._procesar_foto_ocr(list(paths))

    def _procesar_foto_ocr(self, paths):
        """Corre el OCR sobre una foto (en un hilo aparte, para no congelar la ventana mientras
        Tesseract procesa la imagen) y abre la tabla de revisión al terminar. Se usa tanto para
        el botón manual como para las fotos que llegan por la subida desde el celular."""
        if self._ocr_en_progreso or self.ocr_popup_activo is not None:
            # El botón manual no se deshabilita mientras corre el OCR, así que un segundo clic
            # (o una segunda foto del celular llegando casi al mismo tiempo) podría pisar la
            # que ya se está procesando. También cubrimos el caso de que ya haya una tabla de
            # revisión abierta sin confirmar: antes solo se chequeaba _ocr_en_progreso, así que
            # el botón manual podía abrir una SEGUNDA revisión mientras la primera seguía sin
            # cerrar, pisando la referencia en self.ocr_popup_activo (la cola de fotos del
            # celular, más abajo, ya hacía bien este chequeo).
            messagebox.showinfo(
                "Procesando", "Ya hay una foto en proceso o pendiente de revisión, esperá a que termine."
            )
            return
        if isinstance(paths, str):
            paths = [paths]
        self._ocr_en_progreso = True
        threading.Thread(target=self._trabajo_ocr, args=(paths,), daemon=True).start()

    def _trabajo_ocr(self, paths):
        import ocr_import

        try:
            try:
                # Varias fotos: se leen una tras otra y van a una sola tabla de revisión. Una
                # foto que falla no tira las demás (ver ocr_import.extraer_varias); las fotos
                # temporales de la subida por celular se borran a medida que se terminan.
                resultado = ocr_import.extraer_varias(
                    paths, despues_de_cada=self._borrar_si_es_foto_pendiente
                )
            except ocr_import.TesseractNoDisponible as exc:
                # Python borra `exc` al salir del except (aunque el return ya se haya
                # ejecutado) — como self.after difiere la lambda, hay que copiar el texto a
                # una variable normal antes, si no explota con NameError cuando Tkinter la
                # ejecuta más tarde.
                mensaje = str(exc)
                self._agendar_en_ui(lambda: self._on_ocr_error("Tesseract no disponible", mensaje))
                return
            except Exception as exc:  # noqa: BLE001 - no crashear ante una imagen rara
                mensaje = str(exc)
                self._agendar_en_ui(lambda: self._on_ocr_error("Error al procesar la imagen", mensaje))
                return
            if not resultado.candidatos and resultado.fallidas:
                # Ninguna foto se pudo leer: se muestra el motivo (con una sola foto es el de esa).
                nombre, motivo = resultado.fallidas[0]
                mensaje = f"{nombre}: {motivo}"
                if len(resultado.fallidas) > 1:
                    mensaje += f"\n\n(Y {len(resultado.fallidas) - 1} foto(s) más que tampoco se pudieron leer.)"
                self._agendar_en_ui(lambda: self._on_ocr_error("Error al procesar la imagen", mensaje))
                return
            self._agendar_en_ui(
                lambda: self._on_ocr_listo(
                    resultado.candidatos, resultado.hubo_fallback_idioma, resultado.fallidas
                )
            )
        finally:
            for path in paths:
                self._borrar_si_es_foto_pendiente(path)

    def _agendar_en_ui(self, callback):
        """self.after(0, callback), pero sin reventar si la ventana ya se cerró mientras el
        OCR corría en el hilo de fondo (ej. Tesseract tarda unos segundos en una foto grande y
        el usuario cierra la app antes de que termine) — self.after() en una ventana ya
        destruida lanza desde este hilo daemon, sin ningún try/except arriba que lo atrape."""
        try:
            self.after(0, callback)
        except (RuntimeError, tk.TclError):
            pass

    def _borrar_si_es_foto_pendiente(self, path: str):
        """Las fotos que llegan por "Subida por celular" quedan en una carpeta interna de la
        app (config.carpeta_fotos_pendientes()) solo como paso intermedio hasta que el OCR las
        procesa — una vez procesadas ya no hacen falta, y sin borrarlas se acumulan ahí para
        siempre. NO tocamos fotos elegidas a mano con "Importar por foto" (vienen de un
        filedialog): esas son archivos del usuario en su propia carpeta, no nuestros para
        borrar."""
        try:
            p = Path(path)
            if p.parent == config.carpeta_fotos_pendientes():
                p.unlink(missing_ok=True)
        except OSError:
            pass

    def _on_ocr_error(self, titulo: str, mensaje: str):
        self._ocr_en_progreso = False
        if not self.winfo_exists():
            return  # la ventana se cerró mientras el OCR corría en el hilo de fondo
        messagebox.showerror(titulo, mensaje)

    def _on_ocr_listo(self, candidatos, hubo_fallback_idioma: bool, fallidas=()):
        self._ocr_en_progreso = False
        if not self.winfo_exists():
            return  # la ventana se cerró mientras el OCR corría en el hilo de fondo

        if fallidas:
            detalle = "\n".join(
                f"- {nombre}: {(motivo.splitlines() or ['error desconocido'])[0]}" for nombre, motivo in fallidas
            )
            messagebox.showwarning(
                "Algunas fotos no se pudieron leer",
                f"Se leyeron las demás, pero estas fallaron:\n\n{detalle}\n\n"
                "Podés volver a importar solo esas más tarde.",
            )

        if hubo_fallback_idioma:
            messagebox.showwarning(
                "No se pudo usar español",
                "No se pudo cargar el idioma español para leer la foto y se usó inglés en su "
                "lugar, así que los resultados van a ser mucho peores de lo normal. Revisá "
                "los datos con más cuidado antes de confirmar, o probá reinstalar/actualizar "
                "la app.",
            )

        self.ocr_popup_activo = OcrReviewPopup(
            self,
            candidatos,
            on_confirmar=self._procesar_ocr,
            on_cerrar=self._limpiar_ocr_popup_activo,
        )

    def _limpiar_ocr_popup_activo(self):
        self.ocr_popup_activo = None

    def _procesar_ocr(self, filas):
        resultado = db.procesar_lote(filas)
        self._refrescar()
        ResumenImportPopup(self, resultado, on_cerrar=self._refrescar)

    # ---------- Import con IA ----------

    def _importar_ia(self):
        try:
            import ia_import  # noqa: F401 - solo para chequear que la dependencia está
        except ImportError:
            messagebox.showerror(
                "Falta una dependencia",
                "Para importar con IA hace falta instalar anthropic:\n\npip install anthropic",
            )
            return
        IAImportPopup(self, on_resultado=self._on_resultado_ia)

    def _on_resultado_ia(self, candidatos):
        self.ocr_popup_activo = OcrReviewPopup(
            self,
            candidatos,
            on_confirmar=self._procesar_ocr,
            on_cerrar=self._limpiar_ocr_popup_activo,
        )

    # ---------- Subida de fotos desde el celular ----------

    def _toggle_subida_celular(self):
        if self.photo_server is not None:
            # ya está activo: reabre el QR por si el usuario cerró el popup sin desactivar
            SubidaCelularPopup(
                self,
                self._subida_ip,
                self._subida_puerto,
                on_desactivar=self._desactivar_subida_celular,
                estado=self.photo_server.visitas.estado,
            )
            return

        try:
            import photo_server
        except ImportError:
            messagebox.showerror(
                "Falta una dependencia",
                "Para esto hace falta instalar qrcode:\n\npip install qrcode",
            )
            return

        self._asegurar_permiso_firewall()

        self.cola_fotos = queue.Queue()
        servidor = photo_server.PhotoServer(config.carpeta_fotos_pendientes(), self.cola_fotos)
        try:
            ip, puerto = servidor.iniciar()
        except OSError as exc:
            messagebox.showerror(
                "No se pudo activar",
                f"No se pudo levantar el servidor local:\n{exc}\n\n"
                "Podés seguir usando 'Importar por foto' manualmente.",
            )
            return

        self.photo_server = servidor
        self._subida_ip, self._subida_puerto = ip, puerto
        self.subida_btn.configure(text="SUBIDA POR CELULAR (ACTIVA)")

        SubidaCelularPopup(
            self, ip, puerto, on_desactivar=self._desactivar_subida_celular, estado=servidor.visitas.estado
        )
        self._revisar_cola_fotos()

    def _asegurar_permiso_firewall(self):
        """En Windows, deja armado el permiso del firewall para que el celular pueda conectarse
        en cualquier WiFi (ver firewall_windows.py). Pregunta una vez por sesión."""
        import firewall_windows
        import photo_server

        if not firewall_windows.aplica() or getattr(self, "_firewall_preguntado", False):
            return
        if firewall_windows.regla_existe():
            photo_server._registrar("subida por celular: la regla del firewall ya existía")
            return
        self._firewall_preguntado = True
        photo_server._registrar("subida por celular: falta la regla del firewall, se le pregunta al usuario")
        if not messagebox.askyesno(
            "Permiso de Windows",
            "Para que el celular pueda conectarse en cualquier WiFi (no solo en el del "
            "estudio), Windows tiene que darle permiso al programa en el firewall.\n\n"
            "Si tocás Sí, Windows te va a mostrar un cartel pidiendo confirmación. "
            "Se hace una sola vez.\n\n¿Configurarlo ahora?",
        ):
            return
        if firewall_windows.configurar():
            photo_server._registrar("subida por celular: regla del firewall creada")
        else:
            photo_server._registrar("subida por celular: la regla del firewall NO se creó (cancelado o falló)")
            messagebox.showwarning(
                "Sin permiso del firewall",
                "No se pudo configurar el permiso (¿se canceló el cartel de Windows?).\n\n"
                "La subida por celular se activa igual, pero en algunas redes puede quedarse "
                "cargando. Se puede volver a intentar la próxima vez que abras el programa.",
            )

    def _desactivar_subida_celular(self):
        if self.photo_server is not None:
            self.photo_server.detener()
        self.photo_server = None
        self.cola_fotos = None
        self.subida_btn.configure(text="SUBIDA POR CELULAR")

    def _revisar_cola_fotos(self):
        if self.cola_fotos is not None and self.ocr_popup_activo is None and not self._ocr_en_progreso:
            try:
                path_foto = self.cola_fotos.get_nowait()
            except queue.Empty:
                path_foto = None
            if path_foto is not None:
                self._procesar_foto_ocr(path_foto)

        if self.photo_server is not None:
            self.after(500, self._revisar_cola_fotos)
