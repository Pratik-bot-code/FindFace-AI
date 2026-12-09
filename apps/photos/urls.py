"""URL routes for photo uploads, private serving, and admin photo dashboards."""

from django.urls import path

from . import views

app_name = "photos"

urlpatterns = [
    path("", views.GlobalPhotoDashboardView.as_view(), name="global_dashboard"),
    path(
        "events/<uuid:event_pk>/",
        views.EventPhotoDashboardView.as_view(),
        name="event_dashboard",
    ),
    path(
        "events/<uuid:event_pk>/upload/",
        views.BulkPhotoUploadView.as_view(),
        name="upload",
    ),
    path(
        "events/<uuid:event_pk>/batches/<uuid:batch_pk>/status/",
        views.UploadBatchStatusView.as_view(),
        name="batch_status",
    ),
    path(
        "events/<uuid:event_pk>/items/<uuid:item_pk>/retry/",
        views.RetryUploadItemView.as_view(),
        name="retry_item",
    ),
    path(
        "events/<uuid:event_pk>/photos/<uuid:event_photo_pk>/regenerate-thumbnail/",
        views.RegenerateThumbnailView.as_view(),
        name="regenerate_thumbnail",
    ),
    path(
        "events/<uuid:event_pk>/photos/<uuid:event_photo_pk>/delete/",
        views.DeleteEventPhotoView.as_view(),
        name="delete_event_photo",
    ),
    path(
        "events/<uuid:event_pk>/photos/<uuid:event_photo_pk>/original/",
        views.ServeOriginalPhotoView.as_view(),
        name="serve_original",
    ),
    path(
        "events/<uuid:event_pk>/photos/<uuid:event_photo_pk>/thumbnail/",
        views.ServeThumbnailPhotoView.as_view(),
        name="serve_thumbnail",
    ),
]
