"""Views for Phase 5 selfie search and Phase 6 customer gallery & secure downloads."""

import logging
import os
import tempfile
import zipfile

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from apps.core.audit import log_audit_event
from apps.core.models import AuditLog
from apps.core.ratelimit import check_rate_limit
from apps.core.storage import open_private_file, private_file_exists
from apps.events.models import DEFAULT_CONSENT_NOTICE, Event
from apps.events.permissions import (
    get_authorized_active_events_for_request,
    grant_event_session_access,
    has_event_session_access,
)
from apps.photos.validators import sanitize_filename

from .exceptions import SelfieValidationError
from .forms import SelfieSearchForm
from .models import FaceSearchMatch, FaceSearchRequest
from .tasks import create_face_search, get_face_search_status

logger = logging.getLogger("apps.search")


class AutoDeletingTempFileResponse(FileResponse):
    """FileResponse that deletes a temporary ZIP file as soon as streaming finishes."""

    def __init__(self, file_handle, temp_path: str, *args, **kwargs):
        self._temp_path = temp_path
        super().__init__(file_handle, *args, **kwargs)

    def close(self):
        try:
            super().close()
        finally:
            if self._temp_path and os.path.exists(self._temp_path):
                try:
                    os.unlink(self._temp_path)
                except OSError:
                    logger.warning("Failed to remove temp ZIP %s", self._temp_path)


def _get_authorized_search(request, search_id) -> FaceSearchRequest:
    search_req = get_object_or_404(FaceSearchRequest, pk=search_id)
    if request.user.is_authenticated and search_req.user_id == request.user.id:
        return search_req
    session_key = request.session.session_key
    if session_key and search_req.session_key == session_key:
        return search_req
    raise PermissionDenied("You are not authorized to access this face search.")


def _user_can_access_event_results(request, event: Event) -> bool:
    if event.status != Event.Status.ACTIVE or not event.allow_customer_search:
        return False
    if request.user.is_authenticated and event.can_be_managed_by(request.user):
        return True
    return has_event_session_access(request, event)


class CustomerDashboardView(View):
    """Customer dashboard displaying recent searches, matched counts, and events."""

    template_name = "search/customer_dashboard.html"

    def get(self, request):
        authorized_events = list(get_authorized_active_events_for_request(request))
        session_key = request.session.session_key or ""

        if request.user.is_authenticated:
            searches = FaceSearchRequest.objects.filter(
                Q(user=request.user) | (Q(session_key=session_key) if session_key else Q(pk=None))
            ).distinct()[:10]
        elif session_key:
            searches = FaceSearchRequest.objects.filter(session_key=session_key)[:10]
        else:
            searches = FaceSearchRequest.objects.none()

        total_matches = sum(
            s.result_count
            for s in searches
            if s.status == FaceSearchRequest.Status.COMPLETED
        )
        matched_event_count = (
            FaceSearchMatch.objects.filter(search_request__in=searches)
            .values("event_id")
            .distinct()
            .count()
            if searches
            else 0
        )

        return render(
            request,
            self.template_name,
            {
                "authorized_events": authorized_events,
                "recent_searches": searches,
                "total_matches": total_matches,
                "matched_event_count": matched_event_count,
            },
        )


