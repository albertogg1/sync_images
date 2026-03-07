#!/usr/bin/env python3
"""
sync_images_gui.py
==================
Interfaz gráfica (PyQt6) para sync_images.py.

Dependencias adicionales:
    pip install PyQt6
"""

import hashlib
import json
import logging
import os
import sys
import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from PIL import Image, ExifTags

# ---------------------------------------------------------------------------
# Helpers imported / adapted from sync_images.py
# ---------------------------------------------------------------------------

def _default_state_file() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "sync_images" / "state.json"
    return Path.home() / ".sync_images_state.json"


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
    sha256 = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def _load_heic_support(enable: bool):
    if not enable:
        return False
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
        return True
    except ImportError:
        return False


def _load_piexif():
    try:
        import piexif
        return piexif
    except ImportError:
        return None


def resolve_dest_path(src: Path, source: Path, dest: Path, flat: bool) -> Path:
    rel = src.relative_to(source)
    if not flat:
        return dest / rel
    if rel.parent == Path("."):
        return dest / src.name
    dst = dest / src.name
    if not dst.exists():
        return dst
    prefix = "__".join(rel.parent.parts)
    return dest / f"{prefix}__{src.name}"


def _get_exif(img: Image.Image, piexif_mod):
    try:
        if piexif_mod and hasattr(img, "info") and "exif" in img.info:
            return img.info["exif"]
        return img.info.get("exif")
    except Exception:
        return None


def _fix_orientation(img: Image.Image) -> Image.Image:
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


# ---------------------------------------------------------------------------
# Worker thread
# ---------------------------------------------------------------------------

