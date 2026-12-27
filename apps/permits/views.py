import logging
import time
from functools import wraps

from django.core.exceptions import ObjectDoesNotExist
from django.core.validators import validate_email
from django.forms import ValidationError
from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse, UnreadablePostError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.http import content_disposition_header
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.modules import module_required
from apps.forms import crypto, spam, uploads
from apps.forms.answers import many_lines, one_line
from apps.precheck import dossier as precheck
from apps.precheck import engine

from . import completeness, hooks, inspection, prepare, services, steps, storage
from .models import PermitSettings, ProjectKind

logger = logging.getLogger(__name__)
WHAT = {"voranfrage": 1, "gesuch": 2}
HONEYPOT = "webseite"
STARTS_PER_HOUR, FILES_PER_HOUR = 15, 300
# A whole room may try the demo at once. It keeps what people type for an hour, so it needs a limit as well.
DEMO_STARTS_PER_HOUR = 60
# Every new link is a mail to an address that nobody has confirmed.
LINKS_PER_HOUR = 5
LOST = "Dieser Link ist nicht mehr gültig."


def private(view):
    """The link is the key. It must not end up in caches, search engines or the logs of other websites.

    Nobody is logged in here and the address itself is secret, so there is nothing a CSRF token could protect. A
    visitor who blocks cookies would only lose the input.
    """

    @csrf_exempt
    @sensitive_post_parameters()
    @module_required("permits")
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            response = view(request, *args, **kwargs)
        except ObjectDoesNotExist:
            response = gone(request)
        except crypto.Unreadable:
            logger.error("A dossier cannot be read. Check FORMS_KEY.")
            response = unavailable(request)
        add_never_cache_headers(response)
        response["Referrer-Policy"] = "no-referrer"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response

    return wrapper


def wants_json(request):
    return request.headers.get("Accept") == "application/json"


def gone(request):
    if wants_json(request):
        return JsonResponse({"error": LOST}, status=410)
    return render(request, "permits/gone.html", base(), status=410)


def unavailable(request):
    text = "Im Moment können wir nichts speichern. Bitte versuchen Sie es später oder rufen Sie an."
    if wants_json(request):
        return JsonResponse({"error": text}, status=503)
    return render(request, "permits/unavailable.html", base(), status=503)


def base(**extra):
    conf = PermitSettings.load()
    return {"conf": conf, "department": conf.department, "demo": services.is_demo(), "honeypot": HONEYPOT, **extra}


def opened(token):
    dossier = services.load(token)
    if dossier is None:
        raise ObjectDoesNotExist
    return dossier


# Before there is a dossier


@module_required("permits")
@require_GET
def start(request):
    kinds = ProjectKind.objects.filter(is_active=True).prefetch_related("requirements")
    return render(request, "permits/start.html", base(kinds=kinds, precheck=precheck.is_offered()))


class _Page:
    """What apps.forms.spam needs to know to sign the page a visitor opened."""

    def __init__(self, level):
        self.pk = f"permits-{level}"


def _new_dossier(request, page, level, template, context, fields=None, kind=None):
    """Shared by the start page and prepared drafts: asks for the email address, then opens the dossier."""
    email = one_line(request.POST.get("email", "")) if request.method == "POST" else context.get("email", "")
    known = spam.read_token(page, request.POST.get("seite", "")) if request.method == "POST" else None
    context = base(level=level, email=email, **{k: v for k, v in context.items() if k != "email"})
    problems, status = [], 200
    if request.method == "POST":
        status = 422
        try:
            validate_email(email)
        except ValidationError:
            context["email_error"] = "Bitte geben Sie eine gültige E-Mail-Adresse ein. Beispiel: name@example.org"
        if not known:
            problems.append("Diese Seite war lange offen. Bitte senden Sie nochmals ab.")
        elif known[2] < spam.MIN_SECONDS:
            problems.append("Das ging sehr schnell. Bitte senden Sie nochmals ab.")
        if request.POST.get(HONEYPOT):
            problems.append("Ein Feld, das leer bleiben muss, war ausgefüllt. Bitte senden Sie nochmals ab.")
            context["show_honeypot"] = True
        if not problems and "email_error" not in context:
            if not services.available():
                return None, unavailable(request)
            if spam.limited(request, "permit-start", DEMO_STARTS_PER_HOUR if services.is_demo() else STARTS_PER_HOUR):
                problems.append("Von Ihrem Internetanschluss kamen sehr viele Anfragen. Bitte warten Sie eine Stunde.")
                status = 429
            else:
                return services.start(level, email, fields, kind), None
    token = request.POST.get("seite") if known else spam.new_token(page, "", waited=request.method == "POST")
    context |= {"token": token, "problems": problems}
    return None, render(request, template, context, status=status)


