"""Core views: landing page and health check endpoint."""

from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET


@require_GET
def home_view(request):
    """Render landing page or route authenticated admins to event management."""
    if request.user.is_authenticated and request.user.is_event_admin:
        return redirect("events:list")
    return render(request, "core/home.html")


@require_GET
def health_check_view(request):
    """Lightweight readiness probe verifying database connectivity."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return JsonResponse({"status": "error", "database": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "database": "connected"})
