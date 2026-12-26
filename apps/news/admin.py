from django.contrib import admin

from apps.core.admin import ContentAdmin

from .models import Article, Event


@admin.register(Article)
class ArticleAdmin(ContentAdmin):
    list_display = ["title", "published_on"]
    search_fields = ["title"]
    date_hierarchy = "published_on"


@admin.register(Event)
class EventAdmin(ContentAdmin):
    list_display = ["title", "starts_on", "location"]
    search_fields = ["title", "location"]
    date_hierarchy = "starts_on"
