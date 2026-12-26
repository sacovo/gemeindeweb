from apps.core.admin_nav import _has_any_model_perm


def can_view_stats(request):
    return _has_any_model_perm(request, "mcp", "toolcallstat")
