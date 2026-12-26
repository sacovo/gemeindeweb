# Gemeindeweb

Open source website for Swiss municipalities. Django, server-rendered, accessible, made for phones.

**Status: prototype.** Not ready for official use, see [what is missing](#what-is-missing).

## Try it

You need Docker.

```sh
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py load_commune demo/musterwil
docker compose exec web python manage.py createsuperuser
```

Website: http://localhost:8090. Editing: http://localhost:8090/admin/

Musterwil is a fictional commune. All its content is in `demo/musterwil/*.json`.

## Set up your commune

One installation serves one commune. Copy `demo/musterwil`, change the JSON files and load the folder with `load_commune`. Name, colour, contact details and opening hours are in `site.json` and can be edited later under *Einstellungen → Gemeinde*. Colours that are hard to read on white are rejected in the admin.

`load_commune` can be run again. It updates existing entries, and replaces the waste calendar and all example notices.

## What it does

- **Services**: one page per service with one clear button. Online, at the counter or by post can each have their own papers and price
- **Topics**: first steps for situations such as a death or debt, and services grouped by situation
- **Search**: understands typos, umlauts and everyday words (*zügeln* finds *Umzug*). Editors add such words to services and topics
- **Waste**: collection days per zone, holiday exceptions, calendar feed
- **Council**: sessions, business and documents, linked to each other
- **Official notices**: required fields and deadlines for building applications. Notices with personal data must have an expiry date and disappear on their own, even if the background worker is down. The deadline comes first and can be saved to a calendar
- **News, events, departments**
- **Old addresses** redirect to the new pages

There are no visitor statistics and no third-party requests. Everything works without JavaScript.

## Development

```sh
docker compose run --rm web pytest
docker compose run --rm web ruff check .
```

To work on several things at once, `scripts/worktree.sh add NAME` creates a copy with its own branch, database and port.

| Folder | Content |
|---|---|
| `apps/` | One Django app per subject. A model becomes searchable by adding `search_document()` |
| `templates/`, `static/` | Plain HTML and CSS, no build step |
| `demo/` | Content of a commune as JSON |
| `scripts/` | Converts saved pages of an i-web site into that format |

For a server, set `DEBUG=0`, a random `SECRET_KEY`, `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`, change the database password, and put a TLS proxy in front. The image starts gunicorn by default; `compose.yaml` is for development. Set `SITE_PASSWORD` to keep a preview private.

## What is missing

- Drafts with preview, version history, approval by a second person, media library
- Roles for departments, multi-factor login, protection against password guessing
- Signed PDF issues of official publications
- Online forms, email notifications, languages other than German
- Tests with screen readers and with people with disabilities, independent accessibility and security audits
- Backups and monitoring

## Licence

[EUPL 1.2](LICENSE). Anyone may use, host, adapt and support this software, also commercially. Whoever distributes a modified version, or offers it as an online service, must make its source available under the same terms.

The font Atkinson Hyperlegible Next is under the [SIL Open Font License](static/fonts/OFL.txt).
