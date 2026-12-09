"""Comprehensive Phase 5, 6, and 8 tests for selfie search, gallery, downloads, and security."""

import base64
import io
import os
import zipfile
from datetime import date, timedelta

import numpy as np
import pytest
from celery.exceptions import Retry
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image, ImageDraw

from apps.accounts.models import User
from apps.core.models import AuditLog
from apps.core.storage import private_file_exists, save_private_bytes
from apps.detection.detector import DetectionCandidate
from apps.detection.models import DetectedFace
from apps.events.models import Event
from apps.indexing.models import FaceEmbedding
from apps.indexing.tasks import generate_embedding_for_face, synchronize_faiss_index
from apps.photos.models import EventPhoto, Photo
from apps.photos.services import delete_event_photo
from apps.photos.thumbnails import create_or_regenerate_thumbnail
from apps.photos.validators import compute_sha256_bytes
from apps.search.models import FaceSearchMatch, FaceSearchRequest
from apps.search.tasks import clean_expired_search_data


def _make_textured_selfie_bytes(
    size=(400, 400),
    bg=(130, 135, 140),
    blurry: bool = False,
    dark: bool = False,
) -> bytes:
    if dark:
        bg = (5, 5, 5)
    img = Image.new("RGB", size, bg)
    if not blurry and not dark:
        draw = ImageDraw.Draw(img)
        for offset in range(60, 320, 16):
            draw.line([(offset, 60), (offset, 340)], fill=(230, 230, 230), width=3)
            draw.line([(60, offset), (340, offset)], fill=(30, 30, 30), width=2)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


class FakeDetector:
    def __init__(self, candidates):
        self._candidates = candidates

    def detect(self, _bgr_image):
        return list(self._candidates)


class FakeEmbedder:
    def __init__(self, vec: np.ndarray):
        self._vec = vec

    def compute_embedding(self, bgr_image, x1, y1, x2, y2, landmarks=None):
        return self._vec


@pytest.fixture(autouse=True)
def _clear_rate_limit_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def organizer(db):
    return User.objects.create_user(
        username="org_search",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )


@pytest.fixture
def active_event(organizer):
    ev = Event.objects.create(
        owner=organizer,
        name="Search Gala",
        event_date=date(2026, 12, 12),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.PASSCODE,
    )
    ev.set_access_code("Party2026")
    ev.save()
    return ev


@pytest.fixture
def unauthorized_event(organizer):
    ev = Event.objects.create(
        owner=organizer,
        name="Private VIP",
        event_date=date(2026, 12, 13),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.PASSCODE,
    )
    ev.set_access_code("VipSecret")
    ev.save()
    return ev


def _seed_indexed_photo(
    event: Event,
    owner: User,
    filename: str,
    vec: np.ndarray,
    monkeypatch,
    model_version: str = "buffalo_l_r50_v1",
) -> EventPhoto:
    raw = _make_textured_selfie_bytes(size=(600, 600))
    # Vary bytes slightly per filename so SHA-256 is unique unless identical
    raw = raw + filename.encode("utf-8")
    sha = compute_sha256_bytes(raw)
    key = Photo.build_storage_key(sha, "JPEG")
    save_private_bytes(key, raw)
    photo = Photo.objects.create(
        sha256=sha,
        storage_key=key,
        image_format="JPEG",
        mime_type="image/jpeg",
        width=600,
        height=600,
        file_size=len(raw),
        processing_status=Photo.ProcessingStatus.COMPLETED,
        face_detection_status=Photo.FaceDetectionStatus.COMPLETED,
        face_count=1,
    )
    create_or_regenerate_thumbnail(photo)
    ep = EventPhoto.objects.create(
        event=event,
        photo=photo,
        uploaded_by=owner,
        original_filename=filename,
    )
    face = DetectedFace.objects.create(
        photo=photo,
        face_number=1,
        x1=80,
        y1=80,
        x2=280,
        y2=300,
        confidence=0.96,
        face_width=200,
        face_height=220,
        landmarks=[[120, 140], [220, 140], [170, 190], [130, 240], [210, 240]],
    )
    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: FakeEmbedder(vec))
    generate_embedding_for_face(str(face.id), model_version=model_version)
    synchronize_faiss_index(model_version=model_version)
    return ep


