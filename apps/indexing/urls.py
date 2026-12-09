"""URL routes for face embedding generation and FAISS index administration."""

from django.urls import path

from . import views

app_name = "indexing"

urlpatterns = [
    path("", views.IndexingDashboardView.as_view(), name="dashboard"),
    path(
        "generate-pending/",
        views.GeneratePendingEmbeddingsView.as_view(),
        name="generate_pending",
    ),
    path(
        "synchronize/",
        views.SynchronizeFaissIndexView.as_view(),
        name="synchronize",
    ),
    path(
        "rebuild/",
        views.RebuildFaissIndexView.as_view(),
        name="rebuild",
    ),
]
