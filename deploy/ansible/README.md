# Server mit Ansible einrichten

Dieses Beispiel macht aus einem leeren Server die Website einer Gemeinde, mit Firewall, verschlüsseltem Backup, WAF (Filter für Webanfragen) und CrowdSec (Sperre für Angreifer). Eine Installation ist für eine Gemeinde auf einem Server.

Einfacher geht es mit `compose.production.yaml` aus dem Hauptordner. Dort richten Sie Server, Firewall und Backup selbst ein. Dienste und Ordner heissen hier gleich.

| Ordner in `roles/` | Aufgabe |
|---|---|
| `base` | Benutzer, SSH, Firewall, Updates, Uhrzeit, Swap, Protokolle |
| `docker` | Docker |
| `backup` | Backup und Prüfung des Servers |
| `app` | Website, Worker, Datenbank, Redis |
| `proxy` | Caddy mit Zertifikat und WAF, CrowdSec |

## Was Sie brauchen

- Einen frischen Server mit **Debian 13** oder **Ubuntu 26.04**, 4 GB Arbeitsspeicher, 2 Prozessorkernen und 40 GB Platz. Baudossiers brauchen mehr, siehe `permits_max_gb`
- Einen Zugang per SSH-Schlüssel als `root` oder als Benutzer mit `sudo` ohne Passwort
- DNS-Einträge aller Domains, die schon auf den Server zeigen. Sonst gibt es kein Zertifikat
- Offene Ports 22, 80 und 443 (TCP) und 443 (UDP), falls der Anbieter eine eigene Firewall hat
- Auf Ihrem Computer Ansible (getestet mit ansible-core 2.22), OpenSSH, rsync und Python 3
- Einen Mailserver und einen Speicher für das Backup, am besten bei einem anderen Anbieter: S3 oder ein restic-Server

## Vom leeren Server zur Website

**1. Vorbereiten**

```sh
git clone https://github.com/sacovo/gemeindeweb.git
cd gemeindeweb/deploy/ansible
ansible-galaxy collection install -r requirements.yml -p collections
cp inventory.example.ini inventory.ini
cp settings.example.yml settings.yml
```

In `inventory.ini` kommt die Adresse des Servers, in `settings.yml` alles Übrige. Jede Einstellung ist dort erklärt.

**2. Geheimnisse erzeugen**

```sh
./create-secrets.sh | ansible-vault encrypt --output secrets.yml
ansible-vault edit secrets.yml
```

Der erste Befehl fragt nach einem neuen Passwort für die Datei und erzeugt starke Werte. Mit dem zweiten ergänzen Sie das Passwort des Mailkontos und den Zugang zum Backup-Speicher.

**Bewahren Sie jetzt eine Kopie auf**, zum Beispiel im Passwortmanager der Gemeinde: das Passwort der Datei sowie `forms_key` und `restic_password` (`ansible-vault view secrets.yml`). Ohne `forms_key` sind Formulare, Baugesuche und Raumanfragen verloren, auch mit Backup. Ohne `restic_password` lässt sich das Backup nicht öffnen. Das Backup enthält den `forms_key` absichtlich nicht: Wer es stiehlt, kann diese Einträge nicht lesen.

`inventory.ini`, `settings.yml` und `secrets.yml` stehen in `.gitignore`. Sichern Sie sie selbst, aber nicht in einem öffentlichen Repository.

**3. Server einrichten**

```sh
ansible-playbook setup.yml --ask-vault-pass -u root
```

Bei Servern ohne Login als `root` steht dort `-u debian` oder `-u ubuntu`. Der erste Lauf dauert etwa fünf bis zehn Minuten, weil Website und Caddy auf dem Server gebaut werden. Bricht er ab, starten Sie ihn einfach nochmals.

Danach kommt nur noch der Benutzer `deploy` mit seinem Schlüssel auf den Server, `root` nicht mehr. Alle weiteren Läufe brauchen darum kein `-u`:

```sh
ansible-playbook setup.yml --ask-vault-pass
```

Bevor SSH und Firewall schliessen, prüft das Playbook den neuen Zugang. Kommt es nach einer Änderung nicht mehr auf den Server, nimmt dieser sie nach fünf Minuten selbst zurück. War es die Firewall, läuft der Server dann bis zum nächsten Lauf ohne sie: Korrigieren Sie die Einstellung und starten Sie `setup.yml` gleich nochmals.

**4. Inhalte laden**