@pytest.mark.django_db
def test_customer_registration_login_and_admin_block(client):
    reg_resp = client.post(
        reverse("accounts:customer_register"),
        {
            "username": "alice_guest",
            "email": "alice@example.com",
            "first_name": "Alice",
            "last_name": "Guest",
            "password1": "StrongGuestPass123!",
            "password2": "StrongGuestPass123!",
        },
    )
    assert reg_resp.status_code == 302
    assert reg_resp.url == reverse("search:customer_dashboard")

    user = User.objects.get(username="alice_guest")
    assert user.role == User.Role.ATTENDEE
    assert not user.is_event_admin

    # Customer cannot access admin dashboard
    assert client.get(reverse("events:list")).status_code == 403
    assert client.get(reverse("indexing:dashboard")).status_code == 403

    # Logout and login as customer
    client.post(reverse("accounts:logout"))
    login_resp = client.post(
        reverse("accounts:customer_login"),
        {"username": "alice_guest", "password": "StrongGuestPass123!"},
    )
    assert login_resp.status_code == 302
    assert login_resp.url == reverse("search:customer_dashboard")


@pytest.mark.django_db
def test_valid_selfie_search_ranking_and_unauthorized_event_isolation(
    client, organizer, active_event, unauthorized_event, monkeypatch
):
    target_vec = np.zeros(512, dtype=np.float32)
    target_vec[0] = 1.0
    near_vec = np.zeros(512, dtype=np.float32)
    near_vec[0] = 0.8
    near_vec[1] = 0.6

    ep_best = _seed_indexed_photo(active_event, organizer, "best.jpg", target_vec, monkeypatch)
    ep_near = _seed_indexed_photo(active_event, organizer, "near.jpg", near_vec, monkeypatch)
    # Seed exact match in unauthorized_event - must NOT be returned!
    _seed_indexed_photo(unauthorized_event, organizer, "secret_vip.jpg", target_vec, monkeypatch)

    # Unlock ONLY active_event
    gate_url = reverse("events:guest_gate", kwargs={"slug": active_event.slug})
    assert client.post(gate_url, {"passcode": "Party2026"}).status_code == 302

    # Mock selfie detector + embedder
    monkeypatch.setattr(
        "apps.search.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(80, 80, 260, 280, 0.97)]),
    )
    monkeypatch.setattr("apps.search.services.get_face_embedder", lambda: FakeEmbedder(target_vec))

    selfie_file = SimpleUploadedFile(
        "selfie.jpg", _make_textured_selfie_bytes(), content_type="image/jpeg"
    )
    resp = client.post(
        reverse("search:selfie_search"),
        {"selfie_file": selfie_file, "consent_granted": "on"},
    )
    assert resp.status_code == 302

    search_req = FaceSearchRequest.objects.get()
    assert search_req.status == FaceSearchRequest.Status.COMPLETED
    assert search_req.consent_granted is True
    assert search_req.temp_selfie_key == ""  # Cleaned up immediately after processing!
    assert search_req.result_count == 2

    matches = list(FaceSearchMatch.objects.filter(search_request=search_req).order_by("rank"))
    assert len(matches) == 2
    assert matches[0].event_photo_id == ep_best.id
    assert matches[1].event_photo_id == ep_near.id
    assert matches[0].similarity_score >= matches[1].similarity_score

    # Gallery renders thumbnails and metadata without exposing embeddings
    gallery_resp = client.get(reverse("search:results", kwargs={"search_id": search_req.id}))
    assert gallery_resp.status_code == 200
    assert b"best.jpg" in gallery_resp.content
    assert b"secret_vip.jpg" not in gallery_resp.content

    # Different session cannot access this search
    other_client = Client()
    assert (
        other_client.get(reverse("search:results", kwargs={"search_id": search_req.id})).status_code
        == 403
    )


