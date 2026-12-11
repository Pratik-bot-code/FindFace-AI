"""Lightweight FAISS index statistics reader safe for web-only deployments."""

from django.conf import settings

from apps.core.storage import vector_file_exists

from .models import FaissIndexState, _safe_version_slug


def index_storage_key_for_version(model_version: str) -> str:
    """Return the deterministic storage key for a FAISS index binary."""
    safe = _safe_version_slug(model_version)
    return f"indexes/{safe}/index.faiss"


def get_faiss_index_stats(model_version: str | None = None) -> dict:
    """Return FAISS index statistics from PostgreSQL without importing faiss/numpy."""
    version = model_version or settings.ARCFACE_MODEL_VERSION
    state = FaissIndexState.objects.filter(model_version=version).first()
    idx_exists = (
        vector_file_exists(index_storage_key_for_version(version))
        if settings.DEPLOYMENT_ROLE != "web"
        else bool(state and state.index_storage_key)
    )
    return {
        "model_version": version,
        "index_type": state.index_type if state else settings.FAISS_INDEX_TYPE,
        "vector_count": state.vector_count if state else 0,
        "status": state.status if state else FaissIndexState.Status.NOT_BUILT,
        "last_synced_at": state.last_synced_at if state else None,
        "persisted_on_disk": idx_exists,
    }
