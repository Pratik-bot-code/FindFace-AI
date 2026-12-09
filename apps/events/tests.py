"""Tests for event management, pagination, ownership isolation, and guest authorization."""

from datetime import date

import pytest
from django.test import override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.events.models import Event
from apps.events.sharing import build_event_share_url


@pytest.fixture
def admin_a(db):
    return User.objects.create_user(
        username="admin_a",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )


@pytest.fixture
def admin_b(db):
    return User.objects.create_user(
        username="admin_b",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )


@pytest.fixture
def platform_admin(db):
    return User.objects.create_user(
        username="super_platform",
        password="StrongPassword123!",
        role=User.Role.PLATFORM_ADMIN,
    )


@pytest.mark.django_db
def test_create_event_hashes_passcode_and_generates_unique_slug(client, admin_a):
    client.force_login(admin_a)
    payload = {
        "name": "Annual Summit",
        "event_date": "2026-10-15",
        "location": "Bengaluru",
        "description": "Main tech conference",
        "status": Event.Status.ACTIVE,
        "access_mode": Event.AccessMode.PASSCODE,
        "access_code": "Summit2026",
        "require_biometric_consent": "on",
        "consent_notice": "Consent required for facial search.",
    }

    resp1 = client.post(reverse("events:create"), payload)
    assert resp1.status_code == 302
    resp2 = client.post(reverse("events:create"), payload)
    assert resp2.status_code == 302

    events = list(Event.objects.order_by("created_at"))
    assert len(events) == 2
    assert events[0].slug != events[1].slug
    assert events[0].access_code_hash != "Summit2026"
    assert events[0].verify_access_code("Summit2026") is True
    assert events[0].verify_access_code("WrongCode") is False


@pytest.mark.django_db
def test_event_requires_biometric_consent_and_valid_passcode(client, admin_a):
    client.force_login(admin_a)
    resp = client.post(
        reverse("events:create"),
        {
            "name": "Invalid Event",
            "event_date": "2026-10-15",
            "status": Event.Status.DRAFT,
            "access_mode": Event.AccessMode.PASSCODE,
            "access_code": "12",  # too short
            "consent_notice": "Notice",
        },
    )
    assert resp.status_code == 200
    form = resp.context["form"]
    assert "access_code" in form.errors
    assert "require_biometric_consent" in form.errors


@pytest.mark.django_db
def test_event_ownership_isolation_between_admins(client, admin_a, admin_b, platform_admin):
    event_a = Event.objects.create(
        owner=admin_a,
        name="Admin A Private Gala",
        event_date=date(2026, 11, 1),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.OPEN_WITH_LINK,
    )

    # Admin B cannot view, edit, or toggle Admin A's event
    client.force_login(admin_b)
    assert client.get(reverse("events:detail", kwargs={"pk": event_a.pk})).status_code == 404
    assert client.get(reverse("events:edit", kwargs={"pk": event_a.pk})).status_code == 404
    assert (
        client.post(reverse("events:toggle_status", kwargs={"pk": event_a.pk})).status_code == 404
    )

    # Platform admin can view Admin A's event
    client.force_login(platform_admin)
    assert client.get(reverse("events:detail", kwargs={"pk": event_a.pk})).status_code == 200


@pytest.mark.django_db
def test_event_list_pagination_and_filtering(client, admin_a):
    for i in range(15):
        Event.objects.create(
            owner=admin_a,
            name=f"Conference {i:02d}",
            event_date=date(2026, 9, i + 1),
            location="Mumbai" if i % 2 == 0 else "Delhi",
            status=Event.Status.ACTIVE if i < 13 else Event.Status.DRAFT,
            access_mode=Event.AccessMode.OPEN_WITH_LINK,
        )

    client.force_login(admin_a)
    page1 = client.get(reverse("events:list"))
    assert page1.status_code == 200
    assert len(page1.context["events"]) == 12
    assert page1.context["is_paginated"] is True

    page2 = client.get(reverse("events:list"), {"page": 2})
    assert page2.status_code == 200
    assert len(page2.context["events"]) == 3

    filtered = client.get(reverse("events:list"), {"status": Event.Status.DRAFT, "q": "Conference"})
    assert filtered.status_code == 200
    assert len(filtered.context["events"]) == 2


