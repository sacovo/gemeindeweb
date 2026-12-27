import base64
import json
from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.mcp.models import ToolCallStat
from apps.mcp.protocol import LEGACY_VERSION, MODERN_VERSION
from apps.mcp.tools import BINDING_NOTICE
from apps.news.models import Article, Event
from apps.notices.assistant import strip_location_details
from apps.notices.models import Notice
from apps.pages.models import Page, PageVersion
from apps.politics.models import Business, BusinessDocument
from apps.search.engine import index_object
from apps.search.models import SearchEntry
from apps.services.models import Service
from apps.votes.models import Proposal, VoteDay

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


def _mcp_post(
    client,
    method,
    params=None,
    *,
    req_id=1,
    version=MODERN_VERSION,
    extra_headers=None,
    include_meta=True,
    raw_body=None,
    notification=False,
):
    headers = {}
    if version:
        headers["MCP-Protocol-Version"] = version
    if version == MODERN_VERSION:
        headers["Mcp-Method"] = method
        if method == "tools/call" and isinstance(params, dict) and "name" in params:
            headers["Mcp-Name"] = params["name"]
    if extra_headers:
        headers.update(extra_headers)

    if raw_body is None:
        body = {"jsonrpc": "2.0", "method": method}
        if not notification:
            body["id"] = req_id
        merged_params = dict(params or {})
        if include_meta and version == MODERN_VERSION:
            meta = dict(merged_params.get("_meta") or {})
            meta.setdefault("io.modelcontextprotocol/protocolVersion", version)
            merged_params["_meta"] = meta
        if merged_params or params is not None:
            body["params"] = merged_params
        raw_body = json.dumps(body)

    return client.post(
        "/mcp",
        data=raw_body,
        content_type="application/json",
        headers=headers,
    )


def _call_tool(client, name, arguments=None, *, version=MODERN_VERSION, extra_headers=None):
    return _mcp_post(
        client,
        "tools/call",
        {"name": name, "arguments": arguments or {}},
        version=version,
        extra_headers=extra_headers,
    )


def test_module_gate_footer_and_siteconfig_no_bfs_needed(client, admin_client, commune):
    # Off by default: /mcp and /ki-zugang/ return 404 and footer link is absent
    assert client.post("/mcp", data="{}", content_type="application/json").status_code == 404
    assert client.get("/ki-zugang/").status_code == 404
    assert "Zugang für KI-Assistenten" not in client.get("/").content.decode()

    # SiteConfigForm allows enabling "assistants" WITHOUT a BFS number
    url = reverse("admin:core_siteconfig_change", args=[1])
    page = admin_client.get(url)
    data = {k: v for k, v in page.context["adminform"].form.initial.items() if v is not None}
    data |= {"hours-TOTAL_FORMS": 0, "hours-INITIAL_FORMS": 0, "bfs_number": "", "modules": ["assistants"]}
    resp = admin_client.post(url, data)
    assert resp.status_code == 302
    assert SiteConfig.load().modules == ["assistants"]

    # BFS modules (like votes) still require a BFS number
    bad = admin_client.post(url, {**data, "modules": ["assistants", "votes"]})
    assert "brauchen die BFS-Nummer" in bad.content.decode()

    # Footer link appears and /ki-zugang/ renders with strict CSP when enabled
    assert "Zugang für KI-Assistenten" in client.get("/").content.decode()
    info_resp = client.get("/ki-zugang/")
    assert info_resp.status_code == 200
    html = info_resp.content.decode()
    assert "Claude" in html and "ChatGPT" in html and "Mistral" in html
    assert "Anzahl der Aufrufe" in html
    assert "Anbieter Ihres Assistenten" in html
    assert "Fehler sind möglich" in html
    assert 'style="' not in html
    assert "script-src 'self'" in info_resp.headers["Content-Security-Policy"]


