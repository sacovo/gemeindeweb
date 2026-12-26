"""Turn saved public pages of an i-web municipal site into the JSON files that load_commune reads.

Usage: python3 -I scripts/iweb_to_demo.py SAVED_FOLDER OUTPUT_FOLDER BASE_URL
SAVED_FOLDER holds crawl/ents.json (list data), crawl/os2.json (services) and det3/<type>_<id>.html (detail pages).
Personal names and personal email addresses are left out on purpose.
"""

import html
import json
import re
import sys
from collections import Counter
from pathlib import Path

SRC, OUT, BASE = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3].rstrip("/")
ENTS = json.loads((SRC / "crawl/ents.json").read_text())
PERSONAL_MAIL = re.compile(r"[a-zäöü]+\.[a-zäöü]+\d?@", re.I)
SHARED_MAIL = re.compile(r"(soziale\.dienste|gemeindezweigstelle\.sva|wohlen\.\w+)@")


def text(value):
    return re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", " ", str(value)))).strip()


def ref(value, kind):
    found = re.search(rf"/_rte/{kind}/(\d+)", str(value))
    return found and found.group(1)


def page(kind, pk):
    path = SRC / f"det3/{kind}_{pk}.html"
    return path.read_text(errors="replace") if path.exists() else ""


def is_personal(fragment):
    return bool(PERSONAL_MAIL.search(SHARED_MAIL.sub("", fragment)))


def description(source):
    """First rich text block, without layout, without paragraphs that name a person's mailbox."""
    start = source.find('<div class="icms-wysiwyg">')
    if start < 0:
        return ""
    block = source[start + 26 :]
    block = block[: block.find("</div>")]
    block = re.sub(r'<span class="[^"]*sr-only[^"]*">.*?</span>', "", block, flags=re.S)
    block = re.sub(r"</?(span|div|img|font|u|small|sup)[^>]*>", "", block)
    block = re.sub(r'<a [^>]*?href="(/[^"]*)"', lambda m: f'<a href="{BASE}{m.group(1)}"', block)
    block = re.sub(r'<a [^>]*?href="([^"]+)"[^>]*>', r'<a href="\1">', block)
    block = re.sub(r"<(\w+)(?<!<a) [^>]*>", lambda m: m.group(0) if m.group(1) == "a" else f"<{m.group(1)}>", block)
    block = re.sub(r"<h[1-6]>", "<h3>", block)
    block = re.sub(r"</h[1-6]>", "</h3>", block)
    parts = re.split(r"(?<=</p>)|(?<=</ul>)|(?<=</table>)", block)
    kept = [p.strip() for p in parts if text(p) and not is_personal(p)]
    return "\n".join(kept).replace("&nbsp;", " ")


def write(name, data):
    (OUT / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    print(name, {k: len(v) for k, v in data.items()} if isinstance(data, dict) else len(data))


def fold(value):
    value = value.lower().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "é": "e", "è": "e", "à": "a"}))
    return re.sub(r"[\s-]+", "-", re.sub(r"[^\w\s-]", "", value)).strip("-")[:100]


OUT.mkdir(parents=True, exist_ok=True)

# Departments
departments, slugs = [], {}
for row in ENTS["aemter#0"]["rows"]:
    pk, name = ref(row["name"], "amt"), text(row["name"])
    if not pk or fold(name) in slugs.values():
        continue
    slugs[pk] = fold(name)
    mail = text(row["email"])
    departments.append(
        {
            "name": name,
            "phone": text(row["telefon"]),
            "email": "" if is_personal(mail) else mail,
            "description": description(page("amt", pk)),
            "old": f"/_rte/amt/{pk}",
        }
    )
write("departments", departments)

# Services
KIND = {"Download": "pdf", "Extern": "external"}
services = []
for row in json.loads((SRC / "crawl/os2.json").read_text()):
    form = bool(row["online"])
    url = f"{BASE}/online-schalter/{row['id']}/detail" if form else row["loc"]
    action = "form" if form else "portal" if "smartserviceportal" in url else KIND[row["kind"]]
    services.append(
        {
            "title": row["name"],
            "action": action,
            "action_url": url if url.startswith("http") else BASE + url,
            "department": slugs.get(row["aemter"].split(",")[0]),
            "topic_ids": row["themen"].split(","),
            "amt": row["aemter"],
            "description": description(page("onlinedienst", row["id"])),
            "old": f"/_rte/onlinedienst/{row['id']}",
        }
    )
write("services_raw", services)

