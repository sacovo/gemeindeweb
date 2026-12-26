# Gemeindeweb

Open source website for Swiss municipalities (EUPL 1.2). One installation per commune; name, colour and content are data. The demo shows Musterwil, a fictional commune. Status: prototype, meant to show communes what a municipal website can be today.

## Register
Product. It serves tasks and does not sell anything.

## People
- **Residents**, mostly on a phone, often arriving from a search engine, sometimes under stress (debt, a death, a tax deadline). All ages, many with German as a second language, some using assistive technology. They want one answer or one form.
- **Council members and journalists** who follow sessions and business.
- **Editors in the administration**: about 5 to 20 clerks, not technical, on a desktop, a few times a month between other work. They fear breaking something public. Official notices have legal deadlines.

## Purpose
Residents finish a task without phoning. Editors publish correctly without training.

## Principles
1. Tasks before departments.
2. Plain German with Swiss spelling (ss, «»). No marketing language.
3. Every state says what happens next: empty, expired, closed, not found.
4. The safe path is the easy path, above all for personal data and deadlines.
5. Works without JavaScript. WCAG 2.2 AA is the minimum.

## Visual authority
Existing and to be kept: the commune's accent colour as one strong field, tear-off calendar dates, a braid motif, Atkinson Hyperlegible Next, light and dark mode. Logos and coats of arms of real communes must not be used or imitated.

## Limits
- Django templates, plain CSS, HTMX, no build step. Admin is django-unfold 0.113; extend it, do not fork it.
- Strict CSP on public pages: no inline styles or scripts, nothing from other hosts.
- Under 200 KB per page, under 30 KB of JavaScript. Exceptions: the 3D view, and the alternative start page `/tal/`, a showpiece that loads about 1.4 MB (up to 3 MB with close-ups). Its content must stay complete without JavaScript, without WebGL and with reduced motion.
- The prototype notice stays visible. All official notices are invented examples.
- Demo content is invented, except the 3D view and the national and cantonal vote results, which are real open data of Guttannen. Real data of a commune is labelled on every page that shows it. No real people.
