from django.contrib import admin
from .models import CorrectiveAction, Finding, FindingHistory, Tenant


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ('name', 'timezone', 'created_at')
    search_fields = ('name',)


@admin.register(Finding)
class FindingAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'tenant', 'severity', 'state', 'version', 'created_at')
    list_filter = ('state', 'severity', 'tenant')
    search_fields = ('title', 'description')
    readonly_fields = ('version', 'created_at', 'updated_at')


@admin.register(CorrectiveAction)
class CorrectiveActionAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'finding', 'owner', 'due_date', 'status', 'completed_at')
    list_filter = ('status', 'due_date')
    search_fields = ('title', 'description')


@admin.register(FindingHistory)
class FindingHistoryAdmin(admin.ModelAdmin):
    list_display = ('id', 'finding', 'actor', 'from_state', 'to_state', 'created_at')
    list_filter = ('from_state', 'to_state', 'created_at')
    readonly_fields = ('finding', 'actor', 'from_state', 'to_state', 'reason', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