Wie der Ordner einer Gemeinde entsteht, steht im README im Hauptordner. Ihr Ordner heisst hier `meine-gemeinde`:

```sh
rsync -a meine-gemeinde/ deploy@SERVER:gemeinde/
ssh deploy@SERVER
cd /srv/gemeindeweb/app
sudo docker compose run --rm -v /home/deploy/gemeinde:/gemeinde:ro web python manage.py load_commune /gemeinde
```

Zum Ausprobieren geht auch `load_commune demo/musterwil`, ohne `rsync` und ohne `-v`.

**5. Erstes Konto**

```sh
sudo docker compose exec web python manage.py createsuperuser
```

Melden Sie sich unter `/admin/` an. Den zweiten Faktor richten Sie dabei ein. Weitere Personen erfassen Sie dort unter «Benutzer».

**6. Erstes Backup, dann alles prüfen**

```sh
sudo systemctl start gemeindeweb-backup
sudo gemeindeweb-check
```

`All well` heisst: Die Website antwortet, alle Dienste laufen, das Backup ist frisch und es hat Platz.

## Was der Schutz kann und was nicht

| Massnahme | Hilft gegen | Hilft nicht gegen |
|---|---|---|
| SSH nur mit Schlüssel, nur `deploy` | Erraten von Passwörtern | Einen gestohlenen Schlüssel. `deploy` darf alles |
| Firewall | Dienste, die aus Versehen offen sind | Angriffe auf die Website selbst |
| Automatische Updates | Bekannte Lücken in Debian, Ubuntu und Docker | Lücken in der Website, in Caddy, PostgreSQL, Redis und CrowdSec. Diese aktualisieren Sie, siehe unten |
| WAF | Bekannte Angriffsmuster, zum Beispiel SQL-Injection | Neue oder gut getarnte Angriffe, gestohlene Konten, Überlastung durch sehr viele Verbindungen |
| CrowdSec | Adressen, die auffällig viel ausprobieren | Langsame Angriffe und solche von vielen Adressen |
| Zweiter Faktor (in der Website) | Gestohlene Passwörter | Einen Computer, der schon übernommen ist |
| Backup | Defekte, Fehler, gelöschte Daten | Jemanden, der den Server übernimmt: Er kann auch das Backup löschen. Schalten Sie beim Speicher Versionen oder einen Löschschutz ein |

**Docker und die Firewall.** Ein mit Docker veröffentlichter Port (`"5432:5432"`) geht an `ufw` und ähnlichen Firewalls vorbei und ist oft im ganzen Internet erreichbar. Deshalb gibt es hier eigene Regeln, die auch Verbindungen zu Containern sperren. Caddy läuft ohne veröffentlichten Port direkt auf dem Server. Installieren Sie `ufw` nicht zusätzlich.

**Neustart.** Braucht ein Update einen Neustart, geschieht er um 04:30 Uhr (`reboot_time`). Danach startet alles von selbst.

**HTTPS.** Browser merken sich für ein Jahr, dass die Website nur mit HTTPS erreichbar ist (HSTS). Das lässt sich nicht schnell zurücknehmen.

**Verwaltung einschränken.** Mit `admin_networks` ist `/admin/` nur aus bestimmten Netzen erreichbar, zum Beispiel aus dem Gemeindehaus. Wer von zu Hause arbeitet, braucht dann ein VPN.

## Die WAF: zuerst beobachten, dann ablehnen

Die WAF vergleicht jede Anfrage mit den Regeln des OWASP Core Rule Set. Am Anfang (`waf_mode: detect`) notiert sie nur, was sie ablehnen würde. Lassen Sie sie so zwei Wochen laufen und schauen Sie jede Woche nach, denn die Protokolle bleiben nur sieben Tage:

```sh
sudo gemeindeweb-waf
```

Eine Zeile zeigt Anzahl, Regel, Feld und Seite. Hat das ein Mensch bei normaler Benutzung ausgelöst, braucht es eine Ausnahme. Hat jemand Angriffe ausprobiert, braucht es keine. Danach stellen Sie `waf_mode: block` ein und starten `setup.yml` nochmals.

Schon eingebaut sind Ausnahmen für Pläne, die in Teilen hochgeladen werden, für Dateinamen mit Zeichen wie `'` oder `;` und für formatierten Text in der Verwaltung. Damit liefen Suche, Formulare mit Umlauten, Raumanfrage, Baugesuch mit Uploads, Schadenmeldung mit Karte und Fotos, Seiteneditor, Mediathek, `/mcp`, PDF und 3D-Dateien im Test mit `block` durch. Text, der wie ein Befehl aussieht, etwa «; delete bitte», lehnt sie weiterhin ab.

