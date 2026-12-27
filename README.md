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
- **Schaden melden** (Modul): defekte Lampe oder Schlagloch auf der Karte zeigen und sehen, was schon gemeldet ist. Text und Fotos sind erst öffentlich, wenn die Gemeinde sie freigibt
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

Die Übersicht zeigt häufige Aufgaben und was Aufmerksamkeit braucht. Bei jeder Mitteilung steht, ob sie Entwurf, geplant, öffentlich oder abgelaufen ist. Wer etwas veröffentlicht oder hochlädt, muss sagen, ob Personendaten darin stehen, und wann sie gelöscht werden. Alle melden sich mit einem zweiten Faktor an und haben eine Rolle. Auf Wunsch veröffentlicht immer eine zweite Person. Den neuen Abfallkalender tippt man ein, zum Beispiel «jeden Dienstag», oder fügt ihn als Liste ein. Das Programm prüft ihn und zeigt die Unterschiede zum bisherigen.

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

Die Verwaltung verlangt beim ersten Anmelden eine Authenticator-App als zweiten Faktor. Ist der Port besetzt, setzen Sie `PORT` in `.env`. Mails erscheinen lokal nur im Protokoll: `docker compose logs worker`.

## Für die eigene Gemeinde

Pro Gemeinde läuft eine Installation. Kopieren Sie `demo/musterwil`, zum Beispiel nach `demo/quellmatt`, und passen Sie die JSON-Dateien an. Der neue Ordner steht in `.gitignore` und kommt nicht in Ihr Repository: Sichern Sie ihn selbst.

1. **Löschen, was nur zur Demo gehört:** `geo.json`, `geo/`, `votes.json`, `votes_bfs.json`, `permits.json`, `precheck.json` (erfundene Bauregeln), `notices.json`, `publications.json`, `politics.json`, `news.json`, `events.json`, `pages.json` und `media/`. Das alles erfassen Sie später in der Verwaltung. Nur `site.json` ist Pflicht.
2. **Module wählen:** `modules` in `site.json` nennt sie. `votes.json`, `permits.json`, `rooms.json`, `school.json` und `mcp.json` schalten ihr Modul zusätzlich selbst ein. Löschen Sie auch diese Dateien, wenn Sie das Modul nicht wollen.
3. **`site.json` ausfüllen:** Name, Kontakt, Öffnungszeiten (Wochentag 0 ist Montag) und Farbe. Sie muss auf Weiss gut lesbar sein. `example_place` löschen, bei `bfs_number` die eigene Nummer eintragen oder `null`.
4. **Abteilungen, Themen, Dienstleistungen, Formulare und Abfall anpassen.** Die Dateien verweisen mit Kurznamen aufeinander: Aus «Gemeindebüro» in `departments.json` wird `gemeindebuero`. Suchen Sie am Schluss nach «Musterwil» und `example.org`.

```sh
docker compose exec web python manage.py load_commune demo/quellmatt --reset
docker compose exec web python manage.py sync_roles
```

**`--reset` löscht alle Inhalte**, auch Einträge in Formularen. Beim ersten Mal braucht es das, sonst bleibt Musterwil daneben stehen. Danach pflegen Sie alles in der Verwaltung und laden den Ordner nicht mehr: Auch ohne `--reset` überschreibt er Änderungen und ersetzt alle Sammeltage.

**Konten:** Unter «Benutzer» bekommt jede Person eine oder mehrere Rollen. Den zweiten Faktor richtet sie beim ersten Anmelden selbst ein. Verliert sie das Gerät und die Ersatzcodes: `python manage.py reset_2fa NAME`.

**Vor dem Start der echten Website:** Unter «Gemeinde», «Einstellungen», den «Prototyp» ausschalten. Bis dahin steht oben «ist erfunden», und Suchmaschinen sind ausgesperrt. Ein Impressum gibt es nicht als Vorlage, legen Sie dafür eine Seite an.

Für das Modul «Was gilt für mein Grundstück?» lassen Sie `geo.json` und den Ordner `geo` weg, tragen die BFS-Nummer ein und starten `python manage.py geo_update`. Danach laufen die Daten jede Nacht nach. Mit den erfundenen Daten der Demo fragt die Website nie bei Kanton oder Bund an, auch nicht nach Abstimmungsresultaten.

Adressen auf `example.org` sind Platzhalter und führen zu einer Erklärung. Alte Adressen lassen sich auf neue Seiten weiterleiten.

### Auf einem Server

