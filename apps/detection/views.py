"""Authorized admin views for face detection details, previews, and triggers."""

import logging

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from apps.events.permissions import EventOwnershipMixin
from apps.photos.models import EventPhoto, Photo

from .services import render_annotated_preview_bytes
from .tasks import detect_faces_for_photo, retry_failed_detection

logger = logging.getLogger("apps.detection")


class EventTriggerDetectionView(EventOwnershipMixin, View):
    """Trigger face detection for pending or failed photos in an authorized event."""

    def post(self, request, event_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        if not event.require_biometric_consent:
            messages.error(
                request,
                "Biometric consent requirement must be enabled "
                "on this event before running detection.",
            )
            return redirect("photos:event_dashboard", event_pk=event.pk)

        mode = request.POST.get("mode", "pending")
        if mode == "retry_failed":
            target_statuses = [Photo.FaceDetectionStatus.FAILED]
        else:
            target_statuses = [
                Photo.FaceDetectionStatus.PENDING,
                Photo.FaceDetectionStatus.FAILED,
            ]

        photo_ids = (
            EventPhoto.objects.filter(
                event=event,
                photo__face_detection_status__in=target_statuses,
            )
            .values_list("photo_id", flat=True)
            .distinct()
        )
        dispatched = 0
        chunk_size = int(settings.FACE_DETECTION_BATCH_SIZE)
        for photo_id in photo_ids.iterator(chunk_size=chunk_size):
            if mode == "retry_failed":
                retry_failed_detection.delay(str(photo_id))
            else:
                detect_faces_for_photo.delay(str(photo_id))
            dispatched += 1

        logger.info(
            "Admin user=%s queued %s face detection job(s) for event=%s mode=%s",
            request.user.username,
            dispatched,
            event.id,
            mode,
        )
        messages.success(request, f"Queued {dispatched} photograph(s) for face detection.")
        return redirect("photos:event_dashboard", event_pk=event.pk)


class RetryPhotoDetectionView(EventOwnershipMixin, View):
    """Retry or re-run face detection for a single event photograph."""

    def post(self, request, event_pk, event_photo_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        if not event.require_biometric_consent:
            messages.error(request, "Biometric consent is disabled for this event.")
            return redirect(
                "detection:photo_detail",
                event_pk=event.pk,
                event_photo_pk=event_photo_pk,
            )

        event_photo = get_object_or_404(
            EventPhoto.objects.select_related("photo"),
            pk=event_photo_pk,
            event=event,
        )
        force = request.POST.get("force") == "1"
        if force:
            detect_faces_for_photo.delay(str(event_photo.photo_id), force=True)
        else:
            retry_failed_detection.delay(str(event_photo.photo_id))

        messages.info(
            request,
            f'Face detection queued for "{event_photo.original_filename}".',
        )
        return redirect(
            "detection:photo_detail",
            event_pk=event.pk,
            event_photo_pk=event_photo.pk,
        )


class PhotoDetectionDetailView(EventOwnershipMixin, View):
    """Display private original image, annotated bounding-box preview, and face metadata."""

    template_name = "detection/photo_detail.html"

    def get(self, request, event_pk, event_photo_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        event_photo = get_object_or_404(
            EventPhoto.objects.select_related("photo", "uploaded_by"),
            pk=event_photo_pk,
            event=event,
        )
        faces = event_photo.photo.detected_faces.order_by("face_number")
        return render(
            request,
            self.template_name,
            {
                "event": event,
                "event_photo": event_photo,
                "photo": event_photo.photo,
                "faces": faces,
            },
        )


class ServeAnnotatedPreviewView(EventOwnershipMixin, View):
    """Serve an on-demand annotated JPEG preview with bounding boxes to authorized admins only."""

    def get(self, request, event_pk, event_photo_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        event_photo = get_object_or_404(
            EventPhoto.objects.select_related("photo"),
            pk=event_photo_pk,
            event=event,
        )
        preview_bytes = render_annotated_preview_bytes(event_photo.photo)
        response = HttpResponse(preview_bytes, content_type="image/jpeg")
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response
