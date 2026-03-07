#!/usr/bin/env python3
"""
sync_images.py
==============
Escanea un directorio origen (y subdirectorios), comprime las imagenes y las
copia en un directorio destino. En ejecuciones posteriores solo procesa las
imagenes nuevas o modificadas (detectado via SHA256).

Dependencias:
    pip install Pillow pillow-heif piexif

Uso (Windows):
    python sync_images.py
    python sync_images.py --source "C:\\Fotos" --dest "C:\\OneDrive\\Fotos"
    python sync_images.py --flat          # todo al directorio raiz destino
    python sync_images.py --dry-run       # simula sin escribir nada
"""

import argparse
import hashlib
import json
import logging
import os
import sys
from pathlib import Path
import concurrent.futures

from PIL import Image, ExifTags

# =============================================================================
# CONFIGURACION  <- edita aqui tus preferencias
# =============================================================================

CONFIG = {
    # Directorios (pueden sobreescribirse con argumentos de linea de comandos)
    # En Windows usa barras normales o dobles barras invertidas:
    #   "C:/Users/TuNombre/Pictures"
    #   "C:\\Users\\TuNombre\\OneDrive\\Fotos"
    "source_dir": "D:\\Users\\alber\\Pictures\\alberto",
    "dest_dir":   "D:\\Users\\alber\\Desktop\\MEGA\\Fotos\\Alberto",

    # Formatos que se procesaran (en minusculas)
    "input_formats": {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"},

    # Formato de salida: "original" | "jpg" | "webp"
    "output_format": "jpg",

    # COMPROMISO CALIDAD-TAMANO
    # Rango: 1 (minima calidad, archivos muy pequenos) a 95 (maxima calidad)
    #   60 -> archivos muy pequenos, algo de perdida en detalle fino
    #   75 -> buen equilibrio para fotos de viaje / recuerdos
    #   80 -> equilibrado (recomendado)
    #   90 -> alta calidad, archivos moderados
    "quality": 72,

    # Resolucion maxima en pixeles del lado mas largo. None = sin limite
    "max_size": 1440,

    # Mantener metadatos EXIF (fecha, GPS, camara...)
    "keep_exif": True,

    # Si True: vuelca todo al directorio raiz destino sin crear subdirectorios.
    # Si hay colision de nombres se prefija con el subdirectorio de origen.
    # Ej: Viaje/Roma/foto.jpg -> dest/Viaje__Roma__foto.jpg
    "flat": False,

    # Mantener la orientacion original de la imagen (no rotar los pixeles).
    # Si True: aplicaria rotacion segun EXIF (NO recomendado si quieres mantener archivos tal cual).
    "auto_rotate": False,

    # Soporte HEIC/HEIF (requiere: pip install pillow-heif)
    "enable_heic": True,
}

# =============================================================================


def _default_state_file() -> Path:
    """En Windows guarda el estado en %APPDATA%\\sync_images\\state.json."""
    appdata = os.environ.get("APPDATA")  # C:\Users\...\AppData\Roaming
    if appdata:
        return Path(appdata) / "sync_images" / "state.json"
    return Path.home() / ".sync_images_state.json"  # fallback Linux/Mac


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)


# -- Soporte HEIC y piexif opcional ------------------------------------------

def _load_heic_support():
    if not CONFIG["enable_heic"]:
        return False
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
        log.info("Soporte HEIC/HEIF activado.")
        return True
    except ImportError:
        log.warning("pillow-heif no instalado; los archivos HEIC/HEIF seran ignorados.")
        return False


def _load_piexif():
    """Intenta cargar piexif para mejor preservación de metadatos EXIF."""
    try:
        import piexif
        return piexif
    except ImportError:
        log.warning("piexif no instalado; se usará método básico de Pillow para EXIF.")
        return None


# Variable global para piexif
PIEXIF = None


# -- Estado / cache -----------------------------------------------------------

def load_state(state_file: Path) -> dict:
    if state_file.exists():
        try:
            return json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state: dict, state_file: Path):
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")


def file_signature(path: Path) -> str:
    """Genera SHA256 del contenido del archivo para detectar cambios reales."""
    sha256 = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


