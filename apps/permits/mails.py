"""Mails carry the reference number and a link. What people wrote stays on the website."""

from django.conf import settings
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils.formats import date_format

from .models import DRAFT_DAYS, PermitSettings


def _day(value):
    return date_format(value, "j. F Y")


def build(mail):
    """An EmailMessage, or None when there is nobody to write to."""
    dossier, conf = mail.dossier, PermitSettings.load()
    what = "Baugesuch" if dossier.is_application else "Voranfrage"
    office = mail.kind in (mail.Kind.OFFICE, mail.Kind.NOT_DOWNLOADED)
    to = conf.recipient if office else dossier.email
    if not to:
        return None
    keep = "Bewahren Sie den Link gut auf. Wer ihn hat, kann alles lesen und ändern."
    if office:
        path = reverse("admin:permits_dossier_change", args=[dossier.pk]) if settings.ADMIN_ENABLED else ""
        link = f"{settings.SITE_URL}{path}"
    else:
        link = dossier.link
    title, text = {
        "link": (
            f"Ihr Link: {what} {dossier}",
            f"Mit diesem Link machen Sie jederzeit weiter:\n{link}\n\n{keep}\n\n"
            f"Wenn Sie {DRAFT_DAYS} Tage lang nichts speichern, löschen wir den Entwurf. "
            "Haben Sie das nicht selbst angefangen, können Sie diese Mail löschen.",
        ),
        "reminder": (
            f"Ihr Entwurf wird bald gelöscht: {what} {dossier}",
            f"Sie haben länger nichts mehr gespeichert. Am {_day(dossier.delete_on) if dossier.delete_on else ''} "
            f"löschen wir den Entwurf.\n\nMöchten Sie ihn behalten? Öffnen Sie den Link und speichern Sie:\n{link}",
        ),
        "received": (
            f"Angekommen: {what} {dossier}",
            f"Ihre Angaben sind bei uns.\n\nReferenznummer: {dossier}\n\n"
            + (
                "Gültig wird das Gesuch erst mit den Unterschriften. Drucken Sie das PDF aus, lassen Sie es "
                f"unterschreiben und senden Sie es an die Gemeinde. Das PDF und die Adresse finden Sie hier:\n{link}"
                if dossier.is_application
                else f"Wir melden uns. Ihre Voranfrage finden Sie hier:\n{link}"
            ),
        ),
        "request": (
            f"Wir brauchen noch etwas: {what} {dossier}",
            f"Die Bauverwaltung hat eine Frage oder braucht weitere Unterlagen. Was genau, steht hier:\n{link}",
        ),
        "office": (
            f"{what} {dossier} ist eingegangen",
            f"Referenznummer: {dossier}\nAnsehen: {link}",
        ),
        "not_downloaded": (
            f"Noch nicht heruntergeladen: {what} {dossier}",
            f"Dieses Dossier wird am {_day(dossier.delete_on) if dossier.delete_on else ''} gelöscht, "
            f"und niemand hat es bisher heruntergeladen.\n\nHerunterladen: {link}",
        ),
    }[mail.kind]
    if office:
        return EmailMessage(title, text + "\n", to=[to])
    department = conf.department
    contact = [department.name, department.phone, department.email] if department else []
    text = f"Guten Tag\n\n{text}\n\n" + "\n".join(filter(None, contact)) + "\n"
    reply = [department.email] if department and department.email else None
    return EmailMessage(title, text, to=[to], reply_to=reply)
