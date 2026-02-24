# sync_images

Script de Python que escanea un directorio de fotos (incluyendo subdirectorios), comprime las imágenes con un compromiso calidad-tamaño configurable y las copia en otro directorio, pensado para sincronizar con la nube. En ejecuciones posteriores solo procesa las imágenes nuevas o modificadas.

## Características

- **Incremental**: guarda un estado entre ejecuciones y omite las imágenes que no han cambiado.
- **Compresión configurable**: calidad 1–95 y resolución máxima ajustables.
- **Formatos de entrada**: JPG, JPEG, PNG, WEBP, HEIC/HEIF (fotos de iPhone).
- **Formatos de salida**: JPG, WEBP o mantener el formato original.
- **Preservación de metadatos EXIF**: fecha de disparo, GPS, cámara, ISO… usando `piexif` (robusto) con fallback a Pillow.
- **Preservación de fechas de fichero**: restaura el `mtime` original para que el Explorador de Windows muestre la fecha correcta.
- **Corrección de orientación**: rota automáticamente las imágenes según el EXIF antes de comprimir.
- **Modo árbol o plano (`--flat`)**: replica la estructura de carpetas o vuelca todo al directorio raíz destino. En caso de colisión de nombres en modo plano, añade el prefijo de subcarpeta (`Viaje__Roma__foto.jpg`).
- **Modo simulación (`--dry-run`)**: muestra qué haría sin escribir nada.

## Requisitos

- Python 3.10 o superior
- Las siguientes librerías:

```
pip install Pillow pillow-heif piexif
```

`pillow-heif` es opcional (solo necesaria para procesar fotos HEIC/HEIF de iPhone). `piexif` es opcional pero muy recomendable para una copia de EXIF robusta; sin ella el script usa el método básico de Pillow.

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
| `quality` | `80` | Calidad de compresión del 1 al 95 |
| `max_size` | `2560` | Resolución máxima en píxeles del lado más largo (`None` = sin límite) |
| `keep_exif` | `True` | Preservar metadatos EXIF |
| `keep_file_dates` | `True` | Restaurar fechas de fichero (mtime) |
| `flat` | `False` | Volcar todo al raíz destino sin subdirectorios |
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
| `--no-exif` | No copiar metadatos EXIF |
| `--no-dates` | No restaurar fechas de fichero |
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

Al terminar cada ejecución el script guarda en `%APPDATA%\sync_images\state.json` la firma de cada imagen procesada (tamaño en bytes + fecha de modificación). En la siguiente ejecución compara la firma actual con la guardada: si coincide, la imagen se omite. Solo procesa las que son nuevas o han cambiado desde la última vez.

Para forzar que se reprocesen todas, usa `--reset-state`.

## Preservación de metadatos

El script preserva dos capas de información temporal distintas:

**EXIF interno** (fecha de disparo, GPS, modelo de cámara…): se extrae del original con `piexif`, se limpia (se eliminan el thumbnail embebido y la etiqueta `Orientation`, ya que la rotación se aplica a los píxeles) y se reinserta en el archivo comprimido. Si `piexif` no está instalado se usa el método básico de Pillow como fallback.

**Fecha del fichero** (la que muestra el Explorador de Windows en la columna "Fecha de modificación"): se restaura con `os.utime()` después de guardar cada imagen, copiando el `mtime` del archivo original.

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

---

## App de escritorio tipo Galería (nuevo)

Además del script de sincronización, se incluye un prototipo `gallery_app.py` para escritorio con interfaz Tkinter:

- Navegación de fotos en carpeta local.
- Marcado de favoritos persistente en `~/.gallery_app_favorites.json`.
- Exportación de favoritos a otra carpeta.
- Soporte básico de Live Photos: si existe un `.mov` con el mismo nombre base, también se exporta.
- Detección de personas opcional mediante YOLOv8 (`ultralytics`).

### Ejecutar

```bash
python gallery_app.py
```

### Dependencias opcionales para detección de personas

```bash
pip install ultralytics
```

> Nota: La reproducción *integrada* real de Live Photos (foto + vídeo sincronizados con UX estilo Apple) requiere un stack multimedia más completo (por ejemplo Qt + reproductor embebido y parser HEIC/MOV). Este prototipo hace detección/exportación del par de archivos para preparar ese siguiente paso.
