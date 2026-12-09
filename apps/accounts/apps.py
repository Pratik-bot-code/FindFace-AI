"""AppConfig for accounts."""

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Configuration for admin authentication and user accounts."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    verbose_name = "Accounts & Authentication"
