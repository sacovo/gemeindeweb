from django.contrib import admin
from unfold.admin import StackedInline

from apps.core.admin import ContentAdmin

from .models import Service, ServiceRoute, Topic, TopicGroup, TopicStep


class StepInline(StackedInline):
    model = TopicStep
    extra = 0
    fields = ["title", "text", ("service", "department"), ("phone", "position")]
    autocomplete_fields = ["service", "department"]


class GroupInline(StackedInline):
    model = TopicGroup
    extra = 0
    fields = [("name", "position"), "services"]
    autocomplete_fields = ["services"]


class RouteInline(StackedInline):
    model = ServiceRoute
    extra = 0
    fields = [("kind", "title", "position"), "note", "requirements", ("cost", "duration")]


@admin.register(Topic)
class TopicAdmin(ContentAdmin):
    list_display = ["name", "position"]
    list_editable = ["position"]
    prepopulated_fields = {"slug": ["name"]}
    autocomplete_fields = ["department"]
    inlines = [StepInline, GroupInline]


@admin.register(Service)
class ServiceAdmin(ContentAdmin):
    list_display = ["title", "action", "department", "top_position", "is_published", "reviewed_on"]
    list_filter = ["action", "is_published", "topics", "department"]
    search_fields = ["title", "keywords"]
    prepopulated_fields = {"slug": ["title"]}
    filter_horizontal = ["topics"]
    autocomplete_fields = ["department"]
    inlines = [RouteInline]
    fieldsets = [
        (None, {"fields": ["title", "slug", "summary", "description"]}),
        ("Ablauf", {"fields": ["requirements", ("cost", "duration"), ("action", "action_url"), "button_label"]}),
        ("Zuordnung", {"fields": ["department", "topics", "keywords", "top_position"]}),
        ("Status", {"fields": [("is_published", "reviewed_on")]}),
    ]