@private
@require_http_methods(["GET", "HEAD", "POST"])
def begin(request, what):
    level = WHAT.get(what)
    if not level or (level == 2 and not PermitSettings.load().offers_application):
        raise Http404
    dossier, response = _new_dossier(
        request, _Page(level), level, "permits/begin.html", {"step_count": len(steps.for_level(level))}
    )
    return redirect(dossier.private_path()) if dossier else response


@private
@require_http_methods(["GET", "HEAD", "POST"])
def prepared(request, token):
    """Values from an assistant. The person sees all of them before anything is stored."""
    draft = prepare.load(token)
    if draft is None or (draft["level"] == 2 and not PermitSettings.load().offers_application):
        return gone(request)
    level, values = draft["level"], draft["values"]
    fields = {k: v for k, v in values.items() if k in steps.KEYS}
    kind = ProjectKind.objects.filter(is_active=True, name=values.get("art")).first() if level == 2 else None
    names = [name for name, _ in (steps.APPLICATION if level == 2 else steps.INQUIRY)]
    rows = [("Art des Vorhabens", kind.name)] if kind else []
    for name in names:
        rows += [(q.label, q.raw if isinstance(q.raw, str) else ", ".join(q.raw.values()))
                 for q in steps.StepEntry(name, fields).questions if q.filled]  # fmt: skip
    context = {"rows": rows, "email": fields.get("email", "")}
    dossier, response = _new_dossier(
        request, _Page(level), level, "permits/prepared.html", context, fields, kind.pk if kind else None
    )
    if dossier:
        prepare.forget(token)
        return redirect(dossier.private_path())
    return response


# The dossier


def page(request, dossier, template, status=200, **extra):
    names = [name for name, _ in steps.of(dossier)]
    return render(
        request,
        template,
        base(dossier=dossier, steps=steps.of(dossier), first_step=names[0], **extra),
        status=status,
    )


@private
@require_GET
def overview(request, token):
    return _overview(request, opened(token))


def _overview(request, dossier, status=200, problem=""):
    files = services.files(dossier)
    if dossier.is_draft:
        found = completeness.check(dossier, files)
        link = request.build_absolute_uri(dossier.private_path())
        return page(request, dossier, "permits/overview.html", status, link=link, found=found, problem=problem)
    waiting = dossier.requests.filter(answered_at=None).last() if not services.is_demo() else None
    return page(request, dossier, "permits/sent.html", status, **sent_context(dossier, files, waiting, problem=problem))


def sent_context(dossier, files, waiting=None, **extra):
    return {
        "files": files,
        "request_text": waiting.text if waiting else "",
        "open_slot": {"id": "", "name": "Neue Dateien", "files": [f for f in files if not f.is_sent]},
        "accept": uploads.ACCEPT,
        **extra,
    }


@private
@require_POST
def renew(request, token):
    if spam.limited(request, "permit-link", LINKS_PER_HOUR):
        text = "Sie haben gerade mehrere neue Links gemacht. Dieser hier gilt weiter. Bitte warten Sie eine Stunde."
        return _overview(request, opened(token), 429, problem=text)
    with services.editing(token) as dossier:
        old = dossier.token
        dossier.renew_link()
        services.tell(dossier, "link")
    if services.is_demo():
        # The new address was saved, the old one has to go.
        dossier.token, new = old, dossier.token
        services.demo.remove(dossier)
        dossier.token = new
    return redirect(dossier.private_path())


