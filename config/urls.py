"""Root URL configuration for FaceFind AI."""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("", include("apps.core.urls")),
    path("accounts/", include("apps.accounts.urls")),
    path("events/", include("apps.events.urls")),
    path("photos/", include("apps.photos.urls")),
    path("detection/", include("apps.detection.urls")),
    path("indexing/", include("apps.indexing.urls")),
    path("search/", include("apps.search.urls")),
]