# -- Resolucion de nombre destino ---------------------------------------------

def resolve_dest_path(src: Path, source: Path, dest: Path, flat: bool) -> Path:
    """
    Calcula la ruta de destino para src.

    flat=False -> replica la estructura: dest / ruta/relativa / archivo
    flat=True  -> todo en dest /
                  Colision de nombres: Viaje/Roma/foto.jpg -> Viaje__Roma__foto.jpg
    """
    rel = src.relative_to(source)

    if not flat:
        return dest / rel

    # Modo flat: solo nombre de archivo en el raiz destino
    if rel.parent == Path("."):
        # Ya estaba en la raiz del origen, sin riesgo de colision
        return dest / src.name

    # Verificar colisiones en el destino
    dst = dest / src.name
    if not dst.exists():
        return dst

    # Prefijamos la ruta relativa con '__' como separador de directorios
    prefix = "__".join(rel.parent.parts)
    return dest / f"{prefix}__{src.name}"


# -- Procesado de imagen ------------------------------------------------------

def _get_exif(img: Image.Image):
    """Obtiene datos EXIF de la imagen. Usa piexif si está disponible."""
    try:
        if PIEXIF:
            # piexif es más robusto para preservar todos los metadatos
            if hasattr(img, 'info') and 'exif' in img.info:
                return img.info['exif']
        return img.info.get("exif")
    except Exception:
        return None


def _fix_orientation(img: Image.Image) -> Image.Image:
    """Corrige rotacion segun EXIF para que la imagen no quede girada."""
    try:
        exif = img._getexif()
        if exif is None:
            return img
        orientation_key = next(
            (k for k, v in ExifTags.TAGS.items() if v == "Orientation"), None
        )
        if orientation_key and orientation_key in exif:
            rotations = {3: 180, 6: 270, 8: 90}
            angle = rotations.get(exif[orientation_key])
            if angle:
                img = img.rotate(angle, expand=True)
    except Exception:
        pass
    return img


def process_image(src: Path, dst: Path, dry_run: bool):
    """Procesa la imagen src y la guarda en dst.

    Devuelve: (ok: bool, src_kb: float|None, dst_kb: float|None, dst: Path)
    """
    try:
        if dry_run:
            return True, None, None, dst

        dst.parent.mkdir(parents=True, exist_ok=True)

        with Image.open(src) as img:
            # Por defecto no rotar los pixeles; conservar la imagen tal cual en origen.
            if CONFIG.get("auto_rotate"):
                img = _fix_orientation(img)
            exif_bytes = _get_exif(img) if CONFIG["keep_exif"] else None

            out_fmt = CONFIG["output_format"]

            if out_fmt in ("jpg", "original") and img.mode in ("RGBA", "P", "LA"):
                bg = Image.new("RGB", img.size, (255, 255, 255))
                if img.mode == "P":
                    img = img.convert("RGBA")
                if img.mode in ("RGBA", "LA"):
                    bg.paste(img, mask=img.split()[-1])
                img = bg
            elif out_fmt == "webp" and img.mode not in ("RGB", "RGBA", "L"):
                img = img.convert("RGBA")
            elif img.mode not in ("RGB", "RGBA", "L"):
                img = img.convert("RGB")

            max_px = CONFIG["max_size"]
            if max_px and max(img.size) > max_px:
                img.thumbnail((max_px, max_px), Image.LANCZOS)

            if out_fmt == "webp":
                pil_format, ext = "WEBP", ".webp"
            elif out_fmt == "jpg":
                pil_format, ext = "JPEG", ".jpg"
            else:
                suffix_map = {".jpeg": ".jpg", ".heic": ".jpg", ".heif": ".jpg"}
                ext = suffix_map.get(src.suffix.lower(), src.suffix.lower())
                pil_format = "JPEG" if ext in (".jpg", ".jpeg") else ext.lstrip(".").upper()

            dst = dst.with_suffix(ext)

            save_kwargs = {"quality": CONFIG["quality"], "optimize": True}
            if pil_format == "JPEG" and exif_bytes and CONFIG["keep_exif"]:
                save_kwargs["exif"] = exif_bytes
            elif pil_format == "WEBP" and exif_bytes and CONFIG["keep_exif"]:
                save_kwargs["exif"] = exif_bytes

            if pil_format == "WEBP":
                save_kwargs["method"] = 6

            img.save(dst, format=pil_format, **save_kwargs)

            st = src.stat()
            os.utime(dst, (st.st_atime, st.st_mtime))

        src_kb = src.stat().st_size / 1024
        dst_kb = dst.stat().st_size / 1024
        return True, src_kb, dst_kb, dst

    except Exception as e:
        log.error(f"  ERROR procesando {src.name}: {e}")
        return False, None, None, dst