# Waste types
types = []
for path in sorted((SRC / "det3").glob("abfallart_*.html")):
    source = path.read_text(errors="replace")
    name = text(re.search(r'<h1 class="contentTitle">(.*?)</h1>', source, re.S).group(1))
    types.append(
        {"name": name, "description": description(source), "old": f"/_rte/abfallart/{path.stem.split('_')[1]}"}
    )
write("waste_raw", types)

# Council
sessions, by_id = [], {}
for path in sorted((SRC / "det3").glob("anlass_*.html")):
    body = text(path.read_text(errors="replace").split("subpage-content", 1)[1])
    pk = path.stem.split("_")[1]
    title = text(re.search(r'<h1 class="contentTitle">(.*?)</h1>', path.read_text(errors="replace"), re.S).group(1))
    listed = next(
        (
            text(r["_datum"])
            for k in ENTS
            if k.startswith("sitzung#")
            for r in ENTS[k]["rows"]
            if ref(r["name"], "anlass") == pk
        ),
        "",
    )
    when = re.search(r"(\d\d)\.(\d\d)\.(\d{4}),\s*(\d\d)\.(\d\d)", listed)
    if not when:
        continue
    d, m, y, hh, mm = when.groups()
    by_id[pk] = f"{y}-{m}-{d}"
    sessions.append(
        {
            "title": title,
            "date": by_id[pk],
            "time": f"{hh}:{mm}",
            "location": "Casino Wohlen" if "Casino Wohlen" in body else "",
            "old": f"/_rte/anlass/{pk}",
        }
    )
business = []
for row in ENTS["politbusiness#0"]["rows"]:
    d, m, y = row["_geschaeftsdatum"].split(".")
    pk = ref(row["title"], "information")
    if y != "2026":
        continue
    title, number = text(row["title"]), text(row["_nummer"])
    if not number:
        number = f"P-{y}-{re.search(r'der (\d+)', title).group(1)}"
    title = re.sub(
        rf"^(Bericht und Antrag\s*{number}|{number}\s*Bericht und Antrag|{number}|Anfrage {number})\s*", "", title
    )
    title = re.sub(
        r"^(Anfrage|Motion|Postulat|Dringliche Motion)?\s*(betreffend|zur|zum)\s+",
        lambda k: "" if k.group(2) == "betreffend" else k.group(0),
        title,
    )
    source = html.unescape(page("information", pk)).replace("\\/", "/").replace('\\"', '"')
    docs = {}
    for url, label in re.findall(r'href="(?:https?://[^/"]+)?(/_docn?/\d+)[^"]*"[^>]*>(.*?)</a>', source, re.S):
        if text(label) not in ("", "Download"):
            docs.setdefault(url, re.sub(r"\s*\(PDF.*", "", text(label)))
    linked = {by_id[i] for i in re.findall(r"/_rte/anlass/(\d+)", source) if i in by_id}
    business.append(
        {
            "number": number,
            "title": title[:1].upper() + title[1:],
            "kind": row["_kategorieId"],
            "date": f"{y}-{m}-{d}",
            "documents": [{"title": html.unescape(t), "url": BASE + u} for u, t in docs.items()],
            "sessions": sorted(linked),
            "old": f"/_rte/information/{pk}",
        }
    )
write("politics", {"sessions": sessions, "business": business})

# News: title and link only. Events: without organiser, which is sometimes a private person.
news = []
for row in ENTS["aktuellesinformationen#0"]["rows"]:
    pk, day = ref(row["name"], "information"), row["_datum"][:10]
    if row["_kategorieId"] == "news" and day >= "2026-06-01":
        title = re.sub(r"^(Medienmitteilung|Wohlen:)\s+", "", text(row["name"]))
        news.append(
            {
                "title": title,
                "published_on": day,
                "source_url": f"{BASE}/_rte/information/{pk}",
                "old": f"/_rte/information/{pk}",
            }
        )
write("news", sorted(news, key=lambda n: n["published_on"], reverse=True))
events, seen = [], set()
for row in ENTS["anlaesseaktuelles#0"]["rows"]:
    title, start, end = text(html.unescape(row["name"])), row["_datumVon"], row["_datumBis"]
    if (title, start) in seen or re.search("Kehricht|Einwohnerrat", title):
        continue
    seen.add((title, start))
    place = text(row["lokalitaet"])
    events.append(
        {
            "title": title,
            "starts_on": start,
            "ends_on": end if end != start else None,
            "location": place,
            "source_url": f"{BASE}/_rte/anlass/{row['id']}",
            "old": f"/_rte/anlass/{row['id']}",
        }
    )
write("events", events)
print(Counter(s["action"] for s in services))
