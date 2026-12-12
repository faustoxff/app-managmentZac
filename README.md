# Gestor de Clientes (local, Windows)

App de escritorio local para seguimiento de clientes. Sin servidor, sin internet, todo en SQLite.

## Stack
- Python 3 + Tkinter (stdlib, sin dependencias extra)
- SQLite (`sqlite3`, stdlib)
- openpyxl (importar Excel), pytesseract + Pillow (importar por foto/OCR) y qrcode (subida
  desde el celular)
- Servidor para la subida desde el celular con `http.server`/`socketserver` (stdlib, sin
  Flask ni nada externo)
- Empaquetable a `.exe` con PyInstaller

## Correr en desarrollo

```bash
pip install -r requirements.txt
python main.py
```

El core de la app (CRUD, filtros) solo necesita Tkinter y sqlite3, que son parte de
Python estándar. Las dependencias de `requirements.txt` son para importar desde Excel/foto y
para generar el `.exe`; si no se instalan, esos botones muestran un aviso claro en vez de
romper el resto de la app.

## Importar por foto (OCR) — Tesseract

**El `.exe` de Windows generado por GitHub Actions ya trae Tesseract-OCR empaquetado adentro**
(con el idioma español incluido) — no hace falta instalar nada aparte para usar "Importar por
foto" ni "Subida por celular" con ese ejecutable. Ver `.github/workflows/build.yml`
(`choco install tesseract` + `--add-data` de PyInstaller) y `ocr_import.py`
(`_configurar_tesseract_embebido`), que detecta automáticamente si está corriendo empaquetado
y usa ese Tesseract en vez de buscar uno en el sistema.

**Autoprueba del OCR.** `GestorClientes.exe --autoprueba-ocr resultado.txt` corre Tesseract de
verdad (sin abrir la ventana ni tocar la base de datos), escribe `OK` o `FALLO` + el motivo en
`resultado.txt` y sale con código 0 o 1. El workflow de GitHub la corre sobre el `.exe` recién
generado: si el OCR empaquetado no puede leer, **el build falla y no se publica nada** (ya pasó
una vez que se publicó un `.exe` cuyo OCR no podía abrir ningún idioma). También sirve para
revisar a mano una PC donde "Importar por foto" falla. Cuando el OCR falla, el motivo técnico
queda en `diagnostico.log` (Ayuda → Ver log de diagnóstico).

Esto solo aplica al `.exe` ya compilado. Corriendo en modo desarrollo (`python main.py`) sigue
haciendo falta **Tesseract-OCR** instalado en el sistema (es un programa aparte, no una
librería de Python):

- Windows: descargar el instalador desde https://github.com/UB-Mannheim/tesseract/wiki y
  marcar la opción de agregarlo al PATH durante la instalación (o agregarlo a mano después).
- Si Tesseract no está instalado, el botón "Importar por foto" muestra un mensaje claro con
  este mismo link, en vez de romper la app.

Para mejor reconocimiento en español, instalar también el paquete de idioma `spa` de Tesseract
(el instalador de Windows lo ofrece como opción). Si no está disponible, la app cae
automáticamente al idioma por defecto.

## Subida de fotos desde el celular

El botón "Subida por celular" levanta un servidor HTTP local (solo en la red WiFi, no expuesto
a internet) y muestra un código QR. Escaneándolo desde el celular (misma red que la PC) se abre
una página simple para elegir/sacar una foto y subirla; al llegar, la app la procesa con el
mismo OCR de "Importar por foto" automáticamente, sin tocar nada más en la PC.

- Se activa bajo demanda (no hay ningún puerto abierto si no se usa el botón).
- Si Windows Firewall pregunta la primera vez que se activa, hay que permitir el acceso para
  que el celular pueda conectarse.
- Si no se puede levantar el servidor (puerto ocupado, sin permisos), la app avisa y sigue
  funcionando normal — "Importar por foto" con selector de archivo manual sigue disponible.
- El botón "Desactivar" (dentro del popup del QR) cierra el servidor; también se cierra solo
  al cerrar la app.

## Integración con Z2 (carpetas ART)

Z2 es el Gestor de Carpetas ART (web, React + Express + Neon). Al dar de alta un cliente,
Z1 le consulta si esa persona ya tiene una carpeta allá, y si aparece, avisa en el mismo panel
lateral de coincidencias — con una columna "Origen" para distinguir `Local` de `Z2`.

La dirección es **Z1 → Z2**, y no al revés, por una razón concreta: Z2 es una web que está
siempre levantada; Z1 es un `.exe` de escritorio que puede estar apagado. Si fuera Z2 el que
empujara el aviso, se perdería cada vez que la PC no está prendida.

- Z1 **solo lee** de Z2. Nunca escribe ni borra nada de la base del otro programa.
- La normalización (mayúsculas, sin tildes, teléfono solo dígitos) vive **solo en Z2**, en su
  `server/integracion.js`. Z1 manda el texto crudo del formulario a propósito: si pre-normalizara
  acá, los dos lados podrían divergir sin que nada lo indique.
- Es a prueba de caídas: si Z2 está apagado, sin internet, con la URL mal puesta o devolviendo
  cualquier cosa, `integracion_z2.buscar_coincidencias()` devuelve lista vacía y Z1 sigue
  funcionando exactamente igual. La integración suma información, nunca puede romper la app.
- La consulta va en un hilo aparte, con timeout de 3s. Es una búsqueda EN VIVO (cada tecla con
  un debounce de 300ms): consultarla en el hilo de la UI congelaría la ventana, y un timeout
  largo dejaría respuestas viejas tapando las nuevas. Cada respuesta se descarta si mientras
  tanto se tipeó algo más nuevo.

