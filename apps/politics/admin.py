from django.contrib import admin
from unfold.admin import TabularInline

from apps.core.admin import ContentAdmin

from .models import Business, BusinessDocument, Session


@admin.register(Session)
class SessionAdmin(ContentAdmin):
    list_display = ["title", "starts_at", "location", "is_cancelled"]
    date_hierarchy = "starts_at"
    search_fields = ["title"]


class DocumentInline(TabularInline):
    model = BusinessDocument
    extra = 0


@admin.register(Business)
class BusinessAdmin(ContentAdmin):
    list_display = ["number", "title", "kind", "date"]
    list_filter = ["kind"]
    search_fields = ["number", "title"]
    filter_horizontal = ["sessions"]
    inlines = [DocumentInline]
