"""
launcher.py - Lanzador de escritorio para FactuPsyware.

Replica el comportamiento de iniciar_facturacion.bat / iniciar_facturacion_produccion.bat
pero como un .exe standalone (compilado con PyInstaller) para poder tener un icono
de escritorio en vez de un .bat.

Uso: FactuPsyware.exe -> levanta el servidor y abre el navegador.

La eleccion de autorizar una factura en PRUEBA (homologacion) o REAL
(produccion) ya no se fija al arrancar: se elige por factura, en la
propia pantalla de la factura al emitir (ver facturas/views.py:emitir).

IMPORTANTE sobre rutas: este script se ejecuta tanto como .py (dev) como
congelado dentro de un .exe con PyInstaller. En ambos casos BASE_DIR debe
apuntar a la carpeta del proyecto (donde estan manage.py, venv/, config/).
Nunca se pasa un archivo como cwd/argumento de directorio a subprocess:
siempre se resuelve con pathlib y se valida con .is_dir() / .exists()
antes de usarlo, para evitar el WinError 267 (NotADirectoryError) que
rompia la version anterior del launcher.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if getattr(sys, "frozen", False):
    # Ejecutando como .exe: el proyecto vive en la misma carpeta que el .exe.
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

def _es_ruta_de_red(ruta):
    """True si el proyecto vive en una carpeta de red (NAS, recurso
    compartido): ruta UNC (\\\\servidor\\recurso) o unidad mapeada (Z:)."""
    texto = str(ruta)
    if texto.startswith("\\\\"):
        return True
    try:
        import ctypes

        raiz = os.path.splitdrive(texto)[0] + "\\"
        DRIVE_REMOTE = 4
        return ctypes.windll.kernel32.GetDriveTypeW(raiz) == DRIVE_REMOTE
    except Exception:
        return False


EN_RED = _es_ruta_de_red(BASE_DIR)

# Carpeta propia de ESTA computadora (no del NAS) para lo que no se puede
# compartir entre PCs: el venv y un log de respaldo del lanzador.
DATOS_LOCALES = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "FactuPsyware"

if EN_RED:
    # Un venv NO sirve dentro de un NAS: pyvenv.cfg guarda la ruta absoluta
    # del Python de la PC que lo creo, asi que en otra PC queda roto; y
    # recrearlo (~9000 archivos) sobre la red es lentisimo y falla por
    # archivos bloqueados. Cada PC usa su propio venv local; el NAS solo
    # guarda el proyecto y la base de datos. El sufijo separa copias
    # distintas del proyecto que usen la misma PC.
    import hashlib

    _sufijo = hashlib.sha1(str(BASE_DIR).lower().encode("utf-8")).hexdigest()[:8]
    VENV_DIR = DATOS_LOCALES / f"venv-{_sufijo}"
else:
    VENV_DIR = BASE_DIR / "venv"
VENV_PYTHON = VENV_DIR / "Scripts" / "python.exe"
VENV_PYTHONW = VENV_DIR / "Scripts" / "pythonw.exe"
VENV_PIP_MARKER = VENV_DIR / ".deps_ok"
REQUIREMENTS = BASE_DIR / "config" / "requirements.txt"
MANAGE_PY = BASE_DIR / "manage.py"
LOGS_DIR = BASE_DIR / "logs"


def _abrir_log_lanzador():
    """Log del propio lanzador (logs/launcher.log). Si logs/ no se puede
    escribir (NAS sin permisos), cae a la carpeta local de la PC. Asi
    siempre queda un rastro de por que no arranco."""
    for carpeta in (LOGS_DIR, DATOS_LOCALES):
        try:
            carpeta.mkdir(parents=True, exist_ok=True)
            return open(carpeta / "launcher.log", "a", encoding="utf-8")
        except OSError:
            continue
    return None


_LOG_LANZADOR = _abrir_log_lanzador()


def log(mensaje):
    if _LOG_LANZADOR is None:
        return
    try:
        _LOG_LANZADOR.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {mensaje}\n")
        _LOG_LANZADOR.flush()
    except OSError:
        pass


def pausar_y_salir(codigo=1):
    log(f"Saliendo con codigo {codigo}")
    try:
        input("\nPresione Enter para salir . . . ")
    except EOFError:
        time.sleep(60)  # sin consola interactiva: al menos dar tiempo a leer el error
    sys.exit(codigo)


# Puerto fijo, distinto al de Django (8000), para el mini servidor que le
# informa a static/inicio.html en que paso va el arranque (venv, dependencias,
# migraciones, servidor) mientras Django todavia no esta levantado.
PUERTO_ESTADO = 8765
ESTADO_ACTUAL = {"mensaje": "Iniciando…"}


class _EstadoHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/estado":
            self.send_response(404)
            self.end_headers()
            return
        cuerpo = json.dumps(ESTADO_ACTUAL).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, format, *args):
        pass  # no ensuciar la consola con el log de cada request de polling


def iniciar_servidor_estado():
    """Levanta en un hilo aparte un mini servidor HTTP local que expone el
    paso actual del arranque, para que static/inicio.html lo muestre en la
    web en vez de que el usuario tenga que mirar la consola."""
    try:
        servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO_ESTADO), _EstadoHandler)
    except OSError:
        return None  # puerto ocupado: la pantalla de inicio seguira mostrando su mensaje por defecto
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    return servidor


def set_estado(mensaje):
    ESTADO_ACTUAL["mensaje"] = mensaje
    print(mensaje)
    log(mensaje)


def error(*lineas):
    """Muestra un error en un recuadro, lo deja en el log y espera Enter."""
    print()
    print("=" * 60)
    for linea in lineas:
        print(linea)
        log(f"  ! {linea}")
    print("=" * 60)
    pausar_y_salir(1)


def encontrar_python_sistema():
    """Busca un Python instalado en el sistema (py launcher o python en PATH)."""
    for candidato in ("py", "python"):
        try:
            r = subprocess.run(
                [candidato, "--version"],
                cwd=str(BASE_DIR),
                capture_output=True,
                timeout=10,
            )
            if r.returncode == 0:
                return candidato
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def matar_procesos_colgados():
    for nombre in ("pythonw.exe", "python.exe"):
        subprocess.run(
            ["taskkill", "/f", "/im", nombre],
            capture_output=True,
        )


def venv_funciona():
    if not VENV_PYTHON.is_file():
        return False
    if not (VENV_DIR / "Scripts" / "pip.exe").is_file():
        return False
    try:
        r = subprocess.run(
            [str(VENV_PYTHON), "-c", "import django"],
            cwd=str(BASE_DIR),
            capture_output=True,
            timeout=15,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def recrear_venv(py_launcher):
    set_estado("Preparando el entorno por primera vez… puede tardar uno o dos minutos.")
    time.sleep(1)

    if VENV_DIR.exists():
        import shutil

        try:
            shutil.rmtree(VENV_DIR)
        except OSError:
            pass

    if VENV_DIR.exists():
        error(
            f'ERROR: no se pudo borrar la carpeta "{VENV_DIR}" (acceso denegado).',
            "Cerra cualquier ventana de Facturacion o Python abierta",
            "y volve a intentar.",
        )

    VENV_DIR.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([py_launcher, "-m", "venv", str(VENV_DIR)], cwd=str(BASE_DIR))
    if r.returncode != 0 or not VENV_PYTHON.is_file():
        error("ERROR: no se pudo crear el entorno virtual. Revisa que Python este bien instalado.")

    if VENV_PIP_MARKER.exists():
        VENV_PIP_MARKER.unlink()


def instalar_dependencias_si_hace_falta():
    need_install = False
    if not VENV_PIP_MARKER.exists():
        need_install = True
    else:
        actual = REQUIREMENTS.read_bytes()
        marcado = VENV_PIP_MARKER.read_bytes()
        if actual != marcado:
            need_install = True

    if not need_install:
        return

    set_estado("Instalando dependencias necesarias…")
    subprocess.run([str(VENV_PYTHON), "-m", "pip", "install", "--upgrade", "pip", "-q"], cwd=str(BASE_DIR))
    r = subprocess.run(
        [str(VENV_PYTHON), "-m", "pip", "install", "-r", str(REQUIREMENTS), "-q"],
        cwd=str(BASE_DIR),
    )
    if r.returncode != 0:
        error("ERROR: fallo la instalacion de dependencias. Revisa tu conexion a internet.")

    VENV_PIP_MARKER.write_bytes(REQUIREMENTS.read_bytes())
    set_estado("Dependencias instaladas correctamente.")


def aplicar_migraciones_si_hace_falta():
    r = subprocess.run(
        [str(VENV_PYTHON), str(MANAGE_PY), "migrate", "--check"],
        cwd=str(BASE_DIR),
        capture_output=True,
    )
    if r.returncode != 0:
        set_estado("Actualizando la base de datos…")
        r = subprocess.run(
            [str(VENV_PYTHON), str(MANAGE_PY), "migrate"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            errors="replace",
        )
        print(r.stdout)
        if r.returncode != 0:
            error("ERROR: no se pudo actualizar la base de datos.", *(r.stderr or "").strip().splitlines()[-15:])


def resetear_password_admin():
    """Para 'Resetear password admin.bat': usa el mismo venv que el
    lanzador (que en un NAS vive en la PC, no en la carpeta del proyecto)."""
    subprocess.run([str(VENV_PYTHON), str(MANAGE_PY), "changepassword", "admin"], cwd=str(BASE_DIR))
    pausar_y_salir(0)


def asegurar_permisos_restringidos(ruta):
    """Restringe una carpeta o archivo sensible (claves privadas de AFIP,
    SECRET_KEY, db.sqlite3) a solo el usuario actual, usando ACLs reales de
    Windows -- os.chmod no tiene efecto en NTFS. No es fatal si falla (por
    ejemplo, en una unidad de red que no soporte ACLs).

    Para una carpeta hacen falta DOS pasadas de icacls, no una: los flags
    de herencia (OI)(CI) solo son validos en el permiso de un contenedor
    (para que los archivos NUEVOS los hereden). Si se aplican con /T a los
    archivos YA existentes dentro de la carpeta -- como hacia la version
    anterior, todo en un solo comando -- icacls genera una ACE invalida en
    cada archivo y el resultado es una ACL VACIA: sin ningun permiso, ni
    siquiera para el dueno. Eso rompio certificados/ en produccion (todos
    los .crt/.key/.json quedaron con "Permission denied"). Por eso: una
    pasada para la carpeta (con herencia, sin /T) y otra para el contenido
    existente (con /T, sin los flags de contenedor)."""
    if not ruta.exists():
        return
    if EN_RED:
        # En un NAS los permisos los maneja el propio NAS: icacls con un
        # usuario local de Windows puede dejar los archivos sin acceso.
        return
    usuario = os.environ.get("USERNAME", "")
    if not usuario:
        return
    if ruta.is_dir():
        subprocess.run(
            ["icacls", str(ruta), "/inheritance:r", "/grant:r", f"{usuario}:(OI)(CI)F"],
            capture_output=True,
        )
        subprocess.run(
            ["icacls", str(ruta), "/grant:r", f"{usuario}:F", "/T"],
            capture_output=True,
        )
    else:
        subprocess.run(
            ["icacls", str(ruta), "/inheritance:r", "/grant:r", f"{usuario}:F"],
            capture_output=True,
        )


def advertir_si_carpeta_sincronizada():
    """Las claves privadas de AFIP no deberian vivir en una carpeta que se
    sincroniza a la nube (OneDrive, Google Drive, Dropbox): un backup en la
    nube comprometido filtra la clave de produccion. Solo advierte, no
    bloquea el arranque."""
    ruta_str = str(BASE_DIR).lower()
    marcadores = ("onedrive", "google drive", "dropbox", "icloud")
    if any(m in ruta_str for m in marcadores):
        print()
        print("=" * 60)
        print("ADVERTENCIA: la carpeta del proyecto parece estar dentro de")
        print("una carpeta sincronizada a la nube (OneDrive/Drive/Dropbox).")
        print("Las claves privadas de AFIP en certificados/ se subirian a")
        print("la nube junto con el resto de la carpeta. Se recomienda mover")
        print("el proyecto fuera de esa carpeta.")
        print("=" * 60)
        print()


def levantar_servidor():
    set_estado("Iniciando el servidor…")
    LOGS_DIR.mkdir(exist_ok=True)

    log_path = LOGS_DIR / "server.log"
    with open(log_path, "wb") as archivo_log:
        # 127.0.0.1: solo acepta conexiones desde esta misma PC. Antes era
        # 0.0.0.0 (LAN completa) para poder abrir la app desde el celular,
        # pero sin HTTPS por delante el login y la cookie de sesion viajaban
        # sin cifrar por la WiFi -- revisado 2026-08-15, ver security-review.md
        # hallazgo A1. Si hace falta volver a abrir el acceso desde otros
        # dispositivos, hay que ponerle TLS delante primero.
        proceso = subprocess.Popen(
            [str(VENV_PYTHONW), str(MANAGE_PY), "runserver", "127.0.0.1:8000"],
            cwd=str(BASE_DIR),
            stdout=archivo_log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )

    set_estado("Conectando con el servidor…")
    respondio = False
    intentos = 0
    while intentos < 60:
        try:
            resp = urllib.request.urlopen("http://127.0.0.1:8000/", timeout=1)
            if resp.status < 500:
                respondio = True
                break
        except Exception:
            pass
        if proceso.poll() is not None:
            break  # el servidor ya murio: no tiene sentido seguir esperando
        intentos += 1
        time.sleep(1)

    if not respondio:
        # Antes la ventana se cerraba igual y el usuario no veia nada.
        try:
            detalle = log_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            detalle = ""
        ultimas = detalle.splitlines()[-15:] if detalle else ["(el servidor no dejo ningun mensaje)"]
        error(
            "ERROR: el servidor no arranco.",
            f"Detalle completo en: {log_path}",
            "",
            *ultimas,
        )

    set_estado("Listo. Esta ventana se puede cerrar.")
    # Antes había un time.sleep(3) decorativo acá: la pantalla de inicio ya
    # se redirige sola por polling (abrir_pantalla_inicio), así que no hacía
    # falta retener el arranque 3 segundos más.


def abrir_pantalla_inicio():
    """Abre la pantalla de carga (static/inicio.html) apenas arranca el
    .exe, para que el usuario vea algo enseguida en vez de una consola en
    blanco mientras se prepara el entorno (venv, dependencias, migraciones).
    La propia pagina hace polling al servidor y se redirige sola en cuanto
    Django responde, asi que no hace falta abrir el navegador de nuevo
    despues."""
    pantalla = BASE_DIR / "static" / "inicio.html"
    if pantalla.is_file():
        webbrowser.open(pantalla.resolve().as_uri())


def main():
    log(f"--- Inicio. Carpeta: {BASE_DIR} | en red: {EN_RED} | venv: {VENV_DIR}")
    if not MANAGE_PY.is_file():
        error(
            "ERROR: no se encontro manage.py junto al ejecutable.",
            f"Se esperaba en: {MANAGE_PY}",
            "Este .exe debe estar en la raiz del proyecto FactuPsyware.",
        )

    resetear = "--resetear-password" in sys.argv[1:]

    if EN_RED:
        print(f"Proyecto en carpeta de red. Entorno de Python local en: {VENV_DIR}")
    advertir_si_carpeta_sincronizada()

    if not resetear:
        iniciar_servidor_estado()
        abrir_pantalla_inicio()
        matar_procesos_colgados()

    if not venv_funciona():
        # encontrar_python_sistema() solo hace falta para reconstruir el venv:
        # se busca acá adentro, no antes, para no pagar ese subprocess (~200-400ms)
        # en el 99% de los arranques donde el venv ya esta bien.
        py_launcher = encontrar_python_sistema()
        if py_launcher is None:
            error(
                "ERROR: No se encontro Python instalado en esta computadora.",
                "Instalalo desde https://www.python.org/downloads/",
                '(marcar la casilla "Add Python to PATH" durante la instalacion)',
                "y volve a ejecutar este archivo.",
            )
        recrear_venv(py_launcher)

    instalar_dependencias_si_hace_falta()
    if resetear:
        resetear_password_admin()
    aplicar_migraciones_si_hace_falta()
    asegurar_permisos_restringidos(BASE_DIR / "certificados")
    asegurar_permisos_restringidos(BASE_DIR / "secret_key.txt")
    asegurar_permisos_restringidos(BASE_DIR / "db.sqlite3")
    levantar_servidor()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
    except Exception as exc:
        import traceback

        log(traceback.format_exc())
        error(f"ERROR inesperado: {exc}")