@pytest.mark.django_db
def test_selfie_validation_no_face_multiple_faces_blurry_and_consent(
    client, active_event, monkeypatch
):
    client.post(
        reverse("events:guest_gate", kwargs={"slug": active_event.slug}),
        {"passcode": "Party2026"},
    )
    search_url = reverse("search:selfie_search")

    # 1. Missing consent rejected (400)
    resp_no_consent = client.post(
        search_url,
        {
            "selfie_file": SimpleUploadedFile(
                "selfie.jpg", _make_textured_selfie_bytes(), "image/jpeg"
            ),
        },
    )
    assert resp_no_consent.status_code == 400
    assert FaceSearchRequest.objects.count() == 0

    # 2. Invalid image file
    monkeypatch.setattr(
        "apps.search.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(80, 80, 260, 280, 0.97)]),
    )
    client.post(
        search_url,
        {
            "selfie_file": SimpleUploadedFile("bad.jpg", b"not-an-image", "image/jpeg"),
            "consent_granted": "on",
        },
    )
    req_bad = FaceSearchRequest.objects.first()
    assert req_bad.status == FaceSearchRequest.Status.FAILED
    assert req_bad.temp_selfie_key == ""

    # 3. No face detected
    monkeypatch.setattr("apps.search.services.get_face_detector", lambda: FakeDetector([]))
    client.post(
        search_url,
        {
            "selfie_file": SimpleUploadedFile(
                "noface.jpg", _make_textured_selfie_bytes(), "image/jpeg"
            ),
            "consent_granted": "on",
        },
    )
    req_noface = FaceSearchRequest.objects.first()
    assert req_noface.status == FaceSearchRequest.Status.FAILED
    assert "no face" in req_noface.error_message.lower()

    # 4. Multiple faces detected
    monkeypatch.setattr(
        "apps.search.services.get_face_detector",
        lambda: FakeDetector(
            [
                DetectionCandidate(50, 50, 150, 170, 0.95),
                DetectionCandidate(200, 50, 300, 170, 0.94),
            ]
        ),
    )
    client.post(
        search_url,
        {
            "selfie_file": SimpleUploadedFile(
                "twofaces.jpg", _make_textured_selfie_bytes(), "image/jpeg"
            ),
            "consent_granted": "on",
        },
    )
    req_multi = FaceSearchRequest.objects.first()
    assert req_multi.status == FaceSearchRequest.Status.FAILED
    assert "multiple faces" in req_multi.error_message.lower()

    # 5. Blurry selfie rejected
    monkeypatch.setattr(
        "apps.search.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(80, 80, 260, 280, 0.97)]),
    )
    client.post(
        search_url,
        {
            "selfie_file": SimpleUploadedFile(
                "blurry.jpg", _make_textured_selfie_bytes(blurry=True), "image/jpeg"
            ),
            "consent_granted": "on",
        },
    )
    req_blur = FaceSearchRequest.objects.first()
    assert req_blur.status == FaceSearchRequest.Status.FAILED
    assert "blurry" in req_blur.error_message.lower()


@pytest.mark.django_db
def test_no_matches_model_mismatch_and_deduplicated_photo_results(
    client, organizer, active_event, monkeypatch
):
    vec_a = np.zeros(512, dtype=np.float32)
    vec_a[0] = 1.0
    vec_ortho = np.zeros(512, dtype=np.float32)
    vec_ortho[10] = 1.0

    # Photo with 2 faces matching same person -> should appear only ONCE in results
    ep = _seed_indexed_photo(active_event, organizer, "group.jpg", vec_a, monkeypatch)
    face2 = DetectedFace.objects.create(
        photo=ep.photo,
        face_number=2,
        x1=320,
        y1=80,
        x2=480,
        y2=280,
        confidence=0.95,
        face_width=160,
        face_height=200,
        landmarks=[[350, 140], [440, 140], [395, 190], [360, 240], [430, 240]],
    )
    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: FakeEmbedder(vec_a))
    generate_embedding_for_face(str(face2.id), model_version="buffalo_l_r50_v1")
    synchronize_faiss_index(model_version="buffalo_l_r50_v1")

    client.post(
        reverse("events:guest_gate", kwargs={"slug": active_event.slug}),
        {"passcode": "Party2026"},
    )
    monkeypatch.setattr(
        "apps.search.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(80, 80, 260, 280, 0.97)]),
    )

    # Search with orthogonal vector -> 0 matches
    monkeypatch.setattr("apps.search.services.get_face_embedder", lambda: FakeEmbedder(vec_ortho))
    client.post(
        reverse("search:selfie_search"),
        {
            "selfie_file": SimpleUploadedFile(
                "s1.jpg", _make_textured_selfie_bytes(), "image/jpeg"
            ),
            "consent_granted": "on",
        },
    )
    assert FaceSearchRequest.objects.first().result_count == 0

    # Search with matching vector -> deduplicated to 1 match
    monkeypatch.setattr("apps.search.services.get_face_embedder", lambda: FakeEmbedder(vec_a))
    client.post(
        reverse("search:selfie_search"),
        {
            "selfie_file": SimpleUploadedFile(
                "s2.jpg", _make_textured_selfie_bytes(), "image/jpeg"
            ),
            "consent_granted": "on",
        },
    )
    assert FaceSearchRequest.objects.first().result_count == 1

    # Incompatible model version -> does not match v1 index
    with override_settings(ARCFACE_MODEL_VERSION="incompatible_v99"):
        client.post(
            reverse("search:selfie_search"),
            {
                "selfie_file": SimpleUploadedFile(
                    "s3.jpg", _make_textured_selfie_bytes(), "image/jpeg"
                ),
                "consent_granted": "on",
            },
        )
        assert FaceSearchRequest.objects.first().result_count == 0