class SelfieSearchView(View):
    """Responsive selfie upload and WebRTC camera capture interface."""

    template_name = "search/selfie_search.html"

    def _resolve_target_events(self, request, slug: str | None) -> tuple[Event | None, list[Event]]:
        if slug:
            event = get_object_or_404(Event, slug=slug)
            if not event.is_guest_accessible:
                raise Http404("Event is not active.")
            if event.access_mode == Event.AccessMode.OPEN_WITH_LINK:
                grant_event_session_access(request, event)
            if not (
                has_event_session_access(request, event)
                or (request.user.is_authenticated and event.can_be_managed_by(request.user))
            ):
                return event, []
            if not event.allow_customer_search:
                return event, []
            return event, [event]

        events = list(get_authorized_active_events_for_request(request))
        return None, events

    def get(self, request, slug: str | None = None):
        target_event, authorized_events = self._resolve_target_events(request, slug)
        if target_event and not authorized_events:
            if not target_event.allow_customer_search:
                messages.warning(request, "Face search is disabled for this event.")
                return redirect("events:guest_gate", slug=target_event.slug)
            return redirect("events:guest_gate", slug=target_event.slug)

        consent_notice = (
            target_event.consent_notice if target_event else DEFAULT_CONSENT_NOTICE
        )
        return render(
            request,
            self.template_name,
            {
                "form": SelfieSearchForm(),
                "target_event": target_event,
                "authorized_events": authorized_events,
                "consent_notice": consent_notice,
                "max_selfie_mb": settings.SELFIE_MAX_UPLOAD_MB,
                "retention_minutes": settings.SELFIE_RETENTION_MINUTES,
            },
        )

    def post(self, request, slug: str | None = None):
        if not check_rate_limit(
            request, "selfie_search", settings.SEARCH_RATE_LIMIT_PER_MINUTE
        ):
            return HttpResponse(
                "Too many search requests. Please wait a minute before trying again.",
                status=429,
            )

        target_event, authorized_events = self._resolve_target_events(request, slug)
        if target_event and not authorized_events:
            raise PermissionDenied("You are not authorized to search this event.")

        form = SelfieSearchForm(request.POST, request.FILES)
        consent_notice = (
            target_event.consent_notice if target_event else DEFAULT_CONSENT_NOTICE
        )
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {
                    "form": form,
                    "target_event": target_event,
                    "authorized_events": authorized_events,
                    "consent_notice": consent_notice,
                    "max_selfie_mb": settings.SELFIE_MAX_UPLOAD_MB,
                    "retention_minutes": settings.SELFIE_RETENTION_MINUTES,
                },
                status=400,
            )

        try:
            search_req = create_face_search(
                request=request,
                raw_selfie_bytes=form.cleaned_data["raw_selfie_bytes"],
                authorized_events=authorized_events,
                consent_granted=form.cleaned_data["consent_granted"],
            )
        except SelfieValidationError as exc:
            form.add_error(None, str(exc))
            return render(
                request,
                self.template_name,
                {
                    "form": form,
                    "target_event": target_event,
                    "authorized_events": authorized_events,
                    "consent_notice": consent_notice,
                    "max_selfie_mb": settings.SELFIE_MAX_UPLOAD_MB,
                    "retention_minutes": settings.SELFIE_RETENTION_MINUTES,
                },
                status=400,
            )

        return redirect("search:results", search_id=search_req.id)


class SearchStatusView(View):
    """JSON endpoint returning live face search status."""

    def get(self, request, search_id):
        search_req = _get_authorized_search(request, search_id)
        payload = get_face_search_status(search_req)
        payload["results_url"] = reverse(
            "search:results", kwargs={"search_id": search_req.id}
        )
        return JsonResponse(payload)


class SearchResultsGalleryView(View):
    """Event-wise customer gallery with pagination, preview modal, and bulk ZIP controls."""

    template_name = "search/results_gallery.html"

    def get(self, request, search_id):
        search_req = _get_authorized_search(request, search_id)
        event_filter = request.GET.get("event", "").strip()

        matches_qs = (
            FaceSearchMatch.objects.filter(search_request=search_req)
            .select_related("event", "photo", "event_photo", "matched_face")
            .order_by("rank")
        )
        # Filter strictly to events still authorized & active
        allowed_matches = [
            m for m in matches_qs if _user_can_access_event_results(request, m.event)
        ]

        events_summary: dict[str, dict] = {}
        for m in allowed_matches:
            eid = str(m.event_id)
            if eid not in events_summary:
                events_summary[eid] = {"event": m.event, "count": 0}
            events_summary[eid]["count"] += 1

        if event_filter:
            display_matches = [m for m in allowed_matches if str(m.event_id) == event_filter]
        else:
            display_matches = allowed_matches

        paginator = Paginator(display_matches, settings.DEFAULT_PAGE_SIZE)
        page_obj = paginator.get_page(request.GET.get("page"))

        return render(
            request,
            self.template_name,
            {
                "search_req": search_req,
                "page_obj": page_obj,
                "matches": page_obj.object_list,
                "events_summary": list(events_summary.values()),
                "event_filter": event_filter,
                "total_authorized_matches": len(allowed_matches),
                "max_zip_photos": settings.MAX_ZIP_DOWNLOAD_PHOTOS,
            },
        )


