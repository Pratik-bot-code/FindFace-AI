"""Helpers for generating clickable, scheme-safe event sharing URLs."""

from urllib.parse import urlparse

from django.conf import settings
from django.urls import reverse

from .models import Event

LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "0.0.0.0"}


def build_event_share_url(request, event: Event) -> tuple[str, bool]:
    """Build the canonical absolute guest access URL for an event.

    Returns (url, is_local_only). Never includes passcodes in the URL.
    """
    guest_path = reverse("events:guest_gate", kwargs={"slug": event.slug})
    configured_base = getattr(settings, "PUBLIC_BASE_URL", "").strip().rstrip("/")

    if configured_base:
        parsed = urlparse(configured_base)
        scheme = parsed.scheme or ("http" if settings.DEBUG else "https")
        if not settings.DEBUG and scheme != "https":
            scheme = "https"
        netloc = parsed.netloc or parsed.path
        base_url = f"{scheme}://{netloc}{guest_path}"
    else:
        base_url = request.build_absolute_uri(guest_path)
        parsed = urlparse(base_url)
        if not settings.DEBUG and parsed.scheme != "https":
            base_url = parsed._replace(scheme="https").geturl()

    parsed_final = urlparse(base_url)
    hostname = (parsed_final.hostname or "").lower()
    is_local_only = hostname in LOCAL_HOSTNAMES

    if event.access_mode == Event.AccessMode.INVITE_ONLY:
        return f"{base_url}?token={event.invite_token}", is_local_only

    return base_url, is_local_only
