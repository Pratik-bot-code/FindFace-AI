"""Lightweight Pillow-based annotated face bounding-box preview renderer."""

import io

from PIL import Image, ImageDraw, ImageFont, ImageOps

from apps.core.storage import open_private_file
from apps.photos.models import Photo


def render_annotated_preview_bytes(photo: Photo) -> bytes:
    """Render an in-memory annotated JPEG preview without requiring OpenCV."""
    with open_private_file(photo.storage_key) as handle:
        raw_bytes = handle.read()

    with Image.open(io.BytesIO(raw_bytes)) as img:
        oriented = ImageOps.exif_transpose(img).convert("RGB")

    width, height = oriented.size
    draw = ImageDraw.Draw(oriented)
    font = ImageFont.load_default()
    line_thickness = max(2, int(round(max(width, height) / 400)))
    box_color = (34, 197, 94)

    for face in photo.detected_faces.order_by("face_number"):
        draw.rectangle(
            [(face.x1, face.y1), (face.x2, face.y2)],
            outline=box_color,
            width=line_thickness,
        )
        label = f"#{face.face_number} ({face.confidence:.2f})"
        label_y = max(4, face.y1 - 14)
        draw.text((face.x1, label_y), label, fill=box_color, font=font)

    output = io.BytesIO()
    oriented.save(output, format="JPEG", quality=88)
    return output.getvalue()
