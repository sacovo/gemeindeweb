from django.contrib import admin

from apps.core.admin import ContentAdmin

from .models import Synonym


@admin.register(Synonym)
class SynonymAdmin(ContentAdmin):
    list_display = ["term", "meanings"]
    search_fields = ["term", "meanings"]
