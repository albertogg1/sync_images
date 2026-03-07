#!/usr/bin/env python3
"""
sync_images_app.py
Uses `ui_sync_images.Ui_MainWindow` and implements the application logic.
"""
import hashlib
import json
import os
import sys
import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QApplication, QMainWindow, QFileDialog, QMessageBox
from PIL import Image, ExifTags

from ui_sync_images import Ui_MainWindow

# Helper functions (copied/adapted)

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
    except Exception:
        return False


def _load_piexif():
    try:
        import piexif
        return piexif
    except Exception:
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
        orientation_key = next((k for k, v in ExifTags.TAGS.items() if v == "Orientation"), None)
        if orientation_key and orientation_key in exif:
            rotations = {3: 180, 6: 270, 8: 90}
            angle = rotations.get(exif[orientation_key])
            if angle:
                img = img.rotate(angle, expand=True)
    except Exception:
        pass
    return img


# Worker thread (same behavior as earlier)
class SyncWorker(QThread):
    progress = pyqtSignal(int, int)
    log_msg = pyqtSignal(str)
    file_done = pyqtSignal(str, str, object)
    finished_sync = pyqtSignal(int, int, int)

    def __init__(self, config: dict, parent=None):
        super().__init__(parent)
        self.config = dict(config)
        self._cancel = False

    def cancel(self):
        self._cancel = True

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
                    bg = Image.new("RGB", img.size, (255,255,255))
                    if img.mode == "P":
                        img = img.convert("RGBA")
                    if img.mode in ("RGBA","LA"):
                        bg.paste(img, mask=img.split()[-1])
                    img = bg
                elif out_fmt == "webp" and img.mode not in ("RGB","RGBA","L"):
                    img = img.convert("RGBA")
                elif img.mode not in ("RGB","RGBA","L"):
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

    def run(self):
        cfg = self.config
        source = Path(cfg["source_dir"]).expanduser().resolve()
        dest = Path(cfg["dest_dir"]).expanduser().resolve()
        state_file = _default_state_file()
        flat = cfg["flat"]

        if not source.exists():
            self.log_msg.emit(f"ERROR: El directorio origen no existe: {source}")
            self.finished_sync.emit(0,0,0)
            return

        if cfg.get("reset_state"):
            state = load_state(state_file)
            state.pop(str(source), None)
            save_state(state, state_file)
            self.log_msg.emit("Estado reiniciado. Se reprocesarán todas las imágenes.")

        heic_ok = _load_heic_support(cfg.get("enable_heic", True))
        self._piexif = _load_piexif()

        if heic_ok:
            self.log_msg.emit("Soporte HEIC/HEIF activado.")
        if self._piexif:
            self.log_msg.emit("piexif cargado para mejor preservación EXIF.")

        self.log_msg.emit(f"Origen   : {source}")
        self.log_msg.emit(f"Destino  : {dest}")
        self.log_msg.emit(f"Calidad  : {cfg['quality']}  |  Formato: {cfg['output_format']}  |  Max px: {cfg['max_size'] or 'sin límite'}")
        if cfg["dry_run"]:
            self.log_msg.emit("MODO DRY-RUN activado — no se escribirá nada.")
        self.log_msg.emit("-"*50)

        input_formats = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
        all_images = sorted(p for p in source.rglob("*") if p.is_file() and p.suffix.lower() in input_formats)
        total = len(all_images)
        self.log_msg.emit(f"Imágenes encontradas: {total}")
        self.progress.emit(0, total)

        state = load_state(state_file)
        state_key = str(source)
        processed = state.get(state_key, {})

        new_count = skip_count = error_count = 0
        self._errors = []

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
                self._errors.append((rel, str(src), err_msg or ""))

            self.progress.emit(idx, total)

        if not cfg["dry_run"] and not self._cancel:
            state[state_key] = processed
            save_state(state, state_file)

        # dump errors log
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

        self.log_msg.emit("-"*50)
        self.log_msg.emit(f"Procesadas : {new_count}")
        self.log_msg.emit(f"Omitidas   : {skip_count}  (sin cambios)")
        self.log_msg.emit(f"Errores    : {error_count}")
        self.finished_sync.emit(new_count, skip_count, error_count)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        self.worker = None

        # connect browse buttons
        self.ui.btn_src.clicked.connect(lambda: self._browse(self.ui.txt_source))
        self.ui.btn_dst.clicked.connect(lambda: self._browse(self.ui.txt_dest))
        self.ui.btn_log.clicked.connect(lambda: self._browse(self.ui.txt_log_dir))

        self.ui.btn_start.clicked.connect(self._start)
        self.ui.btn_cancel.clicked.connect(self._cancel)

    def _browse(self, line_edit):
        folder = QFileDialog.getExistingDirectory(self, "Seleccionar directorio", line_edit.text())
        if folder:
            line_edit.setText(folder)

    def _build_config(self) -> dict:
        max_size = self.ui.spin_max.value()
        return {
            "source_dir": self.ui.txt_source.text().strip(),
            "dest_dir": self.ui.txt_dest.text().strip(),
            "quality": self.ui.slider_quality.value(),
            "max_size": max_size if max_size > 0 else None,
            "output_format": self.ui.combo_format.currentText(),
            "flat": self.ui.chk_flat.isChecked(),
            "keep_exif": self.ui.chk_exif.isChecked(),
            "auto_rotate": self.ui.chk_rotate.isChecked(),
            "enable_heic": self.ui.chk_heic.isChecked(),
            "dry_run": self.ui.chk_dry.isChecked(),
            "reset_state": self.ui.chk_reset.isChecked(),
            "use_default_log": self.ui.chk_default_log.isChecked(),
            "log_dir": self.ui.txt_log_dir.text().strip(),
        }

    def _set_running(self, running: bool):
        self.ui.btn_start.setEnabled(not running)
        self.ui.btn_cancel.setEnabled(running)
        # enable/disable inputs
        self.ui.txt_source.setEnabled(not running)
        self.ui.txt_dest.setEnabled(not running)
        self.ui.slider_quality.setEnabled(not running)
        self.ui.spin_max.setEnabled(not running)
        self.ui.combo_format.setEnabled(not running)
        self.ui.chk_flat.setEnabled(not running)
        self.ui.chk_exif.setEnabled(not running)
        self.ui.chk_rotate.setEnabled(not running)
        self.ui.chk_heic.setEnabled(not running)
        self.ui.chk_dry.setEnabled(not running)
        self.ui.chk_reset.setEnabled(not running)
        self.ui.chk_default_log.setEnabled(not running)
        self.ui.txt_log_dir.setEnabled(not running and not self.ui.chk_default_log.isChecked())
        self.ui.btn_log.setEnabled(not running and not self.ui.chk_default_log.isChecked())

    def _start(self):
        cfg = self._build_config()
        if not cfg["source_dir"] or not cfg["dest_dir"]:
            QMessageBox.warning(self, "Error", "Especifica los directorios origen y destino.")
            return

        self.ui.log_area.clear()
        self.ui.progress_bar.setValue(0)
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
        self.ui.log_area.append(msg)

    def _on_progress(self, current: int, total: int):
        self.ui.progress_bar.setMaximum(total)
        self.ui.progress_bar.setValue(current)

    def _on_file_done(self, rel: str, status: str, reduction):
        red_str = f"  ({reduction:.0f}% reducción)" if reduction is not None else ""
        self.ui.log_area.append(f"[{status:>4}] {rel}{red_str}")

    def _on_finished(self, new: int, skipped: int, errors: int):
        self._set_running(False)
        self.ui.chk_reset.setChecked(False)
        self.ui.log_area.append("")
        self.ui.log_area.append("=== Sincronización finalizada ===")