@pytest.mark.django_db
def test_search_task_retry_on_transient_failure(client, active_event, monkeypatch):
    client.post(
        reverse("events:guest_gate", kwargs={"slug": active_event.slug}),
        {"passcode": "Party2026"},
    )
    monkeypatch.setattr(
        "apps.search.services.validate_and_extract_selfie_embedding",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("Transient FAISS I/O glitch")),
    )
    with pytest.raises((RuntimeError, Retry)):
        client.post(
            reverse("search:selfie_search"),
            {
                "selfie_file": SimpleUploadedFile(
                    "s.jpg", _make_textured_selfie_bytes(), "image/jpeg"
                ),
                "consent_granted": "on",
            },
        )
    req = FaceSearchRequest.objects.first()
    assert req.retry_count >= 1


@pytest.mark.django_db
def test_secure_single_and_zip_downloads_cleanup_and_rate_limit(
    client, organizer, active_event, monkeypatch
):
    vec = np.zeros(512, dtype=np.float32)
    vec[0] = 1.0
    ep1 = _seed_indexed_photo(active_event, organizer, "dl_one.jpg", vec, monkeypatch)
    ep2 = _seed_indexed_photo(active_event, organizer, "../../evil_name.jpg", vec, monkeypatch)

    client.post(
        reverse("events:guest_gate", kwargs={"slug": active_event.slug}),
        {"passcode": "Party2026"},
    )
    monkeypatch.setattr(
        "apps.search.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(80, 80, 260, 280, 0.97)]),
    )
    monkeypatch.setattr("apps.search.services.get_face_embedder", lambda: FakeEmbedder(vec))
    client.post(
        reverse("search:selfie_search"),
        {
            "selfie_file": SimpleUploadedFile(
                "selfie.jpg", _make_textured_selfie_bytes(), "image/jpeg"
            ),
            "consent_granted": "on",
        },
    )
    search_req = FaceSearchRequest.objects.first()
    matches = list(FaceSearchMatch.objects.filter(search_request=search_req).order_by("rank"))
    assert len(matches) == 2

    # Single download
    single_resp = client.get(
        reverse(
            "search:download_single",
            kwargs={"search_id": search_req.id, "match_id": matches[0].id},
        )
    )
    assert single_resp.status_code == 200
    assert "attachment" in single_resp["Content-Disposition"]
    single_resp.close()

    # Multi-photo ZIP download + traversal sanitization + temp ZIP cleanup
    zip_resp = client.post(
        reverse("search:download_zip", kwargs={"search_id": search_req.id}),
        {"match_ids": [str(matches[0].id), str(matches[1].id)]},
    )
    assert zip_resp.status_code == 200
    temp_zip_path = zip_resp._temp_path
    zip_bytes = b"".join(zip_resp.streaming_content)
    zip_resp.close()
    assert not os.path.exists(temp_zip_path)

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = zf.namelist()
        assert len(names) == 2
        assert all(".." not in n for n in names)

    # Admin disables customer downloads -> 403
    active_event.allow_customer_downloads = False
    active_event.save()
    assert (
        client.get(
            reverse(
                "search:download_single",
                kwargs={"search_id": search_req.id, "match_id": matches[0].id},
            )
        ).status_code
        == 403
    )

    # Rate limit enforcement -> 429
    active_event.allow_customer_downloads = True
    active_event.save()
    with override_settings(DOWNLOAD_RATE_LIMIT_PER_MINUTE=1):
        cache.clear()
        r1 = client.get(
            reverse(
                "search:download_single",
                kwargs={"search_id": search_req.id, "match_id": matches[0].id},
            )
        )
        assert r1.status_code == 200
        r1.close()
        r2 = client.get(
            reverse(
                "search:download_single",
                kwargs={"search_id": search_req.id, "match_id": matches[0].id},
            )
        )
        assert r2.status_code == 429

    # Audit logs recorded
    assert AuditLog.objects.filter(action=AuditLog.Action.BIOMETRIC_CONSENT).exists()
    assert AuditLog.objects.filter(action=AuditLog.Action.SELFIE_SEARCH).exists()
    assert AuditLog.objects.filter(action=AuditLog.Action.PHOTO_DOWNLOAD).exists()
    assert AuditLog.objects.filter(action=AuditLog.Action.ZIP_DOWNLOAD).exists()

    # Keep ep1/ep2 lint-referenced
    assert ep1.id != ep2.id