@private
@require_http_methods(["GET", "HEAD", "POST"])
def discard(request, token):
    dossier = opened(token)
    if not dossier.is_draft:
        return redirect(dossier.private_path())
    if request.method != "POST":
        return page(request, dossier, "permits/discard.html")
    services.discard(dossier)
    return render(request, "permits/discarded.html", base())


@private
@require_http_methods(["GET", "HEAD", "POST"])
def step(request, token, name):
    dossier = opened(token)
    names = [n for n, _ in steps.of(dossier)]
    if name not in names:
        raise Http404
    if not dossier.is_draft:
        return redirect(dossier.private_path())
    if name == "unterlagen":
        return _documents(request, dossier, token)
    if name == precheck.STEP:
        return _precheck(request, dossier, token)
    if name == "pruefen":
        found = completeness.check(dossier, services.files(dossier, unfinished=True))
        return _show_step(request, dossier, name, found=found)
    if name == "abschliessen":
        return _finish(request, dossier, token)
    return _questions(request, dossier, token, name)


def _show_step(request, dossier, name, status=200, **extra):
    order = steps.of(dossier)
    place = [n for n, _ in order].index(name)
    extra |= {
        "name": name,
        "title": order[place][1],
        "number": place + 1,
        "previous": order[place - 1][0] if place else "",
        "next": order[place + 1][0] if place + 1 < len(order) else "",
    }
    return page(request, dossier, f"permits/{extra.pop('template', name)}.html", status, **extra)


def _questions(request, dossier, token, name):
    data = dossier.data
    revision = data.get("revisions", {}).get(name, 0)
    kinds = ProjectKind.objects.filter(is_active=True) if name == "was" else None
    extra = {"template": "questions", "kinds": kinds, "kind": data.get("kind"), "revision": revision}
    if name in ("wo", "anfrage"):
        fields = data.get("fields", {})
        extra["address_search"] = hooks.address_search()
        extra["parcel_link"] = hooks.parcel_link(fields.get("strasse", ""), fields.get("parzelle", ""))
    if request.method != "POST":
        entry = steps.StepEntry(name, data.get("fields", {})).only_wrong()
        return _show_step(request, dossier, name, entry=entry, quiet=True, **extra)

    entry = steps.StepEntry(name, {}, request.POST).only_wrong()
    kind = None
    if name == "was" and request.POST.get("art", "").isdigit():
        kind = ProjectKind.objects.filter(is_active=True, pk=request.POST["art"]).first()
    with services.editing(token) as fresh:
        if not fresh.is_draft:
            return redirect(fresh.private_path())
        revisions = fresh.data.setdefault("revisions", {})
        now = revisions.get(name, 0)
        theirs = steps.StepEntry(name, fresh.data.get("fields", {}))
        differs = theirs.raw != entry.raw or (name == "was" and fresh.data.get("kind") != (kind.pk if kind else None))
        conflict = str(now) != request.POST.get("stand", "") and differs
        if not conflict:
            fresh.data.setdefault("fields", {}).update(entry.raw)
            if name == "was":
                fresh.data["kind"] = kind.pk if kind else None
            revisions[name] = now + 1
            fresh.touch()
    extra |= {"revision": now if conflict else now + 1, "kind": kind.pk if kind else None}
    if conflict:
        changed = [
            (q.label, q.text) for q, own in zip(theirs.questions, entry.questions, strict=True) if q.raw != own.raw
        ]
        return _show_step(request, fresh, name, 409, entry=entry, theirs=changed, conflict=True, **extra)
    if entry.errors:
        return _show_step(request, fresh, name, 422, entry=entry, **extra)
    return _go_on(request, fresh, name)


