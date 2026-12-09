"""Tests for core views and private storage path safety."""

import pytest
from django.test import override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.core.storage import resolve_private_path, validate_storage_key


@pytest.mark.django_db
def test_home_page_renders_for_anonymous_user(client):
    response = client.get(reverse("core:home"))
    assert response.status_code == 200
    assert b"FaceFind AI" in response.content


@pytest.mark.django_db
def test_home_page_redirects_authenticated_admin(client):
    admin_user = User.objects.create_user(
        username="organizer1",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )
    client.force_login(admin_user)
    response = client.get(reverse("core:home"))
    assert response.status_code == 302
    assert response.url == reverse("events:list")


@pytest.mark.django_db
def test_health_check_endpoint(client):
    response = client.get(reverse("core:health"))
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_validate_storage_key_blocks_traversal():
    with pytest.raises(ValueError):
        validate_storage_key("../etc/passwd")
    with pytest.raises(ValueError):
        validate_storage_key("")


def test_resolve_private_path_stays_inside_private_root(tmp_path):
    with override_settings(PRIVATE_MEDIA_ROOT=tmp_path, STORAGE_BACKEND="local"):
        resolved = resolve_private_path("events/123/photo.jpg")
        assert resolved == (tmp_path / "events/123/photo.jpg").resolve()
