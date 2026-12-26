"""Minimal stateless Streamable HTTP MCP handler for 2026-07-28 and 2025-11-25."""

import base64
import binascii
import hashlib
import json
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.core.models import SiteConfig

from .models import record_tool_call
from .tools import ToolInputError, UnknownToolError, call_tool, public_tool_schemas

MODERN_VERSION = "2026-07-28"
LEGACY_VERSION = "2025-11-25"
SUPPORTED_VERSIONS = (MODERN_VERSION, LEGACY_VERSION)
SERVER_NAME = "gemeindeweb-mcp"
SERVER_VERSION = "1.0.0"

INSTRUCTIONS = (
    "Read-only public access to municipal information. Answers contain links and dates; "
    "the municipality's website is the only binding source."
)


def jsonrpc_error(code, message, req_id=None, data=None):
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    body = {"jsonrpc": "2.0", "error": error}
    if req_id is not None:
        body["id"] = req_id
    return body


def jsonrpc_result(req_id, result):
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _decode_header_value(raw):
    """Decode MCP =?base64?...?= sentinel encoding when present."""
    if raw is None:
        return None
    if raw.startswith("=?base64?") and raw.endswith("?="):
        encoded = raw[len("=?base64?") : -len("?=")]
        try:
            return base64.b64decode(encoded, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return None
    return raw


def _client_ip(request):
    if getattr(settings, "TRUST_PROXY_HEADER", False):
        header = request.META.get("HTTP_X_FORWARDED_FOR", "")
        parts = [p.strip() for p in header.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return (request.META.get("REMOTE_ADDR") or "unknown").strip()


def _bump_counter(key, window=60):
    if cache.add(key, 1, timeout=window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=window)
        return 1


def check_rate_limit(request):
    """Return (allowed, retry_after_seconds) using cache-backed per-IP and global counters."""
    ip_digest = hashlib.sha256(_client_ip(request).encode("utf-8")).hexdigest()[:32]
    ip_limit = getattr(settings, "MCP_RATE_LIMIT_IP", 60)
    global_limit = getattr(settings, "MCP_RATE_LIMIT_GLOBAL", 600)
    ip_count = _bump_counter(f"mcp:rl:ip:{ip_digest}", window=60)
    global_count = _bump_counter("mcp:rl:global", window=60)
    if ip_count > ip_limit or global_count > global_limit:
        return False, 60
    return True, 0


def is_origin_allowed(request):
    """Validate Origin header per MCP Streamable HTTP security requirements."""
    origin = request.headers.get("Origin")
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    normalized = f"{parsed.scheme}://{parsed.netloc}".lower()

    host = request.get_host().lower()
    scheme = "https" if request.is_secure() else "http"
    allowed = {f"{scheme}://{host}"}
    for entry in getattr(settings, "CSRF_TRUSTED_ORIGINS", ()):
        allowed.add(entry.rstrip("/").lower())
    for entry in getattr(settings, "MCP_ALLOWED_ORIGINS", ()):
        allowed.add(entry.rstrip("/").lower())
    if normalized in allowed:
        return True
    if settings.DEBUG:
        req_host = host.split(":")[0]
        if req_host in ("localhost", "127.0.0.1") and parsed.hostname in ("localhost", "127.0.0.1"):
            return True
    return False


def _cache_key(request, version, name, arguments):
    site = SiteConfig.load()
    today = timezone.localdate().isoformat()
    minute_bucket = timezone.now().strftime("%Y%m%d%H%M") if name == "opening_hours" else ""
    raw = json.dumps(
        {
            "v": version,
            "h": request.get_host(),
            "m": sorted(site.modules),
            "d": today,
            "t": minute_bucket,
            "n": name,
            "a": arguments or {},
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"mcp:resp:{digest}"


def _validate_version_and_headers(request, method, params):
    """Return (negotiated_version, error_status, error_payload)."""
    header_version = request.headers.get("MCP-Protocol-Version")
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    meta_version = meta.get("io.modelcontextprotocol/protocolVersion")
    init_version = params.get("protocolVersion") if method == "initialize" else None

    for candidate in (header_version, meta_version, init_version):
        if candidate is not None and candidate not in SUPPORTED_VERSIONS:
            return (
                None,
                400,
                jsonrpc_error(
                    -32022,
                    "Unsupported protocol version",
                    data={"supported": list(SUPPORTED_VERSIONS), "requested": candidate},
                ),
            )

    if header_version and meta_version and header_version != meta_version:
        return (
            None,
            400,
            jsonrpc_error(
                -32020,
                f"Header mismatch: MCP-Protocol-Version '{header_version}' does not match _meta '{meta_version}'",
            ),
        )

    if method == "initialize" and not header_version:
        return LEGACY_VERSION, None, None

    version = header_version or meta_version
    if not version:
        return (
            None,
            400,
            jsonrpc_error(-32020, "Missing required header: MCP-Protocol-Version"),
        )

    if version == MODERN_VERSION:
        hdr_method = request.headers.get("Mcp-Method")
        if hdr_method != method:
            return (
                None,
                400,
                jsonrpc_error(-32020, f"Header mismatch: Mcp-Method header must equal '{method}'"),
            )
        if method == "tools/call":
            raw_name = request.headers.get("Mcp-Name")
            decoded = _decode_header_value(raw_name)
            body_name = params.get("name")
            if raw_name is None or decoded is None or decoded != body_name:
                return (
                    None,
                    400,
                    jsonrpc_error(-32020, "Header mismatch: Mcp-Name header does not match params.name"),
                )

    return version, None, None


def handle_rpc_request(request, message):
    """Process one parsed JSON-RPC 2.0 request/notification. Returns (http_status, body_or_none)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return 400, jsonrpc_error(-32600, "Invalid Request: expected a single JSON-RPC 2.0 object")
    method = message.get("method")
    if not isinstance(method, str) or not method:
        return 400, jsonrpc_error(-32600, "Invalid Request: missing method")

    # Notifications omit "id" and receive 202 Accepted with no body.
    if "id" not in message:
        return 202, None

    req_id = message["id"]
    if not isinstance(req_id, (str, int)) or isinstance(req_id, bool):
        return 400, jsonrpc_error(-32600, "Invalid Request: invalid id")

    params = message.get("params") or {}
    if not isinstance(params, dict):
        return 400, jsonrpc_error(-32602, "Invalid params: expected object", req_id=req_id)

    version, err_status, err_body = _validate_version_and_headers(request, method, params)
    if err_status is not None:
        if req_id is not None and err_body is not None:
            err_body["id"] = req_id
        return err_status, err_body

    if method == "server/discover":
        return (
            200,
            jsonrpc_result(
                req_id,
                {
                    "resultType": "complete",
                    "supportedVersions": list(SUPPORTED_VERSIONS),
                    "capabilities": {"tools": {"listChanged": False}},
                    "_meta": {
                        "io.modelcontextprotocol/serverInfo": {
                            "name": SERVER_NAME,
                            "version": SERVER_VERSION,
                        }
                    },
                    "instructions": INSTRUCTIONS,
                    "ttlMs": 300000,
                    "cacheScope": "public",
                },
            ),
        )

    if method == "initialize":
        negotiated = LEGACY_VERSION if params.get("protocolVersion") == LEGACY_VERSION else version
        return (
            200,
            jsonrpc_result(
                req_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": INSTRUCTIONS,
                },
            ),
        )

    if method == "ping":
        return 200, jsonrpc_result(req_id, {})

    if method == "tools/list":
        result = {"tools": public_tool_schemas()}
        if version == MODERN_VERSION:
            result.update({"resultType": "complete", "ttlMs": 300000, "cacheScope": "public"})
        return 200, jsonrpc_result(req_id, result)

    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return 400, jsonrpc_error(-32602, "Invalid params: missing tool name", req_id=req_id)
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            return 400, jsonrpc_error(-32602, "Invalid params: arguments must be an object", req_id=req_id)

        ttl = 30 if name == "opening_hours" else getattr(settings, "MCP_CACHE_SECONDS", 60)
        key = _cache_key(request, version, name, arguments)
        cached = cache.get(key) if ttl > 0 else None
        if cached is not None:
            record_tool_call(name)
            return 200, jsonrpc_result(req_id, cached)

        try:
            tool_result = call_tool(request, name, arguments)
        except UnknownToolError as exc:
            return 200, jsonrpc_error(-32602, str(exc), req_id=req_id)
        except ToolInputError as exc:
            record_tool_call(name)
            return (
                200,
                jsonrpc_result(
                    req_id,
                    {
                        "resultType": "complete",
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                ),
            )

        record_tool_call(name)
        if ttl > 0:
            cache.set(key, tool_result, timeout=ttl)
        return 200, jsonrpc_result(req_id, tool_result)

    return 404, jsonrpc_error(-32601, f"Method not found: {method}", req_id=req_id)
