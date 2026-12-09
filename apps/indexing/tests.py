"""Phase 4 tests for ArcFace embeddings, validation, FAISS IndexFlatIP, and access control."""

import io
from datetime import date

import numpy as np
import pytest
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.core.storage import save_private_bytes, vector_file_exists
from apps.detection.models import DetectedFace
from apps.events.models import Event
from apps.indexing.embedder import InvalidEmbeddingError, validate_and_normalize_embedding
from apps.indexing.faiss_service import FaissIndexService
from apps.indexing.models import FaceEmbedding, FaissIndexState
from apps.indexing.services import generate_embedding_for_detected_face
from apps.indexing.tasks import (
    generate_embedding_for_face,
    generate_embeddings_for_batch,
    generate_embeddings_for_photo,
    rebuild_faiss_index,
    synchronize_faiss_index,
)
from apps.photos.models import EventPhoto, Photo, UploadBatch, UploadItem
from apps.photos.validators import compute_sha256_bytes


def _make_jpeg_bytes(size=(640, 480), color=(80, 120, 160)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


class FakeEmbedder:
    """Mocked ArcFace embedder returning deterministic 512-D vectors."""

    def __init__(self, raw_vector: np.ndarray | None = None):
        if raw_vector is None:
            vec = np.zeros(512, dtype=np.float32)
            vec[0] = 3.0
            vec[1] = 4.0
            self.raw_vector = vec
        else:
            self.raw_vector = raw_vector
        self.calls = 0

    def compute_embedding(self, bgr_image, x1, y1, x2, y2, landmarks=None):
        self.calls += 1
        return self.raw_vector


@pytest.fixture
def owner_admin(db):
    return User.objects.create_user(
        username="idx_admin",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )


@pytest.fixture
def event(owner_admin):
    return Event.objects.create(
        owner=owner_admin,
        name="Indexing Summit",
        event_date=date(2026, 12, 10),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.PASSCODE,
    )


def _create_detected_face(event, owner, seed_color=(50, 60, 70)) -> DetectedFace:
    raw = _make_jpeg_bytes(color=seed_color)
    sha = compute_sha256_bytes(raw)
    key = Photo.build_storage_key(sha, "JPEG")
    save_private_bytes(key, raw)
    photo, _ = Photo.objects.get_or_create(
        sha256=sha,
        defaults={
            "storage_key": key,
            "image_format": "JPEG",
            "mime_type": "image/jpeg",
            "width": 640,
            "height": 480,
            "file_size": len(raw),
            "processing_status": Photo.ProcessingStatus.COMPLETED,
            "face_detection_status": Photo.FaceDetectionStatus.COMPLETED,
            "face_count": 1,
        },
    )
    EventPhoto.objects.get_or_create(
        event=event,
        photo=photo,
        defaults={"uploaded_by": owner, "original_filename": f"{sha[:8]}.jpg"},
    )
    return DetectedFace.objects.create(
        photo=photo,
        face_number=1,
        x1=100,
        y1=100,
        x2=260,
        y2=280,
        confidence=0.97,
        face_width=160,
        face_height=180,
        quality_score=0.9,
        landmarks=[
            [140.0, 150.0],
            [220.0, 150.0],
            [180.0, 195.0],
            [150.0, 235.0],
            [210.0, 235.0],
        ],
    )


@pytest.mark.django_db
def test_embedding_generation_and_normalization(event, owner_admin, monkeypatch):
    face = _create_detected_face(event, owner_admin)
    fake = FakeEmbedder()
    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: fake)

    status = generate_embedding_for_face(str(face.id))
    assert status == FaceEmbedding.Status.COMPLETED

    emb = FaceEmbedding.objects.get(detected_face=face)
    assert emb.embedding_dimension == 512
    vec = emb.load_vector()
    assert vec.dtype == np.float32
    assert vec.shape == (512,)
    assert np.linalg.norm(vec) == pytest.approx(1.0, abs=1e-5)
    assert vec[0] == pytest.approx(0.6, abs=1e-5)
    assert vec[1] == pytest.approx(0.8, abs=1e-5)


