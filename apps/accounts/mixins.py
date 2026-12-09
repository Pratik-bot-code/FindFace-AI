"""Authorization mixins and decorators for event administrators."""

import logging

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied

logger = logging.getLogger("apps.accounts")


class EventAdminRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Require an authenticated user with event admin or platform admin privileges."""

    raise_exception = False

    def test_func(self) -> bool:
        user = self.request.user
        return bool(user.is_authenticated and user.is_event_admin)

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            logger.warning(
                "Unauthorized admin portal access attempt by user=%s path=%s",
                self.request.user.username,
                self.request.path,
            )
            raise PermissionDenied("You do not have administrator permissions.")
        return super().handle_no_permission()
