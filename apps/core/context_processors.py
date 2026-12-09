"""Template context processors for FaceFind AI layout and shell flags."""


def layout_context(request) -> dict:
    """Determine whether to render the admin sidebar shell for the current route."""
    user = getattr(request, "user", None)
    resolver = getattr(request, "resolver_match", None)
    namespace = getattr(resolver, "namespace", "") if resolver else ""
    url_name = getattr(resolver, "url_name", "") if resolver else ""

    admin_namespaces = {"events", "photos", "detection", "indexing"}
    admin_account_urls = {"profile", "password_change"}

    is_admin_route = namespace in admin_namespaces or (
        namespace == "accounts" and url_name in admin_account_urls
    )
    is_admin_shell = bool(
        user and user.is_authenticated and user.is_event_admin and is_admin_route
    )
    return {"is_admin_shell": is_admin_shell}
