from django.contrib import admin

from apps.core.admin import ContentAdmin

from .models import Department


@admin.register(Department)
class DepartmentAdmin(ContentAdmin):
    list_display = ["name", "phone", "email"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}
