"""Event-level authorization helpers for admin ownership and guest sessions."""

from django.db.models import QuerySet

from apps.accounts.mixins import EventAdminRequiredMixin

from .models import Event

EVENT_ACCESS_SESSION_KEY = "authorized_event_ids"


class EventOwnershipMixin(EventAdminRequiredMixin):
    """Restrict event queries to events owned by the admin (or all for platform admins)."""

    def get_queryset(self) -> QuerySet[Event]:
        qs = Event.objects.select_related("owner")
        if self.request.user.is_platform_admin:
            return qs
        return qs.filter(owner=self.request.user)


def grant_event_session_access(request, event: Event) -> None:
    """Record session-scoped guest authorization for a specific event ID."""
    authorized_ids = list(request.session.get(EVENT_ACCESS_SESSION_KEY, []))
    event_id_str = str(event.id)
    if event_id_str not in authorized_ids:
        authorized_ids.append(event_id_str)
        request.session[EVENT_ACCESS_SESSION_KEY] = authorized_ids
        request.session.modified = True


def has_event_session_access(request, event: Event) -> bool:
    """Check whether the current session is authorized to access the event."""
    if not event.is_guest_accessible:
        return False
    if event.access_mode == Event.AccessMode.OPEN_WITH_LINK:
        return True
    authorized_ids = request.session.get(EVENT_ACCESS_SESSION_KEY, [])
    return str(event.id) in authorized_ids


def get_authorized_active_events_for_request(request) -> QuerySet[Event]:
    """Return active events the current user or session is explicitly authorized to search."""
    authorized_ids = list(request.session.get(EVENT_ACCESS_SESSION_KEY, []))
    qs = Event.objects.filter(status=Event.Status.ACTIVE, allow_customer_search=True)
    if request.user.is_authenticated and request.user.is_event_admin:
        if request.user.is_platform_admin:
            return qs
        return qs.filter(id__in=authorized_ids) | qs.filter(owner=request.user)
    if not authorized_ids:
        return Event.objects.none()
    return qs.filter(id__in=authorized_ids)
