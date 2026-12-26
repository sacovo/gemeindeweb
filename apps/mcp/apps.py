from django.apps import AppConfig


class McpConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.mcp"
    verbose_name = "KI-Zugang"
    content_models = ["ToolCallStat"]
    content_loader = "apps.mcp.loading.load_access"
    role_permissions = {
        "administration": [
            "mcp.view_toolcallstat",
        ],
    }