@pytest.mark.django_db
def test_guest_gate_passcode_and_status_enforcement(client, admin_a):
    event = Event.objects.create(
        owner=admin_a,
        name="Wedding Reception",
        event_date=date(2026, 12, 1),
        status=Event.Status.DRAFT,
        access_mode=Event.AccessMode.PASSCODE,
    )
    event.set_access_code("Secret77")
    event.save()

    gate_url = reverse("events:guest_gate", kwargs={"slug": event.slug})

    # Draft events are hidden from guests
    assert client.get(gate_url).status_code == 404

    # Activate event
    event.status = Event.Status.ACTIVE
    event.save()

    # Wrong passcode returns 403
    bad_resp = client.post(gate_url, {"passcode": "Wrong"})
    assert bad_resp.status_code == 403

    # Correct passcode authorizes session
    ok_resp = client.post(gate_url, {"passcode": "Secret77"})
    assert ok_resp.status_code == 302
    authorized_resp = client.get(gate_url)
    assert authorized_resp.status_code == 200
    assert authorized_resp.context["is_authorized"] is True


@pytest.mark.django_db
def test_guest_gate_invite_token_and_rotation(client, admin_a):
    event = Event.objects.create(
        owner=admin_a,
        name="VIP Launch",
        event_date=date(2026, 12, 5),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.INVITE_ONLY,
    )
    old_token = str(event.invite_token)
    gate_url = reverse("events:guest_gate", kwargs={"slug": event.slug})

    # Valid invite token grants session access
    resp = client.get(gate_url, {"token": old_token})
    assert resp.status_code == 200
    assert resp.context["is_authorized"] is True

    # Admin rotates invite token
    client.force_login(admin_a)
    rotate_resp = client.post(reverse("events:rotate_token", kwargs={"pk": event.pk}))
    assert rotate_resp.status_code == 302

    # Fresh guest session with old token is rejected
    fresh_client = client.__class__()
    rejected = fresh_client.get(gate_url, {"token": old_token})
    assert rejected.status_code == 200
    assert rejected.context["is_authorized"] is False


@pytest.mark.django_db
def test_event_detail_and_list_render_clickable_links_and_sharing_controls(client, admin_a):
    client.force_login(admin_a)
    create_resp = client.post(
        reverse("events:create"),
        {
            "name": "Shareable Wedding",
            "event_date": "2026-12-20",
            "status": Event.Status.ACTIVE,
            "access_mode": Event.AccessMode.PASSCODE,
            "access_code": "Wed2026",
            "allow_customer_search": "on",
            "allow_customer_downloads": "on",
            "require_biometric_consent": "on",
            "consent_notice": "Consent text.",
        },
    )
    assert create_resp.status_code == 302
    event = Event.objects.get(name="Shareable Wedding")

    detail_resp = client.get(reverse("events:detail", kwargs={"pk": event.pk}))
    assert detail_resp.status_code == 200
    event_url = detail_resp.context["event_url"]
    assert f"/events/g/{event.slug}/" in event_url
    assert "Wed2026" not in event_url  # Passcode never exposed in URL
    assert f'href="{event_url}"' in detail_resp.content.decode("utf-8")
    assert b"Copy Link" in detail_resp.content
    assert b"Share Event" in detail_resp.content
    assert b"Copy Passcode" in detail_resp.content
    assert b"Open Event" in detail_resp.content

    list_resp = client.get(reverse("events:list"))
    assert list_resp.status_code == 200
    assert b"Open Event Gallery" in list_resp.content
    assert b"Organizer Workspace" in list_resp.content


@pytest.mark.django_db
def test_public_base_url_enforces_https_and_external_invite_routing(rf, admin_a, client):
    event = Event.objects.create(
        owner=admin_a,
        name="Prod Invite Event",
        event_date=date(2026, 12, 22),
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.INVITE_ONLY,
    )
    req = rf.get("/events/")
    with override_settings(DEBUG=False, PUBLIC_BASE_URL="http://photos.facefind.example"):
        share_url, is_local = build_event_share_url(req, event)

    assert is_local is False
    assert share_url == (
        f"https://photos.facefind.example/events/g/{event.slug}/?token={event.invite_token}"
    )

    # Opening the generated relative path+query routes directly to the unlocked event
    path_and_query = f"/events/g/{event.slug}/?token={event.invite_token}"
    guest_resp = client.get(path_and_query)
    assert guest_resp.status_code == 200
    assert guest_resp.context["is_authorized"] is True

