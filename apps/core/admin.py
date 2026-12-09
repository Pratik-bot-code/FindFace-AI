"""Django admin registration for AuditLog."""

from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "actor", "target_type", "target_id", "ip_address", "created_at")
    list_filter = ("action", "created_at")
    search_fields = ("target_id", "actor__username", "ip_address")
    readonly_fields = (
        "id",
        "actor",
        "action",
        "target_type",
        "target_id",
        "ip_address",
        "metadata",
        "created_at",
        "updated_at",
    )
