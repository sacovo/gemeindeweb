from django.apps import AppConfig


class PrecheckConfig(AppConfig):
    name = "apps.precheck"
    verbose_name = "Vorprüfung"
    content_models = ["Zone", "Measure"]
    content_loader = "apps.precheck.loading.load_precheck"
    role_permissions = {
        "bauamt": [
            "precheck.view_zone",
            "precheck.add_zone",
            "precheck.change_zone",
            "precheck.delete_zone",
            "precheck.view_rule",
            "precheck.add_rule",
            "precheck.change_rule",
            "precheck.delete_rule",
            "precheck.view_measure",
            "precheck.change_measure",
        ],
    }