@pytest.mark.django_db
def test_embedding_dimension_and_invalid_vector_rejection(event, owner_admin, monkeypatch):
    with pytest.raises(InvalidEmbeddingError):
        validate_and_normalize_embedding(np.ones(128, dtype=np.float32), expected_dimension=512)

    with pytest.raises(InvalidEmbeddingError):
        validate_and_normalize_embedding(np.zeros(512, dtype=np.float32), expected_dimension=512)

    nan_vec = np.ones(512, dtype=np.float32)
    nan_vec[0] = np.nan
    with pytest.raises(InvalidEmbeddingError):
        validate_and_normalize_embedding(nan_vec, expected_dimension=512)

    face = _create_detected_face(event, owner_admin)
    monkeypatch.setattr(
        "apps.indexing.services.get_face_embedder",
        lambda: FakeEmbedder(raw_vector=np.zeros(512, dtype=np.float32)),
    )
    emb = generate_embedding_for_detected_face(face.id)
    assert emb.status == FaceEmbedding.Status.FAILED
    assert "zero" in emb.error_message.lower()


@pytest.mark.django_db
def test_duplicate_embedding_prevention_and_model_version_separation(
    event, owner_admin, monkeypatch
):
    face = _create_detected_face(event, owner_admin)
    fake = FakeEmbedder()
    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: fake)

    # Running twice for same model version is idempotent
    generate_embedding_for_face(str(face.id), model_name="buffalo_l", model_version="v1")
    generate_embedding_for_face(str(face.id), model_name="buffalo_l", model_version="v1")
    assert fake.calls == 1
    assert FaceEmbedding.objects.filter(detected_face=face, model_version="v1").count() == 1

    # Different model_version creates a separate embedding record
    generate_embedding_for_face(str(face.id), model_name="buffalo_l", model_version="v2")
    assert fake.calls == 2
    assert FaceEmbedding.objects.filter(detected_face=face).count() == 2


@pytest.mark.django_db
def test_batch_and_photo_embedding_tasks(event, owner_admin, monkeypatch):
    f1 = _create_detected_face(event, owner_admin, seed_color=(1, 2, 3))
    f2 = _create_detected_face(event, owner_admin, seed_color=(4, 5, 6))
    batch = UploadBatch.objects.create(event=event, uploaded_by=owner_admin, total_files=2)
    UploadItem.objects.create(
        batch=batch, event=event, photo=f1.photo, original_filename="a.jpg", status="completed"
    )
    UploadItem.objects.create(
        batch=batch, event=event, photo=f2.photo, original_filename="b.jpg", status="completed"
    )

    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: FakeEmbedder())
    assert generate_embeddings_for_photo(str(f1.photo_id)) == 1
    assert generate_embeddings_for_batch(str(batch.id)) == 2
    assert FaceEmbedding.objects.filter(status=FaceEmbedding.Status.COMPLETED).count() == 2


@pytest.mark.django_db
def test_faiss_index_creation_incremental_sync_search_and_persistence(
    event, owner_admin, monkeypatch
):
    f1 = _create_detected_face(event, owner_admin, seed_color=(10, 10, 10))
    f2 = _create_detected_face(event, owner_admin, seed_color=(20, 20, 20))

    vec1 = np.zeros(512, dtype=np.float32)
    vec1[0] = 1.0
    vec2 = np.zeros(512, dtype=np.float32)
    vec2[1] = 1.0

    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: FakeEmbedder(vec1))
    generate_embedding_for_face(str(f1.id), model_version="v_test")

    sync1 = synchronize_faiss_index(model_version="v_test")
    assert sync1["added"] == 1
    assert sync1["total_vectors"] == 1

    # Incremental sync adds only f2 without rebuilding f1
    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: FakeEmbedder(vec2))
    generate_embedding_for_face(str(f2.id), model_version="v_test")
    sync2 = synchronize_faiss_index(model_version="v_test")
    assert sync2["added"] == 1
    assert sync2["total_vectors"] == 2

    # Persistence check using a fresh FaissIndexService instance
    fresh_service = FaissIndexService()
    stats = fresh_service.get_stats(model_version="v_test")
    assert stats["persisted_on_disk"] is True
    assert stats["vector_count"] == 2
    assert stats["status"] == FaissIndexState.Status.READY

    # Cosine similarity search matches f1 first for query vec1
    emb1 = FaceEmbedding.objects.get(detected_face=f1, model_version="v_test")
    hits = fresh_service.search(vec1, model_version="v_test", top_k=2)
    assert hits[0]["embedding_id"] == str(emb1.id)
    assert hits[0]["similarity"] == pytest.approx(1.0, abs=1e-5)