**Fehlalarm.** Wer abgelehnt wird, sieht eine Nummer. Damit finden Sie die Regel:

```sh
sudo gemeindeweb-waf NUMMER
```

Nehmen Sie nur diese Regel aus, und nur für diesen Teil der Website. In `settings.yml`, mit einer eigenen `id` ab 2000:

```yaml
waf_exceptions:
  - 'SecRule REQUEST_FILENAME "@beginsWith /raeume/" "id:2000,phase:1,pass,nolog,ctl:ruleRemoveById=942350"'
```

## CrowdSec: Adressen sperren

CrowdSec liest das Zugriffsprotokoll und sperrt Adressen, die Angriffe ausprobieren, für vier Stunden. Das gilt von Anfang an, auch wenn die WAF erst beobachtet. Lehnt die WAF mehrere Anfragen kurz nacheinander ab, führt auch das zu einer Sperre. Fällt CrowdSec aus, läuft die Website ohne neue Sperren weiter.

Im Gemeindehaus teilen sich alle eine Internetadresse. Tragen Sie sie bei `crowdsec_allow` ein, damit nicht eine Person alle aussperrt.

**Jemand ist gesperrt.** Die Meldung im Browser nennt die Adresse. Sperre ansehen und aufheben, das wirkt nach höchstens 15 Sekunden:

```sh
sudo docker exec crowdsec cscli decisions list
sudo docker exec crowdsec cscli decisions delete --ip 203.0.113.50
```

**Gemeinsame Sperrliste, freiwillig.** Mit `crowdsec_community: true` bekommt Ihr Server eine Liste von Adressen, die anderswo aufgefallen sind. Dafür meldet er jeden erkannten Angriff an die Firma CrowdSec in Frankreich: Adresse des Angreifers, Zeit, Name der Regel und eine Kennung Ihres Servers, dazu die Versionen und die eingeschalteten Regeln. Aufgerufene Seiten und Inhalte gehören nach Angaben von CrowdSec nicht dazu.

IP-Adressen können Personendaten sein, auch die eines Angreifers oder einer Person, die irrtümlich auffällt. Klären Sie vor dem Einschalten mit der Datenschutzstelle, ob die Gemeinde sie weitergeben darf, und ergänzen Sie die Datenschutzerklärung. Ohne die Liste sperrt CrowdSec nur, was es auf Ihrem Server selbst sieht. Die Regeln lädt es in beiden Fällen von CrowdSec herunter.

## Protokolle und private Links

Einige Adressen der Website wirken wie ein Schlüssel: Wer den Link zu einem Baugesuch oder einer Raumanfrage kennt, sieht sie. CrowdSec braucht aber ein Protokoll der Zugriffe. Deshalb ersetzt Caddy den geheimen Teil durch `***`, bevor es etwas schreibt, ebenso Suchbegriffe. Die WAF würde ausserdem notieren, was jemand in ein Formular geschrieben hat. Auch das wird vorher entfernt, es bleibt nur der Name des Feldes.

Die Liste dieser Adressen steht in `roles/proxy/defaults/main.yml`. Kommt in der Website eine neue solche Adresse dazu, gehört sie dorthin. Ein Test der Website schlägt fehl, wenn sie vergessen geht.

Alle Protokolle enthalten IP-Adressen. Sie werden nach sieben Tagen gelöscht (`log_days`), das Zugriffsprotokoll spätestens einen Tag danach. So bleibt genug Zeit, einen Angriff oder Fehlalarm anzuschauen, und es entsteht keine Sammlung darüber, wer die Website besucht.

```sh
sudo journalctl CONTAINER_NAME=app-web-1 --since today
sudo tail -f /srv/gemeindeweb/proxy/logs/access.log
```

## Täglicher Betrieb

