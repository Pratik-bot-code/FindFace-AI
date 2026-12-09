"""AppConfig for indexing."""

from django.apps import AppConfig


class IndexingConfig(AppConfig):
    """Configuration for Phase 4 face embeddings and FAISS vector indexing."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.indexing"
    verbose_name = "Face Embeddings & FAISS Indexing"

    def ready(self) -> None:
        from . import signals  # noqa: F401