class SyncWorker(QThread):
    """Runs the sync in a background thread so the GUI stays responsive."""

    progress = pyqtSignal(int, int)          # current, total
    log_msg = pyqtSignal(str)                # log line
    file_done = pyqtSignal(str, str, object) # rel_path, status, reduction%
    finished_sync = pyqtSignal(int, int, int) # new, skipped, errors

    def __init__(self, config: dict, parent=None):
        super().__init__(parent)
        self.config = dict(config)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    # -- image processing (runs in thread) -----------------------------------

    def _process_image(self, src: Path, dst: Path):
        cfg = self.config
        try:
            if cfg["dry_run"]:
                return True, None, None, dst, None

            dst.parent.mkdir(parents=True, exist_ok=True)

            with Image.open(src) as img:
                if cfg.get("auto_rotate"):
                    img = _fix_orientation(img)
                exif_bytes = _get_exif(img, self._piexif) if cfg["keep_exif"] else None

                out_fmt = cfg["output_format"]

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

                max_px = cfg["max_size"]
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

                save_kwargs = {"quality": cfg["quality"], "optimize": True}
                if pil_format in ("JPEG", "WEBP") and exif_bytes and cfg["keep_exif"]:
                    save_kwargs["exif"] = exif_bytes
                if pil_format == "WEBP":
                    save_kwargs["method"] = 6

                img.save(dst, format=pil_format, **save_kwargs)

                st = src.stat()
                os.utime(dst, (st.st_atime, st.st_mtime))

            src_kb = src.stat().st_size / 1024
            dst_kb = dst.stat().st_size / 1024
            return True, src_kb, dst_kb, dst, None
        except Exception as e:
            err = str(e)
            self.log_msg.emit(f"ERROR procesando {src.name}: {err}")
            return False, None, None, dst, err

    # -- main thread entry point ---------------------------------------------

    def run(self):
        cfg = self.config
        source = Path(cfg["source_dir"]).expanduser().resolve()
        dest = Path(cfg["dest_dir"]).expanduser().resolve()
        state_file = _default_state_file()
        flat = cfg["flat"]

        if not source.exists():
            self.log_msg.emit(f"ERROR: El directorio origen no existe: {source}")
            self.finished_sync.emit(0, 0, 0)
            return

        if cfg.get("reset_state"):
            state = load_state(state_file)
            state.pop(str(source), None)
            save_state(state, state_file)
            self.log_msg.emit("Estado reiniciado. Se reprocesarán todas las imágenes.")

        heic_ok = _load_heic_support(cfg.get("enable_heic", True))
        self._piexif = _load_piexif()

        # recolectar errores (rel_path, abs_path, mensaje)
        self._errors = []

        if heic_ok:
            self.log_msg.emit("Soporte HEIC/HEIF activado.")
        if self._piexif:
            self.log_msg.emit("piexif cargado para mejor preservación EXIF.")

        self.log_msg.emit(f"Origen   : {source}")
        self.log_msg.emit(f"Destino  : {dest}")
        self.log_msg.emit(
            f"Calidad  : {cfg['quality']}  |  Formato: {cfg['output_format']}  |  Max px: {cfg['max_size'] or 'sin límite'}"
        )
        if cfg["dry_run"]:
            self.log_msg.emit("MODO DRY-RUN activado — no se escribirá nada.")
        self.log_msg.emit("-" * 50)

        input_formats = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
        all_images = sorted(
            p for p in source.rglob("*")
            if p.is_file() and p.suffix.lower() in input_formats
        )

        total = len(all_images)
        self.log_msg.emit(f"Imágenes encontradas: {total}")
        self.progress.emit(0, total)

        state = load_state(state_file)
        state_key = str(source)
        processed = state.get(state_key, {})

        new_count = skip_count = error_count = 0

        for idx, src in enumerate(all_images, start=1):
            if self._cancel:
                self.log_msg.emit("*** Cancelado por el usuario ***")
                break

            sig = file_signature(src)
            rel = str(src.relative_to(source))

            if processed.get(rel) == sig:
                skip_count += 1
                self.file_done.emit(rel, "SKIP", None)
                self.progress.emit(idx, total)
                continue

            dst = resolve_dest_path(src, source, dest, flat)
            ok, src_kb, dst_kb, _, err_msg = self._process_image(src, dst)

            if ok:
                new_count += 1
                if not cfg["dry_run"]:
                    processed[rel] = sig
                reduction = None
                if src_kb and dst_kb and src_kb > 0:
                    reduction = (1 - dst_kb / src_kb) * 100
                self.file_done.emit(rel, "OK", reduction)
            else:
                error_count += 1
                self.file_done.emit(rel, "ERR", None)
                # registrar para volcar log al final
                self._errors.append((rel, str(src), err_msg or ""))

            self.progress.emit(idx, total)

        if not cfg["dry_run"] and not self._cancel:
            state[state_key] = processed
            save_state(state, state_file)

        # Volcar archivo de log con errores si los hubo
        try:
            if self._errors:
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                logname = f"errors_{ts}.log"
                if cfg.get("use_default_log", True):
                    state_file = _default_state_file()
                    log_dir = state_file.parent
                else:
                    try:
                        log_dir = Path(cfg.get("log_dir", ".")).expanduser().resolve()
                    except Exception:
                        log_dir = Path(cfg.get("dest_dir", "."))

                logpath = log_dir / logname
                logpath.parent.mkdir(parents=True, exist_ok=True)
                with open(logpath, "w", encoding="utf-8") as fh:
                    fh.write(f"Error log generated: {datetime.datetime.now().isoformat()}\n")
                    fh.write(f"Source: {cfg.get('source_dir')}\n")
                    fh.write(f"Dest:   {cfg.get('dest_dir')}\n")
                    fh.write(f"Log dir default used: {cfg.get('use_default_log')}\n")
                    fh.write("-"*60 + "\n")
                    for rel, abs_path, msg in self._errors:
                        fh.write(f"{rel}\t{abs_path}\t{msg}\n")
                self.log_msg.emit(f"Log de errores escrito en: {logpath}")
        except Exception as e:
            self.log_msg.emit(f"ERROR escribiendo log de errores: {e}")

        self.log_msg.emit("-" * 50)
        self.log_msg.emit(f"Procesadas : {new_count}")
        self.log_msg.emit(f"Omitidas   : {skip_count}  (sin cambios)")
        self.log_msg.emit(f"Errores    : {error_count}")
        self.finished_sync.emit(new_count, skip_count, error_count)


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Sync Images")
        self.setMinimumSize(700, 620)
        self.worker = None

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(8)

        # -- Directories ----------------------------------------------------
        grp_dirs = QGroupBox("Directorios")
        gl = QVBoxLayout(grp_dirs)

        row_src = QHBoxLayout()
        row_src.addWidget(QLabel("Origen:"))
        self.txt_source = QLineEdit("D:\\Users\\alber\\Pictures\\alberto")
        self.txt_source.setMinimumWidth(350)
        row_src.addWidget(self.txt_source, 1)
        btn_src = QPushButton("…")
        btn_src.setFixedWidth(32)
        btn_src.clicked.connect(lambda: self._browse(self.txt_source))
        row_src.addWidget(btn_src)
        gl.addLayout(row_src)

        row_dst = QHBoxLayout()
        row_dst.addWidget(QLabel("Destino:"))
        self.txt_dest = QLineEdit("D:\\Users\\alber\\Desktop\\MEGA\\Fotos\\Alberto")
        self.txt_dest.setMinimumWidth(350)
        row_dst.addWidget(self.txt_dest, 1)
        btn_dst = QPushButton("…")
        btn_dst.setFixedWidth(32)
        btn_dst.clicked.connect(lambda: self._browse(self.txt_dest))
        row_dst.addWidget(btn_dst)
        gl.addLayout(row_dst)

        layout.addWidget(grp_dirs)

        # -- Compression settings -------------------------------------------
        grp_comp = QGroupBox("Compresión")
        cl = QHBoxLayout(grp_comp)

        # Quality
        vq = QVBoxLayout()
        lbl_q = QLabel("Calidad:")
        vq.addWidget(lbl_q)
        hq = QHBoxLayout()
        self.slider_quality = QSlider(Qt.Orientation.Horizontal)
        self.slider_quality.setRange(1, 95)
        self.slider_quality.setValue(72)
        self.slider_quality.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.slider_quality.setTickInterval(10)
        hq.addWidget(self.slider_quality, 1)
        self.lbl_quality_val = QLabel("72")
        self.lbl_quality_val.setFixedWidth(28)
        self.lbl_quality_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hq.addWidget(self.lbl_quality_val)
        vq.addLayout(hq)
        cl.addLayout(vq, 2)

        # Max size
        vm = QVBoxLayout()
        vm.addWidget(QLabel("Max px (lado largo):"))
        self.spin_max = QSpinBox()
        self.spin_max.setRange(0, 10000)
        self.spin_max.setValue(1440)
        self.spin_max.setSpecialValueText("Sin límite")
        vm.addWidget(self.spin_max)
        cl.addLayout(vm, 1)

        # Format
        vf = QVBoxLayout()
        vf.addWidget(QLabel("Formato salida:"))
        self.combo_format = QComboBox()
        self.combo_format.addItems(["jpg", "webp", "original"])
        self.combo_format.setCurrentIndex(0)
        vf.addWidget(self.combo_format)
        cl.addLayout(vf, 1)

        layout.addWidget(grp_comp)

        self.slider_quality.valueChanged.connect(
            lambda v: self.lbl_quality_val.setText(str(v))
        )

        # -- Options --------------------------------------------------------
        grp_opts = QGroupBox("Opciones")
        ol = QHBoxLayout(grp_opts)

        self.chk_flat = QCheckBox("Modo plano (flat)")
        self.chk_flat.setToolTip("Todas las imágenes al directorio raíz destino")
        ol.addWidget(self.chk_flat)

        self.chk_exif = QCheckBox("Mantener EXIF")
        self.chk_exif.setChecked(True)
        ol.addWidget(self.chk_exif)

        self.chk_rotate = QCheckBox("Auto-rotar")
        self.chk_rotate.setToolTip("Rotar píxeles según orientación EXIF")
        ol.addWidget(self.chk_rotate)

        self.chk_heic = QCheckBox("Soporte HEIC")
        self.chk_heic.setChecked(True)
        ol.addWidget(self.chk_heic)

        self.chk_dry = QCheckBox("Dry-run")
        self.chk_dry.setToolTip("Simular sin escribir nada")
        ol.addWidget(self.chk_dry)

        self.chk_reset = QCheckBox("Reset estado")
        self.chk_reset.setToolTip("Olvidar estado y reprocesar todo")
        ol.addWidget(self.chk_reset)

        layout.addWidget(grp_opts)

        # -- Log settings ----------------------------------------------------
        grp_log = QGroupBox("Registro de errores")
        ll = QHBoxLayout(grp_log)

        self.chk_default_log = QCheckBox("Usar ubicación por defecto (%APPDATA%)")
        self.chk_default_log.setChecked(True)
        self.chk_default_log.toggled.connect(self._on_toggle_default_log)
        ll.addWidget(self.chk_default_log)

        self.txt_log_dir = QLineEdit(str(_default_state_file().parent))
        self.txt_log_dir.setEnabled(False)
        self.txt_log_dir.setMinimumWidth(300)
        ll.addWidget(self.txt_log_dir, 1)
        btn_log = QPushButton("…")
        btn_log.setFixedWidth(32)
        btn_log.setEnabled(False)
        btn_log.clicked.connect(lambda: self._browse(self.txt_log_dir))
        self._btn_log_browse = btn_log
        ll.addWidget(btn_log)

        layout.addWidget(grp_log)

        # -- Progress -------------------------------------------------------
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        # -- Log output -----------------------------------------------------
        self.log_area = QTextEdit()
        self.log_area.setReadOnly(True)
        self.log_area.setFont(QFont("Consolas", 9))
        self.log_area.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.log_area, 1)

        # -- Buttons --------------------------------------------------------
        hb = QHBoxLayout()
        self.btn_start = QPushButton("▶  Iniciar sincronización")
        self.btn_start.setMinimumHeight(36)
        self.btn_start.clicked.connect(self._start)
        hb.addWidget(self.btn_start, 1)

        self.btn_cancel = QPushButton("■  Cancelar")
        self.btn_cancel.setMinimumHeight(36)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel)
        hb.addWidget(self.btn_cancel)

        layout.addLayout(hb)

    # -- helpers ------------------------------------------------------------

    def _browse(self, line_edit: QLineEdit):
        folder = QFileDialog.getExistingDirectory(self, "Seleccionar directorio", line_edit.text())
        if folder:
            line_edit.setText(folder)

    def _build_config(self) -> dict:
        max_size = self.spin_max.value()
        return {
            "source_dir": self.txt_source.text().strip(),
            "dest_dir": self.txt_dest.text().strip(),
            "quality": self.slider_quality.value(),
            "max_size": max_size if max_size > 0 else None,
            "output_format": self.combo_format.currentText(),
            "flat": self.chk_flat.isChecked(),
            "keep_exif": self.chk_exif.isChecked(),
            "auto_rotate": self.chk_rotate.isChecked(),
            "enable_heic": self.chk_heic.isChecked(),
            "dry_run": self.chk_dry.isChecked(),
            "reset_state": self.chk_reset.isChecked(),
            "use_default_log": self.chk_default_log.isChecked(),
            "log_dir": self.txt_log_dir.text().strip(),
        }

    def _set_running(self, running: bool):
        self.btn_start.setEnabled(not running)
        self.btn_cancel.setEnabled(running)
        self.txt_source.setEnabled(not running)
        self.txt_dest.setEnabled(not running)
        self.slider_quality.setEnabled(not running)
        self.spin_max.setEnabled(not running)
        self.combo_format.setEnabled(not running)
        self.chk_flat.setEnabled(not running)
        self.chk_exif.setEnabled(not running)
        self.chk_rotate.setEnabled(not running)
        self.chk_heic.setEnabled(not running)
        self.chk_dry.setEnabled(not running)
        self.chk_reset.setEnabled(not running)
        self.chk_default_log.setEnabled(not running)
        self.txt_log_dir.setEnabled(not running and not self.chk_default_log.isChecked())
        self._btn_log_browse.setEnabled(not running and not self.chk_default_log.isChecked())

    # -- slots --------------------------------------------------------------

    def _start(self):
        cfg = self._build_config()
        if not cfg["source_dir"] or not cfg["dest_dir"]:
            QMessageBox.warning(self, "Error", "Especifica los directorios origen y destino.")
            return

        self.log_area.clear()
        self.progress_bar.setValue(0)
        self._set_running(True)

        self.worker = SyncWorker(cfg)
        self.worker.log_msg.connect(self._on_log)
        self.worker.progress.connect(self._on_progress)
        self.worker.file_done.connect(self._on_file_done)
        self.worker.finished_sync.connect(self._on_finished)
        self.worker.start()

    def _cancel(self):
        if self.worker:
            self.worker.cancel()

    def _on_log(self, msg: str):
        self.log_area.append(msg)

    def _on_toggle_default_log(self, checked: bool):
        self.txt_log_dir.setEnabled(not checked)
        self._btn_log_browse.setEnabled(not checked)

    def _on_progress(self, current: int, total: int):
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)

    def _on_file_done(self, rel: str, status: str, reduction):
        red_str = f"  ({reduction:.0f}% reducción)" if reduction is not None else ""
        self.log_area.append(f"[{status:>4}] {rel}{red_str}")

    def _on_finished(self, new: int, skipped: int, errors: int):
        self._set_running(False)
        self.chk_reset.setChecked(False)
        self.log_area.append("")
        self.log_area.append("=== Sincronización finalizada ===")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