**Aktualisieren.** Lesen Sie die [Releases](https://github.com/sacovo/gemeindeweb/releases), ändern Sie `app_version` in `settings.yml` und starten Sie `setup.yml`. Das Playbook baut die neue Version, macht ein Backup, hält die Website an, passt die Datenbank an und startet neu. Die Website ist dabei kurz nicht erreichbar, im Test sieben Sekunden. Grosse Änderungen an der Datenbank dauern länger.

**Zurück zur alten Version.** Setzen Sie `app_version` auf den alten Tag und starten Sie `setup.yml`. Hat die neue Version die Datenbank verändert, kann die alte damit nicht immer umgehen. Dann stellen Sie danach das Backup von vor dem Update wieder her. Was seither eingegangen ist, geht dabei verloren.

**Caddy, WAF, CrowdSec, PostgreSQL und Redis** haben feste Versionen am Schluss von `settings.yml`. Schauen Sie etwa einmal im Monat nach neuen, denn sie aktualisieren sich nicht von selbst. Bei PostgreSQL ändern Sie nur die Zahl nach dem Punkt. Von 17 auf 18 geht es nicht so einfach, dafür muss die Datenbank umgezogen werden. Alte Images entfernt `sudo docker image prune -a`.

**Backup.** Jede Nacht um 02:30 Uhr kommen Datenbank, Medien, private Dateien und 3D-Daten verschlüsselt in den Speicher. Behalten werden sieben Tage und vier Wochen, dazu immer die letzten fünf. So lange stehen dort auch Personendaten, die auf der Website schon gelöscht sind.

**Wiederherstellen**, auf demselben oder einem neuen Server:

```sh
ansible-playbook restore.yml --ask-vault-pass
```

Auf einem neuen Server läuft zuerst `setup.yml` mit denselben `settings.yml` und `secrets.yml`. Das Playbook fragt nach der Domain, bevor es Daten ersetzt. Ein älteres Backup suchen Sie auf dem Server aus und geben seine ID mit `-e snapshot=ID` an:

```sh
sudo bash -c 'set -a; . /etc/gemeindeweb/backup.env; restic snapshots'
```

Üben Sie das zweimal im Jahr auf einem zweiten Server und öffnen Sie danach in der Verwaltung einen Formulareintrag. Erst dann wissen Sie, dass Backup und Schlüssel stimmen. Setzen Sie auf dem Übungsserver vorher `email_host: ""`, damit er keine Mails verschickt, und löschen Sie ihn nachher. Schalten Sie dort auch das Backup aus, sobald die Daten da sind: `sudo systemctl disable --now gemeindeweb-backup.timer`.

**Überwachung.** `gemeindeweb-check` läuft alle zehn Minuten. Mit `monitor_url` meldet es sich bei einem Dienst wie [Healthchecks](https://healthchecks.io), den man auch selbst betreiben kann. Dieser schickt ein Mail, wenn eine Meldung ausbleibt oder etwas nicht stimmt, zum Beispiel wenn das Backup fehlt. Ohne `monitor_url` erfahren Sie davon nichts. Von aussen genügt es, die Startseite abzufragen.

**Schlüssel wechseln.** Ändern Sie `deploy_ssh_keys` und starten Sie `setup.yml`. Nur die Schlüssel in der Liste bleiben gültig.

## Was Sie selbst noch tun müssen

- [ ] Vertrag mit dem Hosting-Anbieter und dem Anbieter des Backup-Speichers, mit Auftragsbearbeitung und Standort der Daten
- [ ] Datenschutz: Datenschutzerklärung an Protokolle, Backup und CrowdSec anpassen, Bearbeitungsverzeichnis, bei Bedarf eine Folgenabschätzung
- [ ] Festlegen, wer Updates macht, wer Alarme bekommt und wer in den Ferien einspringt
- [ ] `forms_key`, `restic_password` und das Passwort von `secrets.yml` an einem zweiten Ort hinterlegen, mit Zugang für zwei Personen
- [ ] Löschschutz beim Backup-Speicher einschalten und die Wiederherstellung üben
- [ ] Überwachung anschliessen und einmal einen Alarm auslösen, zum Beispiel mit `sudo docker stop app-worker-1`
- [ ] Mailversand prüfen, mit SPF, DKIM und DMARC für die Domain
- [ ] Alle Formulare und Uploads selbst durchspielen, bevor die WAF auf `block` steht
- [ ] Sicherheit durch eine unabhängige Stelle prüfen lassen. Dieses Beispiel ersetzt das nicht

## Ausprobieren ohne öffentliche Adresse

Mit `tls_internal: true` stellt Caddy das Zertifikat selbst aus, und der Browser warnt davor. So läuft alles auch in einer virtuellen Maschine auf dem eigenen Computer. Die Domain tragen Sie dafür in `/etc/hosts` ein. Echte Zertifikate von Let's Encrypt gibt es nur mit öffentlicher Adresse.
