"""Tools for AI assistants (MCP): what they share, and how they are found.

The tools are in assistant.py of the app they belong to, which the app names in its AppConfig, see
apps/core/registration.py. Such a module has two lists, both optional:

    TOOLS = [{"name", "position", "title", "description", "german_summary", "inputSchema", "annotations", "handler"}]
    SEARCH_HITS = {"news.article": function(pk)}

`position` decides the place in the list. "requires_module" hides a tool as long as that module is off. A handler gets
(request, site, args), checks args with the functions here and returns render_result(envelope(...)). A search hit is
{"title", "url", "summary", "date"} read from the database again, or None.

Everybody can call these tools. They only read, and only from public querysets. Content with a question about personal
data (PersonalData) is passed on only after a clear "no": what nobody has answered yet stays on the website.
"""

import json
import re
from datetime import date

from django.conf import settings
from django.utils import timezone
from django.utils.html import strip_tags

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled
from apps.core.registration import declared_modules

BINDING_NOTICE = "Verbindlich sind ausschliesslich die Angaben auf der Website der Gemeinde."
READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


class ToolInputError(ValueError):
    """Returned to the model as a tool result with isError=True."""


class UnknownToolError(LookupError):
    """Returned as a JSON-RPC -32602 error."""


def plain_text(html, max_length=2000):
    text = re.sub(r"\s+", " ", strip_tags((html or "").replace("<", " <"))).strip()
    if max_length and len(text) > max_length:
        cut = text[: max_length - 1].rsplit(" ", 1)[0]
        return f"{cut}…"
    return text


def _is_demo_site(site):
    return bool(settings.DEMO_FOLDER) or (site.is_prototype and not site.original_url)


def _demo_notice(site):
    text = f"Hinweis: {site.name} ist eine erfundene Demo-Gemeinde."
    if site.example_place and "votes" in site.modules:
        return (
            f"{text} Eidgenössische und kantonale Abstimmungsresultate sind echte Resultate der Gemeinde "
            f"{site.example_place}. Alle anderen Angaben sind erfunden."
        )
    return f"{text} Alle Angaben sind erfunden."


def abs_url(request, path):
    return request.build_absolute_uri(path or "/")


def envelope(request, site, payload, *, url_path="/", data_date=None):
    as_of = (
        data_date.isoformat() if hasattr(data_date, "isoformat") else str(data_date or timezone.localdate().isoformat())
    )
    result = {
        "commune": site.full_name,
        "website_url": abs_url(request, url_path),
        "data_as_of": as_of,
        "binding_notice": BINDING_NOTICE,
        **payload,
    }
    if _is_demo_site(site):
        result["demo_notice"] = _demo_notice(site)
    return result


def render_result(body, summary_line=""):
    lines = []
    if body.get("demo_notice"):
        lines.append(body["demo_notice"])
    if summary_line:
        lines.append(summary_line)
    lines.append(json.dumps(body, ensure_ascii=False, indent=2))
    text = "\n".join(lines)
    return {
        "resultType": "complete",
        "content": [{"type": "text", "text": text}],
        "structuredContent": body,
        "isError": False,
    }


def int_arg(args, key, default, *, min_value=1, max_value=30):
    val = args.get(key, default)
    if val is None or val == "":
        return default
    if isinstance(val, bool) or not isinstance(val, int):
        raise ToolInputError(f"Parameter '{key}' must be an integer between {min_value} and {max_value}.")
    if not (min_value <= val <= max_value):
        raise ToolInputError(f"Parameter '{key}' must be between {min_value} and {max_value}.")
    return val


def str_arg(args, key, default="", *, required=False, max_length=200):
    val = args.get(key, default)
    if val is None:
        val = default
    if not isinstance(val, str):
        raise ToolInputError(f"Parameter '{key}' must be a string.")
    cleaned = val.strip()[:max_length]
    if required and not cleaned:
        raise ToolInputError(f"Parameter '{key}' is required.")
    return cleaned


def date_arg(args, key):
    raw = str_arg(args, key, max_length=20)
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ToolInputError(f"Parameter '{key}' must be an ISO date (YYYY-MM-DD).") from exc


def department_facts(request, dept):
    if not dept:
        return None
    return {
        "name": dept.name,
        "phone": dept.phone,
        "email": dept.email,
        "address": dept.address,
        "url": abs_url(request, dept.get_absolute_url()),
    }


def available_tools():
    """Return enabled tools in deterministic order. Tools of disabled modules do not exist."""
    tools = [tool for module in declared_modules("assistant") for tool in getattr(module, "TOOLS", [])]
    tools = [tool for tool in tools if not tool.get("requires_module") or is_enabled(tool["requires_module"])]
    return sorted(tools, key=lambda tool: tool["position"])


def public_tool_schemas():
    return [
        {
            "name": t["name"],
            "title": t["title"],
            "description": t["description"],
            "inputSchema": t["inputSchema"],
            "annotations": t["annotations"],
        }
        for t in available_tools()
    ]


def call_tool(request, name, arguments):
    """Execute one enabled tool by name. Raises UnknownToolError or ToolInputError."""
    tool = next((t for t in available_tools() if t["name"] == name), None)
    if tool is None:
        raise UnknownToolError(f"Unknown tool: {name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolInputError("Tool arguments must be a JSON object.")
    site = SiteConfig.load()
    return tool["handler"](request, site, arguments)
