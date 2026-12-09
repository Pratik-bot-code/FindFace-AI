"""Views for bulk uploads, private image serving, and the admin photo dashboard."""

import logging

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from apps.accounts.mixins import EventAdminRequiredMixin
from apps.core.storage import open_private_file, private_file_exists
from apps.events.models import Event
from apps.events.permissions import EventOwnershipMixin, has_event_session_access

from .forms import BulkPhotoUploadForm
from .models import EventPhoto, Photo, Thumbnail, UploadBatch, UploadItem
from .services import delete_event_photo, stage_uploaded_files, stage_uploaded_zip
from .tasks import dispatch_batch_tasks, generate_thumbnail_task, retry_failed_upload_item
from .validators import ZipValidationError, sanitize_filename

logger = logging.getLogger("apps.photos")


def _get_owned_event_queryset(user):
    qs = Event.objects.select_related("owner")
    if user.is_platform_admin:
        return qs
    return qs.filter(owner=user)


def _is_ajax(request) -> bool:
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
    )


class GlobalPhotoDashboardView(EventAdminRequiredMixin, View):
    """Cross-event photo, deduplication, and background processing overview."""

    template_name = "photos/global_dashboard.html"

    def get(self, request):
        owned_events = _get_owned_event_queryset(request.user)
        event_photos = EventPhoto.objects.filter(event__in=owned_events)
        batches = UploadBatch.objects.filter(event__in=owned_events).select_related(
            "event", "uploaded_by"
        )
        items = UploadItem.objects.filter(event__in=owned_events)

        unique_photo_ids = event_photos.values("photo_id").distinct()
        unique_photos = Photo.objects.filter(id__in=unique_photo_ids)
        thumb_counts = Thumbnail.objects.filter(photo_id__in=unique_photo_ids).aggregate(
            completed=Count("id", filter=Q(status=Thumbnail.Status.COMPLETED)),
            pending=Count(
                "id",
                filter=Q(status__in=[Thumbnail.Status.PENDING, Thumbnail.Status.PROCESSING]),
            ),
            failed=Count("id", filter=Q(status=Thumbnail.Status.FAILED)),
        )

        duplicate_total = (
            batches.aggregate(total=Sum("duplicate_files_count"))["total"] or 0
        )

        context = {
            "total_event_photos": event_photos.count(),
            "unique_photos_count": unique_photos.count(),
            "duplicate_files_count": duplicate_total,
            "processed_success_count": unique_photos.filter(
                processing_status=Photo.ProcessingStatus.COMPLETED
            ).count(),
            "failed_items_count": items.filter(status=UploadItem.Status.FAILED).count(),
            "pending_items_count": items.filter(
                status__in=[UploadItem.Status.PENDING, UploadItem.Status.PROCESSING]
            ).count(),
            "thumb_counts": thumb_counts,
            "events": owned_events.annotate(link_count=Count("event_photos"))[:20],
            "recent_batches": batches[:10],
        }
        return render(request, self.template_name, context)


