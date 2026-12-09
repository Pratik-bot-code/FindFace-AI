"""Phase 3 tests for SCRFD face detection, Celery tasks, previews, and access control."""

import io
from datetime import date

import pytest
from celery.exceptions import Retry
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.core.storage import save_private_bytes
from apps.detection.detector import DetectionCandidate
from apps.detection.models import DetectedFace
from apps.detection.services import run_face_detection_for_photo
from apps.detection.tasks import (
    detect_faces_for_batch,
    detect_faces_for_photo,
    retry_failed_detection,
)
from apps.events.models import Event
from apps.photos.models import EventPhoto, Photo, UploadBatch, UploadItem
from apps.photos.services import delete_event_photo
from apps.photos.validators import compute_sha256_bytes


def _make_jpeg_bytes(size=(800, 600), color=(90, 140, 180), exif_orientation=None) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    kwargs = {}
    if exif_orientation is not None:
        exif = img.getexif()
        exif[274] = exif_orientation
        kwargs["exif"] = exif.tobytes()
    img.save(buf, format="JPEG", **kwargs)
    return buf.getvalue()


class FakeDetector:
    """Mocked SCRFD detector returning deterministic DetectionCandidate objects."""

    def __init__(self, candidates):
        self._candidates = candidates
        self.calls = 0

    def detect(self, bgr_image):
        self.calls += 1
        return list(self._candidates)


@pytest.fixture
def owner_admin(db):
    return User.objects.create_user(
        username="det_admin",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )


@pytest.fixture
def other_admin(db):
    return User.objects.create_user(
        username="other_det_admin",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )


@pytest.fixture
def event(owner_admin):
    return Event.objects.create(
        owner=owner_admin,
        name="Detection Gala",
        event_date=date(2026, 11, 20),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.PASSCODE,
    )


def _create_photo_in_event(
    event, owner, raw_bytes: bytes, filename: str = "sample.jpg"
) -> EventPhoto:
    sha = compute_sha256_bytes(raw_bytes)
    key = Photo.build_storage_key(sha, "JPEG")
    save_private_bytes(key, raw_bytes)
    with Image.open(io.BytesIO(raw_bytes)) as img:
        w, h = img.size
    photo, _ = Photo.objects.get_or_create(
        sha256=sha,
        defaults={
            "storage_key": key,
            "image_format": "JPEG",
            "mime_type": "image/jpeg",
            "width": w,
            "height": h,
            "file_size": len(raw_bytes),
            "processing_status": Photo.ProcessingStatus.COMPLETED,
        },
    )
    ep, _ = EventPhoto.objects.get_or_create(
        event=event,
        photo=photo,
        defaults={"uploaded_by": owner, "original_filename": filename},
    )
    return ep


@pytest.mark.django_db
def test_one_face_detected(event, owner_admin, monkeypatch):
    ep = _create_photo_in_event(event, owner_admin, _make_jpeg_bytes((800, 600)))
    fake = FakeDetector(
        [
            DetectionCandidate(
                100.4,
                120.2,
                260.8,
                320.6,
                0.96,
                landmarks=[
                    [140.0, 180.0],
                    [220.0, 180.0],
                    [180.0, 220.0],
                    [150.0, 270.0],
                    [210.0, 270.0],
                ],
            )
        ]
    )
    monkeypatch.setattr("apps.detection.services.get_face_detector", lambda: fake)

    result = detect_faces_for_photo(str(ep.photo_id))
    assert result == Photo.FaceDetectionStatus.COMPLETED

    ep.photo.refresh_from_db()
    event.refresh_from_db()
    assert ep.photo.face_count == 1
    assert ep.photo.detection_duration_ms is not None
    assert event.total_faces == 1
    face = DetectedFace.objects.get(photo=ep.photo)
    assert face.face_number == 1
    assert face.landmarks is not None and len(face.landmarks) == 5


@pytest.mark.django_db
def test_multiple_faces_detected(event, owner_admin, monkeypatch):
    ep = _create_photo_in_event(event, owner_admin, _make_jpeg_bytes((1200, 800)))
    fake = FakeDetector(
        [
            DetectionCandidate(50, 50, 180, 210, 0.88),
            DetectionCandidate(400, 100, 560, 300, 0.98),
            DetectionCandidate(800, 120, 930, 270, 0.92),
        ]
    )
    monkeypatch.setattr("apps.detection.services.get_face_detector", lambda: fake)

    detect_faces_for_photo(str(ep.photo_id))
    faces = list(DetectedFace.objects.filter(photo=ep.photo).order_by("face_number"))
    assert len(faces) == 3
    assert [f.face_number for f in faces] == [1, 2, 3]
    # Sorted by confidence descending
    assert faces[0].confidence >= faces[1].confidence >= faces[2].confidence