def _go_on(request, dossier, name):
    if request.POST.get("weiter") == "spaeter":
        return redirect(dossier.private_path())
    names = [n for n, _ in steps.of(dossier)]
    return redirect("permit_step", token=dossier.token, name=names[names.index(name) + 1])


def _documents(request, dossier, token, status=200, problem="", problem_slot=None):
    if request.method == "POST" and not problem:
        with services.editing(token) as fresh:
            slots = completeness.slots(fresh, [])
            reasons = {s["id"]: one_line(request.POST.get(f"grund-{s['id']}", ""))[:240] for s in slots if s["id"]}
            fresh.data["not_needed"] = {pk: text for pk, text in reasons.items() if text}
            revisions = fresh.data.setdefault("revisions", {})
            revisions["unterlagen"] = revisions.get("unterlagen", 0) + 1
            fresh.touch()
        return _go_on(request, fresh, "unterlagen")
    slots = completeness.slots(dossier, services.files(dossier, unfinished=True))
    for slot in slots:
        for file in slot["files"]:
            file.seen = completeness.seen(file)
            file.hints = completeness.hints(file, slot["requirement"])
    extra = {"slots": slots, "accept": uploads.ACCEPT, "problem": problem, "problem_slot": problem_slot}
    extra["kind"] = completeness.kind_of(dossier) if dossier.is_application else None
    return _show_step(request, dossier, "unterlagen", status, **extra)


def _precheck(request, dossier, token):
    """Compares numbers with the building rules. May be left out, and never keeps anybody from sending."""
    from apps.geo.views import may_look_up

    name, action = precheck.STEP, request.POST.get("weiter", "")
    data, kind, basis = precheck.stored(dossier), completeness.kind_of(dossier), precheck.basis_of(dossier)
    outdated = precheck.is_outdated(dossier)
    revision = dossier.data.get("revisions", {}).get(name, 0)
    if action == "ohne" or not kind:
        if request.method == "POST":
            with services.editing(token) as fresh:
                if fresh.is_draft:
                    precheck.forget(fresh)
                    fresh.data.setdefault("revisions", {})[name] = revision + 1
                    fresh.touch()
            return _go_on(request, fresh, name)
        return _show_step(request, dossier, name, kind=None)

    site = precheck.site_of(dossier, lambda egrid: may_look_up(request, egrid))
    if site["status"] == "none" and data and not outdated:
        site = data["site"]  # The canton does not answer right now. What we knew before is still better.
    chosen = request.POST.get("zone") or data.get("zone")
    place = engine.locate(site, kind, chosen)
    asked = [] if place.must_choose else engine.questions(place)
    extra = {"kind": kind, "place": place, "revision": revision, "outdated": outdated}
    extra["zones"] = engine.Zone.objects.all() if place.must_choose or place.is_own_choice else None
    if request.method != "POST" or action == "zone" or place.must_choose:
        source = data["answers"] if data and not outdated else precheck.prefilled(dossier)
        if data and outdated:
            source = {**source, **data["answers"]}
        # What was typed before the zone was changed stays.
        entry = engine.Numbers(asked, source | request.POST.dict() if request.method == "POST" else source)
        # A number from the description may be wrong there. Here nobody has typed it yet.
        extra["quiet"] = not data
        result = precheck.result(dossier, kind) if request.method != "POST" else None
        return _show_step(request, dossier, name, entry=entry, result=result, **extra)

    entry = engine.Numbers(asked, post=request.POST)
    with services.editing(token) as fresh:
        if not fresh.is_draft:
            return redirect(fresh.private_path())
        revisions = fresh.data.setdefault("revisions", {})
        now = revisions.get(name, 0)
        theirs = precheck.stored(fresh).get("answers", {})
        conflict = str(now) != request.POST.get("stand", "") and theirs != entry.raw
        if not conflict:
            if entry.raw or place.reason:
                zone = place.zone.pk if place.is_own_choice else None
                precheck.keep(fresh, basis, site, zone, entry, place.zone.fingerprint() if place.zone else "")
            else:
                precheck.forget(fresh)
            revisions[name] = now + 1
            fresh.touch()
    extra["revision"] = now if conflict else now + 1
    if conflict:
        rows = [(q.label, theirs.get(q.key) or "–") for q in entry.questions if theirs.get(q.key, "") != q.raw]
        return _show_step(request, fresh, name, 409, entry=entry, theirs=rows, conflict=True, **extra)
    if entry.errors:
        return _show_step(request, fresh, name, 422, entry=entry, **extra)
    if action == "vergleichen":
        return redirect(f"{reverse('permit_step', args=[token, name])}#ergebnis")
    return _go_on(request, fresh, name)


