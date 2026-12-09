"""Django admin registration for FaceEmbedding and FaissIndexState."""

from django.contrib import admin

from .models import FaceEmbedding, FaissIndexState


@admin.register(FaceEmbedding)
class FaceEmbeddingAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "detected_face",
        "model_name",
        "model_version",
        "embedding_dimension",
        "status",
        "is_indexed",
        "faiss_vector_id",
    )
    list_filter = ("status", "is_indexed", "model_version")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(FaissIndexState)
class FaissIndexStateAdmin(admin.ModelAdmin):
    list_display = (
        "model_version",
        "model_name",
        "index_type",
        "vector_count",
        "status",
        "last_synced_at",
    )
    list_filter = ("status",)
