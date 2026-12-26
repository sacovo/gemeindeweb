from apps.core.loading import switch_on


def load_access(source):
    data = source.read("mcp", {})
    if isinstance(data, dict) and data.get("enabled"):
        switch_on("assistants")