@pytest.mark.django_db
def test_no_faces_detected(event, owner_admin, monkeypatch):
    ep = _create_photo_in_event(event, owner_admin, _make_jpeg_bytes((640, 480)))
    fake = FakeDetector([])
    monkeypatch.setattr("apps.detection.services.get_face_detector", lambda: fake)

    result = detect_faces_for_photo(str(ep.photo_id))
    assert result == Photo.FaceDetectionStatus.NO_FACES
    ep.photo.refresh_from_db()
    assert ep.photo.face_count == 0
    assert DetectedFace.objects.filter(photo=ep.photo).count() == 0


@pytest.mark.django_db
def test_invalid_and_corrupted_photograph_detection_handling(event, owner_admin, monkeypatch):
    fake = FakeDetector([])
    monkeypatch.setattr("apps.detection.services.get_face_detector", lambda: fake)

    # Invalid (non-image) bytes stored under a Photo record
    invalid_bytes = b"not a valid image payload"
    sha_bad = compute_sha256_bytes(invalid_bytes)
    save_private_bytes("originals/invalid_test.jpg", invalid_bytes)
    bad_photo = Photo.objects.create(
        sha256=sha_bad,
        storage_key="originals/invalid_test.jpg",
        image_format="JPEG",
        mime_type="image/jpeg",
        width=100,
        height=100,
        file_size=len(invalid_bytes),
    )

    assert detect_faces_for_photo(str(bad_photo.id)) == Photo.FaceDetectionStatus.FAILED
    bad_photo.refresh_from_db()
    assert "corrupted" in bad_photo.detection_error.lower()

    # Corrupted (truncated JPEG) bytes
    trunc_bytes = _make_jpeg_bytes((400, 400))[:90]
    sha_trunc = compute_sha256_bytes(trunc_bytes)
    save_private_bytes("originals/trunc_test.jpg", trunc_bytes)
    trunc_photo = Photo.objects.create(
        sha256=sha_trunc,
        storage_key="originals/trunc_test.jpg",
        image_format="JPEG",
        mime_type="image/jpeg",
        width=400,
        height=400,
        file_size=len(trunc_bytes),
    )
    assert detect_faces_for_photo(str(trunc_photo.id)) == Photo.FaceDetectionStatus.FAILED
    trunc_photo.refresh_from_db()
    assert trunc_photo.detection_error != ""


@pytest.mark.django_db
def test_bounding_box_clamping_exif_and_confidence_filter(event, owner_admin, monkeypatch):
    # 800x400 image rotated 90 deg via EXIF -> oriented 400x800
    ep = _create_photo_in_event(
        event,
        owner_admin,
        _make_jpeg_bytes((800, 400), exif_orientation=6),
    )
    fake = FakeDetector(
        [
            # Out-of-bounds box clamped to [0..400, 0..800]
            DetectionCandidate(-15.0, 20.0, 430.0, 320.0, 0.91),
            # Below threshold (0.5 default) -> filtered out
            DetectionCandidate(50.0, 50.0, 150.0, 150.0, 0.25),
            # Too small (< 20px) -> filtered out
            DetectionCandidate(10.0, 10.0, 18.0, 18.0, 0.95),
        ]
    )
    monkeypatch.setattr("apps.detection.services.get_face_detector", lambda: fake)

    run_face_detection_for_photo(ep.photo_id)
    ep.photo.refresh_from_db()
    assert ep.photo.oriented_width == 400
    assert ep.photo.oriented_height == 800

    faces = list(DetectedFace.objects.filter(photo=ep.photo))
    assert len(faces) == 1
    face = faces[0]
    assert face.x1 == 0
    assert face.y1 == 20
    assert face.x2 == 400
    assert face.y2 == 320
    assert face.face_width == 400
    assert face.face_height == 300
    assert face.confidence == pytest.approx(0.91, abs=1e-4)
    assert 0.0 <= face.quality_score <= 1.0


@pytest.mark.django_db
def test_duplicate_task_execution_is_idempotent(event, owner_admin, monkeypatch):
    ep = _create_photo_in_event(event, owner_admin, _make_jpeg_bytes((800, 600)))
    fake = FakeDetector([DetectionCandidate(100, 100, 220, 240, 0.95)])
    monkeypatch.setattr("apps.detection.services.get_face_detector", lambda: fake)

    detect_faces_for_photo(str(ep.photo_id))
    detect_faces_for_photo(str(ep.photo_id))
    assert fake.calls == 1
    assert DetectedFace.objects.filter(photo=ep.photo).count() == 1

    # Forced re-run replaces cleanly without duplicating rows
    detect_faces_for_photo(str(ep.photo_id), force=True)
    assert fake.calls == 2
    assert DetectedFace.objects.filter(photo=ep.photo).count() == 1


