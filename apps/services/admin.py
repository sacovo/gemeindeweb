from django.contrib import admin

from apps.core.admin import ContentAdmin

from .models import Service, Topic


@admin.register(Topic)
class TopicAdmin(ContentAdmin):
    list_display = ["name", "position"]
    list_editable = ["position"]
    prepopulated_fields = {"slug": ["name"]}


@admin.register(Service)
class ServiceAdmin(ContentAdmin):
    list_display = ["title", "action", "department", "top_position", "is_published", "reviewed_on"]
    list_filter = ["action", "is_published", "topics", "department"]
    search_fields = ["title", "keywords"]
    prepopulated_fields = {"slug": ["title"]}
    filter_horizontal = ["topics"]
    autocomplete_fields = ["department"]
    fieldsets = [
        (None, {"fields": ["title", "slug", "summary", "description"]}),
        ("Ablauf", {"fields": ["requirements", ("cost", "duration"), ("action", "action_url")]}),
        ("Zuordnung", {"fields": ["department", "topics", "keywords", "top_position"]}),
        ("Status", {"fields": [("is_published", "reviewed_on")]}),
    ]
