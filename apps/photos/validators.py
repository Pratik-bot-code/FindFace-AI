"""Validation helpers for uploaded images, filenames, and ZIP archives."""

import hashlib
import io
import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

from django.conf import settings
from PIL import Image, UnidentifiedImageError

from .models import FORMAT_MIME_MAP


class ImageValidationError(Exception):
    """Raised when uploaded file bytes fail size, format, or integrity checks."""


class ZipValidationError(Exception):
    """Raised when a ZIP archive is invalid, unsafe, or exceeds safety bounds."""


@dataclass(frozen=True)
class ValidatedImageInfo:
    """Validated metadata extracted directly from decoded image bytes."""

    sha256: str
    image_format: str
    mime_type: str
    width: int
    height: int
    file_size: int


def sanitize_filename(filename: str, fallback: str = "upload.bin") -> str:
    """Strip directory parts and control characters from a user-supplied filename."""
    base = os.path.basename((filename or "").replace("\\", "/")).strip()
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", "", base)
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned[:255]


def compute_sha256_bytes(data: bytes) -> str:
    """Compute hex SHA-256 digest from raw image bytes."""
    return hashlib.sha256(data).hexdigest()


def validate_image_bytes(
    data: bytes,
    max_size_bytes: int | None = None,
) -> ValidatedImageInfo:
    """Validate actual binary image content, format, size, and pixel decodability."""
    limit = max_size_bytes or settings.MAX_PHOTO_UPLOAD_BYTES
    if not data:
        raise ImageValidationError("Uploaded file is empty.")
    if len(data) > limit:
        max_mb = limit // (1024 * 1024)
        raise ImageValidationError(f"File exceeds maximum allowed size of {max_mb} MB.")

    try:
        with Image.open(io.BytesIO(data)) as img:
            image_format = (img.format or "").upper()
            if image_format not in settings.ALLOWED_IMAGE_FORMATS:
                raise ImageValidationError(
                    f"Unsupported image format {image_format or 'unknown'}. "
                    "Allowed formats: JPG, JPEG, PNG, WEBP."
                )
            img.verify()

        # Re-open and decode pixel data to catch truncated or corrupted images.
        with Image.open(io.BytesIO(data)) as decoded:
            decoded.load()
            width, height = decoded.size
    except ImageValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageValidationError("Image exceeds safe pixel decompression limits.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ImageValidationError("File is corrupted or not a valid image.") from exc

    if width <= 0 or height <= 0:
        raise ImageValidationError("Image dimensions must be positive.")

    return ValidatedImageInfo(
        sha256=compute_sha256_bytes(data),
        image_format=image_format,
        mime_type=FORMAT_MIME_MAP[image_format],
        width=width,
        height=height,
        file_size=len(data),
    )


def _is_unsafe_zip_member(member_name: str, info: zipfile.ZipInfo) -> bool:
    """Check for path traversal, absolute paths, drive letters, or symlinks."""
    if not member_name or "\\" in member_name:
        return True
    if member_name.startswith("/") or re.match(r"^[A-Za-z]:", member_name):
        return True
    posix_parts = PurePosixPath(member_name).parts
    if any(part in {"..", ""} for part in posix_parts):
        return True
    # Reject POSIX symlinks stored in ZIP external attributes
    unix_mode = (info.external_attr >> 16) & 0o170000
    if unix_mode == 0o120000:
        return True
    return False


def _is_ignorable_zip_metadata(member_name: str) -> bool:
    parts = PurePosixPath(member_name).parts
    if not parts:
        return True
    if parts[0] == "__MACOSX" or parts[-1].startswith("._") or parts[-1] == ".DS_Store":
        return True
    return False


def safe_extract_zip_entries(zip_file_obj) -> list[tuple[str, bytes]]:
    """Safely inspect and extract entries from a ZIP upload, blocking traversal and ZIP bombs."""
    if hasattr(zip_file_obj, "size") and zip_file_obj.size > settings.MAX_ZIP_UPLOAD_BYTES:
        max_mb = settings.MAX_ZIP_UPLOAD_MB
        raise ZipValidationError(f"ZIP archive exceeds maximum size of {max_mb} MB.")

    try:
        if hasattr(zip_file_obj, "seek"):
            zip_file_obj.seek(0)
        zf = zipfile.ZipFile(zip_file_obj, mode="r")
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise ZipValidationError("Uploaded file is not a valid or readable ZIP archive.") from exc

    entries: list[tuple[str, bytes]] = []
    total_uncompressed = 0
    max_entries = settings.MAX_ZIP_FILES
    max_entry_bytes = settings.MAX_PHOTO_UPLOAD_BYTES
    max_total_bytes = settings.MAX_ZIP_UNCOMPRESSED_BYTES
    max_ratio = settings.MAX_ZIP_COMPRESSION_RATIO

    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise ZipValidationError(
                f"ZIP archive contains too many entries ({len(infos)} > {max_entries})."
            )

        for info in infos:
            if info.is_dir():
                continue

            if _is_unsafe_zip_member(info.filename, info):
                raise ZipValidationError(
                    f"Unsafe file path detected inside ZIP archive: {info.filename!r}"
                )

            if _is_ignorable_zip_metadata(info.filename):
                continue

            # Check declared header bounds before reading
            if info.file_size > max_entry_bytes:
                raise ZipValidationError(
                    f"ZIP entry {info.filename!r} exceeds per-file size limit."
                )

            if info.file_size > 1024 * 1024:
                ratio = info.file_size / max(info.compress_size, 1)
                if ratio > max_ratio:
                    raise ZipValidationError(
                        f"Suspicious compression ratio detected for {info.filename!r}."
                    )

            # Stream decompression with hard byte counters to catch spoofed ZIP headers
            chunks: list[bytes] = []
            entry_bytes = 0
            try:
                with zf.open(info, mode="r") as member_stream:
                    while True:
                        chunk = member_stream.read(65536)
                        if not chunk:
                            break
                        entry_bytes += len(chunk)
                        total_uncompressed += len(chunk)
                        if entry_bytes > max_entry_bytes:
                            raise ZipValidationError(
                                f"ZIP entry {info.filename!r} exceeds uncompressed size limit."
                            )
                        if total_uncompressed > max_total_bytes:
                            raise ZipValidationError(
                                "ZIP archive exceeds total uncompressed extraction limit."
                            )
                        chunks.append(chunk)
            except ZipValidationError:
                raise
            except (zipfile.BadZipFile, RuntimeError, OSError, EOFError) as exc:
                raise ZipValidationError(
                    f"Corrupted or encrypted ZIP entry: {info.filename!r}"
                ) from exc

            clean_name = sanitize_filename(info.filename)
            entries.append((clean_name, b"".join(chunks)))

    if not entries:
        raise ZipValidationError("ZIP archive contains no files to process.")

    return entries
