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


def test_vercel_prod_settings_registers_staticfiles_and_handles_collectstatic(monkeypatch):
    import importlib
    import sys

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "config.settings")
    monkeypatch.delenv("DJANGO_ENV", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("DJANGO_SECRET_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["manage.py", "collectstatic", "--noinput"])

    import config.settings as settings_pkg
    import config.settings.prod as prod_mod

    importlib.reload(prod_mod)
    importlib.reload(settings_pkg)

    assert "django.contrib.staticfiles" in settings_pkg.INSTALLED_APPS
    assert settings_pkg.STATIC_URL == "/static/"
    assert settings_pkg.STATIC_ROOT == prod_mod.BASE_DIR / "staticfiles"
    assert (
        settings_pkg.STORAGES["staticfiles"]["BACKEND"]
        == "whitenoise.storage.CompressedManifestStaticFilesStorage"
    )
    assert len(settings_pkg.SECRET_KEY) >= 32


def test_manage_py_recovers_from_blank_django_settings_module(monkeypatch):
    import manage

    captured = {}

    def fake_execute(argv):
        captured["settings_module"] = manage.os.environ.get("DJANGO_SETTINGS_MODULE")
        captured["argv"] = argv

    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "   ")
    monkeypatch.setattr("django.core.management.execute_from_command_line", fake_execute)
    monkeypatch.setattr(manage.sys, "argv", ["manage.py", "collectstatic", "--noinput"])

    manage.main()

    assert captured["settings_module"] == "config.settings"
    assert captured["argv"] == ["manage.py", "collectstatic", "--noinput"]
