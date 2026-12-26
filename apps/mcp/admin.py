from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import ToolCallStat


@admin.register(ToolCallStat)
class ToolCallStatAdmin(ModelAdmin):
    list_display = ["date", "tool", "count"]
    list_filter = ["tool", "date"]
    readonly_fields = ["date", "tool", "count"]
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
