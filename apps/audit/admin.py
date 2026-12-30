from django.contrib import admin
from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor', 'school', 'action', 'object_type', 'ip_address')
    list_filter = ('action', 'school', 'created_at')
    search_fields = ('description', 'object_id', 'actor__username')
    readonly_fields = ('hash', 'previous_hash')
