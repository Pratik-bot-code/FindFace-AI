"""Authorized admin views for face embeddings and FAISS index management."""

import logging

from django.conf import settings
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import redirect, render
from django.views import View

from apps.accounts.mixins import EventAdminRequiredMixin
from apps.detection.models import DetectedFace
from apps.events.models import Event

from .faiss_service import FaissIndexService
from .models import FaceEmbedding, FaissIndexState
from .tasks import (
    generate_embedding_for_face,
    rebuild_faiss_index,
    synchronize_faiss_index,
)

logger = logging.getLogger("apps.indexing")


def _owned_faces_queryset(user):
    if user.is_platform_admin:
        return DetectedFace.objects.all()
    owned_events = Event.objects.filter(owner=user)
    return DetectedFace.objects.filter(photo__event_links__event__in=owned_events).distinct()


class IndexingDashboardView(EventAdminRequiredMixin, View):
    """Admin dashboard showing embedding generation and FAISS index status."""

    template_name = "indexing/dashboard.html"

    def get(self, request):
        active_version = settings.ARCFACE_MODEL_VERSION
        faces_qs = _owned_faces_queryset(request.user)
        embeddings_qs = FaceEmbedding.objects.filter(
            detected_face__in=faces_qs,
            model_version=active_version,
        )

        total_detected_faces = faces_qs.count()
        completed_embeddings = embeddings_qs.filter(
            status=FaceEmbedding.Status.COMPLETED
        ).count()
        failed_embeddings = embeddings_qs.filter(
            status=FaceEmbedding.Status.FAILED
        ).count()
        pending_existing = embeddings_qs.filter(
            status__in=[FaceEmbedding.Status.PENDING, FaceEmbedding.Status.PROCESSING]
        ).count()
        unstarted_faces = faces_qs.exclude(
            embeddings__model_version=active_version
        ).count()
        pending_embeddings = pending_existing + unstarted_faces
        indexed_embeddings = embeddings_qs.filter(
            status=FaceEmbedding.Status.COMPLETED,
            is_indexed=True,
        ).count()

        faiss_stats = FaissIndexService().get_stats(model_version=active_version)
        index_states = FaissIndexState.objects.all()

        context = {
            "active_model_name": settings.ARCFACE_MODEL_NAME,
            "active_model_version": active_version,
            "embedding_backend": settings.EMBEDDING_STORAGE_BACKEND,
            "stats": {
                "total_detected_faces": total_detected_faces,
                "total_generated_embeddings": completed_embeddings,
                "embeddings_pending": pending_embeddings,
                "failed_embeddings": failed_embeddings,
                "indexed_embeddings": indexed_embeddings,
                "index_model_version": active_version,
                "total_vectors_in_faiss": faiss_stats["vector_count"],
                "last_synced_at": faiss_stats["last_synced_at"],
                "index_status": faiss_stats["status"],
            },
            "index_states": index_states,
        }
        return render(request, self.template_name, context)


class GeneratePendingEmbeddingsView(EventAdminRequiredMixin, View):
    """Queue embedding generation for detected faces lacking a completed embedding."""

    def post(self, request):
        active_version = settings.ARCFACE_MODEL_VERSION
        faces_qs = _owned_faces_queryset(request.user).filter(
            photo__event_links__event__require_biometric_consent=True
        )
        pending_faces = (
            faces_qs.filter(
                Q(embeddings__isnull=True)
                | ~Q(embeddings__model_version=active_version)
                | Q(
                    embeddings__model_version=active_version,
                    embeddings__status__in=[
                        FaceEmbedding.Status.PENDING,
                        FaceEmbedding.Status.FAILED,
                    ],
                )
            )
            .distinct()
            .values_list("id", flat=True)
        )

        dispatched = 0
        chunk_size = int(settings.EMBEDDING_BATCH_SIZE)
        for face_id in pending_faces.iterator(chunk_size=chunk_size):
            generate_embedding_for_face.delay(str(face_id))
            dispatched += 1

        logger.info(
            "Admin user=%s queued %s embedding job(s) for version=%s",
            request.user.username,
            dispatched,
            active_version,
        )
        messages.success(request, f"Queued {dispatched} face(s) for embedding generation.")
        return redirect("indexing:dashboard")


class SynchronizeFaissIndexView(EventAdminRequiredMixin, View):
    """Trigger incremental FAISS index synchronization."""

    def post(self, request):
        version = request.POST.get("model_version") or settings.ARCFACE_MODEL_VERSION
        synchronize_faiss_index.delay(model_version=version)
        logger.info(
            "Admin user=%s triggered FAISS incremental sync for version=%s",
            request.user.username,
            version,
        )
        messages.success(
            request,
            f'FAISS index synchronization queued for model version "{version}".',
        )
        return redirect("indexing:dashboard")


class RebuildFaissIndexView(EventAdminRequiredMixin, View):
    """Trigger full FAISS index rebuild from stored embeddings."""

    def post(self, request):
        version = request.POST.get("model_version") or settings.ARCFACE_MODEL_VERSION
        rebuild_faiss_index.delay(model_version=version)
        logger.info(
            "Admin user=%s triggered FAISS full rebuild for version=%s",
            request.user.username,
            version,
        )
        messages.info(
            request,
            f'Full FAISS index rebuild queued for model version "{version}".',
        )
        return redirect("indexing:dashboard")
