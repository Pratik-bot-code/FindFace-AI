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


@pytest.mark.django_db
def test_web_views_and_celery_dispatch_work_without_ai_packages(client, monkeypatch, tmp_path):
    import io
    import subprocess
    import sys
    from datetime import date

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    from apps.core.storage import save_private_bytes
    from apps.detection.models import DetectedFace
    from apps.events.models import Event
    from apps.photos.models import EventPhoto, Photo
    from apps.photos.validators import compute_sha256_bytes
    from apps.search.models import FaceSearchRequest

    # 1. Verify a fresh Python process with AI libraries blocked can boot Django and resolve URLs
    probe_code = (
        "import sys; "
        "blocked = ['cv2', 'numpy', 'faiss', 'insightface', 'onnxruntime', 'scipy', 'skimage']; "
        "sys.modules.update({m: None for m in blocked}); "
        "import os; os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.test'; "
        "import django; django.setup(); "
        "import apps.detection.views, apps.detection.tasks, apps.indexing.models, "
        "apps.indexing.views, apps.indexing.tasks, apps.photos.tasks, "
        "apps.search.views, apps.search.tasks; "
        "from django.urls import resolve; "
        "resolve('/'); resolve('/search/'); resolve('/indexing/'); "
        "print('WEB_ONLY_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "WEB_ONLY_OK" in proc.stdout

    # 2. Verify web views (annotated preview via Pillow, indexing stats, selfie queuing) in-process
    admin_user = User.objects.create_user(
        username="split_admin",
        password="StrongPassword123!",
        role=User.Role.EVENT_ADMIN,
    )
    event = Event.objects.create(
        name="Split Deployment Gala",
        event_date=date.today(),
        owner=admin_user,
        status=Event.Status.ACTIVE,
        access_mode=Event.AccessMode.OPEN_WITH_LINK,
        require_biometric_consent=True,
    )
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (40, 90, 160)).save(buf, format="JPEG")
    img_bytes = buf.getvalue()

    with override_settings(
        PRIVATE_MEDIA_ROOT=tmp_path,
        STORAGE_BACKEND="local",
        DEPLOYMENT_ROLE="web",
    ):
        key = "originals/split_test.jpg"
        save_private_bytes(key, img_bytes)
        photo = Photo.objects.create(
            sha256=compute_sha256_bytes(img_bytes),
            storage_key=key,
            image_format="JPEG",
            mime_type="image/jpeg",
            width=320,
            height=240,
            file_size=len(img_bytes),
        )
        DetectedFace.objects.create(
            photo=photo,
            face_number=1,
            x1=50,
            y1=40,
            x2=150,
            y2=140,
            confidence=0.98,
            face_width=100,
            face_height=100,
        )
        ep = EventPhoto.objects.create(
            event=event,
            photo=photo,
            uploaded_by=admin_user,
            original_filename="split_test.jpg",
        )

        client.force_login(admin_user)
        preview_resp = client.get(
            reverse(
                "detection:serve_annotated",
                kwargs={"event_pk": event.pk, "event_photo_pk": ep.pk},
            )
        )
        assert preview_resp.status_code == 200
        assert preview_resp["Content-Type"] == "image/jpeg"

        idx_resp = client.get(reverse("indexing:dashboard"))
        assert idx_resp.status_code == 200

        dispatched = []
        monkeypatch.setattr(
            "apps.search.tasks.process_face_search.delay",
            lambda sid: dispatched.append(sid),
        )
        selfie = SimpleUploadedFile("selfie.jpg", img_bytes, content_type="image/jpeg")
        search_resp = client.post(
            reverse("search:selfie_search_event", kwargs={"slug": event.slug}),
            {"selfie_file": selfie, "consent_granted": "on"},
        )
        assert search_resp.status_code == 302
        assert len(dispatched) == 1
        assert FaceSearchRequest.objects.filter(pk=dispatched[0]).exists()