@pytest.mark.django_db(transaction=True)
def test_privacy_selfie_cleanup_data_deletion_and_embedding_cascade(
    client, organizer, active_event, monkeypatch
):
    vec = np.zeros(512, dtype=np.float32)
    vec[0] = 1.0
    ep = _seed_indexed_photo(active_event, organizer, "privacy.jpg", vec, monkeypatch)

    # Expired temporary selfie cleanup task
    expired_req = FaceSearchRequest.objects.create(
        consent_granted=True,
        temp_selfie_key="temp_selfies/expired_test.bin",
        expires_at=timezone.now() - timedelta(minutes=10),
        model_name="buffalo_l",
        model_version="buffalo_l_r50_v1",
    )
    save_private_bytes(expired_req.temp_selfie_key, b"temp-selfie")
    assert private_file_exists(expired_req.temp_selfie_key)
    assert clean_expired_search_data() == 1
    assert not private_file_exists("temp_selfies/expired_test.bin")

    # Customer data deletion workflow
    customer = User.objects.create_user(
        username="privacy_customer",
        password="StrongPassword123!",
        role=User.Role.ATTENDEE,
    )
    FaceSearchRequest.objects.create(
        user=customer,
        consent_granted=True,
        model_name="buffalo_l",
        model_version="buffalo_l_r50_v1",
    )
    client.force_login(customer)
    del_resp = client.post(
        reverse("accounts:customer_delete_data"),
        {"delete_account": "1"},
    )
    assert del_resp.status_code == 302
    assert FaceSearchRequest.objects.filter(user=customer).count() == 0
    customer.refresh_from_db()
    assert customer.is_active is False
    assert AuditLog.objects.filter(action=AuditLog.Action.DATA_DELETION).exists()

    # Photo deletion cascades to FaceEmbedding
    assert FaceEmbedding.objects.filter(detected_face__photo=ep.photo).count() == 1
    delete_event_photo(ep)
    assert FaceEmbedding.objects.count() == 0


@pytest.mark.django_db
def test_csrf_protection_and_session_cookie_security(settings):
    assert settings.SESSION_COOKIE_HTTPONLY is True
    assert settings.SESSION_COOKIE_SAMESITE == "Lax"
    assert settings.CSRF_COOKIE_SAMESITE == "Lax"

    csrf_client = Client(enforce_csrf_checks=True)
    resp = csrf_client.post(reverse("accounts:customer_login"), {"username": "x", "password": "y"})
    assert resp.status_code == 403


@pytest.mark.django_db
def test_landing_and_camera_capture_selfie_search(client, organizer, active_event, monkeypatch):
    home_resp = client.get(reverse("core:home"))
    assert home_resp.status_code == 200
    assert b"Find every moment. Just upload your face." in home_resp.content
    assert b"ff-bg-canvas" in home_resp.content
    assert b"Find My Photos" in home_resp.content
    assert b"Admin Login" in home_resp.content

    vec = np.zeros(512, dtype=np.float32)
    vec[0] = 1.0
    _seed_indexed_photo(active_event, organizer, "cam_match.jpg", vec, monkeypatch)

    client.post(
        reverse("events:guest_gate", kwargs={"slug": active_event.slug}),
        {"passcode": "Party2026"},
    )
    monkeypatch.setattr(
        "apps.search.services.get_face_detector",
        lambda: FakeDetector([DetectionCandidate(80, 80, 260, 280, 0.97)]),
    )
    monkeypatch.setattr("apps.search.services.get_face_embedder", lambda: FakeEmbedder(vec))

    raw_cam = _make_textured_selfie_bytes()
    data_url = f"data:image/jpeg;base64,{base64.b64encode(raw_cam).decode('ascii')}"
    resp = client.post(
        reverse("search:selfie_search_event", kwargs={"slug": active_event.slug}),
        {"camera_data_url": data_url, "consent_granted": "on"},
    )
    assert resp.status_code == 302
    assert FaceSearchRequest.objects.first().result_count == 1