def test_strip_location_details():
    assert strip_location_details("Beispielweg 4, Parzelle 0001", "Musterwil") == "Beispielweg"
    assert strip_location_details("Dorfstrasse 12a-14, Nr. 5, GB 99", "Musterwil") == "Dorfstrasse"
    assert strip_location_details("E-GRID CH123456789012, Hauptstrasse 7", "Musterwil") == "Hauptstrasse"
    assert strip_location_details("Parzelle 123, GB 456", "Musterwil") == "Musterwil"


def test_protocol_modern_and_legacy_and_error_handling(client, demo):
    # Modern 2026-07-28: server/discover, ping, tools/list, base64 Mcp-Name
    disc = _mcp_post(client, "server/discover")
    assert disc.status_code == 200
    disc_data = disc.json()["result"]
    assert disc_data["resultType"] == "complete"
    assert MODERN_VERSION in disc_data["supportedVersions"]
    assert LEGACY_VERSION in disc_data["supportedVersions"]
    assert disc_data["capabilities"]["tools"]["listChanged"] is False

    ping = _mcp_post(client, "ping")
    assert ping.status_code == 200 and ping.json()["result"] == {}

    listing = _mcp_post(client, "tools/list")
    assert listing.status_code == 200
    names = [t["name"] for t in listing.json()["result"]["tools"]]
    assert "search" in names and "opening_hours" in names and "get_vote_results" in names

    # Base64-encoded Mcp-Name sentinel works
    b64_name = "=?base64?" + base64.b64encode(b"opening_hours").decode("ascii") + "?="
    b64_resp = _mcp_post(
        client,
        "tools/call",
        {"name": "opening_hours", "arguments": {}},
        extra_headers={"Mcp-Name": b64_name},
    )
    assert b64_resp.status_code == 200
    assert b64_resp.json()["result"]["isError"] is False

    # Legacy 2025-11-25: initialize without MCP-Protocol-Version header, notification 202, tools/call
    init_resp = _mcp_post(
        client,
        "initialize",
        {"protocolVersion": LEGACY_VERSION, "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        version=None,
    )
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["protocolVersion"] == LEGACY_VERSION

    notif = _mcp_post(client, "notifications/initialized", version=LEGACY_VERSION, notification=True)
    assert notif.status_code == 202 and notif.content == b""

    legacy_call = _call_tool(
        client,
        "opening_hours",
        version=LEGACY_VERSION,
        extra_headers={"Mcp-Session-Id": "ignored-legacy-session"},
    )
    assert legacy_call.status_code == 200
    assert legacy_call.json()["result"]["structuredContent"]["binding_notice"] == BINDING_NOTICE

    # Unknown version -> 400 -32022
    bad_ver = _mcp_post(client, "tools/list", version="1999-01-01")
    assert bad_ver.status_code == 400
    assert bad_ver.json()["error"]["code"] == -32022
    assert MODERN_VERSION in bad_ver.json()["error"]["data"]["supported"]

    # Header mismatch -> 400 -32020
    mismatch_method = _mcp_post(client, "tools/list", extra_headers={"Mcp-Method": "ping"})
    assert mismatch_method.status_code == 400 and mismatch_method.json()["error"]["code"] == -32020

    mismatch_name = _mcp_post(
        client,
        "tools/call",
        {"name": "opening_hours", "arguments": {}},
        extra_headers={"Mcp-Name": "list_news"},
    )
    assert mismatch_name.status_code == 400 and mismatch_name.json()["error"]["code"] == -32020

    mismatch_ver = _mcp_post(
        client,
        "tools/list",
        {"_meta": {"io.modelcontextprotocol/protocolVersion": LEGACY_VERSION}},
    )
    assert mismatch_ver.status_code == 400 and mismatch_ver.json()["error"]["code"] == -32020

    missing_hdr = _mcp_post(client, "tools/list", version=None)
    assert missing_hdr.status_code == 400 and missing_hdr.json()["error"]["code"] == -32020

    # Unknown method -> 404 -32601
    unknown_method = _mcp_post(client, "resources/list")
    assert unknown_method.status_code == 404 and unknown_method.json()["error"]["code"] == -32601

    # Unknown tool -> -32602
    unknown_tool = _call_tool(client, "delete_everything")
    assert unknown_tool.json()["error"]["code"] == -32602

    # Non-POST -> 405
    assert client.get("/mcp").status_code == 405
    assert client.delete("/mcp").status_code == 405

    # Malformed JSON -> 400 -32700; batch array -> 400 -32600
    assert _mcp_post(client, "ping", raw_body="{broken").json()["error"]["code"] == -32700
    assert _mcp_post(client, "ping", raw_body="[]").json()["error"]["code"] == -32600


def test_origin_size_rate_limits_and_stats_privacy(client, demo, settings):
    # Invalid Origin rejected with 403
    bad_origin = _mcp_post(client, "ping", extra_headers={"Origin": "https://evil.example"})
    assert bad_origin.status_code == 403

    # Matching Origin allowed
    ok_origin = _mcp_post(client, "ping", extra_headers={"Origin": "http://testserver"})
    assert ok_origin.status_code == 200

    # Oversized body rejected with 413
    settings.MCP_MAX_REQUEST_BYTES = 200
    huge = _mcp_post(client, "tools/call", {"name": "search", "arguments": {"query": "a" * 500}})
    assert huge.status_code == 413
    settings.MCP_MAX_REQUEST_BYTES = 16384

    # Tool call counts only (no query text stored)
    r1 = _call_tool(client, "search", {"query": "geheimefrage123"})
    r2 = _call_tool(client, "search", {"query": "geheimefrage123"})
    assert r1.status_code == 200 and r2.status_code == 200
    stat = ToolCallStat.objects.get(tool="search")
    assert stat.count == 2
    assert "geheimefrage" not in str(list(ToolCallStat.objects.values()))

    # Per-IP rate limit -> 429 with Retry-After
    cache.clear()
    settings.MCP_RATE_LIMIT_IP = 2
    settings.MCP_RATE_LIMIT_GLOBAL = 100
    assert _mcp_post(client, "ping").status_code == 200
    assert _mcp_post(client, "ping").status_code == 200
    limited = _mcp_post(client, "ping")
    assert limited.status_code == 429 and limited.headers.get("Retry-After")

    # Global rate limit -> 429 even from a different IP
    cache.clear()
    settings.MCP_RATE_LIMIT_IP = 100
    settings.MCP_RATE_LIMIT_GLOBAL = 1
    assert _mcp_post(client, "ping").status_code == 200
    assert _mcp_post(client, "ping").status_code == 429


def test_all_tools_work_and_carry_url_date_binding_and_demo_notice(client, demo, settings):
    settings.DEMO_FOLDER = "demo/musterwil"
    calls = [
        ("search", {"query": "Umzug"}),
        ("get_service", {"query": "Umzug"}),
        ("next_collections", {}),
        ("list_events", {}),
        ("list_news", {}),
        ("list_council_business", {}),
        ("get_session", {}),
        ("list_notices", {}),
        ("get_vote_results", {}),
        ("opening_hours", {}),
        ("list_pages", {}),
        ("get_page", {"slug": "portraet"}),
    ]
    for name, args in calls:
        resp = _call_tool(client, name, args)
        assert resp.status_code == 200, name
        result = resp.json()["result"]
        assert result["isError"] is False, (name, result)
        sc = result["structuredContent"]
        assert sc["website_url"].startswith("http://testserver/"), name
        assert sc["data_as_of"], name
        assert sc["binding_notice"] == BINDING_NOTICE, name
        assert "erfunden" in sc["demo_notice"].lower(), name

    # When votes module is switched off, get_vote_results disappears completely
    site = SiteConfig.load()
    site.modules = ["assistants"]
    site.save(update_fields=["modules"])
    names = [t["name"] for t in _mcp_post(client, "tools/list").json()["result"]["tools"]]
    assert "get_vote_results" not in names
    assert _call_tool(client, "get_vote_results").json()["error"]["code"] == -32602


def test_all_leak_paths_are_blocked(client, demo):
    today = timezone.localdate()
    user = User.objects.create_user("mcp_editor", password="ein-sicheres-passwort", is_staff=True)

    # 1. Notices: draft, scheduled, expired never appear; personal-data notice is redacted and hidden from search
    draft_notice = Notice.objects.create(
        kind=Notice.Kind.OTHER,
        title="LEAK_DRAFT_NOTICE",
        body="Secret draft",
        published_on=today,
        contains_personal_data=False,
        is_published=False,
    )
    Notice.objects.create(
        kind=Notice.Kind.OTHER,
        title="LEAK_SCHED_NOTICE",
        body="Secret future",
        published_on=today + timedelta(days=5),
        contains_personal_data=False,
        is_published=True,
    )
    expired_notice = Notice.objects.create(
        kind=Notice.Kind.BUILDING,
        title="LEAK_EXPIRED_NOTICE",
        applicant="LEAK_EXPIRED_APPLICANT",
        location="Geheimweg 99, Parzelle 777",
        display_place="Bauverwaltung",
        published_on=today - timedelta(days=40),
        deadline=today - timedelta(days=10),
        public_until=today - timedelta(days=1),
        contains_personal_data=True,
        is_published=True,
    )
    pii_notice = Notice.objects.create(
        kind=Notice.Kind.BUILDING,
        title="LEAK_PII_TITLE_NEUBAU",
        applicant="LEAK_PII_APPLICANT_NAME",
        location="Waldweg 42, Parzelle 888",
        display_place="Bauverwaltung",
        body="<p>LEAK_PII_BODY_TEXT</p>",
        published_on=today,
        deadline=today + timedelta(days=30),
        public_until=today + timedelta(days=60),
        contains_personal_data=True,
        is_published=True,
    )
    index_object(Notice, pii_notice.pk)
    # Also inject stale SearchEntry rows for draft/expired notices
    SearchEntry.objects.update_or_create(
        model="notices.notice",
        object_id=draft_notice.pk,
        defaults={
            "kind": "Amtlich",
            "title": "LEAK_DRAFT_NOTICE",
            "url": draft_notice.get_absolute_url(),
            "folded": "leak_draft_notice",
        },
    )
    SearchEntry.objects.update_or_create(
        model="notices.notice",
        object_id=expired_notice.pk,
        defaults={
            "kind": "Amtlich",
            "title": "LEAK_EXPIRED_NOTICE",
            "url": expired_notice.get_absolute_url(),
            "folded": "leak_expired_notice",
        },
    )

    notices_text = _call_tool(client, "list_notices").content.decode()
    for secret in (
        "LEAK_DRAFT_NOTICE",
        "LEAK_SCHED_NOTICE",
        "LEAK_EXPIRED_NOTICE",
        "LEAK_EXPIRED_APPLICANT",
        "LEAK_PII_TITLE_NEUBAU",
        "LEAK_PII_APPLICANT_NAME",
        "LEAK_PII_BODY_TEXT",
        "Parzelle 888",
        "Waldweg 42",
    ):
        assert secret not in notices_text, secret
    assert "Waldweg" in notices_text
    assert pii_notice.get_absolute_url() in notices_text

    # pii_notice must NOT appear in search either
    assert _call_tool(client, "search", {"query": "LEAK_PII"}).json()["result"]["structuredContent"]["results"] == []
    assert _call_tool(client, "search", {"query": "LEAK_SCHED"}).json()["result"]["structuredContent"]["results"] == []

    # 2. PersonalData=yes excluded on Article, Event, Business, BusinessDocument, Page, PageVersion
    pii_article = Article.objects.create(
        title="LEAK_PII_ARTICLE",
        published_on=today,
        personal_data="yes",
        delete_on=today + timedelta(days=10),
    )
    index_object(Article, pii_article.pk)
    pii_event = Event.objects.create(
        title="LEAK_PII_EVENT",
        starts_on=today + timedelta(days=3),
        personal_data="yes",
        delete_on=today + timedelta(days=10),
    )
    index_object(Event, pii_event.pk)
    pii_business = Business.objects.create(
        number="999",
        title="LEAK_PII_BUSINESS",
        kind="Antrag",
        date=today,
        personal_data="yes",
        delete_on=today + timedelta(days=10),
    )
    index_object(Business, pii_business.pk)
    clean_business = Business.objects.create(
        number="998",
        title="Öffentliches Geschäft",
        kind="Antrag",
        date=today,
        personal_data="no",
    )
    BusinessDocument.objects.create(
        business=clean_business,
        title="LEAK_PII_DOC",
        url="https://example.org/doc.pdf",
        personal_data="yes",
        delete_on=today + timedelta(days=10),
    )

    assert "LEAK_PII_ARTICLE" not in _call_tool(client, "list_news").content.decode()
    assert (
        _call_tool(client, "search", {"query": "LEAK_PII_ARTICLE"}).json()["result"]["structuredContent"]["results"]
        == []
    )
    assert "LEAK_PII_EVENT" not in _call_tool(client, "list_events").content.decode()
    assert (
        _call_tool(client, "search", {"query": "LEAK_PII_EVENT"}).json()["result"]["structuredContent"]["results"] == []
    )
    biz_text = _call_tool(client, "list_council_business").content.decode()
    assert "LEAK_PII_BUSINESS" not in biz_text
    assert "LEAK_PII_DOC" not in biz_text
    assert (
        _call_tool(client, "search", {"query": "LEAK_PII_BUSINESS"}).json()["result"]["structuredContent"]["results"]
        == []
    )

    # 3. Pages: draft, planned future version, personal_data=yes version, and draft edits never leak
    draft_page = Page.objects.create(title="LEAK_DRAFT_PAGE", section=Page.Section.LIVING, personal_data="no")
    index_object(Page, draft_page.pk)
    planned_page = Page.objects.create(title="LEAK_PLANNED_PAGE", section=Page.Section.LIVING, personal_data="no")
    planned_page.publish(user, personal_data="no", public_from=today + timedelta(days=10))
    index_object(Page, planned_page.pk)
    pii_page = Page.objects.create(title="LEAK_PII_PAGE", section=Page.Section.LIVING)
    pii_page.publish(user, personal_data="yes", delete_on=today + timedelta(days=10))
    index_object(Page, pii_page.pk)

    live_page = Page.objects.create(
        title="Öffentliche Live-Seite",
        section=Page.Section.LIVING,
        blocks=[{"id": "a1b2", "type": "text", "data": {"title": "Live", "body": "<p>Öffentlicher Text.</p>"}}],
    )
    live_page.publish(user, personal_data="no")
    # Now mutate the draft row without republishing
    live_page.title = "LEAK_UNPUBLISHED_DRAFT_EDIT"
    live_page.save()

    pages_text = _call_tool(client, "list_pages").content.decode()
    for secret in ("LEAK_DRAFT_PAGE", "LEAK_PLANNED_PAGE", "LEAK_PII_PAGE", "LEAK_UNPUBLISHED_DRAFT_EDIT"):
        assert secret not in pages_text, secret
    assert "Öffentliche Live-Seite" in pages_text

    get_live = _call_tool(client, "get_page", {"slug": live_page.slug}).content.decode()
    assert "Öffentliche Live-Seite" in get_live
    assert "LEAK_UNPUBLISHED_DRAFT_EDIT" not in get_live
    assert _call_tool(client, "get_page", {"slug": planned_page.slug}).json()["result"]["isError"] is True
    assert _call_tool(client, "get_page", {"slug": pii_page.slug}).json()["result"]["isError"] is True

    # Ensure expired PageVersion also never leaks
    exp_page = Page.objects.create(title="LEAK_EXPIRED_PAGE", section=Page.Section.LIVING)
    exp_ver = exp_page.publish(user, personal_data="no")
    PageVersion.objects.filter(pk=exp_ver.pk).delete()  # simulate gone; create stale search entry
    SearchEntry.objects.create(
        model="pages.page",
        object_id=exp_page.pk,
        kind="Seite",
        title="LEAK_EXPIRED_PAGE",
        url=exp_page.get_absolute_url(),
        folded="leak_expired_page",
    )
    assert (
        _call_tool(client, "search", {"query": "LEAK_EXPIRED_PAGE"}).json()["result"]["structuredContent"]["results"]
        == []
    )

    # 4. Hidden / implausible vote proposals never appear
    vday = VoteDay.objects.create(date=today - timedelta(days=2), source=VoteDay.Source.BFS)
    hidden_prop = Proposal.objects.create(
        day=vday,
        level=Proposal.Level.NATIONAL,
        title="LEAK_HIDDEN_PROPOSAL",
        is_hidden=True,
        hidden_reason="Test",
    )
    bad_prop = Proposal.objects.create(
        day=vday,
        level=Proposal.Level.NATIONAL,
        title="LEAK_IMPLAUSIBLE_PROPOSAL",
        is_plausible=False,
        validation_error="Test",
    )
    votes_text = _call_tool(client, "get_vote_results", {"date": vday.date.isoformat()}).content.decode()
    assert "LEAK_HIDDEN_PROPOSAL" not in votes_text
    assert "LEAK_IMPLAUSIBLE_PROPOSAL" not in votes_text
    for stale_p in (hidden_prop, bad_prop):
        SearchEntry.objects.create(
            model="votes.proposal",
            object_id=stale_p.pk,
            kind="Abstimmung",
            title=stale_p.title,
            url=stale_p.get_absolute_url(),
            folded=stale_p.title.lower(),
        )
    assert _call_tool(client, "search", {"query": "LEAK_HIDDEN"}).json()["result"]["structuredContent"]["results"] == []

    # 5. Unpublished service never leaks
    unpub_svc = Service.objects.create(title="LEAK_UNPUB_SERVICE", slug="leak-unpub-service", is_published=False)
    SearchEntry.objects.create(
        model="services.service",
        object_id=unpub_svc.pk,
        kind="Dienstleistung",
        title=unpub_svc.title,
        url=unpub_svc.get_absolute_url(),
        folded="leak_unpub_service",
    )
    assert _call_tool(client, "get_service", {"slug": "leak-unpub-service"}).json()["result"]["isError"] is True
    assert _call_tool(client, "search", {"query": "LEAK_UNPUB"}).json()["result"]["structuredContent"]["results"] == []


def test_one_address_cannot_use_up_the_limit_of_all(client, demo, settings):
    settings.MCP_RATE_LIMIT_IP, settings.MCP_RATE_LIMIT_GLOBAL = 2, 5
    codes = [_mcp_post(client, "ping").status_code for _ in range(10)]
    assert codes == [200] * 2 + [429] * 8
    assert client.post("/mcp", data="{}", content_type="application/json", REMOTE_ADDR="192.0.2.9").status_code == 400


def test_a_whole_ipv6_network_counts_as_one(client, demo, settings):
    settings.MCP_RATE_LIMIT_IP = 2
    codes = [
        client.post("/mcp", data="{}", content_type="application/json", REMOTE_ADDR=f"2001:db8:0:1::{n}").status_code
        for n in range(1, 4)
    ]
    assert codes == [400, 400, 429]


@pytest.mark.parametrize("body", ["[" * 16000, '{"jsonrpc": "2.0", "id": ' + "9" * 5000 + ', "method": "ping"}'])
def test_unreadable_json_is_an_answer_not_a_crash(client, demo, body):
    answer = _mcp_post(client, "ping", raw_body=body)
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == -32700
