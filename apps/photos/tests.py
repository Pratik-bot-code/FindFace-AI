"""Comprehensive Phase 2 tests for bulk upload, deduplication, private storage, and thumbnails."""

import io
import zipfile
from datetime import date

import pytest
from celery.exceptions import Retry
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.core.storage import get_private_storage, private_file_exists
from apps.events.models import Event
from apps.photos.models import EventPhoto, Photo, Thumbnail, UploadBatch, UploadItem
from apps.photos.tasks import retry_failed_upload_item
from apps.photos.validators import compute_sha256_bytes


def _make_image_bytes(
    fmt: str = "JPEG",
    size: tuple[int, int] = (800, 600),
    color=(40, 120, 200),
    mode: str = "RGB",
    exif_orientation: int | None = None,
) -> bytes:
    img = Image.new(mode, size, color)
    buf = io.BytesIO()
    save_kwargs = {}
    if exif_orientation is not None and fmt == "JPEG":
        exif = img.getexif()
        exif[274] = exif_orientation  # 0x0112 Orientation tag
        save_kwargs["exif"] = exif.tobytes()
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


def _make_zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.fixture
def owner_admin(db):
    return User.objects.create_user(
        username="photo_admin",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )


@pytest.fixture
def other_admin(db):
    return User.objects.create_user(
        username="other_photo_admin",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )


@pytest.fixture
def event_one(owner_admin):
    ev = Event.objects.create(
        owner=owner_admin,
        name="Summer Gala",
        event_date=date(2026, 8, 20),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.PASSCODE,
    )
    ev.set_access_code("Gala2026")
    ev.save()
    return ev


@pytest.fixture
def event_two(owner_admin):
    return Event.objects.create(
        owner=owner_admin,
        name="Autumn Expo",
        event_date=date(2026, 9, 10),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.OPEN_WITH_LINK,
    )


@pytest.mark.django_db
def test_successful_single_photo_upload(client, owner_admin, event_one):
    client.force_login(owner_admin)
    img_bytes = _make_image_bytes("JPEG", size=(640, 480))
    upload_file = SimpleUploadedFile("party.jpg", img_bytes, content_type="image/jpeg")

    resp = client.post(
        reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
        {"files": [upload_file]},
    )
    assert resp.status_code == 302

    event_one.refresh_from_db()
    assert event_one.total_photos == 1
    assert event_one.processed_photos == 1
    assert Photo.objects.count() == 1
    assert EventPhoto.objects.filter(event=event_one).count() == 1

    photo = Photo.objects.first()
    assert photo.sha256 == compute_sha256_bytes(img_bytes)
    assert photo.storage_key.startswith("originals/")
    assert "party.jpg" not in photo.storage_key
    assert private_file_exists(photo.storage_key)

    batch = UploadBatch.objects.first()
    assert batch.status == UploadBatch.Status.COMPLETED
    assert batch.unique_photos_added == 1
    assert batch.duplicate_files_count == 0
    assert batch.failed_files_count == 0


@pytest.mark.django_db
def test_multiple_file_upload_and_dashboard_gallery(client, owner_admin, event_one):
    client.force_login(owner_admin)
    files = [
        SimpleUploadedFile("one.jpg", _make_image_bytes("JPEG", color=(10, 20, 30)), "image/jpeg"),
        SimpleUploadedFile("two.png", _make_image_bytes("PNG", color=(40, 50, 60)), "image/png"),
        SimpleUploadedFile(
            "three.webp", _make_image_bytes("WEBP", color=(70, 80, 90)), "image/webp"
        ),
    ]
    resp = client.post(
        reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
        {"files": files},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        HTTP_ACCEPT="application/json",
    )
    assert resp.status_code == 202
    data = resp.json()
    assert data["total_files"] == 3

    status_resp = client.get(data["status_url"])
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["status"] == UploadBatch.Status.COMPLETED
    assert status_data["processed_files"] == 3
    assert status_data["unique_photos_added"] == 3

    dash_resp = client.get(reverse("photos:event_dashboard", kwargs={"event_pk": event_one.pk}))
    assert dash_resp.status_code == 200
    assert dash_resp.context["stats"]["total_photographs"] == 3


