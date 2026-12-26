# Working on this repository

Read [PRODUCT.md](PRODUCT.md) for people, principles and limits. Setup: [README.md](README.md).

- Change code only in your own worktree, never in the main checkout: `scripts/worktree.sh add NAME`. Commit there, with one or two sentences on why. Do not merge or push; whoever gave you the task does that.
- Before you finish: `docker compose run --rm web pytest`, the same with `ruff check .` and `ruff format .`. New behaviour gets a test.
- The repository is public. Never commit credentials or names of real people. The demo may show data of real communes if every such page says so: nobody may take it for their website.
- User-facing text is German with Swiss spelling (ss, «»). Code and comments are English.

## What would do harm
- Public pages read content only through `public()`, `published()` or `not_expired()`. Expiry must not depend on a worker. Files are served only by `media_file`.
- What is published or uploaded builds on `PersonalData` and is checked by `apps/pii`. A person decides, on the server and without a preselected answer. Never store or log findings.
- An address that works as a key (`apps/permits`) never goes into `get_absolute_url()`: Django shows those to all staff.
- Staff views outside `/admin/` need `@staff_verified_required`.
- Strict CSP: no inline styles or scripts, no other hosts. Embedded content goes only through `apps/pages/embeds.py` and loads after a click on a notice that names the provider. Only extras may need JavaScript.
- `apps/precheck` never says or implies that something is allowed. Every doubt gives `OFFICE`.
- `apps/assist/gateway.py` is the only exit to an AI. Forms, accounts and logs must not import `apps.assist`, nor the other way round.
- The `rich` filter is only for an `HtmlField`. Page blocks print headings as `<h{{ level }}>`, never with a fixed level.

## Where to start
New app: `apps/core/registration.py`. Optional part of the website: `apps/core/modules.py`. Page block: `apps/pages/blocks.py`. Docstrings explain the rest.