def _process_image_worker(src_path: str, dst_path: str, rel: str, dry_run: bool):
    """Worker function executed in a separate process.

    Returns: (rel, ok, src_kb, dst_kb, dst_written, sig, mtime, size, err_msg)
    """
    # Ensure optional libs are loaded in worker process
    try:
        _load_heic_support()
    except Exception:
        pass
    global PIEXIF
    try:
        PIEXIF = _load_piexif()
    except Exception:
        PIEXIF = None

    src = Path(src_path)
    dst = Path(dst_path)
    sig = None
    mtime = None
    size = None
    try:
        try:
            st = src.stat()
            mtime = st.st_mtime
            size = st.st_size
        except Exception:
            st = None

        sig = file_signature(src)

        ok, src_kb, dst_kb, dst_written = process_image(src, dst, dry_run=dry_run)

        try:
            st2 = src.stat()
            mtime = st2.st_mtime
            size = st2.st_size
        except Exception:
            pass

        if ok:
            return (rel, True, src_kb, dst_kb, str(dst_written), sig, mtime, size, None)
        return (rel, False, None, None, str(dst), sig, mtime, size, "process_error")

    except Exception as e:
        return (rel, False, None, None, str(dst), sig, mtime, size, str(e))


# -- Escaneo y sincronizacion -------------------------------------------------