@pytest.mark.django_db
def test_invalid_and_corrupted_image_rejection(client, owner_admin, event_one):
    client.force_login(owner_admin)
    fake_jpg = SimpleUploadedFile("spoofed.jpg", b"not actually an image", "image/jpeg")
    truncated_jpg = SimpleUploadedFile(
        "truncated.jpg",
        _make_image_bytes("JPEG")[:120],
        "image/jpeg",
    )

    resp = client.post(
        reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
        {"files": [fake_jpg, truncated_jpg]},
    )
    assert resp.status_code == 302
    assert Photo.objects.count() == 0
    assert EventPhoto.objects.count() == 0

    batch = UploadBatch.objects.first()
    assert batch.status == UploadBatch.Status.FAILED
    assert batch.failed_files_count == 2
    assert UploadItem.objects.filter(status=UploadItem.Status.FAILED).count() == 2


@pytest.mark.django_db
def test_sha256_duplicate_detection_within_same_event(client, owner_admin, event_one):
    client.force_login(owner_admin)
    raw = _make_image_bytes("JPEG", color=(123, 45, 67))
    f1 = SimpleUploadedFile("cam_001.jpg", raw, "image/jpeg")
    f2 = SimpleUploadedFile("renamed_copy.jpg", raw, "image/jpeg")

    client.post(
        reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
        {"files": [f1, f2]},
    )

    assert Photo.objects.count() == 1
    assert EventPhoto.objects.filter(event=event_one).count() == 1
    batch = UploadBatch.objects.first()
    assert batch.unique_photos_added == 1
    assert batch.duplicate_files_count == 1
    assert batch.items.filter(status=UploadItem.Status.DUPLICATE).count() == 1


@pytest.mark.django_db
def test_same_photo_assigned_to_multiple_events_without_duplicating_file(
    client, owner_admin, event_one, event_two
):
    client.force_login(owner_admin)
    raw = _make_image_bytes("PNG", color=(99, 180, 220))

    client.post(
        reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
        {"files": [SimpleUploadedFile("shared_a.png", raw, "image/png")]},
    )
    client.post(
        reverse("photos:upload", kwargs={"event_pk": event_two.pk}),
        {"files": [SimpleUploadedFile("shared_b.png", raw, "image/png")]},
    )

    assert Photo.objects.count() == 1
    assert EventPhoto.objects.filter(event=event_one).count() == 1
    assert EventPhoto.objects.filter(event=event_two).count() == 1
    event_one.refresh_from_db()
    event_two.refresh_from_db()
    assert event_one.total_photos == 1
    assert event_two.total_photos == 1


@pytest.mark.django_db
def test_private_image_access_permissions_and_no_public_urls(
    client, owner_admin, other_admin, event_one
):
    storage = get_private_storage()
    with pytest.raises(ValueError):
        storage.url("originals/ab/cd/test.jpg")

    client.force_login(owner_admin)
    raw = _make_image_bytes("JPEG")
    client.post(
        reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
        {"files": [SimpleUploadedFile("private.jpg", raw, "image/jpeg")]},
    )
    ep = EventPhoto.objects.get(event=event_one)
    orig_url = reverse(
        "photos:serve_original",
        kwargs={"event_pk": event_one.pk, "event_photo_pk": ep.pk},
    )
    thumb_url = reverse(
        "photos:serve_thumbnail",
        kwargs={"event_pk": event_one.pk, "event_photo_pk": ep.pk},
    )

    # Owner admin is allowed
    owner_orig = client.get(orig_url)
    assert owner_orig.status_code == 200
    assert owner_orig["X-Content-Type-Options"] == "nosniff"
    assert "private" in owner_orig["Cache-Control"]
    owner_orig.close()

    owner_thumb = client.get(thumb_url)
    assert owner_thumb.status_code == 200
    owner_thumb.close()

    # Different admin is blocked (403)
    client.force_login(other_admin)
    assert client.get(orig_url).status_code == 403
    assert client.get(thumb_url).status_code == 403

    # Anonymous guest without passcode is blocked (403), then allowed after passcode gate
    anon_client = client.__class__()
    assert anon_client.get(orig_url).status_code == 403
    gate_url = reverse("events:guest_gate", kwargs={"slug": event_one.slug})
    assert anon_client.post(gate_url, {"passcode": "Gala2026"}).status_code == 302
    guest_orig = anon_client.get(f"{orig_url}?download=1")
    assert guest_orig.status_code == 200
    assert "attachment" in guest_orig["Content-Disposition"]
    guest_orig.close()