@pytest.mark.django_db
def test_failed_detection_retry_flow(event, owner_admin, monkeypatch):
    ep = _create_photo_in_event(event, owner_admin, _make_jpeg_bytes((640, 480)))

    class FlakyDetector:
        def detect(self, _img):
            raise RuntimeError("Transient ONNX runtime failure")

    monkeypatch.setattr("apps.detection.services.get_face_detector", lambda: FlakyDetector())

    with pytest.raises((RuntimeError, Retry)):
        detect_faces_for_photo(str(ep.photo_id))

    ep.photo.refresh_from_db()
    assert ep.photo.face_detection_status == Photo.FaceDetectionStatus.FAILED

    # Now restore working detector and retry
    monkeypatch.setattr(
        "apps.detection.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(120, 80, 260, 240, 0.93)]),
    )
    assert retry_failed_detection(str(ep.photo_id)) == "queued"
    ep.photo.refresh_from_db()
    assert ep.photo.face_detection_status == Photo.FaceDetectionStatus.COMPLETED
    assert ep.photo.face_count == 1


@pytest.mark.django_db
def test_unauthorized_access_to_detection_endpoints_and_annotated_preview(
    client, owner_admin, other_admin, event, monkeypatch
):
    ep = _create_photo_in_event(event, owner_admin, _make_jpeg_bytes((640, 480)))
    monkeypatch.setattr(
        "apps.detection.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(100, 100, 220, 240, 0.94)]),
    )
    detect_faces_for_photo(str(ep.photo_id))

    detail_url = reverse(
        "detection:photo_detail",
        kwargs={"event_pk": event.pk, "event_photo_pk": ep.pk},
    )
    annotated_url = reverse(
        "detection:serve_annotated",
        kwargs={"event_pk": event.pk, "event_photo_pk": ep.pk},
    )
    trigger_url = reverse("detection:trigger_event", kwargs={"event_pk": event.pk})

    # Anonymous redirects to login
    assert client.get(detail_url).status_code == 302
    assert client.get(annotated_url).status_code == 302

    # Unrelated event admin gets 404 (EventOwnershipMixin isolation)
    client.force_login(other_admin)
    assert client.get(detail_url).status_code == 404
    assert client.get(annotated_url).status_code == 404
    assert client.post(trigger_url).status_code == 404

    # Attendee gets 403
    attendee = User.objects.create_user(
        username="guest_only",
        password="StrongPassword123!",
        role=User.Role.ATTENDEE,
    )
    client.force_login(attendee)
    assert client.get(detail_url).status_code == 403
    assert client.get(annotated_url).status_code == 403

    # Owner admin succeeds and annotated preview returns JPEG bytes
    client.force_login(owner_admin)
    detail_resp = client.get(detail_url)
    assert detail_resp.status_code == 200
    preview_resp = client.get(annotated_url)
    assert preview_resp.status_code == 200
    assert preview_resp["Content-Type"] == "image/jpeg"
    assert preview_resp["X-Content-Type-Options"] == "nosniff"
    assert len(preview_resp.content) > 0


@pytest.mark.django_db
def test_batch_face_detection_processing(client, owner_admin, event, monkeypatch):
    client.force_login(owner_admin)
    files = [
        SimpleUploadedFile("g1.jpg", _make_jpeg_bytes((600, 400), (10, 20, 30)), "image/jpeg"),
        SimpleUploadedFile("g2.jpg", _make_jpeg_bytes((600, 400), (40, 50, 60)), "image/jpeg"),
    ]
    client.post(reverse("photos:upload", kwargs={"event_pk": event.pk}), {"files": files})
    batch = UploadBatch.objects.get(event=event)

    monkeypatch.setattr(
        "apps.detection.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(50, 50, 150, 170, 0.90)]),
    )
    dispatched = detect_faces_for_batch(str(batch.id))
    assert dispatched == 2
    assert (
        Photo.objects.filter(
            id__in=UploadItem.objects.filter(batch=batch).values("photo_id"),
            face_detection_status=Photo.FaceDetectionStatus.COMPLETED,
        ).count()
        == 2
    )


@pytest.mark.django_db(transaction=True)
def test_photo_deletion_cleans_up_detected_faces(event, owner_admin, monkeypatch):
    ep = _create_photo_in_event(event, owner_admin, _make_jpeg_bytes((640, 480)))
    monkeypatch.setattr(
        "apps.detection.services.get_face_detector",
        lambda: FakeDetector(
            [
                DetectionCandidate(50, 50, 150, 160, 0.92),
                DetectionCandidate(220, 60, 320, 170, 0.89),
            ]
        ),
    )
    detect_faces_for_photo(str(ep.photo_id))
    assert DetectedFace.objects.filter(photo_id=ep.photo_id).count() == 2

    delete_event_photo(ep)
    assert DetectedFace.objects.count() == 0
    event.refresh_from_db()
    assert event.total_faces == 0