def sync(source: Path, dest: Path, state_file: Path, flat: bool, dry_run: bool):
    state     = load_state(state_file)
    state_key = str(source)
    processed = state.get(state_key, {})

    all_images = [
        p for p in source.rglob("*")
        if p.is_file() and p.suffix.lower() in CONFIG["input_formats"]
    ]

    total = len(all_images)
    log.info(f"Imagenes encontradas : {total}")
    log.info(f"Modo                 : {'plano (flat): todo en raiz destino' if flat else 'arbol de directorios'}")

    new_count = skip_count = error_count = 0

    def _print_progress(i, total, name, reduction=None, status=" "):
        # Barra simple: [#####.....] 34% name ( -45%)
        width = 36
        pct = int((i / total) * 100) if total else 100
        filled = int((pct / 100) * width)
        bar = "█" * filled + "-" * (width - filled)
        red_str = f" ({reduction:.0f}% reduccion)" if reduction is not None else ""
        status_label = status.center(5)
        # Construir la línea completa y rellenar con espacios para limpiar restos previos
        # Evitar que la ruta larga cause wrapping en consola: mostrar solo la cola
        max_name = 40
        display_name = name if len(name) <= max_name else "..." + name[-(max_name-3):]
        line = f"{status_label} [{bar}] {pct:3d}% {display_name}{red_str}"
        max_len = 120
        if len(line) < max_len:
            line = line + " " * (max_len - len(line))
        print(f"\r{line}", end="", flush=True)

    # Collect tasks after fast pre-check; then process in parallel
    tasks = []  # list of (idx, src_path, dst_path, rel)
    for idx, src in enumerate(sorted(all_images), start=1):
        # Fast check: compare mtime and size first to avoid hashing unchanged files
        rel = str(src.relative_to(source))
        try:
            st = src.stat()
        except Exception:
            st = None

        prev = processed.get(rel)
        if st is not None and isinstance(prev, dict):
            if prev.get("mtime") == st.st_mtime and prev.get("size") == st.st_size:
                skip_count += 1
                _print_progress(idx, total, rel, reduction=None, status="SKIP")
                continue

        # Either we don't have mtime/size info or they changed — compute hash check
        sig = None
        try:
            sig = file_signature(src)
        except Exception:
            sig = None

        # Support older state format where processed[rel] was just the hash string
        prev_hash = None
        if isinstance(prev, dict):
            prev_hash = prev.get("hash")
        else:
            prev_hash = prev

        if sig is not None and prev_hash == sig:
            skip_count += 1
            _print_progress(idx, total, rel, reduction=None, status="SKIP")
            continue

        dst = resolve_dest_path(src, source, dest, flat)
        tasks.append((idx, str(src), str(dst), rel))

    # If no tasks to process, finish early
    if not tasks:
        # End progress line
        print()
        if not dry_run:
            state[state_key] = processed
            save_state(state, state_file)
        log.info("-" * 55)
        log.info(f"Procesadas : {new_count}")
        log.info(f"Omitidas   : {skip_count}  (sin cambios desde la ultima ejecucion)")
        log.info(f"Errores    : {error_count}")
        log.info("-" * 55)
        return

    # Decide number of workers
    cpu_count = os.cpu_count() or 1
    workers = min(4, cpu_count)

    # Process with ProcessPoolExecutor
    done_count = 0
    futures = {}
    try:
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
            for idx, src_str, dst_str, rel in tasks:
                fut = ex.submit(_process_image_worker, src_str, dst_str, rel, dry_run)
                futures[fut] = (idx, rel)

            for fut in concurrent.futures.as_completed(futures):
                rel = futures[fut][1]
                done_count += 1
                try:
                    (rel_ret, ok, src_kb, dst_kb, dst_written, sig, mtime, size, err_msg) = fut.result()
                except Exception as e:
                    ok = False
                    src_kb = dst_kb = None
                    dst_written = None
                    sig = None
                    mtime = size = None
                    err_msg = str(e)
                    log.error(f"Worker exception for {rel}: {err_msg}")

                i = skip_count + done_count
                if ok:
                    new_count += 1
                    if not dry_run:
                        # store detailed state for faster pre-check next run
                        processed[rel_ret] = {"hash": sig, "mtime": mtime, "size": size}
                    reduction = None
                    if src_kb and dst_kb:
                        reduction = (1 - dst_kb / src_kb) * 100 if src_kb else 0
                    _print_progress(i, total, rel_ret, reduction=reduction, status="OK")
                else:
                    error_count += 1
                    _print_progress(i, total, rel, reduction=None, status="ERR")

    except Exception as e:
        # Fallback: process sequentially if parallel execution fails for any reason
        log.warning(f"Parallel processing failed, falling back to sequential: {e}")
        for idx, src_str, dst_str, rel in tasks:
            src = Path(src_str)
            dst = Path(dst_str)
            ok, src_kb, dst_kb, dst_written = process_image(src, dst, dry_run=dry_run)
            done_count += 1
            i = skip_count + done_count
            if ok:
                new_count += 1
                if not dry_run:
                    try:
                        st = src.stat()
                        processed[rel] = {"hash": file_signature(src), "mtime": st.st_mtime, "size": st.st_size}
                    except Exception:
                        processed[rel] = file_signature(src)
                reduction = None
                if src_kb and dst_kb:
                    reduction = (1 - dst_kb / src_kb) * 100 if src_kb else 0
                _print_progress(i, total, rel, reduction=reduction, status="OK")
            else:
                error_count += 1
                _print_progress(i, total, rel, reduction=None, status="ERR")

    # Terminar la linea de progreso
    print()

    if not dry_run:
        state[state_key] = processed
        save_state(state, state_file)

    log.info("-" * 55)
    log.info(f"Procesadas : {new_count}")
    log.info(f"Omitidas   : {skip_count}  (sin cambios desde la ultima ejecucion)")
    log.info(f"Errores    : {error_count}")
    log.info("-" * 55)