`compose.yaml` ist nur für die Entwicklung. Für einen Server gibt es `compose.production.yaml`, mit Gunicorn, eigenen Volumes und Caddy, das die TLS-Zertifikate holt. Der Name der Website muss schon auf den Server zeigen, und die Ports 80 und 443 müssen offen sein. Mit Firewall, WAF, CrowdSec und verschlüsseltem Backup richtet [deploy/ansible](deploy/ansible/README.md) einen ganzen Server ein.

```sh
cp .env.example .env
openssl rand -hex 32                          # SECRET_KEY
openssl rand -base64 32 | tr '+/' '-_'        # FORMS_KEY
openssl rand -hex 24                          # POSTGRES_PASSWORD
```

Tragen Sie die drei Werte und `DOMAIN=www.gemeinde.example` in `.env` ein, dazu die Angaben zum Mailserver. Ohne ihn verschickt die Website keine Bestätigungen, obwohl sie welche ankündigt. `.env` darf nur für Sie lesbar sein. Die übrigen Einstellungen für den Betrieb setzt die Compose-Datei.

```sh
alias gw='docker compose -f compose.production.yaml'
gw build
gw run --rm web python manage.py migrate
gw run --rm web python manage.py load_commune demo/quellmatt
gw run --rm web python manage.py sync_roles
gw run --rm web python manage.py createsuperuser
gw up -d
```

Der Ordner der Gemeinde muss vor `gw build` auf dem Server liegen, denn er kommt ins Image. Es braucht Docker Compose ab 2.23.1. Mit einem eigenen Proxy lassen Sie den Dienst `proxy` weg. Setzen Sie dann `X-Forwarded-Proto` und `X-Forwarded-For`. Die Website antwortet auf `127.0.0.1:8000`. Hat das Datenbankpasswort Sonderzeichen, gehören sie in der `DATABASE_URL` als `%40` und so weiter geschrieben.

**Sichern.** Drei Dinge gehören dazu: die Datenbank, die Dateien und `.env`. Bewahren Sie `.env` getrennt auf. Ohne `FORMS_KEY` sind Formulareinträge und Baugesuche auch mit Backup verloren. Mit Schlüssel und Backup zusammen kann sie jeder lesen.

```sh
gw exec -T db pg_dump -U gemeinde -Fc gemeinde > db.dump
gw run --rm -T --no-deps web tar -cz -C / media private > dateien.tar.gz
```

**Wiederherstellen**, in eine leere Installation mit derselben `.env` und derselben Version des Codes, ohne vorher `migrate` zu starten:

```sh
gw up -d --wait db
gw exec -T db pg_restore -U gemeinde -d gemeinde --no-owner --exit-on-error < db.dump
gw run --rm -T --no-deps web tar -xz -C / < dateien.tar.gz
gw up -d
```

Prüfen Sie danach in der Verwaltung, ob sich ein Formulareintrag öffnen lässt. Einträge, deren Frist seit dem Backup abgelaufen ist, löscht die nächste Nacht.

**Aktualisieren.** Zuerst sichern, dann:

```sh
git fetch --tags && git checkout v0.4.0       # die gewünschte Version
gw build
gw run --rm web python manage.py migrate
gw run --rm web python manage.py sync_roles
gw up -d
```

