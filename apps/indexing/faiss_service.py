"""Model-version-aware FAISS IndexFlatIP vector indexing service with atomic persistence."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from typing import TYPE_CHECKING

import numpy as np
from django.conf import settings
from django.db import transaction
from django.utils import timezone

if TYPE_CHECKING:
    import faiss

from apps.core.storage import (
    read_vector_bytes,
    resolve_vector_path,
    vector_file_exists,
    write_vector_bytes_atomic,
)

from .embedder import validate_and_normalize_embedding
from .models import FaceEmbedding, FaissIndexState, _safe_version_slug

logger = logging.getLogger("apps.indexing")


def _get_faiss():
    import faiss as _faiss

    return _faiss


class FaissIndexService:
    """Manages FAISS IndexFlatIP indexes (cosine similarity via normalized inner product)."""

    _lock = threading.Lock()

    def __init__(self, dimension: int | None = None) -> None:
        self.dimension = int(dimension or settings.EMBEDDING_DIMENSION)

    @staticmethod
    def index_storage_key(model_version: str) -> str:
        safe = _safe_version_slug(model_version)
        return f"indexes/{safe}/index.faiss"

    @staticmethod
    def mapping_storage_key(model_version: str) -> str:
        safe = _safe_version_slug(model_version)
        return f"indexes/{safe}/mapping.json"

    def _create_empty_index(self) -> faiss.IndexFlatIP:
        return _get_faiss().IndexFlatIP(self.dimension)

    def _load_index_and_mapping(
        self, model_version: str
    ) -> tuple[faiss.IndexFlatIP, list[str]]:
        idx_key = self.index_storage_key(model_version)
        map_key = self.mapping_storage_key(model_version)

        if vector_file_exists(idx_key) and vector_file_exists(map_key):
            idx_path = resolve_vector_path(idx_key)
            index = _get_faiss().read_index(str(idx_path))
            mapping_data = json.loads(read_vector_bytes(map_key).decode("utf-8"))
            embedding_ids = list(mapping_data.get("embedding_ids", []))
            if index.ntotal != len(embedding_ids):
                raise RuntimeError(
                    f"FAISS index/mapping count mismatch ({index.ntotal} != {len(embedding_ids)}). "
                    "Run full index rebuild."
                )
            return index, embedding_ids

        return self._create_empty_index(), []

    def _persist_atomic(
        self,
        model_version: str,
        index: faiss.IndexFlatIP,
        embedding_ids: list[str],
    ) -> tuple[str, str]:
        idx_key = self.index_storage_key(model_version)
        map_key = self.mapping_storage_key(model_version)

        idx_target = resolve_vector_path(idx_key)
        idx_target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_idx_name = tempfile.mkstemp(dir=str(idx_target.parent), prefix=".tmp_faiss_")
        os.close(fd)
        try:
            _get_faiss().write_index(index, tmp_idx_name)
            os.replace(tmp_idx_name, idx_target)
        except Exception:
            if os.path.exists(tmp_idx_name):
                os.unlink(tmp_idx_name)
            raise

        payload = json.dumps(
            {
                "model_version": model_version,
                "index_type": settings.FAISS_INDEX_TYPE,
                "dimension": self.dimension,
                "embedding_ids": embedding_ids,
            }
        ).encode("utf-8")
        write_vector_bytes_atomic(map_key, payload)
        return idx_key, map_key

    def synchronize_incremental(
        self,
        model_version: str | None = None,
        model_name: str | None = None,
    ) -> dict:
        """Incrementally add newly completed unindexed FaceEmbeddings to FAISS."""
        version = model_version or settings.ARCFACE_MODEL_VERSION
        name = model_name or settings.ARCFACE_MODEL_NAME
        batch_size = int(settings.EMBEDDING_BATCH_SIZE)

        with self._lock:
            state, _ = FaissIndexState.objects.get_or_create(
                model_version=version,
                defaults={
                    "model_name": name,
                    "index_type": settings.FAISS_INDEX_TYPE,
                    "dimension": self.dimension,
                },
            )
            state.status = FaissIndexState.Status.BUILDING
            state.error_message = ""
            state.save(update_fields=["status", "error_message", "updated_at"])

            try:
                index, embedding_ids = self._load_index_and_mapping(version)
                existing_ids = set(embedding_ids)

                qs = (
                    FaceEmbedding.objects.filter(
                        model_version=version,
                        status=FaceEmbedding.Status.COMPLETED,
                        is_indexed=False,
                    )
                    .order_by("created_at")
                    .iterator(chunk_size=batch_size)
                )

                added_records: list[tuple[FaceEmbedding, int]] = []
                vectors_buffer: list[np.ndarray] = []

                for emb in qs:
                    emb_id_str = str(emb.id)
                    if emb_id_str in existing_ids:
                        added_records.append((emb, embedding_ids.index(emb_id_str)))
                        continue
                    vec = validate_and_normalize_embedding(
                        emb.load_vector(),
                        expected_dimension=self.dimension,
                    )
                    faiss_id = len(embedding_ids)
                    embedding_ids.append(emb_id_str)
                    existing_ids.add(emb_id_str)
                    vectors_buffer.append(vec)
                    added_records.append((emb, faiss_id))

                if vectors_buffer:
                    matrix = np.vstack(vectors_buffer).astype(np.float32)
                    index.add(matrix)

                idx_key, map_key = self._persist_atomic(version, index, embedding_ids)

                with transaction.atomic():
                    for emb, fid in added_records:
                        FaceEmbedding.objects.filter(pk=emb.pk).update(
                            is_indexed=True,
                            faiss_vector_id=fid,
                            updated_at=timezone.now(),
                        )
                    now = timezone.now()
                    state.model_name = name
                    state.index_storage_key = idx_key
                    state.mapping_storage_key = map_key
                    state.vector_count = index.ntotal
                    state.status = FaissIndexState.Status.READY
                    state.last_synced_at = now
                    state.error_message = ""
                    state.save()

                logger.info(
                    "FAISS incremental sync complete version=%s added=%s total=%s",
                    version,
                    len(vectors_buffer),
                    index.ntotal,
                )
                return {
                    "model_version": version,
                    "added": len(vectors_buffer),
                    "total_vectors": int(index.ntotal),
                    "status": state.status,
                }
            except Exception as exc:
                state.status = FaissIndexState.Status.FAILED
                state.error_message = str(exc)
                state.save(update_fields=["status", "error_message", "updated_at"])
                logger.exception("FAISS incremental sync failed version=%s", version)
                raise

    def rebuild_index(
        self,
        model_version: str | None = None,
        model_name: str | None = None,
    ) -> dict:
        """Rebuild a clean FAISS index from database records in memory-bounded batches."""
        version = model_version or settings.ARCFACE_MODEL_VERSION
        name = model_name or settings.ARCFACE_MODEL_NAME
        batch_size = int(settings.EMBEDDING_BATCH_SIZE)

        with self._lock:
            state, _ = FaissIndexState.objects.get_or_create(
                model_version=version,
                defaults={
                    "model_name": name,
                    "index_type": settings.FAISS_INDEX_TYPE,
                    "dimension": self.dimension,
                },
            )
            state.status = FaissIndexState.Status.BUILDING
            state.error_message = ""
            state.save(update_fields=["status", "error_message", "updated_at"])

            try:
                new_index = self._create_empty_index()
                embedding_ids: list[str] = []
                id_assignments: list[tuple[str, int]] = []

                qs = (
                    FaceEmbedding.objects.filter(
                        model_version=version,
                        status=FaceEmbedding.Status.COMPLETED,
                    )
                    .order_by("created_at")
                    .iterator(chunk_size=batch_size)
                )

                chunk_vecs: list[np.ndarray] = []
                for emb in qs:
                    vec = validate_and_normalize_embedding(
                        emb.load_vector(),
                        expected_dimension=self.dimension,
                    )
                    faiss_id = len(embedding_ids)
                    embedding_ids.append(str(emb.id))
                    id_assignments.append((emb.id, faiss_id))
                    chunk_vecs.append(vec)

                    if len(chunk_vecs) >= batch_size:
                        new_index.add(np.vstack(chunk_vecs).astype(np.float32))
                        chunk_vecs.clear()

                if chunk_vecs:
                    new_index.add(np.vstack(chunk_vecs).astype(np.float32))

                idx_key, map_key = self._persist_atomic(version, new_index, embedding_ids)

                with transaction.atomic():
                    FaceEmbedding.objects.filter(model_version=version).update(
                        is_indexed=False,
                        faiss_vector_id=None,
                    )
                    for emb_pk, fid in id_assignments:
                        FaceEmbedding.objects.filter(pk=emb_pk).update(
                            is_indexed=True,
                            faiss_vector_id=fid,
                            updated_at=timezone.now(),
                        )
                    now = timezone.now()
                    state.model_name = name
                    state.index_storage_key = idx_key
                    state.mapping_storage_key = map_key
                    state.vector_count = new_index.ntotal
                    state.status = FaissIndexState.Status.READY
                    state.last_synced_at = now
                    state.error_message = ""
                    state.save()

                logger.info(
                    "FAISS full rebuild complete version=%s total_vectors=%s",
                    version,
                    new_index.ntotal,
                )
                return {
                    "model_version": version,
                    "total_vectors": int(new_index.ntotal),
                    "status": state.status,
                }
            except Exception as exc:
                state.status = FaissIndexState.Status.FAILED
                state.error_message = str(exc)
                state.save(update_fields=["status", "error_message", "updated_at"])
                logger.exception("FAISS rebuild failed version=%s", version)
                raise

    def search(
        self,
        query_vector: np.ndarray,
        model_version: str | None = None,
        top_k: int = 10,
    ) -> list[dict]:
        """Search normalized query embedding against FAISS IndexFlatIP (cosine similarity)."""
        version = model_version or settings.ARCFACE_MODEL_VERSION
        normalized_q = validate_and_normalize_embedding(
            query_vector, expected_dimension=self.dimension
        )

        with self._lock:
            index, embedding_ids = self._load_index_and_mapping(version)
            if index.ntotal == 0:
                return []
            k = min(int(top_k), int(index.ntotal))
            distances, indices = index.search(normalized_q.reshape(1, -1), k)

        results = []
        for score, idx in zip(distances[0], indices[0], strict=True):
            if idx < 0 or idx >= len(embedding_ids):
                continue
            results.append(
                {
                    "embedding_id": embedding_ids[idx],
                    "faiss_vector_id": int(idx),
                    "similarity": float(score),
                }
            )
        return results

    def get_stats(self, model_version: str | None = None) -> dict:
        """Return index statistics for a model version."""
        version = model_version or settings.ARCFACE_MODEL_VERSION
        state = FaissIndexState.objects.filter(model_version=version).first()
        idx_exists = vector_file_exists(self.index_storage_key(version))
        return {
            "model_version": version,
            "index_type": state.index_type if state else settings.FAISS_INDEX_TYPE,
            "vector_count": state.vector_count if state else 0,
            "status": state.status if state else FaissIndexState.Status.NOT_BUILT,
            "last_synced_at": state.last_synced_at if state else None,
            "persisted_on_disk": idx_exists,
        }
