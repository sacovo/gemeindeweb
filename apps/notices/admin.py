from django.contrib import admin

from apps.core.admin import ContentAdmin

from .models import Notice


@admin.register(Notice)
class NoticeAdmin(ContentAdmin):
    list_display = ["title", "kind", "published_on", "deadline", "public_until", "is_published"]
    list_filter = ["kind", "is_published", "contains_personal_data"]
    search_fields = ["title", "location"]
    date_hierarchy = "published_on"
    fieldsets = [
        (None, {"fields": ["kind", "title", "body"]}),
        ("Baugesuch", {"fields": ["applicant", "location", "display_place"]}),
        ("Fristen", {"fields": [("published_on", "deadline"), ("contains_personal_data", "public_until")]}),
        ("Status", {"fields": [("is_published", "is_example")]}),
    ]
