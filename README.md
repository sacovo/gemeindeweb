# Gemeindeweb

Eine freie Website für Schweizer Gemeinden: schnell, barrierearm und für das Handy gebaut.

**[Demo ansehen](https://gemeindeweb.sandrocovo.ch)** mit Musterwil, einer erfundenen Gemeinde.

*Open source website for Swiss municipalities, built by AI agents. The first version took about two hours and 15 minutes of human time. Django, server-rendered, EUPL 1.2. Development notes are in English in [AGENTS.md](AGENTS.md).*

![Die Startseite fragt: Was möchten Sie erledigen?](.github/images/home.png)

## Worum es geht

Viele Gemeinden kaufen für ihre Website einzeln ein, obwohl alle fast dasselbe brauchen: Dienstleistungen, Abfuhrdaten, amtliche Mitteilungen, Politik. Dieses Projekt zeigt, was sich heute mit wenig Aufwand bauen lässt, und stellt das Ergebnis allen zur Verfügung.

Entstanden ist es am 26. Dezember 2026. Für die erste Version brauchten KI-Agenten rund zwei Stunden und ein Mensch etwa 15 Minuten. Die Module kamen am selben Tag dazu. Der Mensch hat Ziele gesetzt und entschieden. Die Agenten haben recherchiert, programmiert, gestaltet, getestet und sich gegenseitig geprüft.

**Es ist ein Prototyp.** Für den echten Einsatz [fehlt noch einiges](#was-noch-fehlt).

## Was es kann

![Vier Seiten auf dem Handy: Startseite, Schulferien, freie Zeiten der Sporthalle und Guttannen in 3D](.github/images/phone.png)

- **Dienstleistungen** nach Lebenslage geordnet. Jede Seite sagt, was man braucht, was es kostet und wie es weitergeht
- **Suche**, die Alltagswörter und Tippfehler versteht: «zügeln» findet «Umzug melden»
- **Entsorgung** mit Abfuhrdaten pro Zone, Verschiebungen an Feiertagen und Kalender-Abo
- **Politik**: Sitzungen, Geschäfte und Dokumente, miteinander verknüpft
- **Amtliche Mitteilungen** mit Fristen. Einträge mit Personendaten verschwinden nach Ablauf von selbst
- **Amtliche Ausgaben als PDF**, nummeriert und unveränderlich. Personendaten stehen in eigenen Beilagen, die nach Ablauf gelöscht werden
- **Online-Formulare**, die die Verwaltung selbst zusammenstellt. Einträge sind verschlüsselt und werden nach einer Frist gelöscht
- **Personendaten**: Wer etwas publiziert, sagt, ob es Personendaten enthält und wann sie gelöscht werden. Sieht der Text trotz «Nein» danach aus, fragt die Verwaltung einmal nach
- **Was gilt für mein Grundstück?** (Modul): Zone, Schutzgebiete und Naturgefahren zu einer Adresse, aus amtlichen Quellen
- **Räume und Hallen** (Modul): sehen, wann eine Halle frei ist, und sie anfragen. Die Gemeinde bestätigt, führt Serien wie das wöchentliche Training und sieht Konflikte
- **Schulferien** (Modul): nächste Ferien, Feiertage und schulfreie Tage pro Schule, auch zum Abonnieren
- **Baugesuche** (Modul): Voranfrage stellen oder ein Gesuch vorbereiten, mit Plänen, Vergleich mit der Bauordnung und PDF zum Unterschreiben
- **Abstimmungsresultate** (Modul): eidgenössische und kantonale Resultate der eigenen Gemeinde, automatisch vom Bundesamt für Statistik
- **3D-Ansicht** (Modul): die Gemeinde als Geländemodell, dazu Karten seit 1864
- **Zugang für KI-Assistenten** (Modul): Assistenten lesen öffentliche Inhalte, ohne Namen aus Mitteilungen
- **Neuigkeiten, Veranstaltungen und Verwaltung**
- **Eigene Seiten** aus Bausteinen wie Text, Bildern, Schritten oder Zeitplan, zum Beispiel für ein Bauprojekt. Mit Entwurf, Vorschau, Versionen und Mediathek

Jede Gemeinde schaltet nur die Module ein, die sie braucht. Die Website zählt keine Besuche. Videos und Karten anderer Anbieter lädt sie erst nach einem Klick. Was man für ein Anliegen braucht, funktioniert auch ohne JavaScript.

### Für die Redaktion

![Übersicht der Verwaltung mit häufigen Aufgaben und offenen Punkten](.github/images/admin.png)

Die Übersicht zeigt häufige Aufgaben und was Aufmerksamkeit braucht. Bei jeder Mitteilung steht, ob sie Entwurf, geplant, öffentlich oder abgelaufen ist. Wer etwas veröffentlicht oder hochlädt, muss sagen, ob Personendaten darin stehen, und wann sie gelöscht werden. Alle melden sich mit einem zweiten Faktor an und haben eine Rolle. Auf Wunsch veröffentlicht immer eine zweite Person. Einen neuen Abfallkalender liest das Programm aus dem PDF und zeigt die Unterschiede, auch ohne KI.

In der öffentlichen Demo ist dieser Bereich abgeschaltet; auf dem eigenen Computer lässt er sich ausprobieren.

## Was noch fehlt

Mit etwas mehr Zeit machbar:

- Rechte pro Abteilung statt nur pro Aufgabe
- Benachrichtigungen per E-Mail, weitere Sprachen
- Elektronisches Siegel über einen Schweizer Dienst. Heute geht nur ein Zertifikat als Datei
- Virenprüfung für hochgeladene Dateien

Das braucht vor allem Menschen:

- Tests mit Einwohnerinnen und Einwohnern, auch mit Screenreadern. Bisher gab es nur automatische Prüfungen
- Unabhängige Prüfung von Sicherheit und Barrierefreiheit
- Rechtliche Abklärungen, besonders zu Publikation, Datenschutz und Baugesuchen
- Prüfung der Baugesuche und der Messregeln durch eine Bauverwaltung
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

Für das Modul «Was gilt für mein Grundstück?» lassen Sie `geo.json` und den Ordner `geo` weg, tragen die BFS-Nummer ein und starten `python manage.py geo_update`. Danach laufen die Daten jede Nacht nach. Mit den erfundenen Daten der Demo fragt die Website nie bei Kanton oder Bund an, auch nicht nach Abstimmungsresultaten.

Adressen auf `example.org` sind Platzhalter und führen zu einer Erklärung. Alte Adressen lassen sich auf neue Seiten weiterleiten.

Für einen Server: `DEBUG=0`, ein zufälliger `SECRET_KEY`, `ALLOWED_HOSTS` und `CSRF_TRUSTED_ORIGINS` setzen, ein eigenes Datenbankpasswort wählen und einen Proxy mit TLS davorstellen. `compose.yaml` ist für die Entwicklung gedacht.

| Einstellung | Wirkung |
|---|---|
| `SITE_PASSWORD` | Schützt eine Vorschau mit einem Passwort |
| `ADMIN_ENABLED=0` | Schaltet die Verwaltung ab, für eine öffentliche Demo |
| `FORMS_KEY` | Verschlüsselt die Einträge der Online-Formulare. Ohne Schlüssel lässt sich kein Formular veröffentlichen, und **ohne ihn sind Einträge verloren**. Getrennt vom Backup der Datenbank aufbewahren. Wechsel: neuen Schlüssel voranstellen, `neu,alt`, und den alten 180 Tage behalten, mit dem Modul Baugesuche so lange, bis alle älteren Dossiers gelöscht sind |
| `TRUST_PROXY_HEADER=1` | Nötig hinter einem Proxy, der `X-Forwarded-For` setzt. Sonst zählen alle Besucher zusammen als eine Person, und Formulare sind nach 20 Einträgen pro Stunde gesperrt |
| `PRIVATE_ROOT` | Ordner für Pläne und Fotos der Baugesuche, verschlüsselt. Er braucht ein eigenes Volume, gehört ins Backup und nie in einen Ordner, den der Webserver ausliefert |
| `PERMITS_MAX_GB` | So viel Platz dürfen alle Baudossiers zusammen brauchen, ohne Angabe 20 |
| `SITE_URL`, `EMAIL_*`, `DEFAULT_FROM_EMAIL` | Mails über neue Einträge, siehe `.env.example` |
| `MEDIA_ROOT` | Ordner für Bilder und PDF. Er braucht ein eigenes Volume und gehört ins Backup |
| `SEAL_FILE`, `SEAL_PASSWORD`, `SEAL_TIMESTAMP_URL` | Zertifikat (.p12) und Zeitstempeldienst für die amtlichen PDF. Ohne Zertifikat erscheinen sie ohne Signatur |
| `DEMO_FOLDER` | Lädt den Ordner jede Nacht neu und **löscht alle Änderungen** |

### Hinweise auf Personendaten

Die Prüfung sucht Namen, Geburtsdaten, Adressen, Telefon-, Konto- und AHV-Nummern. Sie warnt nur und ersetzt den eigenen Blick nicht. Alles läuft auf dem eigenen Server. Gespeichert werden nur die Anzahl Funde und, wenn jemand «Nein» bestätigt, eine Prüfsumme des Textes.

Gefragt wird bei Inhalten, Seiten, Dateien, amtlichen Mitteilungen und Ausgaben, Dokumenten der Politik und Formularen. Eine hochgeladene Datei ist erst nach der Antwort öffentlich; ohne Antwort wird sie nach 20 Tagen gelöscht (einstellbar unter «Gemeinde»). Fotos und Scans kann die Prüfung nicht lesen.

Ohne weitere Einrichtung arbeitet sie mit festen Regeln und Namenslisten des Bundesamts für Statistik.

Ein kleines Sprachmodell findet zusätzlich seltene Namen. Es ist freiwillig, braucht rund 300 MB Platz und während einer Prüfung etwa 230 MB Arbeitsspeicher: `PII_MODEL=1 docker compose build`. Geladen wird es nur dabei oder mit `python manage.py pii_model fetch`.

| Einstellung, Befehl | Wirkung |
|---|---|
| `PII_SECONDS` | So lange darf das Modell beim Speichern rechnen (Vorgabe 6). Danach gelten die Regeln allein. 0 schaltet es dort ab |
| `PII_MODEL_DIR` | Ordner mit den Dateien des Modells |
| `python manage.py pii_scan` | Prüft alle Inhalte, bei denen die Frage offen oder mit «Nein» beantwortet ist. Läuft auch jede Nacht |

### Baugesuche online vorbereiten

Das Modul nimmt Voranfragen entgegen und führt durch ein Baugesuch: Angaben, Unterlagen, Prüfung auf Lücken, PDF zum Unterschreiben. **Gültig wird das Gesuch erst mit den Unterschriften auf Papier.** Ganz elektronisch einreichen ist nicht eingebaut; dafür gelten kantonale Regeln.

Vor dem Einschalten prüft das Bauamt in der Verwaltung unter «Baugesuche» die Liste der Unterlagen und die Einstellungen, danach die Texte auf der Website. Wer für ein Gesuch das Portal des Kantons verlangt, trägt dessen Adresse ein.

**Vorprüfung der Masse.** Sobald unter «Zonen und Regeln» eine Zone steht, können Einwohnerinnen und Einwohner Höhe, Abstände und Dach mit der Bauordnung vergleichen, für sich allein oder als freiwilligen Schritt im Gesuch. Das ist ein Zahlenvergleich und keine Zusage. Das Bauamt erfasst die Regeln pro Zone und bestätigt sie als geprüft, erst dann erscheinen sie. Jede Änderung hebt die Bestätigung auf. Die Erklärungen «So wird gemessen» sind Vorschläge und müssen zur eigenen Bauordnung passen.

- Private Links stehen in der Adresse. Schreiben Sie im Proxy keine Adressen unter `/baugesuch/d/` ins Protokoll
- Der Proxy muss Anfragen bis 35 MB durchlassen. Grössere Dateien kommen in Teilen von 2 MB
- Nach der Übergabe löscht das System ein Dossier, ohne Angabe nach 90 Tagen. Das Original gehört in Ihre Geschäftsverwaltung

### Räume, Hallen und Schulferien

Beide Module brauchen den Schulkalender. Er steht in der Verwaltung unter «Schulkalender», auch wenn die Seite für Eltern ausgeschaltet ist. Erfassen Sie einmal pro Jahr das nächste Schuljahr. Ändern sich Ferien, zeigt die Verwaltung vor dem Speichern, welche Reservationen das trifft.

Vor dem Einschalten der Räume erfassen Sie Gebäude, Räume, Nutzergruppen und Tarife und prüfen unter «Einstellungen» die Bedingungen. Die Reihenfolge der Nutzergruppen zeigt, wer bei einem Konflikt Vorrang hat. Entscheiden muss immer eine Person.

- Anfragen brauchen `FORMS_KEY`. Ohne Schlüssel zeigt das Modul nur, was frei ist. Behalten Sie einen alten Schlüssel, bis die längste Serie abgelaufen und gelöscht ist
- Private Links stehen in der Adresse. Schreiben Sie im Proxy keine Adressen unter `/raeume/anfrage/` und `/raeume/hauswart/` ins Protokoll
- Die Migration legt die PostgreSQL-Erweiterung `btree_gist` an. Der Datenbankbenutzer braucht dafür das Recht `CREATE` auf der Datenbank
- Bestehende Installationen starten einmal `python manage.py sync_roles`, damit die Rollen «Räume» und «Schulkalender» entstehen

### 3D-Ansicht

Das Modul zeigt die Gemeinde als Modell und auf historischen Karten. Die Daten bereitet ein eigener Container vor, nie der Webserver. Er lädt offene Daten von swisstopo, langsam und nur einmal. Bricht er ab, starten Sie ihn einfach nochmals.

```sh
docker compose run --rm view3d build_view3d 782   # BFS-Nummer der Gemeinde
```

Das Ergebnis liegt in `var/view3d`, dazu ein Archiv mit Prüfsumme. Auf dem Server installieren Sie es so:

```sh
python manage.py install_view3d https://…/view3d-782-2027-01-05.tar.gz --sha256 …
```

`VIEW3D_ROOT` nennt den Ordner auf dem Server. Er muss ausserhalb des Containers liegen und für ihn beschreibbar sein. Danach schalten Sie das Modul unter «Gemeinde» ein. Orte und Beschreibung pflegen Sie in der Verwaltung. Mit `--texts datei.json` gehören sie zum Datensatz. Einmal im Jahr genügt ein neuer Durchlauf.

**Startseite «Tal»:** Unter `/tal/` gibt es eine zweite, mutigere Startseite. Wer scrollt, fliegt durch das Gelände der Gemeinde, mit Sonnenstand und Schatten der aktuellen Uhrzeit. Suche, Aufgaben und Termine stehen auch ohne 3D da. Die Seite erscheint nur, wenn 3D-Daten vorhanden sind und jemand den Flugweg der Gemeinde festgelegt hat: `apps/view3d/flights/<BFS-Nummer>.json`, als Vorlage dient `782.json`.

### KI-Hilfe für die Verwaltung

Freiwillig und ausgeschaltet, bis ein Superuser sie unter «KI-Hilfe» einschaltet. Sie macht Vorschläge, entscheiden muss immer eine Person. Zwei Aufgaben gibt es: den neuen Abfallkalender aus einem PDF einlesen und eine Kurzbeschreibung für ein Geschäft vorschlagen. Der Abfallkalender lässt sich auch ganz ohne KI einlesen, einfügen oder tippen und mit dem bisherigen vergleichen.

Jeder Anbieter mit einer Schnittstelle im Format von OpenAI ist möglich, auch ein eigener Server mit Ollama oder llama.cpp. Für Scans kann ein Dokumentleser dazukommen (Format von Mistral OCR). Schlüssel stehen nur in der Umgebung.

| Einstellung | Wirkung |
|---|---|
| `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL` | Schlüssel, Adresse und Modell. Der Schlüssel geht nur an diese Adresse, auch wenn in der Verwaltung eine andere steht |
| `AI_PRODUCT_ID` | Bei Infomaniak genügen Schlüssel und Produktnummer, die Adresse ergibt sich daraus |
| `MISTRAL_API_KEY`, `AI_READER_BASE_URL`, `AI_READER_MODEL` | Dokumentleser. Vorgabe ist `api.eu.mistral.ai`: Nur diese Adresse sagt zu, dass in der EU gerechnet wird |

An einen Anbieter in der Schweiz oder der EU geht zuerst nur Öffentliches. Für interne Entwürfe und gewöhnliche Personendaten braucht es eine Freigabe mit Angaben zu Vertrag, Speicherung und Folgenabschätzung. Sie gilt nur bis zum Ende des Vertrags. Besonders schützenswerte Personendaten verlassen den eigenen Server nie. Das Protokoll zeigt Zeit, Aufgabe, Anbieter, Umfang und Person, aber keinen Inhalt.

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

Die Namenslisten in `apps/pii/data` stammen vom Bundesamt für Statistik (freie Nutzung mit Quellenangabe).

Die Schrift Atkinson Hyperlegible Next steht unter der [SIL Open Font License](static/fonts/OFL.txt).

### Datenquellen Abstimmungsresultate

Eidgenössische und kantonale Abstimmungsresultate stammen vom Bundesamt für Statistik (BFS) über opendata.swiss (`sd-t-17-02-*-eidgAbstimmung.json` und `sd-t-17-02-*-kantAbstimmung.json`) und werden mit der Angabe «Quelle: Bundesamt für Statistik (BFS)» angezeigt. Die Dateien sind auf opendata.swiss als `terms_ask` (Bund) beziehungsweise `terms_by_ask` (Kanton) gekennzeichnet: Eine kommerzielle Nutzung bedarf einer vorgängigen Bewilligung des BFS. Eine Gemeinde selbst nutzt sie nicht kommerziell; wer Gemeindeweb jedoch gegen Entgelt für Gemeinden betreibt, klärt die Nutzung vorab bei `poku@bfs.admin.ch` ab.

Die Demo zeigt echte Resultate der Gemeinde Guttannen (BFS-Nummer 782) neben erfundenen kommunalen Abstimmungen von Musterwil. Sie liegen als Auszug in `demo/musterwil/votes_bfs.json`, mit Quelle, Datum und Hinweis zur Nutzung, und werden ohne Netz geladen. **Diese Datei steht nicht unter der EUPL**, es gelten die Nutzungsbedingungen oben. Nach einem Abstimmungssonntag erneuern Sie den Auszug mit einem Befehl und nehmen die Datei ins Repository auf:

```sh
docker compose run --rm web python manage.py snapshot_votes demo/musterwil
```

Der Auszug umfasst die letzten zwei Jahre. Wer die Demo als Vorlage für eine eigene Gemeinde nimmt, löscht `votes_bfs.json` und in `site.json` die Zeile `example_place` und trägt die eigene BFS-Nummer ein.