@pytest.mark.django_db
def test_faiss_rebuild_removes_deleted_embeddings_and_cleans_vector_files(
    event, owner_admin, monkeypatch
):
    f1 = _create_detected_face(event, owner_admin, seed_color=(31, 32, 33))
    f2 = _create_detected_face(event, owner_admin, seed_color=(41, 42, 43))
    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: FakeEmbedder())

    generate_embedding_for_face(str(f1.id), model_version="v_rebuild")
    generate_embedding_for_face(str(f2.id), model_version="v_rebuild")
    synchronize_faiss_index(model_version="v_rebuild")

    emb1 = FaceEmbedding.objects.get(detected_face=f1, model_version="v_rebuild")
    key1 = emb1.embedding_storage_key
    assert vector_file_exists(key1)

    # Delete f1 -> FaceEmbedding cascades, external .npy file deleted, index marked STALE
    f1.delete()
    assert not vector_file_exists(key1)
    state = FaissIndexState.objects.get(model_version="v_rebuild")
    assert state.status == FaissIndexState.Status.STALE

    # Rebuild removes deleted vector cleanly
    res = rebuild_faiss_index(model_version="v_rebuild")
    assert res["total_vectors"] == 1
    state.refresh_from_db()
    assert state.status == FaissIndexState.Status.READY
    assert state.vector_count == 1


@pytest.mark.django_db
def test_database_backend_mode_for_embedding_storage(event, owner_admin, monkeypatch):
    face = _create_detected_face(event, owner_admin, seed_color=(55, 65, 75))
    monkeypatch.setattr("apps.indexing.services.get_face_embedder", lambda: FakeEmbedder())
    with override_settings(EMBEDDING_STORAGE_BACKEND="database"):
        emb = generate_embedding_for_detected_face(face.id, model_version="v_db")
        assert emb.embedding_data is not None
        assert len(bytes(emb.embedding_data)) == 512 * 4
        assert emb.embedding_storage_key == ""
        vec = emb.load_vector()
        assert np.linalg.norm(vec) == pytest.approx(1.0, abs=1e-5)


@pytest.mark.django_db
def test_indexing_dashboard_and_unauthorized_access(client, owner_admin):
    dash_url = reverse("indexing:dashboard")
    sync_url = reverse("indexing:synchronize")
    rebuild_url = reverse("indexing:rebuild")
    gen_url = reverse("indexing:generate_pending")

    # Anonymous redirected to login
    assert client.get(dash_url).status_code == 302
    assert client.post(sync_url).status_code == 302

    # Attendee gets 403
    attendee = User.objects.create_user(
        username="non_admin_idx",
        password="StrongPassword123!",
        role=User.Role.ATTENDEE,
    )
    client.force_login(attendee)
    assert client.get(dash_url).status_code == 403
    assert client.post(sync_url).status_code == 403
    assert client.post(rebuild_url).status_code == 403
    assert client.post(gen_url).status_code == 403

    # Authorized admin succeeds
    client.force_login(owner_admin)
    resp = client.get(dash_url)
    assert resp.status_code == 200
