from django.apps import AppConfig


class PoliticsConfig(AppConfig):
    name = "apps.politics"
    verbose_name = "Politik"
    content_models = ["Session", "Business"]
    content_loader = "apps.politics.loading.load_politics"
    assistant = "apps.politics.assistant"
    role_permissions = {
        "kanzlei": [
            "politics.view_session",
            "politics.add_session",
            "politics.change_session",
            "politics.delete_session",
            "politics.view_business",
            "politics.add_business",
            "politics.change_business",
            "politics.delete_business",
            "politics.view_businessdocument",
            "politics.add_businessdocument",
            "politics.change_businessdocument",
            "politics.delete_businessdocument",
        ],
    }
