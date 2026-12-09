"""URL routes for AI face detection details, annotated previews, and triggers."""

from django.urls import path

from . import views

app_name = "detection"

urlpatterns = [
    path(
        "events/<uuid:event_pk>/run/",
        views.EventTriggerDetectionView.as_view(),
        name="trigger_event",
    ),
    path(
        "events/<uuid:event_pk>/photos/<uuid:event_photo_pk>/",
        views.PhotoDetectionDetailView.as_view(),
        name="photo_detail",
    ),
    path(
        "events/<uuid:event_pk>/photos/<uuid:event_photo_pk>/retry/",
        views.RetryPhotoDetectionView.as_view(),
        name="retry_photo",
    ),
    path(
        "events/<uuid:event_pk>/photos/<uuid:event_photo_pk>/annotated/",
        views.ServeAnnotatedPreviewView.as_view(),
        name="serve_annotated",
    ),
]
