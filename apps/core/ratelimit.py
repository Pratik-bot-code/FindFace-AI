"""Cache-backed sliding-window rate limiter for search and download endpoints."""

from django.core.cache import cache

from .audit import get_client_ip


def check_rate_limit(
    request,
    scope: str,
    limit: int,
    window_seconds: int = 60,
) -> bool:
    """Increment counter for actor/IP in scope; return True if within limit, False if exceeded."""
    if limit <= 0:
        return True

    if getattr(request, "user", None) and request.user.is_authenticated:
        subject = f"u:{request.user.pk}"
    else:
        subject = f"ip:{get_client_ip(request) or 'unknown'}"

    key = f"rl:{scope}:{subject}"
    # Atomic add if missing, then incr
    if cache.add(key, 1, timeout=window_seconds):
        return True
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=window_seconds)
        return True
    return count <= limit