Was neu ist und welche Einstellungen dazukommen, steht in den [Releases](https://github.com/sacovo/gemeindeweb/releases). `sync_roles` legt neue Rollen an und lässt Ihre Anpassungen stehen.

### Einstellungen

Der Proxy muss jede Anfrage ganz entgegennehmen, bevor er sie weitergibt, und auch die Antwort zwischenspeichern. Sonst blockieren wenige langsame Verbindungen die ganze Website. In `compose.production.yaml` ist das eingerichtet. Für einen eigenen Proxy: nginx macht es von sich aus, dort genügt `client_max_body_size 40m`. Bei Caddy braucht es diese Angaben:

```
request_body {
	max_size 40MB
}
reverse_proxy 127.0.0.1:8000 {
	request_buffers 40MB
	response_buffers 25MB
}
```

| Einstellung | Wirkung |
|---|---|
| `SITE_PASSWORD` | Schützt eine Vorschau mit einem Passwort |
| `ADMIN_ENABLED=0` | Schaltet die Verwaltung ab, für eine öffentliche Demo |
| `FORMS_KEY` | Verschlüsselt die Einträge der Online-Formulare. Ohne Schlüssel lässt sich kein Formular veröffentlichen, und **ohne ihn sind Einträge verloren**. Getrennt vom Backup der Datenbank aufbewahren. Wechsel: neuen Schlüssel voranstellen, `neu,alt`, und den alten 180 Tage behalten, mit dem Modul Baugesuche so lange, bis alle älteren Dossiers gelöscht sind |
| `TRUST_PROXY_HEADER=1` | Nötig hinter einem Proxy, der `X-Forwarded-For` setzt. Sonst zählen alle Besucher zusammen als eine Person, und Formulare sind nach 20 Einträgen pro Stunde gesperrt |
| `SECURE_HSTS_SECONDS` | Browser rufen die Website so viele Sekunden lang nur noch über HTTPS auf, zum Beispiel 31536000 für ein Jahr. Erst setzen, wenn TLS sicher läuft: Es lässt sich nicht rasch zurücknehmen. Nicht nötig, wenn schon der Proxy diese Angabe macht |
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

### Schaden melden

Einwohnerinnen und Einwohner melden Schäden ohne Konto. Sie tippen auf die Karte, suchen eine Adresse oder beschreiben den Ort. Vor dem Senden sehen sie, was in der Nähe schon gemeldet ist.

**Sofort öffentlich sind nur Kategorie, Ort und Stand.** Text und Fotos gibt jemand aus der Verwaltung frei, nach der Frage, ob Personendaten zu erkennen sind. Kontaktangaben sind freiwillig und nie öffentlich. Von Fotos bleibt nur eine Kopie ohne Angaben zu Ort, Zeit und Gerät.

Vor dem Einschalten legen Sie unter «Schadenmeldungen» die Kategorien mit den zuständigen Stellen an und prüfen die Einstellungen:

| Einstellung | Vorgabe |
|---|---|
| Neue Meldungen sofort zeigen | Ja. Ohne Häkchen erscheint eine Meldung erst, wenn Sie sie öffentlich zeigen |
| Fotos möglich | Ja, höchstens drei |
| Erledigte Meldungen zeigen | 30 Tage |
| Meldungen löschen nach | 90 Tage nach dem Abschluss |
| Kontakt spätestens löschen nach | 365 Tage nach Eingang, auch wenn die Meldung noch offen ist |

- Karten, Luftbilder und Adressen brauchen die BFS-Nummer und einmal `python manage.py geo_update`, auch ohne das Modul «Was gilt für mein Grundstück?». Vorher fragt das Formular nur nach einer Beschreibung
- Karten und Luftbilder holt der Server bei swisstopo und behält sie bis zu 180 Tage. Der Browser fragt nie dort an
- Meldungen brauchen `FORMS_KEY`. Ohne Schlüssel zeigt das Modul nur, was schon gemeldet ist. Behalten Sie einen alten Schlüssel, bis alle älteren Meldungen gelöscht sind
- Private Links stehen in der Adresse. Schreiben Sie im Proxy keine Adressen unter `/schaden-melden/stand/` ins Protokoll
- Der Proxy muss Anfragen bis 35 MB durchlassen
- Bestehende Installationen starten einmal `python manage.py sync_roles`, damit die Rolle «Schadenmeldungen» entsteht

Die Demo zeigt Karten von Guttannen (© swisstopo) mit erfundenen Meldungen. Die Kartenbilder liegen in `demo/musterwil/geo` und stehen nicht unter der EUPL. Neu holen: `python manage.py snapshot_maps demo/musterwil`. Wer die Demo als Vorlage nimmt, löscht `maps.json` und in `reports.json` die Beispiele unter `reports`.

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

Freiwillig und ausgeschaltet, bis ein Superuser sie unter «KI-Hilfe» einschaltet. Sie macht Vorschläge, entscheiden muss immer eine Person. Zwei Aufgaben gibt es: den neuen Abfallkalender aus einem PDF einlesen und eine Kurzbeschreibung für ein Geschäft vorschlagen. Ohne KI tippen Sie den Abfallkalender ein oder fügen ihn als Liste ein. Beides prüft das Programm und vergleicht es mit dem bisherigen.

**Ein PDF ohne KI einzulesen ist nur ein Versuch.** Er passt für deutsche Kalender mit einer Tabelle voller Daten, etwa Monate gegen Abfallarten. Kalenderblätter mit Symbolen oder Farben, Bilder und Merkblätter in mehreren Spalten liest das Programm nicht; meistens merkt es das und sagt es. In einem Test mit zwölf Kalendern, die es nicht kannte, fand es 22 % der Termine. Seither liest es Tabellen besser und lässt Unsicheres eher weg, neu gemessen ist das aber nicht.

Angekreuzt ist ohne KI nur, was ein früheres Jahr auf der Website bestätigt: gleiche Abfallart und Zone, gleiche Wochentage, gleich viele Tage. Alles andere kreuzen Sie an, nachdem Sie es mit dem Kalender verglichen haben. Ob es mit einem KI-Anbieter besser geht, ist nicht gemessen.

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
