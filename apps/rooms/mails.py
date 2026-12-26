"""Mails to people with a private link carry the reference and the link, nothing they wrote.

Whoever got a reservation from a clerk has no link. They read room and time in the mail itself.
"""

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils.formats import date_format

from apps.forms import crypto

from . import tasks
from .models import Mail, RoomSettings


def send(to, title, text, contact=None):
    """Written into the database now, sent after the transaction. In the demo nothing is written."""
    if not to or settings.DEMO_FOLDER or not crypto.available():
        return False
    reply = contact.email if contact else ""
    mail = Mail()
    mail.content = {"to": to, "title": title, "text": text, "reply": reply}
    mail.save()
    transaction.on_commit(lambda: tasks.queue(mail.pk), robust=True)
    return True


def _letter(text, contact):
    lines = [contact.name, contact.phone, contact.email] if contact else []
    return f"Guten Tag\n\n{text}\n\n" + "\n".join(filter(None, lines)) + "\n"


def tell(request, kind):
    """To the person who asked."""
    contact, conf = request.space.contact, RoomSettings.load()
    until = date_format(request.delete_on, "j. F Y")
    keep = f"Bewahren Sie den Link gut auf. Wer ihn hat, kann alles lesen. Er gilt bis {until}."
    title, text = {
        "received": (
            "Ihre Anfrage ist angekommen",
            "Ihre Anfrage für einen Raum ist bei uns. Das ist noch keine Reservation: Gültig wird sie erst, wenn wir "
            f"sie bestätigen. Wir antworten innert {conf.answer_days} Arbeitstagen.\n\n"
            f"Hier sehen Sie den Stand, oder Sie ziehen die Anfrage zurück:\n{request.link}\n\n{keep}",
        ),
        "link": ("Ihr neuer Link", f"Ihre Anfrage finden Sie jetzt hier:\n{request.link}\n\n{keep}"),
        "confirmed": ("Ihre Reservation ist bestätigt", f"Alle Angaben stehen hier:\n{request.link}\n\n{keep}"),
        "partly": (
            "Ihre Reservation ist teilweise bestätigt",
            f"Einzelne Termine sind nicht möglich. Welche gelten, steht hier:\n{request.link}\n\n{keep}",
        ),
        "declined": ("Ihre Anfrage können wir nicht bestätigen", f"Die Begründung steht hier:\n{request.link}"),
        "asked": ("Wir haben eine Frage zu Ihrer Anfrage", f"Bitte lesen und antworten Sie hier:\n{request.link}"),
        "offered": ("Wir schlagen Ihnen etwas anderes vor", f"Schauen Sie den Vorschlag hier an:\n{request.link}"),
        "changed": (
            "Ihre Reservation hat sich geändert",
            f"Ein Termin wurde verschoben oder abgesagt. Was jetzt gilt, steht hier:\n{request.link}",
        ),
    }[kind]
    return send(request.contact.get("email"), f"{title} ({request})", _letter(text, contact), contact)


def tell_office(request, title):
    conf = RoomSettings.load()
    path = reverse("admin:rooms_roomrequest_change", args=[request.pk]) if settings.ADMIN_ENABLED else ""
    text = f"Referenznummer: {request}\nAnsehen: {settings.SITE_URL}{path}\n"
    return send(conf.recipient, f"{title} ({request})", text)


def tell_holder(space, contact, title, lines, reason=""):
    """To somebody without a private link, for example a club with a series."""
    text = "\n".join([f"{title}. Raum: {space}", "", *lines])
    if reason:
        text += f"\n\n{reason}"
    text += "\n\nHaben Sie Fragen? Melden Sie sich bei uns."
    return send(contact.get("email"), title, _letter(text, space.contact), space.contact)
