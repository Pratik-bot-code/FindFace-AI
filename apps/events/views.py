"""Views for event management and event-level authorization."""

import logging

from django.conf import settings
from django.contrib import messages
from django.db.models import Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from .forms import EventForm, EventPasscodeForm
from .models import Event
from .permissions import (
    EventOwnershipMixin,
    grant_event_session_access,
    has_event_session_access,
)
from .sharing import build_event_share_url

logger = logging.getLogger("apps.events")


def _store_session_passcode(request, event: Event, raw_code: str) -> None:
    """Keep recently set passcode in the admin's session only for Copy Passcode UX."""
    cache_map = dict(request.session.get("admin_event_passcodes", {}))
    if raw_code:
        cache_map[str(event.pk)] = raw_code
    elif event.access_mode != Event.AccessMode.PASSCODE:
        cache_map.pop(str(event.pk), None)
    request.session["admin_event_passcodes"] = cache_map
    request.session.modified = True


class EventListView(EventOwnershipMixin, ListView):
    """Paginated event dashboard for authenticated administrators."""

    model = Event
    template_name = "events/event_list.html"
    context_object_name = "events"
    paginate_by = settings.DEFAULT_PAGE_SIZE

    def get_queryset(self):
        qs = super().get_queryset()
        query = self.request.GET.get("q", "").strip()
        status_filter = self.request.GET.get("status", "").strip()

        if query:
            qs = qs.filter(
                Q(name__icontains=query)
                | Q(location__icontains=query)
                | Q(slug__icontains=query)
            )
        if status_filter in dict(Event.Status.choices):
            qs = qs.filter(status=status_filter)
        return qs

    def get_context_data(self, **kwargs):
        from apps.core.models import AuditLog
        from apps.photos.models import UploadBatch
        from apps.search.models import FaceSearchMatch

        context = super().get_context_data(**kwargs)
        base_qs = super().get_queryset()
        aggregates = base_qs.aggregate(
            total_photos=Sum("total_photos"),
            processed_photos=Sum("processed_photos"),
            total_faces=Sum("total_faces"),
        )
        for ev in context["events"]:
            ev.share_url, ev.is_local_share_url = build_event_share_url(self.request, ev)

        total_matches = FaceSearchMatch.objects.filter(event__in=base_qs).count()
        recent_batches = UploadBatch.objects.filter(event__in=base_qs).select_related("event")[:5]
        if self.request.user.is_platform_admin:
            recent_audits = AuditLog.objects.select_related("actor")[:6]
        else:
            recent_audits = AuditLog.objects.filter(actor=self.request.user)[:6]

        context.update(
            {
                "query": self.request.GET.get("q", "").strip(),
                "status_filter": self.request.GET.get("status", "").strip(),
                "status_choices": Event.Status.choices,
                "total_events_count": base_qs.count(),
                "active_events_count": base_qs.filter(status=Event.Status.ACTIVE).count(),
                "total_photos_count": aggregates["total_photos"] or 0,
                "processed_photos_count": aggregates["processed_photos"] or 0,
                "total_faces_count": aggregates["total_faces"] or 0,
                "total_matches_count": total_matches,
                "recent_batches": recent_batches,
                "recent_audits": recent_audits,
            }
        )
        return context


class EventCreateView(EventOwnershipMixin, CreateView):
    """Create a new photography event owned by the current administrator."""

    model = Event
    form_class = EventForm
    template_name = "events/event_form.html"

    def form_valid(self, form):
        form.instance.owner = self.request.user
        response = super().form_valid(form)
        _store_session_passcode(
            self.request,
            self.object,
            form.cleaned_data.get("access_code", ""),
        )
        logger.info(
            "Event created id=%s slug=%s owner=%s",
            self.object.id,
            self.object.slug,
            self.request.user.username,
        )
        messages.success(self.request, f'Event "{self.object.name}" created successfully.')
        return response


class EventDetailView(EventOwnershipMixin, DetailView):
    """Display event details, authorization settings, and indexing overview."""

    model = Event
    template_name = "events/event_detail.html"
    context_object_name = "event"

    def get_context_data(self, **kwargs):
        from apps.photos.models import UploadBatch
        from apps.search.models import FaceSearchMatch

        context = super().get_context_data(**kwargs)
        event_url, is_local_share_url = build_event_share_url(self.request, self.object)
        passcodes = self.request.session.get("admin_event_passcodes", {})

        context["event_url"] = event_url
        context["guest_entry_url"] = event_url
        context["is_local_share_url"] = is_local_share_url
        context["has_passcode"] = bool(self.object.access_code_hash)
        context["configured_passcode"] = passcodes.get(str(self.object.pk), "")
        context["event_matches_count"] = FaceSearchMatch.objects.filter(event=self.object).count()
        context["recent_batches"] = UploadBatch.objects.filter(event=self.object)[:5]
        if self.object.access_mode == Event.AccessMode.INVITE_ONLY:
            context["invite_url"] = event_url
        return context


