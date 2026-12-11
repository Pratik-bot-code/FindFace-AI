"""Database models for Phase 4 ArcFace embeddings and FAISS index state."""

from __future__ import annotations

import io
import re
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models

if TYPE_CHECKING:
    import numpy as np

from apps.core.models import TimeStampedUUIDModel
from apps.core.storage import (
    delete_vector_file,
    read_vector_bytes,
    vector_file_exists,
    write_vector_bytes_atomic,
)


def _safe_version_slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip()) or "default"


class FaceEmbedding(TimeStampedUUIDModel):
    """Stores model metadata and normalized float32 vector for a DetectedFace."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    detected_face = models.ForeignKey(
        "detection.DetectedFace",
        on_delete=models.CASCADE,
        related_name="embeddings",
    )
    model_name = models.CharField(max_length=100)
    model_version = models.CharField(max_length=100, db_index=True)
    embedding_dimension = models.PositiveIntegerField(default=512)
    # Populated when EMBEDDING_STORAGE_BACKEND == "database"; otherwise stored in VECTOR_STORE_ROOT.
    embedding_data = models.BinaryField(null=True, blank=True)
    embedding_storage_key = models.CharField(max_length=255, blank=True)

    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    is_indexed = models.BooleanField(default=False, db_index=True)
    faiss_vector_id = models.BigIntegerField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("detected_face", "model_name", "model_version"),
                name="uniq_face_model_version",
            ),
        ]
        indexes = [
            models.Index(fields=("model_version", "status", "is_indexed")),
            models.Index(fields=("model_version", "faiss_vector_id")),
        ]

    @staticmethod
    def build_vector_key(model_version: str, face_id) -> str:
        safe_ver = _safe_version_slug(model_version)
        return f"embeddings/{safe_ver}/{face_id}.npy"

    def save_vector(self, vector: np.ndarray) -> None:
        """Persist a validated, normalized float32 embedding outside or inside DB per config."""
        import numpy as np

        arr = np.asarray(vector, dtype=np.float32).reshape(-1)
        if settings.EMBEDDING_STORAGE_BACKEND == "database":
            self.embedding_data = arr.tobytes()
            self.embedding_storage_key = ""
        else:
            buf = io.BytesIO()
            np.save(buf, arr, allow_pickle=False)
            key = self.build_vector_key(self.model_version, self.detected_face_id)
            write_vector_bytes_atomic(key, buf.getvalue())
            self.embedding_storage_key = key
            self.embedding_data = None

    def load_vector(self) -> np.ndarray:
        """Load the stored float32 embedding as a 1D NumPy array."""
        import numpy as np

        if self.embedding_data:
            arr = np.frombuffer(bytes(self.embedding_data), dtype=np.float32).copy()
            return arr
        if self.embedding_storage_key and vector_file_exists(self.embedding_storage_key):
            raw = read_vector_bytes(self.embedding_storage_key)
            arr = np.load(io.BytesIO(raw), allow_pickle=False)
            return np.asarray(arr, dtype=np.float32).reshape(-1)
        raise ValueError(f"Embedding vector payload missing for FaceEmbedding={self.id}")

    def delete_vector_file(self) -> None:
        """Delete external vector file if present."""
        if self.embedding_storage_key:
            delete_vector_file(self.embedding_storage_key)

    def __str__(self) -> str:
        return f"FaceEmbedding(face={self.detected_face_id} {self.model_version} {self.status})"


class FaissIndexState(TimeStampedUUIDModel):
    """Tracks persisted per-model-version FAISS index status and synchronization metadata."""

    class Status(models.TextChoices):
        NOT_BUILT = "not_built", "Not Built"
        BUILDING = "building", "Building"
        READY = "ready", "Ready"
        STALE = "stale", "Needs Sync"
        FAILED = "failed", "Failed"

    model_name = models.CharField(max_length=100)
    model_version = models.CharField(max_length=100, unique=True)
    index_type = models.CharField(max_length=32, default="IndexFlatIP")
    dimension = models.PositiveIntegerField(default=512)
    vector_count = models.PositiveIntegerField(default=0)
    index_storage_key = models.CharField(max_length=255, blank=True)
    mapping_storage_key = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.NOT_BUILT,
        db_index=True,
    )
    last_synced_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ("model_version",)

    def __str__(self) -> str:
        return f"FaissIndexState({self.model_version} vectors={self.vector_count} {self.status})"
