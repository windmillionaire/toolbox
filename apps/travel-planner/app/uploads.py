from __future__ import annotations

import mimetypes
import re
from io import BytesIO
from pathlib import Path

import pillow_heif
from PIL import Image, ImageOps

pillow_heif.register_heif_opener()

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_IMAGE_EDGE = 2400

ALLOWED_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif",
    ".pdf", ".txt", ".md", ".csv", ".tsv", ".json", ".ics",
})

CONVERT_TO_JPEG = frozenset({".heic", ".heif"})
RESIZEABLE_IMAGES = frozenset({".jpg", ".jpeg", ".png", ".webp"})
SAFE_CHAR_RE = re.compile(r"[^A-Za-z0-9._-]+")


class UploadError(ValueError):
    pass


def sanitize_filename(original: str) -> tuple[str, str]:
    base = Path(original or "upload").name
    ext = Path(base).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadError(f"Unsupported file type '{ext or '(none)'}'.")
    stem = Path(base).stem
    clean_stem = SAFE_CHAR_RE.sub("-", stem).strip(".-_")[:80] or "file"
    return clean_stem, ext


def _process_image(raw: bytes, ext: str) -> tuple[bytes, str, str]:
    with Image.open(BytesIO(raw)) as img:
        img = ImageOps.exif_transpose(img)
        w, h = img.size
        needs_resize = max(w, h) > MAX_IMAGE_EDGE
        if needs_resize:
            img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)

        if ext in CONVERT_TO_JPEG or (ext in {".jpg", ".jpeg"} and needs_resize):
            rgb = img.convert("RGB")
            buf = BytesIO()
            rgb.save(buf, format="JPEG", quality=88, optimize=True)
            return buf.getvalue(), ".jpg", "image/jpeg"

        if needs_resize and ext == ".png":
            buf = BytesIO()
            img.save(buf, format="PNG", optimize=True)
            return buf.getvalue(), ".png", "image/png"

        if needs_resize and ext == ".webp":
            buf = BytesIO()
            img.save(buf, format="WEBP", quality=88)
            return buf.getvalue(), ".webp", "image/webp"

    mime = mimetypes.guess_type(f"x{ext}")[0] or "application/octet-stream"
    return raw, ext, mime


def save_upload(trip_dir: Path, original_name: str, raw: bytes) -> tuple[str, str, int]:
    if not raw:
        raise UploadError("Uploaded file is empty.")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise UploadError("File exceeds the 25 MiB upload limit.")

    stem, ext = sanitize_filename(original_name)
    if ext in CONVERT_TO_JPEG or ext in RESIZEABLE_IMAGES:
        try:
            payload, out_ext, mime = _process_image(raw, ext)
        except Exception as exc:
            raise UploadError("Could not read image file.") from exc
    else:
        payload = raw
        out_ext = ext
        mime = mimetypes.guess_type(f"x{ext}")[0] or "application/octet-stream"

    uploads_dir = trip_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    candidate = f"{stem}{out_ext}"
    counter = 2
    while (uploads_dir / candidate).exists():
        candidate = f"{stem}-{counter}{out_ext}"
        counter += 1

    target = uploads_dir / candidate
    target.write_bytes(payload)
    return candidate, mime, len(payload)