@pytest.mark.django_db
def test_thumbnail_creation_exif_transparency_and_regeneration(client, owner_admin, event_one):
    client.force_login(owner_admin)
    # 1200x600 with EXIF orientation 6 (rotated 90 deg -> becomes 600x1200 -> thumb 150x300)
    rotated_jpg = _make_image_bytes(
        "JPEG",
        size=(1200, 600),
        exif_orientation=6,
    )
    transparent_png = _make_image_bytes(
        "PNG",
        size=(900, 450),
        mode="RGBA",
        color=(255, 0, 0, 128),
    )
    orig_sha = compute_sha256_bytes(rotated_jpg)

    client.post(
        reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
        {
            "files": [
                SimpleUploadedFile("rotated.jpg", rotated_jpg, "image/jpeg"),
                SimpleUploadedFile("alpha.png", transparent_png, "image/png"),
            ]
        },
    )

    ep_rot = EventPhoto.objects.get(event=event_one, original_filename="rotated.jpg")
    ep_alpha = EventPhoto.objects.get(event=event_one, original_filename="alpha.png")

    thumb_rot = ep_rot.photo.thumbnail
    assert thumb_rot.status == Thumbnail.Status.COMPLETED
    assert thumb_rot.storage_key.startswith("thumbnails/")
    assert thumb_rot.width == 150
    assert thumb_rot.height == 300

    # Original file remains untouched
    with get_private_storage().open(ep_rot.photo.storage_key, "rb") as fh:
        assert compute_sha256_bytes(fh.read()) == orig_sha

    thumb_alpha = ep_alpha.photo.thumbnail
    assert thumb_alpha.status == Thumbnail.Status.COMPLETED
    assert thumb_alpha.width == 300
    assert thumb_alpha.height == 150
    with get_private_storage().open(thumb_alpha.storage_key, "rb") as fh:
        with Image.open(fh) as thumb_img:
            assert thumb_img.mode == "RGBA"

    # Regenerate thumbnail
    regen_resp = client.post(
        reverse(
            "photos:regenerate_thumbnail",
            kwargs={"event_pk": event_one.pk, "event_photo_pk": ep_rot.pk},
        )
    )
    assert regen_resp.status_code == 302
    thumb_rot.refresh_from_db()
    assert thumb_rot.status == Thumbnail.Status.COMPLETED


@pytest.mark.django_db
def test_zip_upload_success_corrupted_and_traversal_protection(client, owner_admin, event_one):
    client.force_login(owner_admin)
    upload_url = reverse("photos:upload", kwargs={"event_pk": event_one.pk})

    # 1. Valid ZIP archive
    valid_zip = _make_zip_bytes(
        [
            ("nested/img1.jpg", _make_image_bytes("JPEG", color=(1, 2, 3))),
            ("nested/img2.png", _make_image_bytes("PNG", color=(4, 5, 6))),
        ]
    )
    ok_resp = client.post(
        upload_url,
        {"zip_file": SimpleUploadedFile("photos.zip", valid_zip, "application/zip")},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        HTTP_ACCEPT="application/json",
    )
    assert ok_resp.status_code == 202
    assert EventPhoto.objects.filter(event=event_one).count() == 2

    # 2. Corrupted ZIP rejected
    bad_zip = SimpleUploadedFile("broken.zip", b"PK\x03\x04corrupted", "application/zip")
    bad_resp = client.post(
        upload_url,
        {"zip_file": bad_zip},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        HTTP_ACCEPT="application/json",
    )
    assert bad_resp.status_code == 400
    assert "not a valid" in bad_resp.json()["error"].lower()

    # 3. ZIP path traversal rejected
    traversal_zip = _make_zip_bytes([("../../evil.jpg", _make_image_bytes("JPEG"))])
    trav_resp = client.post(
        upload_url,
        {"zip_file": SimpleUploadedFile("evil.zip", traversal_zip, "application/zip")},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        HTTP_ACCEPT="application/json",
    )
    assert trav_resp.status_code == 400
    assert "unsafe file path" in trav_resp.json()["error"].lower()

    # 4. ZIP bomb / uncompressed size limit rejected
    with override_settings(MAX_ZIP_UNCOMPRESSED_BYTES=1024):
        bomb_zip = _make_zip_bytes([("big.jpg", _make_image_bytes("JPEG"))])
        bomb_resp = client.post(
            upload_url,
            {"zip_file": SimpleUploadedFile("bomb.zip", bomb_zip, "application/zip")},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            HTTP_ACCEPT="application/json",
        )
        assert bomb_resp.status_code == 400
        assert "exceeds" in bomb_resp.json()["error"].lower()