class SecureSingleDownloadView(View):
    """Authorized single-photo download endpoint with rate limiting and audit logging."""

    def get(self, request, search_id, match_id):
        if not check_rate_limit(
            request, "download", settings.DOWNLOAD_RATE_LIMIT_PER_MINUTE
        ):
            return HttpResponse("Download rate limit exceeded. Please wait.", status=429)

        search_req = _get_authorized_search(request, search_id)
        match = get_object_or_404(
            FaceSearchMatch.objects.select_related("event", "photo", "event_photo"),
            pk=match_id,
            search_request=search_req,
        )
        event = match.event
        if not event.allow_customer_downloads or not _user_can_access_event_results(
            request, event
        ):
            raise PermissionDenied("Downloads are not authorized for this event.")

        if not private_file_exists(match.photo.storage_key):
            raise Http404("Photograph file not found.")

        log_audit_event(
            request,
            AuditLog.Action.PHOTO_DOWNLOAD,
            target_type="EventPhoto",
            target_id=str(match.event_photo_id),
            metadata={"event_id": str(event.id), "search_id": str(search_req.id)},
        )

        handle = open_private_file(match.photo.storage_key)
        response = FileResponse(
            handle,
            content_type=match.photo.mime_type,
            as_attachment=True,
            filename=sanitize_filename(match.event_photo.original_filename, fallback="photo.jpg"),
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response


class SecureZipDownloadView(View):
    """Authorized multi-photo or full-gallery ZIP download with automatic temp cleanup."""

    def post(self, request, search_id):
        if not check_rate_limit(
            request, "download", settings.DOWNLOAD_RATE_LIMIT_PER_MINUTE
        ):
            return HttpResponse("Download rate limit exceeded. Please wait.", status=429)

        search_req = _get_authorized_search(request, search_id)
        download_all = request.POST.get("download_all") == "1"
        selected_ids = request.POST.getlist("match_ids")

        qs = FaceSearchMatch.objects.filter(search_request=search_req).select_related(
            "event", "photo", "event_photo"
        )
        if not download_all:
            if not selected_ids:
                messages.warning(request, "Please select at least one photograph to download.")
                return redirect("search:results", search_id=search_req.id)
            qs = qs.filter(id__in=selected_ids)

        authorized_matches = [
            m
            for m in qs
            if m.event.allow_customer_downloads
            and _user_can_access_event_results(request, m.event)
        ]

        if not authorized_matches:
            raise PermissionDenied("No authorized downloadable photographs found.")

        max_photos = int(settings.MAX_ZIP_DOWNLOAD_PHOTOS)
        if len(authorized_matches) > max_photos:
            messages.warning(
                request,
                f"You can download at most {max_photos} photos per ZIP archive.",
            )
            authorized_matches = authorized_matches[:max_photos]

        fd, temp_zip_path = tempfile.mkstemp(prefix="facefind_dl_", suffix=".zip")
        os.close(fd)
        try:
            with zipfile.ZipFile(temp_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                used_names: set[str] = set()
                for match in authorized_matches:
                    if not private_file_exists(match.photo.storage_key):
                        continue
                    safe_name = sanitize_filename(
                        match.event_photo.original_filename, fallback="photo.jpg"
                    )
                    arcname = f"{match.event.slug}/{match.rank:03d}_{safe_name}"
                    if arcname in used_names:
                        arcname = f"{match.event.slug}/{match.rank:03d}_{match.id}_{safe_name}"
                    used_names.add(arcname)
                    with open_private_file(match.photo.storage_key) as img_handle:
                        zf.writestr(arcname, img_handle.read())

            log_audit_event(
                request,
                AuditLog.Action.ZIP_DOWNLOAD,
                target_type="FaceSearchRequest",
                target_id=str(search_req.id),
                metadata={"photo_count": len(authorized_matches)},
            )
            zip_handle = open(temp_zip_path, "rb")
            response = AutoDeletingTempFileResponse(
                zip_handle,
                temp_path=temp_zip_path,
                content_type="application/zip",
                as_attachment=True,
                filename=f"facefind_photos_{str(search_req.id)[:8]}.zip",
            )
            response["X-Content-Type-Options"] = "nosniff"
            response["Cache-Control"] = "private, no-store"
            return response
        except Exception:
            if os.path.exists(temp_zip_path):
                os.unlink(temp_zip_path)
            raise
