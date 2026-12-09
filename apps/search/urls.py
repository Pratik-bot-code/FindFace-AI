"""URL routes for customer selfie search, gallery, preview, and secure downloads."""

from django.urls import path

from . import views

app_name = "search"

urlpatterns = [
    path("dashboard/", views.CustomerDashboardView.as_view(), name="customer_dashboard"),
    path("", views.SelfieSearchView.as_view(), name="selfie_search"),
    path("event/<slug:slug>/", views.SelfieSearchView.as_view(), name="selfie_search_event"),
    path("<uuid:search_id>/status/", views.SearchStatusView.as_view(), name="status"),
    path("<uuid:search_id>/results/", views.SearchResultsGalleryView.as_view(), name="results"),
    path(
        "<uuid:search_id>/download/<uuid:match_id>/",
        views.SecureSingleDownloadView.as_view(),
        name="download_single",
    ),
    path(
        "<uuid:search_id>/download-zip/",
        views.SecureZipDownloadView.as_view(),
        name="download_zip",
    ),
]
