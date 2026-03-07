# sync_images

Script de Python que escanea un directorio de fotos (incluyendo subdirectorios), comprime las imágenes con un compromiso calidad-tamaño configurable y las copia en otro directorio, pensado para sincronizar con la nube. En ejecuciones posteriores solo procesa las imágenes nuevas o modificadas (detectadas mediante SHA256).

## Características

- **Incremental con SHA256**: guarda un estado entre ejecuciones y omite las imágenes que no han cambiado. Usa SHA256 para detectar cambios reales en el contenido.
- **Compresión configurable**: calidad 1–95 y resolución máxima ajustables.
- **Formatos de entrada**: JPG, JPEG, PNG, WEBP, HEIC/HEIF (fotos de iPhone).
- **Formatos de salida**: JPG, WEBP o mantener el formato original.
- **Preservación completa de metadatos EXIF**: fecha de disparo, GPS, cámara, ISO… usando `piexif` con fallback a Pillow si no está disponible.
- **Preservación de fechas de fichero**: restaura el `mtime` original para que el Explorador de Windows muestre la fecha correcta.
- **Orientación por defecto inalterada**: por defecto el script NO rota los píxeles según la etiqueta EXIF `Orientation` y mantiene la imagen exactamente como está en el origen. Si prefieres aplicar la rotación automáticamente, habilita `auto_rotate` en el bloque `CONFIG` o ajústalo temporalmente antes de ejecutar.
- **Modo árbol o plano (`--flat`)**: replica la estructura de carpetas o vuelca todo al directorio raíz destino. En caso de colisión de nombres en modo plano, añade el prefijo de subcarpeta (`Viaje__Roma__foto.jpg`).
- **Modo simulación (`--dry-run`)**: muestra qué haría sin escribir nada.

## Requisitos

- Python 3.10 o superior
- Las siguientes librerías:

```
pip install Pillow pillow-heif piexif
```

`pillow-heif` es opcional (solo necesaria para procesar fotos HEIC/HEIF de iPhone). `piexif` es opcional pero muy recomendable para preservar mejor los metadatos EXIF (GPS, fechas, cámara, etc.); sin ella el script usa el método básico de Pillow.

## Instalación

1. Descarga `sync_images.py` en cualquier carpeta, por ejemplo `C:\Scripts\`.
2. Instala las dependencias:
   ```
   pip install Pillow pillow-heif piexif
   ```
3. Abre el script con un editor de texto y edita el bloque `CONFIG` al principio del archivo con tus rutas y preferencias.

## Configuración

Todas las opciones se pueden establecer editando el diccionario `CONFIG` al inicio del script, o pasándolas como argumentos en la línea de comandos (los argumentos tienen prioridad).

| Parámetro | Valor por defecto | Descripción |
|---|---|---|
| `source_dir` | *(editar)* | Carpeta de fotos originales |
| `dest_dir` | *(editar)* | Carpeta destino sincronizada con la nube |
| `input_formats` | `.jpg .jpeg .png .webp .heic .heif` | Formatos que se procesarán |
| `output_format` | `jpg` | Formato de salida: `jpg`, `webp` u `original` |
| `quality` | `72` | Calidad de compresión del 1 al 95 |
| `max_size` | `1440` | Resolución máxima en píxeles del lado más largo (`None` = sin límite) |
| `keep_exif` | `True` | Preservar metadatos EXIF |
| `keep_file_dates` | `True` | Restaurar fechas de fichero (mtime) |
| `flat` | `True` | Volcar todo al raíz destino sin subdirectorios |
| `enable_heic` | `True` | Activar soporte HEIC/HEIF |

### Guía de calidad

| Valor | Resultado |
|---|---|
| 60 | Archivos muy pequeños, algo de pérdida visible en detalle fino |
| 75 | Buen equilibrio para fotos de viaje y recuerdos |
| **80** | **Equilibrado — valor recomendado** |
| 90 | Alta calidad, pérdida prácticamente imperceptible |

## Uso

```
python sync_images.py [opciones]
```

### Opciones

| Argumento | Descripción |
|---|---|
| `--source <ruta>` | Directorio origen |
| `--dest <ruta>` | Directorio destino |
| `--quality <1-95>` | Calidad de compresión |
| `--max-size <px>` | Resolución máxima en píxeles |
| `--format <jpg\|webp\|original>` | Formato de salida |
| `--flat` | Vuelca todo al raíz destino sin subdirectorios |
| `--dry-run` | Simula sin escribir nada |
| `--reset-state` | Olvida el historial y reprocesa todas las imágenes |

### Ejemplos

```bat
:: Uso básico (lee la configuración del script)
python sync_images.py

:: Especificar rutas directamente
python sync_images.py --source "C:\Users\Ana\Pictures" --dest "C:\Users\Ana\OneDrive\Fotos"

