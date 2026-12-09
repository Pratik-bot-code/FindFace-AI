"""Signals for cleaning up external vector files and marking FAISS index stale on deletion."""

from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import FaceEmbedding, FaissIndexState


@receiver(post_delete, sender=FaceEmbedding)
def cleanup_embedding_vector_on_delete(sender, instance: FaceEmbedding, **kwargs):
    """Remove external float32 vector file and flag FAISS index stale if it was indexed."""
    instance.delete_vector_file()
    if instance.is_indexed:
        FaissIndexState.objects.filter(
            model_version=instance.model_version,
            status=FaissIndexState.Status.READY,
        ).update(status=FaissIndexState.Status.STALE)