class EventUpdateView(EventOwnershipMixin, UpdateView):
    """Update event configuration and access policy."""

    model = Event
    form_class = EventForm
    template_name = "events/event_form.html"

    def form_valid(self, form):
        response = super().form_valid(form)
        _store_session_passcode(
            self.request,
            self.object,
            form.cleaned_data.get("access_code", ""),
        )
        logger.info(
            "Event updated id=%s by user=%s",
            self.object.id,
            self.request.user.username,
        )
        messages.success(self.request, f'Event "{self.object.name}" updated.')
        return response


class EventStatusToggleView(EventOwnershipMixin, View):
    """Toggle event status between active and archived (POST only)."""

    def post(self, request, pk):
        event = get_object_or_404(self.get_queryset(), pk=pk)
        if event.status == Event.Status.ARCHIVED:
            event.status = Event.Status.ACTIVE
            messages.success(request, f'Event "{event.name}" reactivated.')
        else:
            event.status = Event.Status.ARCHIVED
            messages.info(request, f'Event "{event.name}" archived.')
        event.save(update_fields=["status", "updated_at"])
        logger.info(
            "Event status changed id=%s status=%s by user=%s",
            event.id,
            event.status,
            request.user.username,
        )
        return redirect("events:detail", pk=event.pk)


class EventRotateInviteTokenView(EventOwnershipMixin, View):
    """Rotate the event's invite token to invalidate old invite links (POST only)."""

    def post(self, request, pk):
        event = get_object_or_404(self.get_queryset(), pk=pk)
        event.rotate_invite_token()
        logger.info(
            "Invite token rotated for event id=%s by user=%s",
            event.id,
            request.user.username,
        )
        messages.success(request, "Invite link rotated. Previous invite links are now invalid.")
        return redirect("events:detail", pk=event.pk)


class EventGuestAccessGateView(View):
    """Guest-facing event authorization gate (Passcode / Invite Token / Direct Link).

    In Phase 4, passing this gate redirects to the selfie upload & search gallery.
    """

    template_name = "events/guest_gate.html"

    def _get_active_event(self, slug: str) -> Event:
        event = get_object_or_404(Event, slug=slug)
        if not event.is_guest_accessible:
            raise Http404("This event is not currently active.")
        return event

    def get(self, request, slug: str):
        event = self._get_active_event(slug)
        token_param = request.GET.get("token", "").strip()

        if event.access_mode == Event.AccessMode.INVITE_ONLY and token_param:
            if token_param == str(event.invite_token):
                grant_event_session_access(request, event)
                messages.success(request, "Invite verified. You are authorized for this event.")
            else:
                messages.error(request, "Invalid or expired invite link.")
        elif event.access_mode == Event.AccessMode.OPEN_WITH_LINK:
            grant_event_session_access(request, event)

        is_authorized = has_event_session_access(request, event)
        return render(
            request,
            self.template_name,
            {
                "event": event,
                "is_authorized": is_authorized,
                "form": EventPasscodeForm(),
            },
        )

    def post(self, request, slug: str):
        event = self._get_active_event(slug)
        form = EventPasscodeForm(request.POST)

        if event.access_mode != Event.AccessMode.PASSCODE:
            return redirect("events:guest_gate", slug=event.slug)

        if form.is_valid():
            if event.verify_access_code(form.cleaned_data["passcode"]):
                grant_event_session_access(request, event)
                logger.info("Guest authorized via passcode for event id=%s", event.id)
                messages.success(
                    request,
                    "Access granted. Please review the biometric consent notice.",
                )
                return redirect("events:guest_gate", slug=event.slug)
            logger.warning("Invalid guest passcode attempt for event id=%s", event.id)
            form.add_error("passcode", "Incorrect event passcode.")

        return render(
            request,
            self.template_name,
            {
                "event": event,
                "is_authorized": False,
                "form": form,
            },
            status=403,
        )