@pytest.mark.django_db
def test_upload_failure_and_retry_flow(client, owner_admin, event_one, monkeypatch):
    client.force_login(owner_admin)
    raw = _make_image_bytes("JPEG", color=(55, 66, 77))

    from apps.photos import services as photo_services

    original_validate = photo_services.validate_image_bytes

    def flaky_validate(_data, max_size_bytes=None):
        raise RuntimeError("Transient storage/decoder glitch")

    monkeypatch.setattr(photo_services, "validate_image_bytes", flaky_validate)

    # In test settings CELERY_TASK_EAGER_PROPAGATES=True; catch the Celery Retry exception
    with pytest.raises((RuntimeError, Retry)):
        client.post(
            reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
            {"files": [SimpleUploadedFile("retry_me.jpg", raw, "image/jpeg")]},
        )

    item = UploadItem.objects.get(original_filename="retry_me.jpg")
    assert item.status == UploadItem.Status.FAILED
    assert item.staging_key != ""
    assert private_file_exists(item.staging_key)

    # Restore validator and retry via view
    monkeypatch.setattr(photo_services, "validate_image_bytes", original_validate)
    retry_resp = client.post(
        reverse(
            "photos:retry_item",
            kwargs={"event_pk": event_one.pk, "item_pk": item.pk},
        )
    )
    assert retry_resp.status_code == 302
    item.refresh_from_db()
    assert item.status == UploadItem.Status.COMPLETED
    assert EventPhoto.objects.filter(event=event_one).count() == 1
    assert retry_failed_upload_item(item) is False  # Already completed


@pytest.mark.django_db(transaction=True)
def test_safe_deletion_and_storage_cleanup_across_events(
    client, owner_admin, event_one, event_two
):
    client.force_login(owner_admin)
    raw = _make_image_bytes("JPEG", color=(11, 22, 33))

    client.post(
        reverse("photos:upload", kwargs={"event_pk": event_one.pk}),
        {"files": [SimpleUploadedFile("shared.jpg", raw, "image/jpeg")]},
    )
    client.post(
        reverse("photos:upload", kwargs={"event_pk": event_two.pk}),
        {"files": [SimpleUploadedFile("shared.jpg", raw, "image/jpeg")]},
    )

    photo = Photo.objects.get()
    orig_key = photo.storage_key
    thumb_key = photo.thumbnail.storage_key
    ep1 = EventPhoto.objects.get(event=event_one, photo=photo)
    ep2 = EventPhoto.objects.get(event=event_two, photo=photo)

    # Delete from event_one: original & thumbnail MUST remain because event_two still references it
    resp1 = client.post(
        reverse(
            "photos:delete_event_photo",
            kwargs={"event_pk": event_one.pk, "event_photo_pk": ep1.pk},
        )
    )
    assert resp1.status_code == 302
    assert Photo.objects.filter(pk=photo.pk).exists()
    assert private_file_exists(orig_key)
    assert private_file_exists(thumb_key)

    # Delete from event_two: now unreferenced, so Photo, Thumbnail, and private files are deleted
    resp2 = client.post(
        reverse(
            "photos:delete_event_photo",
            kwargs={"event_pk": event_two.pk, "event_photo_pk": ep2.pk},
        )
    )
    assert resp2.status_code == 302
    assert not Photo.objects.filter(pk=photo.pk).exists()
    assert not Thumbnail.objects.filter(photo_id=photo.pk).exists()
    assert not private_file_exists(orig_key)
    assert not private_file_exists(thumb_key)