class EventPhotoDashboardView(EventOwnershipMixin, View):
    """Admin dashboard for bulk uploads, batch progress, and private gallery management."""

    template_name = "photos/event_photo_dashboard.html"

    def get(self, request, event_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        query = request.GET.get("q", "").strip()
        thumb_status = request.GET.get("thumb_status", "").strip()

        links_qs = (
            EventPhoto.objects.filter(event=event)
            .select_related("photo", "photo__thumbnail", "uploaded_by")
            .annotate(reference_count=Count("photo__event_links"))
            .order_by("-created_at")
        )
        if query:
            links_qs = links_qs.filter(
                Q(original_filename__icontains=query) | Q(photo__sha256__icontains=query)
            )
        if thumb_status in dict(Thumbnail.Status.choices):
            links_qs = links_qs.filter(photo__thumbnail__status=thumb_status)

        paginator = Paginator(links_qs, settings.DEFAULT_PAGE_SIZE)
        page_obj = paginator.get_page(request.GET.get("page"))

        event_batches = UploadBatch.objects.filter(event=event).select_related("uploaded_by")
        event_items = UploadItem.objects.filter(event=event)
        photo_ids = EventPhoto.objects.filter(event=event).values("photo_id")

        batch_totals = event_batches.aggregate(
            duplicates=Sum("duplicate_files_count"),
            unique_added=Sum("unique_photos_added"),
        )
        thumb_stats = Thumbnail.objects.filter(photo_id__in=photo_ids).aggregate(
            completed=Count("id", filter=Q(status=Thumbnail.Status.COMPLETED)),
            pending=Count(
                "id",
                filter=Q(status__in=[Thumbnail.Status.PENDING, Thumbnail.Status.PROCESSING]),
            ),
            failed=Count("id", filter=Q(status=Thumbnail.Status.FAILED)),
        )
        detection_stats = Photo.objects.filter(id__in=photo_ids).aggregate(
            with_faces=Count(
                "id", filter=Q(face_detection_status=Photo.FaceDetectionStatus.COMPLETED)
            ),
            no_faces=Count(
                "id", filter=Q(face_detection_status=Photo.FaceDetectionStatus.NO_FACES)
            ),
            failed=Count(
                "id", filter=Q(face_detection_status=Photo.FaceDetectionStatus.FAILED)
            ),
            pending=Count(
                "id",
                filter=Q(
                    face_detection_status__in=[
                        Photo.FaceDetectionStatus.PENDING,
                        Photo.FaceDetectionStatus.PROCESSING,
                    ]
                ),
            ),
            total_faces=Sum("face_count"),
        )
        detection_processed = (detection_stats["with_faces"] or 0) + (
            detection_stats["no_faces"] or 0
        )

        context = {
            "event": event,
            "form": BulkPhotoUploadForm(),
            "page_obj": page_obj,
            "event_photos": page_obj.object_list,
            "query": query,
            "thumb_status": thumb_status,
            "thumb_status_choices": Thumbnail.Status.choices,
            "recent_batches": event_batches[:8],
            "failed_items": event_items.filter(status=UploadItem.Status.FAILED)[:15],
            "stats": {
                "total_photographs": EventPhoto.objects.filter(event=event).count(),
                "unique_photographs": Photo.objects.filter(id__in=photo_ids).count(),
                "duplicates_detected": batch_totals["duplicates"] or 0,
                "processed_success": Photo.objects.filter(
                    id__in=photo_ids,
                    processing_status=Photo.ProcessingStatus.COMPLETED,
                ).count(),
                "failed_files": event_items.filter(status=UploadItem.Status.FAILED).count(),
                "pending_files": event_items.filter(
                    status__in=[UploadItem.Status.PENDING, UploadItem.Status.PROCESSING]
                ).count(),
                "thumb_completed": thumb_stats["completed"] or 0,
                "thumb_pending": thumb_stats["pending"] or 0,
                "thumb_failed": thumb_stats["failed"] or 0,
                "det_processed": detection_processed,
                "det_total_faces": detection_stats["total_faces"] or 0,
                "det_with_faces": detection_stats["with_faces"] or 0,
                "det_no_faces": detection_stats["no_faces"] or 0,
                "det_failed": detection_stats["failed"] or 0,
                "det_pending": detection_stats["pending"] or 0,
            },
            "max_photo_mb": settings.MAX_PHOTO_UPLOAD_MB,
            "max_zip_mb": settings.MAX_ZIP_UPLOAD_MB,
        }
        return render(request, self.template_name, context)


class BulkPhotoUploadView(EventOwnershipMixin, View):
    """Handle multi-file or ZIP bulk photo upload and enqueue Celery processing."""

    def post(self, request, event_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        form = BulkPhotoUploadForm(request.POST, request.FILES)

        if not form.is_valid():
            error_text = "; ".join(
                str(err) for errs in form.errors.values() for err in errs
            )
            if _is_ajax(request):
                return JsonResponse({"error": error_text}, status=400)
            messages.error(request, error_text)
            return redirect("photos:event_dashboard", event_pk=event.pk)

        files = form.cleaned_data.get("files") or []
        zip_file = form.cleaned_data.get("zip_file")

        try:
            if zip_file:
                batch = stage_uploaded_zip(event, request.user, zip_file)
            else:
                batch = stage_uploaded_files(event, request.user, files)
        except ZipValidationError as exc:
            logger.warning("ZIP upload rejected for event=%s: %s", event.id, exc)
            if _is_ajax(request):
                return JsonResponse({"error": str(exc)}, status=400)
            messages.error(request, str(exc))
            return redirect("photos:event_dashboard", event_pk=event.pk)

        dispatch_batch_tasks(batch)
        batch.refresh_from_db()

        if _is_ajax(request):
            return JsonResponse(
                {
                    "batch_id": str(batch.id),
                    "status_url": reverse(
                        "photos:batch_status",
                        kwargs={"event_pk": event.pk, "batch_pk": batch.id},
                    ),
                    "total_files": batch.total_files,
                    "status": batch.status,
                },
                status=202,
            )

        messages.success(
            request,
            f"Upload batch queued ({batch.total_files} file(s)). "
            f"Unique added: {batch.unique_photos_added}, "
            f"Duplicates: {batch.duplicate_files_count}, "
            f"Failed: {batch.failed_files_count}.",
        )
        return redirect("photos:event_dashboard", event_pk=event.pk)


class UploadBatchStatusView(EventOwnershipMixin, View):
    """JSON endpoint returning live batch processing and deduplication progress."""

    def get(self, request, event_pk, batch_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        batch = get_object_or_404(UploadBatch, pk=batch_pk, event=event)
        failed_items = list(
            batch.items.filter(status=UploadItem.Status.FAILED).values(
                "id", "original_filename", "error_message"
            )[:10]
        )
        return JsonResponse(
            {
                "batch_id": str(batch.id),
                "status": batch.status,
                "status_display": batch.get_status_display(),
                "total_files": batch.total_files,
                "processed_files": batch.processed_files,
                "progress_percent": batch.progress_percent,
                "unique_photos_added": batch.unique_photos_added,
                "duplicate_files_count": batch.duplicate_files_count,
                "failed_files_count": batch.failed_files_count,
                "failed_items": [
                    {
                        "id": str(item["id"]),
                        "filename": item["original_filename"],
                        "error": item["error_message"],
                    }
                    for item in failed_items
                ],
            }
        )


class RetryUploadItemView(EventOwnershipMixin, View):
    """Retry a failed UploadItem if its staged payload is still present."""

    def post(self, request, event_pk, item_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        item = get_object_or_404(UploadItem, pk=item_pk, event=event)
        if retry_failed_upload_item(item):
            messages.success(request, f'Retrying "{item.original_filename}".')
        else:
            messages.warning(
                request,
                f'Cannot retry "{item.original_filename}" '
                "(staged payload unavailable or not failed).",
            )
        return redirect("photos:event_dashboard", event_pk=event.pk)


class RegenerateThumbnailView(EventOwnershipMixin, View):
    """Force regeneration of a 300x300 thumbnail without altering the original."""

    def post(self, request, event_pk, event_photo_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        event_photo = get_object_or_404(
            EventPhoto.objects.select_related("photo"),
            pk=event_photo_pk,
            event=event,
        )
        generate_thumbnail_task.delay(str(event_photo.photo_id), force=True)
        messages.info(
            request,
            f'Thumbnail regeneration queued for "{event_photo.original_filename}".',
        )
        return redirect("photos:event_dashboard", event_pk=event.pk)


class DeleteEventPhotoView(EventOwnershipMixin, View):
    """Safely unlink an EventPhoto and clean up private files if unreferenced elsewhere."""

    def post(self, request, event_pk, event_photo_pk):
        event = get_object_or_404(self.get_queryset(), pk=event_pk)
        event_photo = get_object_or_404(
            EventPhoto.objects.select_related("event", "photo"),
            pk=event_photo_pk,
            event=event,
        )
        filename = event_photo.original_filename
        deleted_original = delete_event_photo(event_photo)
        if deleted_original:
            messages.success(
                request,
                f'Deleted "{filename}" and removed unreferenced private files.',
            )
        else:
            messages.info(
                request,
                f'Removed "{filename}" from this event. Original retained for other events.',
            )
        return redirect("photos:event_dashboard", event_pk=event.pk)


class BasePrivateServeView(View):
    """Base authenticated/authorized private image serving view."""

    def _authorize_event_photo(self, request, event_pk, event_photo_pk) -> EventPhoto:
        event_photo = get_object_or_404(
            EventPhoto.objects.select_related("event", "photo", "photo__thumbnail"),
            pk=event_photo_pk,
            event_id=event_pk,
        )
        event = event_photo.event
        is_admin = request.user.is_authenticated and event.can_be_managed_by(request.user)
        is_guest = has_event_session_access(request, event)
        if not (is_admin or is_guest):
            logger.warning(
                "Unauthorized private photo access blocked event=%s event_photo=%s user=%s",
                event.id,
                event_photo.id,
                request.user.username if request.user.is_authenticated else "anonymous",
            )
            raise PermissionDenied("You are not authorized to access this photograph.")
        return event_photo

    def _build_file_response(
        self,
        storage_key: str,
        mime_type: str,
        download_name: str,
        as_attachment: bool,
    ) -> FileResponse:
        if not private_file_exists(storage_key):
            raise Http404("Requested photograph file could not be found.")
        handle = open_private_file(storage_key)
        response = FileResponse(
            handle,
            content_type=mime_type,
            as_attachment=as_attachment,
            filename=sanitize_filename(download_name, fallback="photo.bin"),
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, max-age=3600"
        return response


class ServeOriginalPhotoView(BasePrivateServeView):
    """Stream a private original photograph only to authorized admins or event guests."""

    def get(self, request, event_pk, event_photo_pk):
        event_photo = self._authorize_event_photo(request, event_pk, event_photo_pk)
        as_attachment = request.GET.get("download") == "1"
        return self._build_file_response(
            storage_key=event_photo.photo.storage_key,
            mime_type=event_photo.photo.mime_type,
            download_name=event_photo.original_filename,
            as_attachment=as_attachment,
        )


class ServeThumbnailPhotoView(BasePrivateServeView):
    """Stream a private 300x300 thumbnail only to authorized admins or event guests."""

    def get(self, request, event_pk, event_photo_pk):
        event_photo = self._authorize_event_photo(request, event_pk, event_photo_pk)
        thumbnail = Thumbnail.objects.filter(
            photo=event_photo.photo,
            status=Thumbnail.Status.COMPLETED,
        ).first()
        if not thumbnail:
            raise Http404("Thumbnail is not ready yet.")
        return self._build_file_response(
            storage_key=thumbnail.storage_key,
            mime_type=thumbnail.mime_type,
            download_name=f"thumb_{event_photo.original_filename}.webp",
            as_attachment=False,
        )
