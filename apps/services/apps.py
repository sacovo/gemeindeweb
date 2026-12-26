from django.apps import AppConfig


class ServicesConfig(AppConfig):
    name = "apps.services"
    verbose_name = "Dienstleistungen"
    content_models = ["Topic", "Service"]
    content_loader = "apps.services.loading.load_services"
    assistant = "apps.services.assistant"
    role_permissions = {
        "redaktion": [
            "services.view_service",
            "services.add_service",
            "services.change_service",
            "services.delete_service",
            "services.view_topic",
            "services.add_topic",
            "services.change_topic",
            "services.delete_topic",
            "services.view_serviceroute",
            "services.add_serviceroute",
            "services.change_serviceroute",
            "services.delete_serviceroute",
            "services.view_topicstep",
            "services.add_topicstep",
            "services.change_topicstep",
            "services.delete_topicstep",
            "services.view_topicgroup",
            "services.add_topicgroup",
            "services.change_topicgroup",
            "services.delete_topicgroup",
        ],
    }