def _finish(request, dossier, token):
    files = services.files(dossier)
    found = completeness.check(dossier, services.files(dossier, unfinished=True))
    state = sum(dossier.data.get("revisions", {}).values()) * 1000 + len(files)
    problems = []
    if request.method == "POST":
        if str(state) != request.POST.get("stand", ""):
            problems.append("Das Dossier wurde inzwischen geändert. Bitte schauen Sie es nochmals an.")
        elif found["missing"] and not found["blocked"] and not request.POST.get("spaeter"):
            problems.append("Kreuzen Sie an, dass Sie die fehlenden Unterlagen nachreichen, oder ergänzen Sie sie.")
        else:
            try:
                with services.editing(token) as fresh:
                    services.submit(fresh)
                return redirect(fresh.private_path())
            except services.Refused as error:
                problems.append(error.text)
            except (ObjectDoesNotExist, crypto.Unreadable):
                raise
            except Exception:
                logger.exception("A dossier could not be sent")
                problems.append("Das hat nicht geklappt. Alles ist noch gespeichert, bitte versuchen Sie es nochmals.")
    kind = completeness.kind_of(dossier) if dossier.is_application else None
    context = {
        "found": found,
        "problems": problems,
        "state": state,
        "files": files,
        "sections": steps.entries(dossier),
        "kind": kind,
        "result": precheck.for_sending(dossier, kind),
        "signatures": steps.signatures(dossier) if dossier.is_application else [],
    }
    return _show_step(request, dossier, "abschliessen", 422 if problems else 200, **context)


@private
@require_POST
def supplement(request, token):
    try:
        with services.editing(token) as dossier:
            services.supplement(dossier, many_lines(request.POST.get("antwort", ""))[:3000])
    except services.Refused as error:
        dossier = opened(token)
        waiting = dossier.requests.filter(answered_at=None).last()
        context = sent_context(dossier, services.files(dossier), waiting, problem=error.text, problem_slot="")
        return page(request, dossier, "permits/sent.html", error.status, **context)
    return redirect(dossier.private_path())


@private
@require_GET
def document(request, token):
    dossier = opened(token)
    if dossier.is_draft:
        return redirect(dossier.private_path())
    if services.is_demo():
        content = services.demo_pdf(dossier)
    else:
        content = crypto.decrypt(dossier.snapshots.last().pdf_encrypted)
    name = "Baugesuch" if dossier.is_application else "Voranfrage"
    return harden(HttpResponse(content, content_type="application/pdf"), f"{name}_{dossier}.pdf")


# Files


def back(dossier, slot=""):
    """To the page where the files are, at the right document."""
    if dossier.is_draft:
        address = reverse("permit_step", args=[dossier.token, "unterlagen"])
        return redirect(f"{address}#unterlage-{slot or 'weitere'}")
    return redirect(f"{dossier.private_path()}#unterlage-weitere")


