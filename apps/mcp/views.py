import json

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

from apps.core.modules import module_required

from .protocol import SUPPORTED_VERSIONS, check_rate_limit, handle_rpc_request, is_origin_allowed, jsonrpc_error
from .tools import available_tools


def _json_response(payload, status=200, extra_headers=None):
    headers = {"Cache-Control": "no-store"}
    if extra_headers:
        headers.update(extra_headers)
    return HttpResponse(
        json.dumps(payload, ensure_ascii=False),
        status=status,
        content_type="application/json; charset=utf-8",
        headers=headers,
    )


@csrf_exempt
@module_required("assistants")
def mcp_endpoint(request):
    """Single stateless Streamable HTTP MCP endpoint (/mcp), read-only and cookie-free."""
    if request.method != "POST":
        return _json_response(
            jsonrpc_error(-32600, "Only POST is supported on this MCP endpoint."),
            status=405,
            extra_headers={"Allow": "POST"},
        )

    if not is_origin_allowed(request):
        return _json_response(jsonrpc_error(-32000, "Invalid Origin header."), status=403)

    max_bytes = getattr(settings, "MCP_MAX_REQUEST_BYTES", 16384)
    content_length = request.headers.get("Content-Length")
    if content_length and content_length.isdigit() and int(content_length) > max_bytes:
        return _json_response(jsonrpc_error(-32600, f"Request body exceeds {max_bytes} bytes."), status=413)
    raw_body = request.body
    if len(raw_body) > max_bytes:
        return _json_response(jsonrpc_error(-32600, f"Request body exceeds {max_bytes} bytes."), status=413)

    allowed, retry_after = check_rate_limit(request)
    if not allowed:
        return _json_response(
            jsonrpc_error(-32029, "Too many requests. Please try again shortly."),
            status=429,
            extra_headers={"Retry-After": str(retry_after)},
        )

    try:
        message = json.loads(raw_body.decode("utf-8"))
    except (ValueError, RecursionError):  # Also numbers that are too long, and lists in lists in lists
        return _json_response(jsonrpc_error(-32700, "Parse error: invalid JSON."), status=400)

    status, payload = handle_rpc_request(request, message)
    if payload is None:
        return HttpResponse(status=status)
    return _json_response(payload, status=status)


@module_required("assistants")
def info(request):
    """Plain-German explanation page for connecting AI assistants."""
    endpoint_url = request.build_absolute_uri("/mcp")
    tools = available_tools()
    return render(
        request,
        "mcp/info.html",
        {
            "endpoint_url": endpoint_url,
            "tools": tools,
            "supported_versions": SUPPORTED_VERSIONS,
            "is_demo": bool(settings.DEMO_FOLDER),
        },
    )
