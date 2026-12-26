# Working on this repository

Read [PRODUCT.md](PRODUCT.md) for people, principles and limits, and [README.md](README.md) (in German) for setup.

## Rules
- Change code only in your own worktree, never in the main checkout: `scripts/worktree.sh add NAME`. It prints the folder and address of your copy. Read-only work such as reviews needs none.
- Commit on your branch. Do not merge into `main` or push; whoever gave you the task does that.
- Commit messages: one or two sentences on why.
- Before you finish: `docker compose run --rm web pytest`, `docker compose run --rm web ruff check .` and `ruff format`.
- The repository is public. Never commit credentials, names of real people, or content taken from a real commune.

## Code
- Public pages read notices only through `Notice.objects.public()`. Expiry must not depend on a worker.
- Rich text is an `HtmlField`, which is sanitised on save. Use the `rich` filter for nothing else.
- Public pages have a strict CSP: no inline styles or scripts, no other hosts. They work without JavaScript.
- User-facing text is German with Swiss spelling (ss, «»). Code and comments are English.
- New behaviour gets a test. Model changes get a migration.