@private
@require_POST
def upload(request, token):
    """An ordinary file field. Works without JavaScript, for smaller files."""
    request.upload_handlers = [uploads.LimitedUploadHandler(request)]
    chosen = request.FILES.getlist("datei")
    slot = request.POST.get("unterlage", "")
    dossier = opened(token)
    problems = [] if chosen else ["Bitte wählen Sie zuerst eine Datei."]
    until = time.monotonic() + inspection.SECONDS
    for item in chosen:
        if spam.limited(request, "permit-file", FILES_PER_HOUR):
            problems.append("Das waren sehr viele Dateien. Bitte warten Sie eine Stunde.")
            break
        try:
            if services.is_demo():
                with services.editing(token) as fresh:
                    services.add_whole(fresh, item, slot, until)
            else:
                services.add_whole(dossier, item, slot, until)
                with services.editing(token) as fresh:
                    fresh.touch()
        except services.Refused as error:
            problems.append(f"«{services.clean_name(item.name)}»: {error.text}")
    dossier = opened(token)
    if not problems:
        return back(dossier, slot)
    text = " ".join(problems)
    if dossier.is_draft:
        return _documents(request, dossier, token, 422, text, slot)
    waiting = dossier.requests.filter(answered_at=None).last() if not services.is_demo() else None
    context = sent_context(dossier, services.files(dossier), waiting, problem=text, problem_slot=slot)
    return page(request, dossier, "permits/sent.html", 422, **context)


def answer(file):
    return JsonResponse({"id": str(file.pk), "next": file.parts, "part": storage.PART, "done": file.is_complete})


@private
@require_POST
def upload_begin(request, token):
    if services.is_demo():
        # The whole file goes to `upload`, is looked at and forgotten.
        return JsonResponse({"whole": True})
    if spam.limited(request, "permit-file", FILES_PER_HOUR):
        return JsonResponse({"error": "Das waren sehr viele Dateien. Bitte warten Sie eine Stunde."}, status=429)
    size = request.POST.get("groesse", "")
    try:
        with services.editing(token) as dossier:
            file = services.begin_upload(
                dossier,
                request.POST.get("name", ""),
                int(size) if size.isdigit() and len(size) < 13 else 0,
                request.POST.get("unterlage", ""),
                request.POST.get("merkmal", "")[:100],
            )
    except services.Refused as error:
        return JsonResponse({"error": error.text}, status=error.status)
    return answer(file)


@private
@require_POST
def upload_part(request, token, pk, index):
    """One part as plain bytes. Anything that breaks off is simply sent again."""
    dossier = opened(token)
    length = request.META.get("CONTENT_LENGTH") or ""
    if not length.isdigit() or int(length) > storage.PART:
        return JsonResponse({"error": "Dieser Teil ist zu gross."}, status=413)
    try:
        data = request.read(int(length))
        file = services.add_part(dossier, pk, index, data)
    except (UnreadablePostError, OSError):
        return JsonResponse({"error": "Die Verbindung ist abgebrochen."}, status=400)
    except services.Wait as error:
        return JsonResponse({"next": error.next}, status=409)
    except services.Refused as error:
        return JsonResponse({"error": error.text}, status=error.status)
    return answer(file)


@private
@require_GET
def file(request, token, pk):
    dossier = opened(token)
    found = services.find_file(dossier, pk)
    if not found or not found.is_complete or services.is_demo():
        raise Http404
    return download(found)


@private
@require_POST
def file_remove(request, token, pk):
    slot = ""
    try:
        with services.editing(token) as dossier:
            found = services.find_file(dossier, pk)
            if found:
                slot = str(found.requirement_id or "")
                services.remove_file(dossier, found)
                dossier.touch()
    except services.Refused:
        pass
    return back(dossier, slot)


def download(file):
    """Decrypted while it is sent. Always saved, never shown in the browser with our address."""
    if not storage.is_whole(file):
        raise crypto.Unreadable
    response = StreamingHttpResponse(storage.read(file), content_type=file.content_type)
    response["Content-Length"] = file.size
    return harden(response, file.name)


def harden(response, name):
    response["Content-Disposition"] = content_disposition_header(True, name)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response["Cache-Control"] = "private, no-store"
    return response
