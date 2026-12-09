"""Tests for admin authentication, authorization, and profile management."""

import pytest
from django.urls import reverse

from apps.accounts.models import User


@pytest.mark.django_db
def test_event_admin_can_login_and_logout(client):
    User.objects.create_user(
        username="eventadmin",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )
    login_url = reverse("accounts:login")
    response = client.post(
        login_url,
        {"username": "eventadmin", "password": "StrongPassword123!"},
    )
    assert response.status_code == 302
    assert response.url == reverse("events:list")

    logout_response = client.post(reverse("accounts:logout"))
    assert logout_response.status_code == 302
    assert logout_response.url == reverse("core:home")


@pytest.mark.django_db
def test_attendee_cannot_login_to_admin_portal(client):
    User.objects.create_user(
        username="guestuser",
        password="StrongPassword123!",
        role=User.Role.ATTENDEE,
    )
    response = client.post(
        reverse("accounts:login"),
        {"username": "guestuser", "password": "StrongPassword123!"},
    )
    assert response.status_code == 200
    assert b"does not have administrator privileges" in response.content


@pytest.mark.django_db
def test_attendee_gets_403_on_protected_admin_views(client):
    attendee = User.objects.create_user(
        username="guestuser",
        password="StrongPassword123!",
        role=User.Role.ATTENDEE,
    )
    client.force_login(attendee)
    response = client.get(reverse("events:list"))
    assert response.status_code == 403


@pytest.mark.django_db
def test_unauthenticated_user_redirected_to_login(client):
    response = client.get(reverse("events:list"))
    assert response.status_code == 302
    assert reverse("accounts:login") in response.url


@pytest.mark.django_db
def test_admin_can_update_profile_and_password(client):
    admin_user = User.objects.create_user(
        username="admin_profile",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )
    client.force_login(admin_user)

    profile_resp = client.post(
        reverse("accounts:profile"),
        {
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.com",
            "organization": "Analytical Studio",
        },
    )
    assert profile_resp.status_code == 302
    admin_user.refresh_from_db()
    assert admin_user.organization == "Analytical Studio"

    pw_resp = client.post(
        reverse("accounts:password_change"),
        {
            "old_password": "StrongPassword123!",
            "new_password1": "NewStrongPassword456!",
            "new_password2": "NewStrongPassword456!",
        },
    )
    assert pw_resp.status_code == 302
    admin_user.refresh_from_db()
    assert admin_user.check_password("NewStrongPassword456!")