# -- CLI ----------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(
        description="Sincroniza imagenes comprimidas a carpeta de nube.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ejemplos (Windows):
  python sync_images.py
  python sync_images.py --source "C:\\Fotos" --dest "C:\\OneDrive\\Fotos"
  python sync_images.py --flat
  python sync_images.py --dry-run
  python sync_images.py --reset-state
        """
    )
    p.add_argument("--source",      help="Directorio origen con las fotos originales")
    p.add_argument("--dest",        help="Directorio destino (sincronizado con la nube)")
    p.add_argument("--quality",     type=int, help="Calidad de compresion 1-95 (defecto: 80)")
    p.add_argument("--max-size",    type=int, help="Resolucion maxima en pixeles del lado mas largo")
    p.add_argument("--format",      choices=["original", "jpg", "webp"], help="Formato de salida")
    p.add_argument("--flat",        action="store_true",
                   help="Vuelca todas las imagenes al raiz destino sin subdirectorios")
    p.add_argument("--dry-run",     action="store_true",
                   help="Simula sin escribir nada (muestra que haria)")
    p.add_argument("--reset-state", action="store_true",
                   help="Olvida el estado guardado y reprocesa todas las imagenes")
    return p.parse_args()


def main():
    global PIEXIF
    args = parse_args()

    # Sobreescribir CONFIG con argumentos CLI
    if args.source:   CONFIG["source_dir"]    = args.source
    if args.dest:     CONFIG["dest_dir"]      = args.dest
    if args.quality:  CONFIG["quality"]       = args.quality
    if args.max_size: CONFIG["max_size"]      = args.max_size
    if args.format:   CONFIG["output_format"] = args.format
    if args.flat:     CONFIG["flat"]          = True

    source     = Path(CONFIG["source_dir"]).expanduser().resolve()
    dest       = Path(CONFIG["dest_dir"]).expanduser().resolve()
    state_file = _default_state_file()
    flat       = CONFIG["flat"]

    if not source.exists():
        log.error(f"El directorio origen no existe: {source}")
        sys.exit(1)

    if args.reset_state:
        state = load_state(state_file)
        state.pop(str(source), None)
        save_state(state, state_file)
        log.info("Estado reiniciado. Se reprocesaran todas las imagenes.")

    # Cargar soporte opcional
    _load_heic_support()
    PIEXIF = _load_piexif()

    log.info(f"Origen     : {source}")
    log.info(f"Destino    : {dest}")
    log.info(f"Calidad    : {CONFIG['quality']}  |  Formato: {CONFIG['output_format']}  |  Max px: {CONFIG['max_size']}")
    log.info(f"Estado en  : {state_file}")
    if args.dry_run:
        log.info("AVISO: MODO DRY-RUN activado - no se escribira nada.")
    log.info("-" * 55)

    sync(source, dest, state_file, flat=flat, dry_run=args.dry_run)


if __name__ == "__main__":
    main()


# =============================================================================
# COMO PROGRAMAR LA EJECUCION AUTOMATICA EN WINDOWS 
# =============================================================================
#
# OPCION A - Programador de tareas (sin ventana emergente, recomendado):
#   1. Busca "Programador de tareas" en el menu Inicio
#   2. Crear tarea basica -> nombre: "Sync Fotos Nube"
#   3. Desencadenador: Diariamente a las 02:00 (o cuando prefieras)
#   4. Accion -> Iniciar un programa:
#        Programa:    pythonw.exe
#        Argumentos:  "C:\ruta\sync_images.py"
#      (pythonw.exe esta en C:\Users\...\AppData\Local\Programs\Python\Python3xx\
#       y ejecuta sin abrir ventana de consola)
#
# OPCION B - Archivo .bat para lanzarlo manualmente con doble clic:
#   Crea un archivo sync_fotos.bat con este contenido:
#
#       @echo off
#       python "C:\ruta\a\sync_images.py" ^
#           --source "C:\Users\TuNombre\Pictures" ^
#           --dest   "C:\Users\TuNombre\OneDrive\Fotos"
#       pause
#
# OPCION C - Combinar el .bat con el Programador de tareas:
#   Accion -> Programa: cmd.exe
#   Argumentos: /c "C:\ruta\a\sync_fotos.bat"
# =============================================================================
