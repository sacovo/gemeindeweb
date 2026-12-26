# Gemeindeweb

Eine freie Website für Schweizer Gemeinden: schnell, barrierearm und für das Handy gebaut.

**[Demo ansehen](https://gemeindeweb.sandrocovo.ch)** mit Musterwil, einer erfundenen Gemeinde.

*Open source website for Swiss municipalities, built by AI agents in about two hours with 15 minutes of human time. Django, server-rendered, EUPL 1.2. Development notes are in English in [AGENTS.md](AGENTS.md).*

![Die Startseite fragt: Was möchten Sie erledigen?](.github/images/home.png)

## Worum es geht

Viele Gemeinden kaufen für ihre Website einzeln ein, obwohl alle fast dasselbe brauchen: Dienstleistungen, Abfuhrdaten, amtliche Mitteilungen, Politik. Dieses Projekt zeigt, was sich heute mit wenig Aufwand bauen lässt, und stellt das Ergebnis allen zur Verfügung.

Entstanden ist es am 26. Dezember 2026, in rund zwei Stunden Arbeit von KI-Agenten und etwa 15 Minuten eines Menschen. Der Mensch hat Ziele gesetzt und entschieden. Die Agenten haben recherchiert, programmiert, gestaltet, getestet und sich gegenseitig geprüft.

**Es ist ein Prototyp.** Für den echten Einsatz [fehlt noch einiges](#was-noch-fehlt).

## Was es kann

![Vier Seiten auf dem Handy: Startseite, Geldsorgen, Betreibungsauszug, Entsorgung](.github/images/phone.png)

- **Dienstleistungen** nach Lebenslage geordnet. Jede Seite sagt, was man braucht, was es kostet und wie es weitergeht
- **Suche**, die Alltagswörter und Tippfehler versteht: «zügeln» findet «Umzug melden»
- **Entsorgung** mit Abfuhrdaten pro Zone, Verschiebungen an Feiertagen und Kalender-Abo
- **Politik**: Sitzungen, Geschäfte und Dokumente, miteinander verknüpft
- **Amtliche Mitteilungen** mit Fristen. Einträge mit Personendaten verschwinden nach Ablauf von selbst
- **Neuigkeiten, Veranstaltungen und Verwaltung**

Die Website zählt keine Besuche, lädt nichts von anderen Anbietern und funktioniert auch ohne JavaScript.

### Für die Redaktion

![Übersicht der Verwaltung mit häufigen Aufgaben und offenen Punkten](.github/images/admin.png)

Die Übersicht zeigt häufige Aufgaben und was Aufmerksamkeit braucht. Bei jeder Mitteilung steht, ob sie Entwurf, geplant, öffentlich oder abgelaufen ist. In der öffentlichen Demo ist dieser Bereich abgeschaltet; auf dem eigenen Computer lässt er sich ausprobieren.

## Was noch fehlt

Mit etwas mehr Zeit machbar:

- Anmeldung mit zweitem Faktor und Rechte pro Abteilung
- Entwürfe mit Vorschau, Versionen und Freigabe durch eine zweite Person
- Online-Formulare, Benachrichtigungen per E-Mail, weitere Sprachen
- Signierte PDF-Ausgaben der amtlichen Publikationen

Das braucht vor allem Menschen:

- Tests mit Einwohnerinnen und Einwohnern, auch mit Screenreadern. Bisher gab es nur automatische Prüfungen
- Unabhängige Prüfung von Sicherheit und Barrierefreiheit
- Rechtliche Abklärungen, besonders zu Publikation und Datenschutz
- Gute Inhalte, für die jemand in der Gemeinde zuständig ist

## Ausprobieren

Sie brauchen Docker.

```sh
git clone https://github.com/sacovo/gemeindeweb.git
cd gemeindeweb
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py load_commune demo/musterwil
docker compose exec web python manage.py createsuperuser
```

Website: http://localhost:8090, Verwaltung: http://localhost:8090/admin/

## Für die eigene Gemeinde

Pro Gemeinde läuft eine Installation. Kopieren Sie `demo/musterwil`, passen Sie die JSON-Dateien an und laden Sie den Ordner mit `load_commune`. Name, Farbe, Kontakt und Öffnungszeiten stehen in `site.json`. Danach pflegen Sie alles in der Verwaltung.

Adressen auf `example.org` sind Platzhalter und führen zu einer Erklärung. Alte Adressen lassen sich auf neue Seiten weiterleiten.

Für einen Server: `DEBUG=0`, ein zufälliger `SECRET_KEY`, `ALLOWED_HOSTS` und `CSRF_TRUSTED_ORIGINS` setzen, ein eigenes Datenbankpasswort wählen und einen Proxy mit TLS davorstellen. `compose.yaml` ist für die Entwicklung gedacht.

| Einstellung | Wirkung |
|---|---|
| `SITE_PASSWORD` | Schützt eine Vorschau mit einem Passwort |
| `ADMIN_ENABLED=0` | Schaltet die Verwaltung ab, für eine öffentliche Demo |
| `DEMO_FOLDER` | Lädt den Ordner jede Nacht neu und **löscht alle Änderungen** |

## Technik

Django 5.2, django-unfold, PostgreSQL, Redis, Celery und HTMX. Seiten kommen fertig vom Server, CSS und JavaScript brauchen keinen Build.

```sh
docker compose run --rm web pytest
docker compose run --rm web ruff check .
```

| Ordner | Inhalt |
|---|---|
| `apps/` | Eine Django-App pro Thema |
| `templates/`, `static/` | HTML, CSS und etwas JavaScript |
| `demo/musterwil/` | Inhalte der erfundenen Gemeinde |
| `scripts/worktree.sh` | Kopie mit eigenem Branch und eigener Datenbank, für parallele Arbeit |

## Mitmachen

Fehler und Ideen gehören in die [Issues](https://github.com/sacovo/gemeindeweb/issues). Besonders hilfreich sind Rückmeldungen aus Gemeinden und von Menschen, die Hilfsmittel wie Screenreader nutzen.

## Lizenz

[EUPL 1.2](LICENSE). Alle dürfen die Software nutzen, anpassen, betreiben und betreuen, auch gegen Bezahlung. Wer eine veränderte Version weitergibt oder als Dienst anbietet, stellt deren Code unter denselben Bedingungen zur Verfügung.

Die Schrift Atkinson Hyperlegible Next steht unter der [SIL Open Font License](static/fonts/OFL.txt).
