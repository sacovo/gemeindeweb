"""The comparison without a dossier. Everything typed comes by POST and goes back into the page. Nothing is stored."""

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled, module_required
from apps.forms.answers import one_line
from apps.forms.spam import limited
from apps.geo import tokens
from apps.geo.facts import clear_match, facts
from apps.geo.models import Address, GeoState
from apps.geo.search import search
from apps.geo.views import SEARCHES, may_look_up, private, read_token
from apps.permits.models import PermitSettings, ProjectKind

from . import engine
from .dossier import is_offered
from .models import Zone


def _find_parcel(request, token, query, chosen):
    """(token, parcels to choose from, problem as (field, text))"""
    if token:
        if read_token(token):
            return token, [], None
        return "", [], ("adresse", "Links zu einem Grundstück gelten einen Tag. Bitte suchen Sie nochmals.")
    if not query:
        return "", [], None
    if limited(request, "geo-search", SEARCHES):
        return "", [], ("adresse", "Von Ihrem Anschluss kamen sehr viele Suchen. In einer Stunde geht es weiter.")
    for street, parcel in ((query, ""), ("", query)):
        state, egrid = clear_match(street, parcel)
        if state == "found":
            return tokens.make(egrid), [], None
    # Anything less than the exact words is a proposal.
    rows = [r for r in search(query, limit=20)["rows"] if r["egrid"]]
    if rows:
        choice = [{"title": r["title"], "note": r["note"], "token": tokens.make(r["egrid"])} for r in rows]
        return "", choice, ("treffer", "Bitte wählen Sie das Grundstück.")
    if chosen:
        return "", [], None  # Empty land is not in the register. Then the chosen zone counts.
    text = "Diese Adresse kennen wir nicht. Unbebautes Land fehlt im Register. Wählen Sie dann unten die Zone."
    return "", [], ("adresse", text)


@module_required("permits")
@csrf_exempt
@sensitive_post_parameters()
@sensitive_variables()
@private
@require_http_methods(["GET", "HEAD", "POST"])
def index(request, token=""):
    if not is_offered():
        raise Http404
    post, asked = request.POST, request.method == "POST"
    has_parcels = is_enabled("parcel") and GeoState.load().belongs_to(SiteConfig.load()) and Address.objects.exists()
    query, chosen = one_line(post.get("adresse", ""))[:100], post.get("zone", "")
    pk = post.get("art", "")
    kinds = ProjectKind.objects.filter(is_active=True)
    kind = kinds.filter(pk=pk).first() if pk.isascii() and pk.isdigit() and len(pk) < 10 else None

    rows, problems = [], []
    if has_parcels:
        token, rows, problem = _find_parcel(request, token or post.get("parzelle", ""), query, chosen)
        problems += [problem] if problem else []
    else:
        token = ""
    egrid = read_token(token) if token else ""
    site = facts(egrid, may_look_up(request, egrid)) if egrid else engine.NO_SITE
    place = engine.locate(site, kind, chosen)
    if asked:
        if place.must_choose and not problems:
            text = "Bitte wählen Sie die Zone."
            if has_parcels and not egrid:
                text = "Geben Sie eine Adresse ein, oder wählen Sie die Zone."
            problems.append(("adresse" if has_parcels and not egrid else "zone", text))
        if not kind:
            problems.append(("art", "Bitte wählen Sie, was Sie planen."))

    conf = PermitSettings.load()
    context = {
        "conf": conf,
        "department": conf.department,
        "kinds": kinds,
        "kind": kind,
        "zones": Zone.objects.all(),
        "chosen": chosen,
        "place": place,
        "token": token,
        "address": Address.objects.filter(egrid=egrid).exclude(street="").first() if egrid else None,
        "invented": Zone.objects.filter(is_invented=True).exists(),
    }
    action = post.get("tun", "")
    if not asked or problems or action == "zurueck":
        # Sent back without a mistake means that somebody wants to change something.
        shown = [] if action == "zurueck" else problems
        context |= {"has_parcels": has_parcels, "query": query, "rows": rows, "problems": shown}
        return render(request, "precheck/index.html", context, status=422 if shown else 200)

    entry = engine.Numbers([] if place.reason else engine.questions(place), post=post if action else {})
    context["entry"] = entry
    if action == "vergleichen" and not entry.errors and not place.reason:
        context["result"] = engine.compare(place, kind, entry)
    return render(request, "precheck/compare.html", context, status=422 if entry.errors else 200)
