"""Talks to the configured services. Only gateway.py may call this.

The standard library is enough: one POST, no redirects, no proxies, certificates checked.
"""

import base64
import http.client
import json
import ssl
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from django.views.decorators.debug import sensitive_variables

MAX_ANSWER = 2 * 1024 * 1024


class ProviderError(Exception):
    """`reason` is a fixed code, see gateway.REASONS. The provider's own words are not kept."""

    def __init__(self, reason, again=False):
        super().__init__(reason)
        self.reason = reason
        # Whether a second attempt makes sense
        self.again = again


@dataclass(frozen=True)
class Answer:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def chat(target, *, messages, schema, max_output, seconds):
    """One question to a service that follows the OpenAI format."""
    body = {
        "model": target.model,
        "messages": messages,
        # Infomaniak streams unless told otherwise.
        "stream": False,
        "temperature": 0,
        "max_completion_tokens": max_output,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "antwort", "strict": True, "schema": schema},
        },
    }
    if target.host == "api.infomaniak.com":
        # Their models think first by default. Copying lines needs no thinking, and it costs time and tokens.
        body["reasoning_effort"] = "none"
    return _answer(_post(target, "/chat/completions", body, seconds))


def read_document(target, *, content, seconds):
    """Pages as text and HTML tables, in the format of Mistral OCR.

    The document travels inside the request. Nothing is uploaded, so nothing has to be deleted afterwards.
    """
    body = {
        "model": target.model,
        "document": {
            "type": "document_url",
            "document_url": "data:application/pdf;base64," + base64.b64encode(content).decode(),
        },
        "table_format": "html",
        "include_image_base64": False,
        "include_blocks": True,
    }
    raw = _post(target, "/ocr", body, seconds)
    try:
        data = json.loads(raw)
        return [
            {
                "markdown": str(p["markdown"]),
                "tables": {str(t["id"]): str(t["content"]) for t in p.get("tables") or []},
                "blocks": p.get("blocks") or [],
            }
            for p in data["pages"]
        ]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ProviderError("format") from None


@sensitive_variables("key", "headers", "request", "body")
def _post(target, path, body, seconds):
    """One attempt."""
    headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "Gemeindeweb"}
    if target.key:
        headers["Authorization"] = f"Bearer {target.key}"
    request = Request(f"{target.url}{path}", json.dumps(body).encode(), headers, method="POST")  # noqa: S310
    context = ssl.create_default_context()
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context), _NoRedirects())
    try:
        with opener.open(request, timeout=seconds) as response:
            return _read(response, time.monotonic() + seconds)
    except HTTPError as error:
        with error:
            raise ProviderError(*_status(error.code)) from None
    except (URLError, OSError, http.client.HTTPException) as error:
        cause = getattr(error, "reason", error)
        if isinstance(cause, ssl.SSLError):
            raise ProviderError("certificate") from None
        if isinstance(cause, TimeoutError):
            raise ProviderError("timeout") from None
        raise ProviderError("unreachable", again=True) from None


def _read(response, deadline):
    parts, size = [], 0
    while part := response.read(65536):
        size += len(part)
        if size > MAX_ANSWER:
            raise ProviderError("too_long")
        if time.monotonic() > deadline:
            raise ProviderError("timeout")
        parts.append(part)
    return b"".join(parts)


def _status(code):
    if code in (401, 403):
        return "key", False
    if code == 429:
        return "busy", True
    if code >= 500:
        return "unreachable", True
    # Redirects end here as well: the text only goes to the configured address.
    return "rejected", False


def _answer(raw):
    try:
        data = json.loads(raw)
        choice = data["choices"][0]
        text = choice["message"]["content"]
        usage = data.get("usage") or {}
        tokens = [int(usage.get(name) or 0) for name in ("prompt_tokens", "completion_tokens")]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ProviderError("format") from None
    if choice.get("finish_reason") == "length":
        raise ProviderError("too_long")
    if not isinstance(text, str) or not text.strip():
        raise ProviderError("format")
    return Answer(text, *tokens)
