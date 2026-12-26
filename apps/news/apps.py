from django.apps import AppConfig


class NewsConfig(AppConfig):
    name = "apps.news"
    verbose_name = "Aktuelles"
    content_models = ["Article", "Event"]
    content_loader = "apps.news.loading.load_news"
    assistant = "apps.news.assistant"
    role_permissions = {
        "redaktion": [
            "news.view_article",
            "news.add_article",
            "news.change_article",
            "news.delete_article",
            "news.view_event",
            "news.add_event",
            "news.change_event",
            "news.delete_event",
        ],
    }
