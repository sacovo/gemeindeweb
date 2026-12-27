from itertools import groupby

from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import csrf_exempt, csrf_protect

from apps.forms.spam import limited

from .models import Document, Issue
from .services import find

MAX_CHECK = 15 * 1024 * 1024
CHECKS_PER_HOUR = 60
TOO_LARGE = "Diese Datei ist zu gross für eine unserer Ausgaben."


def index(request):
    issues = Issue.objects.public().order_by("-year", "-number")
    years = [(year, list(items)) for year, items in groupby(issues, key=lambda i: i.year)]
    return render(request, "publications/index.html", {"years": years})


def detail(request, year, number):
    issue = get_object_or_404(Issue.objects.public(), year=year, number=number)
    public = {d.pk for d in Document.objects.public().filter(issue=issue)}
    documents = list(issue.documents.defer("content").select_related("notice", "issue"))
    for doc in documents:
        doc.is_public = doc.pk in public
    return render(
        request, "publications/detail.html", {"issue": issue, "main": documents[0], "attachments": documents[1:]}
    )


def pdf_response(document):
    response = HttpResponse(bytes(document.content), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{document.filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    # Browsers show PDFs with a viewer of their own, which the policy for pages would block.
    response["Content-Security-Policy"] = "frame-ancestors 'none'"
    if document.position:
        # Copies in caches and search engines would outlive the date.
        response["Cache-Control"] = "no-store"
        response["X-Robots-Tag"] = "noindex, noarchive"
    return response


def document(request, year, number, position):
    documents = Document.objects.public().select_related("issue")
    return pdf_response(get_object_or_404(documents, issue__year=year, issue__number=number, position=position))


@csrf_exempt
def check(request):
    """Compares a file with our checksums. The file is not kept."""
    if request.method == "POST":
        # Before anything reads the request, because Django writes large files to the disk while it reads.
        length = request.META.get("CONTENT_LENGTH") or ""
        if length.isdigit() and int(length) > MAX_CHECK + 100_000:
            return render(request, "publications/check.html", {"error": TOO_LARGE}, status=413)
        if limited(request, "issue-check", CHECKS_PER_HOUR):
            text = "Das waren sehr viele Prüfungen. Bitte warten Sie eine Stunde."
            return render(request, "publications/check.html", {"error": text}, status=429)
    return _check(request)


@csrf_protect
def _check(request):
    context = {}
    if request.method == "POST":
        upload = request.FILES.get("datei")
        if not upload:
            context["error"] = "Wählen Sie zuerst eine PDF-Datei."
        elif upload.size > MAX_CHECK:
            context["error"] = TOO_LARGE
        else:
            context.update(checked=True, name=upload.name, document=find(upload.read()))
    return render(request, "publications/check.html", context)