:: Todo al directorio raíz, formato WebP, calidad 75
python sync_images.py --flat --format webp --quality 75

:: Ver qué haría sin modificar nada
python sync_images.py --dry-run

:: Forzar reprocesar todas las imágenes desde cero
python sync_images.py --reset-state
```

## Cómo funciona el modo incremental

Al terminar cada ejecución el script guarda en `%APPDATA%\sync_images\state.json` el hash SHA256 de cada imagen procesada. En la siguiente ejecución calcula el SHA256 de cada archivo y lo compara con el guardado: si coincide, la imagen se omite. Solo procesa las que son nuevas o han cambiado desde la última vez.

Esto garantiza que solo se recomprimen las imágenes que realmente han sido modificadas en su contenido, no por cambios en fechas de archivo u otros metadatos del sistema de archivos.

Para forzar que se reprocesen todas, usa `--reset-state`.

## Preservación de metadatos

El script preserva todos los metadatos importantes de las imágenes:

**Metadatos EXIF** (fecha de disparo, GPS, modelo de cámara, ISO, orientación…): se extraen del original y se reinsertan en el archivo comprimido. El script usa `piexif` (si está disponible) para preservar todos los metadatos EXIF de forma robusta, incluyendo coordenadas GPS, fechas, configuración de la cámara, etc. Si `piexif` no está instalado, se usa el método básico de Pillow como fallback.

**Fecha del fichero** (la que muestra el Explorador de Windows en la columna "Fecha de modificación"): se restaura con `os.utime()` después de guardar cada imagen, copiando el `mtime` del archivo original.

**Formato de archivo**: por defecto se mantiene el formato original de cada imagen (JPG, PNG, WEBP...), pero puedes forzar la conversión a JPG o WEBP con `--format`.

## Ejecución automática en Windows

### Opción A — Programador de tareas *(recomendado)*

1. Abre el **Programador de tareas** desde el menú Inicio.
2. Haz clic en **Crear tarea básica** y ponle un nombre, por ejemplo `Sync Fotos Nube`.
3. Elige el desencadenador: **Diariamente** a las `02:00` (o la hora que prefieras).
4. En **Acción**, selecciona **Iniciar un programa** y rellena:
   - **Programa**: `pythonw.exe` *(ejecuta sin abrir ventana de consola)*
   - **Argumentos**: `"C:\Scripts\sync_images.py"`

> `pythonw.exe` se encuentra normalmente en `C:\Users\TuNombre\AppData\Local\Programs\Python\Python3xx\`.

### Opción B — Archivo `.bat` para doble clic

Crea un archivo `sync_fotos.bat` con el siguiente contenido:

```bat
@echo off
python "C:\Scripts\sync_images.py" ^
    --source "C:\Users\TuNombre\Pictures" ^
    --dest   "C:\Users\TuNombre\OneDrive\Fotos"
pause
```

Puedes combinar esta opción con el Programador de tareas usando `cmd.exe /c "C:\Scripts\sync_fotos.bat"` como programa a ejecutar.

## Interfaz gráfica (PyQt)

Se ha añadido una pequeña GUI basada en PyQt para usar el script de forma interactiva: `sync_images_gui.py`.

- Requisitos adicionales:

```
pip install PyQt6
```

- Ejecutar la interfaz:

```powershell
python sync_images_gui.py
```

La GUI permite seleccionar origen y destino, ajustar calidad, tamaño máximo, formato de salida y opciones (flat, mantener EXIF, auto-rotate, soporte HEIC, dry-run, reset state). Incluye barra de progreso, log en pantalla y botón para cancelar.

### Log de errores

Si durante la ejecución hay errores al procesar imágenes, la GUI genera un archivo de log con las entradas fallidas. Por defecto se guarda en la carpeta de estado (la misma que contiene `%APPDATA%\sync_images\state.json`).

Nombre de archivo: `errors_YYYYMMDD_HHMMSS.log`.

También puedes elegir una carpeta personalizada desde la interfaz (desactiva "Usar ubicación por defecto (%APPDATA%)" y selecciona la carpeta deseada).

## Entorno virtual (recomendado)

Se recomienda usar un `venv` para aislar dependencias. Ejemplos (Windows):

PowerShell:
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
python -m pip install Pillow pillow-heif piexif PyQt6
python sync_images_gui.py
```

CMD:
```cmd
python -m venv .venv
.\.venv\Scripts\activate.bat
python -m pip install -U pip
python -m pip install Pillow pillow-heif piexif PyQt6
python sync_images_gui.py
```

Si prefieres no activar el venv en el shell, puedes ejecutar directamente el intérprete del venv:

```powershell
.venv\Scripts\python.exe sync_images_gui.py
```

---
Si quieres, puedo añadir un `requirements.txt` y un breve `README` de instalación automatizada. ¿Lo añado? 
