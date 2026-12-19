import uuid
from pathlib import Path
from werkzeug.utils import secure_filename

from config import AVATAR_UPLOAD_DIR, Config, IMAGE_UPLOAD_DIR, VIDEO_UPLOAD_DIR
from backend.services.privacy import strip_image_metadata


def _ext(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _file_size(file_storage) -> int:
    stream = file_storage.stream
    pos = stream.tell()
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(pos)
    return size


def _has_valid_image_signature(file_storage, ext: str) -> bool:
    stream = file_storage.stream
    pos = stream.tell()
    header = stream.read(16)
    stream.seek(pos)
    if ext == "png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in {"jpg", "jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if ext == "gif":
        return header.startswith((b"GIF87a", b"GIF89a"))
    if ext == "webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def save_image_upload(file_storage, target_dir: Path | None = None, prefix: str = "img") -> str:
    if not file_storage or not file_storage.filename:
        raise ValueError("Empty image file.")
    ext = _ext(secure_filename(file_storage.filename))
    if ext not in Config.ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError(f"Unsupported image type '.{ext}'. Allowed: png, jpg, jpeg, webp, gif.")
    if not (file_storage.mimetype or "").startswith("image/"):
        raise ValueError("Uploaded file is not a valid image.")
    size = _file_size(file_storage)
    if size <= 0:
        raise ValueError("Image file appears to be empty.")
    if size > Config.MAX_IMAGE_BYTES:
        raise ValueError("Each image must be 10 MB or smaller.")
    if not _has_valid_image_signature(file_storage, ext):
        raise ValueError("Image file contents do not match its file extension.")

    out_dir = target_dir or IMAGE_UPLOAD_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{prefix}_{uuid.uuid4().hex[:16]}.{ext}"
    # Strip EXIF/GPS/XMP/comment metadata before writing to disk
    file_storage.stream.seek(0)
    raw_bytes = file_storage.stream.read()
    cleaned_bytes = strip_image_metadata(raw_bytes, ext)
    (out_dir / filename).write_bytes(cleaned_bytes)
    folder = "avatars" if out_dir == AVATAR_UPLOAD_DIR else "images"
    return f"/static/uploads/{folder}/{filename}"


def save_video_upload(file_storage) -> str:
    if not file_storage or not file_storage.filename:
        raise ValueError("Empty video file.")
    ext = _ext(secure_filename(file_storage.filename))
    if ext not in Config.ALLOWED_VIDEO_EXTENSIONS:
        raise ValueError(f"Unsupported video type '.{ext}'. Allowed: mp4, webm, mov.")
    mime = file_storage.mimetype or ""
    if not (mime.startswith("video/") or mime == "application/octet-stream"):
        raise ValueError("Uploaded file is not a valid video.")
    size = _file_size(file_storage)
    if size <= 0:
        raise ValueError("Video file appears to be empty.")
    if size > Config.MAX_VIDEO_BYTES:
        raise ValueError("Video file must be 50 MB or smaller.")

    VIDEO_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"vid_{uuid.uuid4().hex[:16]}.{ext}"
    file_storage.save(VIDEO_UPLOAD_DIR / filename)
    return f"/static/uploads/videos/{filename}"