Configuración: **Configuración → Integración con Z2**. Se pone la URL base de Z2 y el
`INTEGRATION_TOKEN` de su `.env`; quedan guardados en el `config.json` de la app, no en el
repo. Con "Probar conexión" se verifica sin tener que cargar un cliente de prueba. Si lo dejás
vacío, la integración queda apagada.

## Dónde se guarda la base de datos

- Windows: `%APPDATA%\GestorClientes\clientes.db`
- Linux/Mac (para desarrollo): `~/.local/share/GestorClientes/clientes.db`

Se crea automáticamente al primer inicio, tanto corriendo `python main.py` como desde el `.exe`
empaquetado (ver `config.py`). No depende del directorio del ejecutable, así que funciona bien
con `--onefile` (que usa un directorio temporal efímero para extraer el código).

## Generar el .exe (en Windows)

```bash
pip install -r requirements.txt
pyinstaller --onefile --windowed --name GestorClientes main.py
```

El ejecutable queda en `dist/GestorClientes.exe`. No necesita Python instalado en la máquina destino.

### Generar el .exe sin tener Windows (GitHub Actions)

PyInstaller no hace cross-compile: un build corrido en Linux genera un binario de Linux, no un
`.exe`. El workflow en `.github/workflows/build.yml` resuelve esto compilando en runners de
GitHub (Windows y Linux) cada vez que se hace push a `main`, o manualmente desde la pestaña
"Actions" del repo ("Run workflow").

Los ejecutables generados quedan como *artifacts* de esa ejecución (pestaña Actions → el run
correspondiente → sección Artifacts), listos para descargar sin necesitar Windows en la máquina
local.

### Publicar una nueva versión (GitHub Release)

Además de compilar en cada push a `main`, el workflow crea automáticamente una **GitHub
Release** cuando se pushea un tag con formato `vX.Y.Z`, con el `.exe` adjunto como asset:

```bash
git tag v1.1.0
git push origin v1.1.0
```

Eso es lo que consulta la función de auto-actualización de la app (`updater.py`, menú
Ayuda → "Buscar actualización"): compara `version.__version__` contra el tag de la última
release. Al pushear un tag nuevo, acordate de subir también `version.__version__` en
`version.py` a ese mismo número — si no, la app no va a detectar la actualización como más
nueva.

### Auto-actualización — requiere permisos de escritura en su propia carpeta

El `.exe` se reemplaza a sí mismo al actualizar (descarga la versión nueva y usa un script
`.bat` temporal para hacer el reemplazo, ya que un `.exe` no puede sobrescribirse mientras
sigue corriendo). Para que esto funcione, la carpeta donde vive `GestorClientes.exe` necesita
permisos de escritura para el usuario normal de Windows.

**Evitar instalarlo en `C:\Program Files\`** (ahí Windows exige permisos de administrador para
escribir, y la actualización va a fallar silenciosamente en el paso de reemplazo). Se
recomienda dejarlo en una carpeta de usuario normal — el Escritorio, Documentos, o una carpeta
propia como `C:\Users\<usuario>\GestorClientes\` — igual que ya se hace con los datos de la
app, que viven en `%APPDATA%\GestorClientes\` en vez de junto al ejecutable.

Si la actualización falla por permisos, la app se lo va a decir en un mensaje de error en vez
de romperse — pero de todos modos, correr desde una carpeta de usuario evita el problema
directamente.

## Funcionalidad

- Alta, edición, borrado y cambio de estado de clientes.
- Estados configurables (nombre y color) desde el botón "Estados".
- Filtros por estado, rango de fechas y texto libre (nombre/notas/recomendado por).
- Los nombres se guardan siempre en MAYÚSCULA (alta manual, edición, y todas las
  importaciones), incluso mientras se escribe en el formulario.
- **Validación de duplicados**: al cargar un cliente (a mano, o vía Excel/foto), si ya existe
  uno con el mismo teléfono (normalizado) o el mismo nombre (sin importar mayúsculas/tildes),
  se avisa antes de cargar — sin bloquear, se puede ver el existente o cargar igual.
- **Aviso de coincidencias mientras se carga**: al dar de alta un cliente nuevo, una ventanita
  al costado del formulario va mostrando, a medida que se tipea, los clientes que ya están
  cargados y se parecen. Busca por teléfono (exacto) y por nombre (contenido: tipeando "JOSE"
  ya avisa que existe "JOSE GARCIA"). No frena la escritura ni se lleva el foco del campo, y
  doble clic en una fila abre el cliente existente. Igual al completar el nombre, sigue
  apareciendo el aviso modal de confirmación al apretar Guardar. Si está configurada la
  integración con Z2, el mismo panel incluye las carpetas del otro programa (ver arriba).
- **Importar Excel** (`.xlsx`): deja mapear qué columna del archivo corresponde a cada campo
  (nombre, contacto, estado, notas), y recuerda el último mapeo usado para no repetirlo con
  archivos del mismo formato. Al final muestra cuántos se cargaron OK, cuántos son posibles
  duplicados (revisables uno por uno) y cuántos fallaron por datos faltantes.
- **Importar por foto**: extrae nombre y teléfono de una foto de planilla de turnos vía OCR
  local (sin internet, sin APIs pagas). Muestra una tabla editable para corregir lo detectado
  antes de confirmar la carga. Ver la sección de instalación de Tesseract más arriba.
- **Subida por celular**: sacá la foto directo desde el teléfono (mismo WiFi, sin cables ni
  apps) y se procesa sola con el mismo OCR. Ver sección dedicada más arriba.
- **Auto-actualización** (menú Ayuda → "Buscar actualización"): consulta si hay una versión
  más nueva publicada en GitHub Releases y, si el usuario confirma, descarga y reemplaza el
  `.exe` sola. Ver la sección de "Auto-actualización" más arriba sobre dónde instalarla.
