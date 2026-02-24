#!/usr/bin/env python3
"""Aplicación de escritorio tipo galería para fotos locales.

Incluye:
- Navegación de imágenes (JPG/PNG/WEBP/HEIC si Pillow lo soporta)
- Marcado de favoritos persistente en JSON
- Exportación de favoritos a una carpeta (incluyendo .mov emparejado de Live Photos)
- Detección opcional de personas con YOLOv8 (si `ultralytics` está instalado)
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Iterable

from PIL import Image, ImageOps, ImageTk


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
FAVORITES_FILE = Path.home() / ".gallery_app_favorites.json"


@dataclass
class DetectionResult:
    person_count: int
    source: str


def iter_images(folder: Path) -> Iterable[Path]:
    for path in folder.rglob("*"):
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS:
            yield path


def infer_live_video_pair(image_path: Path) -> Path | None:
    """Busca vídeo emparejado de una Live Photo de iPhone por nombre base."""
    candidates = [
        image_path.with_suffix(".mov"),
        image_path.with_suffix(".MOV"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


class GalleryApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Galería local")
        self.root.geometry("1100x780")

        self.images: list[Path] = []
        self.index = 0
        self.current_tk: ImageTk.PhotoImage | None = None
        self.favorites = self._load_favorites()

        self._build_ui()

    def _build_ui(self) -> None:
        top = tk.Frame(self.root)
        top.pack(fill="x", padx=8, pady=8)

        tk.Button(top, text="Abrir carpeta", command=self.open_folder).pack(side="left")
        tk.Button(top, text="⬅ Anterior", command=self.prev_image).pack(side="left", padx=4)
        tk.Button(top, text="Siguiente ➡", command=self.next_image).pack(side="left")
        tk.Button(top, text="⭐ Favorito", command=self.toggle_favorite).pack(side="left", padx=12)
        tk.Button(top, text="Exportar favoritos", command=self.export_favorites).pack(side="left")
        tk.Button(top, text="Detectar personas", command=self.detect_people).pack(side="left", padx=12)

        self.info = tk.Label(self.root, text="Abre una carpeta para empezar.", anchor="w")
        self.info.pack(fill="x", padx=10)

        self.canvas = tk.Label(self.root, bg="#111")
        self.canvas.pack(fill="both", expand=True, padx=8, pady=8)

    def _load_favorites(self) -> set[str]:
        if not FAVORITES_FILE.exists():
            return set()
        try:
            data = json.loads(FAVORITES_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return {str(p) for p in data}
        except Exception:
            pass
        return set()

    def _save_favorites(self) -> None:
        FAVORITES_FILE.write_text(
            json.dumps(sorted(self.favorites), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def open_folder(self) -> None:
        folder = filedialog.askdirectory(title="Selecciona carpeta de fotos")
        if not folder:
            return
        paths = sorted(iter_images(Path(folder)))
        if not paths:
            messagebox.showwarning("Sin imágenes", "No se encontraron imágenes compatibles.")
            return
        self.images = paths
        self.index = 0
        self.show_current()

    def current_path(self) -> Path | None:
        if not self.images:
            return None
        return self.images[self.index]

    def show_current(self) -> None:
        path = self.current_path()
        if path is None:
            return

        img = Image.open(path)
        img = ImageOps.exif_transpose(img)
        img.thumbnail((1050, 680))
        self.current_tk = ImageTk.PhotoImage(img)

        self.canvas.configure(image=self.current_tk)

        fav = "⭐" if str(path) in self.favorites else "·"
        live = " (Live: sí)" if infer_live_video_pair(path) else ""
        self.info.configure(
            text=f"{self.index + 1}/{len(self.images)} {fav}  {path}{live}"
        )

    def next_image(self) -> None:
        if not self.images:
            return
        self.index = (self.index + 1) % len(self.images)
        self.show_current()

    def prev_image(self) -> None:
        if not self.images:
            return
        self.index = (self.index - 1) % len(self.images)
        self.show_current()

    def toggle_favorite(self) -> None:
        path = self.current_path()
        if path is None:
            return
        key = str(path)
        if key in self.favorites:
            self.favorites.remove(key)
        else:
            self.favorites.add(key)
        self._save_favorites()
        self.show_current()

    def export_favorites(self) -> None:
        if not self.favorites:
            messagebox.showinfo("Favoritos", "No hay favoritos para exportar.")
            return
        dest = filedialog.askdirectory(title="Selecciona carpeta destino para favoritos")
        if not dest:
            return
        dest_path = Path(dest)

        copied = 0
        for fav in sorted(self.favorites):
            src = Path(fav)
            if not src.exists():
                continue
            target = dest_path / src.name
            shutil.copy2(src, target)
            copied += 1

            live_video = infer_live_video_pair(src)
            if live_video:
                shutil.copy2(live_video, dest_path / live_video.name)

        messagebox.showinfo("Exportación completada", f"Se copiaron {copied} imágenes favoritas.")

    def detect_people(self) -> None:
        path = self.current_path()
        if path is None:
            return

        try:
            result = run_person_detection(path)
            messagebox.showinfo(
                "Detección",
                f"Personas detectadas: {result.person_count}\nModelo: {result.source}",
            )
        except ImportError:
            messagebox.showwarning(
                "Dependencia opcional",
                "Instala `ultralytics` para activar detección de personas:\n\n"
                "pip install ultralytics",
            )
        except Exception as exc:
            messagebox.showerror("Error", f"No se pudo ejecutar la detección: {exc}")


def run_person_detection(image_path: Path) -> DetectionResult:
    """Cuenta personas (clase COCO=0) usando YOLOv8 si está disponible."""
    from ultralytics import YOLO  # dependencia opcional

    model = YOLO("yolov8n.pt")
    results = model.predict(source=str(image_path), verbose=False)

    person_count = 0
    if results:
        boxes = results[0].boxes
        if boxes is not None and boxes.cls is not None:
            for cls_idx in boxes.cls.tolist():
                if int(cls_idx) == 0:
                    person_count += 1

    return DetectionResult(person_count=person_count, source="yolov8n")


def main() -> None:
    root = tk.Tk()
    app = GalleryApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
