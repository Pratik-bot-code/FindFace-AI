"""URL routes for event management and guest authorization gate."""

from django.urls import path

from . import views

app_name = "events"

urlpatterns = [
    path("", views.EventListView.as_view(), name="list"),
    path("create/", views.EventCreateView.as_view(), name="create"),
    path("<uuid:pk>/", views.EventDetailView.as_view(), name="detail"),
    path("<uuid:pk>/edit/", views.EventUpdateView.as_view(), name="edit"),
    path("<uuid:pk>/toggle-status/", views.EventStatusToggleView.as_view(), name="toggle_status"),
    path(
        "<uuid:pk>/rotate-token/",
        views.EventRotateInviteTokenView.as_view(),
        name="rotate_token",
    ),
    path("g/<slug:slug>/", views.EventGuestAccessGateView.as_view(), name="guest_gate"),
]