def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

    def _build_config(self) -> dict:
        max_size = self.ui.spin_max.value()
        return {
            "source_dir": self.ui.txt_source.text().strip(),
            "dest_dir": self.ui.txt_dest.text().strip(),
            "quality": self.ui.slider_quality.value(),
            "max_size": max_size if max_size > 0 else None,
            "output_format": self.ui.combo_format.currentText(),
            "flat": self.ui.chk_flat.isChecked(),
            "keep_exif": self.ui.chk_exif.isChecked(),
            "auto_rotate": self.ui.chk_rotate.isChecked(),
            "enable_heic": self.ui.chk_heic.isChecked(),
            "dry_run": self.ui.chk_dry.isChecked(),
            "reset_state": self.ui.chk_reset.isChecked(),
            "use_default_log": self.ui.chk_default_log.isChecked(),
            "log_dir": self.ui.txt_log_dir.text().strip(),
        }

    def _set_running(self, running: bool):
        self.ui.btn_start.setEnabled(not running)
        self.ui.btn_cancel.setEnabled(running)
        # enable/disable inputs
        self.ui.txt_source.setEnabled(not running)
        self.ui.txt_dest.setEnabled(not running)
        self.ui.slider_quality.setEnabled(not running)
        self.ui.spin_max.setEnabled(not running)
        self.ui.combo_format.setEnabled(not running)
        self.ui.chk_flat.setEnabled(not running)
        self.ui.chk_exif.setEnabled(not running)
        self.ui.chk_rotate.setEnabled(not running)
        self.ui.chk_heic.setEnabled(not running)
        self.ui.chk_dry.setEnabled(not running)
        self.ui.chk_reset.setEnabled(not running)
        self.ui.chk_default_log.setEnabled(not running)
        self.ui.txt_log_dir.setEnabled(not running and not self.ui.chk_default_log.isChecked())
        self.ui.btn_log.setEnabled(not running and not self.ui.chk_default_log.isChecked())

    def _start(self):
        cfg = self._build_config()
        if not cfg["source_dir"] or not cfg["dest_dir"]:
            QMessageBox.warning(self, "Error", "Especifica los directorios origen y destino.")
            return

        self.ui.log_area.clear()
        self.ui.progress_bar.setValue(0)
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
        self.ui.log_area.append(msg)

    def _on_progress(self, current: int, total: int):
        self.ui.progress_bar.setMaximum(total)
        self.ui.progress_bar.setValue(current)

    def _on_file_done(self, rel: str, status: str, reduction):
        red_str = f"  ({reduction:.0f}% reducción)" if reduction is not None else ""
        self.ui.log_area.append(f"[{status:>4}] {rel}{red_str}")

    def _on_finished(self, new: int, skipped: int, errors: int):
        self._set_running(False)
        self.ui.chk_reset.setChecked(False)
        self.ui.log_area.append("")
        self.ui.log_area.append("=== Sincronización finalizada ===")


def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
