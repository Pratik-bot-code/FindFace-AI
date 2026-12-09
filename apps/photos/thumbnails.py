"""Asynchronous thumbnail generation using Pillow without modifying originals."""

import io
import logging

from django.conf import settings
from django.utils import timezone
from PIL import Image, ImageOps

from apps.core.storage import open_private_file, save_private_bytes_overwrite

from .models import Photo, Thumbnail

logger = logging.getLogger("apps.photos")


def generate_thumbnail_bytes(
    original_bytes: bytes,
    size: tuple[int, int] | None = None,
) -> tuple[bytes, int, int]:
    """Create a 300x300 aspect-preserving WebP thumbnail with EXIF orientation & alpha handling."""
    target_size = size or settings.THUMBNAIL_SIZE
    with Image.open(io.BytesIO(original_bytes)) as img:
        oriented = ImageOps.exif_transpose(img)

        has_alpha = oriented.mode in {"RGBA", "LA"} or (
            oriented.mode == "P" and "transparency" in oriented.info
        )
        converted = oriented.convert("RGBA" if has_alpha else "RGB")
        converted.thumbnail(target_size, Image.Resampling.LANCZOS)

        out = io.BytesIO()
        converted.save(out, format="WEBP", quality=85, method=6)
        thumb_bytes = out.getvalue()
        return thumb_bytes, converted.width, converted.height


def create_or_regenerate_thumbnail(photo: Photo, force: bool = False) -> Thumbnail:
    """Generate and persist a private thumbnail for a Photo without altering the original."""
    thumb_key = Thumbnail.build_storage_key(photo.sha256)
    thumbnail, _ = Thumbnail.objects.get_or_create(
        photo=photo,
        defaults={
            "storage_key": thumb_key,
            "status": Thumbnail.Status.PENDING,
        },
    )

    if (
        not force
        and thumbnail.status == Thumbnail.Status.COMPLETED
        and thumbnail.file_size > 0
    ):
        return thumbnail

    thumbnail.status = Thumbnail.Status.PROCESSING
    thumbnail.error_message = ""
    thumbnail.save(update_fields=["status", "error_message", "updated_at"])

    try:
        with open_private_file(photo.storage_key) as original_handle:
            original_bytes = original_handle.read()

        thumb_bytes, width, height = generate_thumbnail_bytes(original_bytes)
        saved_key = save_private_bytes_overwrite(thumb_key, thumb_bytes)

        thumbnail.storage_key = saved_key
        thumbnail.image_format = "WEBP"
        thumbnail.mime_type = "image/webp"
        thumbnail.width = width
        thumbnail.height = height
        thumbnail.file_size = len(thumb_bytes)
        thumbnail.status = Thumbnail.Status.COMPLETED
        thumbnail.error_message = ""
        thumbnail.generated_at = timezone.now()
        thumbnail.save(
            update_fields=[
                "storage_key",
                "image_format",
                "mime_type",
                "width",
                "height",
                "file_size",
                "status",
                "error_message",
                "generated_at",
                "updated_at",
            ]
        )
        logger.info("Thumbnail generated photo_id=%s size=%sx%s", photo.id, width, height)
        return thumbnail
    except Exception as exc:
        thumbnail.status = Thumbnail.Status.FAILED
        thumbnail.error_message = str(exc)
        thumbnail.save(update_fields=["status", "error_message", "updated_at"])
        logger.exception("Thumbnail generation failed for photo_id=%s", photo.id)
        raise
