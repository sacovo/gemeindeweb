"""Import federal and cantonal vote results from opendata.swiss / BFS JSON files."""

import http.client
import json
import logging
import re
import ssl
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.geo.client import connect_public
from apps.search.engine import index_object

from .models import BFS_ATTRIBUTION, Proposal, VoteDay, VoteResult, VoteSource
from .validation import validate_result_numbers

logger = logging.getLogger(__name__)

ZURICH = ZoneInfo("Europe/Zurich")

CKAN_PACKAGES = {
    VoteSource.Kind.NATIONAL: (
        "https://ckan.opendata.swiss/api/3/action/package_show"
        "?id=echtzeitdaten-am-abstimmungstag-zu-eidgenoessischen-abstimmungsvorlagen"
    ),
    VoteSource.Kind.CANTONAL: (
        "https://ckan.opendata.swiss/api/3/action/package_show"
        "?id=echtzeitdaten-am-abstimmungstag-zu-kantonalen-abstimmungsvorlagen"
    ),
}

DATE_IN_URL_RE = re.compile(r"(\d{4})(\d{2})(\d{2})")
USER_AGENT = f"gemeindeweb/0.1 (+{getattr(settings, 'SOURCE_URL', 'https://github.com/sacovo/gemeindeweb')})"


class ImportPayloadError(ValueError):
    """Raised when a downloaded payload is malformed or incomplete."""


MAX_ANSWER = 60 * 1024 * 1024
MAX_SECONDS = 120


class _PublicHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, request):
        def connection(host, **options):
            result = http.client.HTTPSConnection(host, context=ssl.create_default_context(), **options)
            result._create_connection = connect_public
            return result

        return self.do_open(connection, request)


def _opener():
    """The catalogue names the addresses. Only public ones over HTTPS count, also after a redirect, and no files."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        _PublicHTTPS,
        urllib.request.HTTPRedirectHandler,
        urllib.request.HTTPDefaultErrorHandler,
        urllib.request.HTTPErrorProcessor,
        urllib.request.UnknownHandler,
    ):
        opener.add_handler(handler())
    return opener


def _read(answer, url):
    """The whole answer. The time limit of a connection only counts for each piece of it."""
    body, until = bytearray(), time.monotonic() + MAX_SECONDS
    while part := answer.read1(1 << 20):
        body += part
        if len(body) > MAX_ANSWER:
            raise ImportPayloadError(f"Die Antwort von {url} ist zu gross.")
        if time.monotonic() > until:
            raise ImportPayloadError(f"Die Antwort von {url} dauert zu lange.")
    return bytes(body)


def http_fetch(url, *, etag=None, last_modified=None, timeout=25):
    """Fetch JSON over HTTP(S) with ETag support. Returns (status, payload, headers)."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    req = urllib.request.Request(url, headers=headers)
    try:
        with _opener().open(req, timeout=timeout) as resp:
            raw = _read(resp, url).decode("utf-8")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ImportPayloadError(f"Ungültiges JSON von {url}: {exc}") from exc
            resp_headers = {
                "etag": resp.headers.get("ETag", ""),
                "last_modified": resp.headers.get("Last-Modified", ""),
            }
            return resp.status, data, resp_headers
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return 304, None, {"etag": etag or "", "last_modified": last_modified or ""}
        raise ImportPayloadError(f"HTTP {exc.code} beim Abruf von {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ImportPayloadError(f"Verbindungsfehler beim Abruf von {url}: {exc}") from exc


def _normalize_bfs(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _parse_vote_date(raw):
    text = str(raw or "").strip()
    if len(text) == 8 and text.isdigit():
        return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_timestamp(raw):
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if timezone.is_naive(dt):
        return dt.replace(tzinfo=ZURICH)
    return dt


def _extract_title(vorlage):
    entries = vorlage.get("vorlagenTitel") or []
    by_lang = {item.get("langKey"): (item.get("text") or "").strip() for item in entries if isinstance(item, dict)}
    for lang in ("de", "fr", "it", "rm"):
        if by_lang.get(lang):
            return by_lang[lang]
    return f"Vorlage {vorlage.get('vorlagenId', '')}".strip()


def _parse_int_or_none(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _extract_result(raw, scope, area_name):
    """Extract raw counts from BFS JSON. Percentages are intentionally ignored."""
    if not isinstance(raw, dict):
        return None
    return {
        "scope": scope,
        "area_name": (area_name or "")[:120],
        "counted": bool(raw.get("gebietAusgezaehlt", False)),
        "yes_votes": _parse_int_or_none(raw.get("jaStimmenAbsolut")),
        "no_votes": _parse_int_or_none(raw.get("neinStimmenAbsolut")),
        "valid_votes": _parse_int_or_none(raw.get("gueltigeStimmen")),
        "ballots_cast": _parse_int_or_none(raw.get("eingelegteStimmzettel")),
        "eligible_voters": _parse_int_or_none(raw.get("anzahlStimmberechtigte")),
    }


def _classify_relations(vorlagen, *, is_national):
    """Classify normal, main, counterproposal, and tiebreak proposals."""
    group_counts = Counter()
    for v in vorlagen:
        hv = v.get("hauptvorlagenId")
        if hv is not None:
            group_counts[str(hv)] += 1

    relations = {}
    main_ids = {}
    for v in vorlagen:
        vid = str(v.get("vorlagenId"))
        hv = v.get("hauptvorlagenId")
        art = v.get("vorlagenArtId")
        title_lower = _extract_title(v).lower()

        if is_national and art in (4, 5, 6):
            if art == 4:
                relations[vid] = Proposal.Relation.MAIN
                main_ids[vid] = None
            elif art == 5:
                relations[vid] = Proposal.Relation.COUNTERPROPOSAL
                main_ids[vid] = str(hv) if hv is not None else None
            else:
                relations[vid] = Proposal.Relation.TIEBREAK
                main_ids[vid] = str(hv) if hv is not None else None
        elif hv is not None and group_counts[str(hv)] > 1:
            hv_str = str(hv)
            if "stichfrage" in title_lower:
                relations[vid] = Proposal.Relation.TIEBREAK
                main_ids[vid] = hv_str
            elif vid == hv_str:
                relations[vid] = Proposal.Relation.MAIN
                main_ids[vid] = None
            else:
                relations[vid] = Proposal.Relation.COUNTERPROPOSAL
                main_ids[vid] = hv_str
        else:
            relations[vid] = Proposal.Relation.NORMAL
            main_ids[vid] = None
    return relations, main_ids


def _get_or_create_source(kind):
    source, _ = VoteSource.objects.get_or_create(
        kind=kind,
        defaults={
            "catalogue_url": CKAN_PACKAGES[kind],
            "attribution": BFS_ATTRIBUTION,
            "licence_note": (
                "terms_ask (kommerzielle Nutzung bewilligungspflichtig)"
                if kind == VoteSource.Kind.NATIONAL
                else "terms_by_ask (kommerzielle Nutzung bewilligungspflichtig, Quelle nennen)"
            ),
        },
    )
    return source


def discover_resources(kind, fetcher=http_fetch):
    """Discover JSON vote files from opendata.swiss CKAN catalogue."""
    source = _get_or_create_source(kind)
    url = source.catalogue_url or CKAN_PACKAGES[kind]
    now = timezone.now()
    source.last_checked_at = now
    try:
        status, payload, _headers = fetcher(url)
    except ImportPayloadError as exc:
        source.last_error = str(exc)
        source.save(update_fields=["last_checked_at", "last_error"])
        raise

    if status != 200 or not isinstance(payload, dict) or not payload.get("success"):
        msg = f"Katalogantwort ungültig ({kind})."
        source.last_error = msg
        source.save(update_fields=["last_checked_at", "last_error"])
        raise ImportPayloadError(msg)

    resources = payload.get("result", {}).get("resources", [])
    discovered = []
    licence_note = source.licence_note
    for res in resources:
        if not isinstance(res, dict):
            continue
        fmt = str(res.get("format") or "").upper()
        res_url = str(res.get("url") or "").strip()
        if fmt != "JSON" or not res_url:
            continue
        vote_date = _parse_vote_date(res.get("coverage"))
        if vote_date is None:
            match = DATE_IN_URL_RE.search(res_url)
            if match:
                vote_date = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if vote_date is None:
            continue
        if res.get("rights") and not licence_note:
            licence_note = str(res["rights"])
        discovered.append((vote_date, res_url))

    # Deduplicate by date keeping the first entry reported by CKAN.
    by_date = {}
    for vote_date, res_url in discovered:
        by_date.setdefault(vote_date, res_url)
    sorted_items = sorted(by_date.items(), key=lambda item: item[0], reverse=True)

    source.licence_note = licence_note[:300]
    source.save(update_fields=["last_checked_at", "licence_note"])
    return sorted_items


def _find_commune_in_vorlage(vorlage, target_bfs, *, is_national):
    """Return (canton_dict, commune_dict) matching target_bfs."""
    if is_national:
        for canton in vorlage.get("kantone") or []:
            for commune in canton.get("gemeinden") or []:
                if _normalize_bfs(commune.get("geoLevelnummer")) == target_bfs:
                    return canton, commune
        return None, None
    for commune in vorlage.get("gemeinden") or []:
        if _normalize_bfs(commune.get("geoLevelnummer")) == target_bfs:
            return None, commune
    return None, None


def _quarantine_or_save_proposal(
    *,
    day,
    level,
    external_id,
    defaults,
    results_data,
    validation_errors,
    raw_snapshot,
):
    """Persist valid results atomically, or quarantine implausible data without overwriting good data."""
    with transaction.atomic():
        existing = Proposal.objects.filter(day=day, level=level, external_id=external_id).first()
        if validation_errors:
            reason = " ".join(validation_errors)
            if existing and existing.results.exists():
                existing.validation_error = reason
                existing.quarantined_payload = raw_snapshot
                existing.save(update_fields=["validation_error", "quarantined_payload"])
                return existing, "quarantined"
            if existing:
                for key, value in defaults.items():
                    if key not in ("is_hidden", "hidden_reason", "slug"):
                        setattr(existing, key, value)
                existing.is_plausible = False
                existing.validation_error = reason
                existing.quarantined_payload = raw_snapshot
                existing.save()
                index_object(Proposal, existing.pk)
                return existing, "quarantined"
            proposal = Proposal(
                day=day,
                level=level,
                external_id=external_id,
                is_plausible=False,
                validation_error=reason,
                quarantined_payload=raw_snapshot,
                **defaults,
            )
            proposal.save()
            index_object(Proposal, proposal.pk)
            return proposal, "quarantined"

        if existing:
            for key, value in defaults.items():
                if key not in ("is_hidden", "hidden_reason", "slug"):
                    setattr(existing, key, value)
            existing.is_plausible = True
            existing.validation_error = ""
            existing.quarantined_payload = None
            existing.save()
            proposal = existing
            action = "updated"
        else:
            proposal = Proposal(
                day=day,
                level=level,
                external_id=external_id,
                is_plausible=True,
                validation_error="",
                quarantined_payload=None,
                **defaults,
            )
            proposal.save()
            action = "created"

        for res_data in results_data:
            VoteResult.objects.update_or_create(
                proposal=proposal,
                scope=res_data["scope"],
                defaults={
                    "area_name": res_data["area_name"],
                    "counted": res_data["counted"],
                    "yes_votes": res_data["yes_votes"],
                    "no_votes": res_data["no_votes"],
                    "valid_votes": res_data["valid_votes"],
                    "ballots_cast": res_data["ballots_cast"],
                    "eligible_voters": res_data["eligible_voters"],
                },
            )
        index_object(Proposal, proposal.pk)
        return proposal, action


def _validate_results_list(results_data, *, is_coupled_ballot):
    errors = []
    for res in results_data:
        label = dict(VoteResult.Scope.choices).get(res["scope"], res["scope"])
        errors.extend(
            validate_result_numbers(
                res["yes_votes"],
                res["no_votes"],
                res["valid_votes"],
                res["ballots_cast"],
                res["eligible_voters"],
                is_coupled_ballot=is_coupled_ballot,
                counted=res["counted"],
                label=label,
            )
        )
    return errors


def _link_main_proposals(day, level, main_map, saved_by_ext_id):
    for ext_id, main_ext_id in main_map.items():
        if not main_ext_id:
            continue
        proposal = saved_by_ext_id.get(ext_id)
        main_obj = saved_by_ext_id.get(main_ext_id)
        if proposal and main_obj and proposal.main_proposal_id != main_obj.pk:
            proposal.main_proposal = main_obj
            proposal.save(update_fields=["main_proposal"])


def import_vote_payload(payload, bfs_number, level, source_url=""):
    """Validate and import one national or cantonal BFS JSON payload for a commune."""
    target_bfs = _normalize_bfs(bfs_number)
    if target_bfs is None:
        raise ImportPayloadError(f"Ungültige BFS-Nummer: {bfs_number}")
    if not isinstance(payload, dict):
        raise ImportPayloadError("Antwort ist kein JSON-Objekt.")

    vote_date = _parse_vote_date(payload.get("abstimmtag"))
    if vote_date is None:
        raise ImportPayloadError("Abstimmungsdatum fehlt oder ist ungültig.")
    data_timestamp = _parse_timestamp(payload.get("timestamp"))

    is_national = level == Proposal.Level.NATIONAL
    if is_national:
        schweiz = payload.get("schweiz")
        if not isinstance(schweiz, dict) or not isinstance(schweiz.get("vorlagen"), list):
            raise ImportPayloadError("Unvollständige Bundesdatei: 'schweiz.vorlagen' fehlt.")
        raw_items = [(None, v) for v in schweiz["vorlagen"] if isinstance(v, dict)]
        vorlagen_list = [v for _, v in raw_items]
        relations, main_map = _classify_relations(vorlagen_list, is_national=True)
    else:
        kantone = payload.get("kantone")
        if not isinstance(kantone, list):
            raise ImportPayloadError("Unvollständige Kantonsdatei: 'kantone' fehlt.")
        raw_items = []
        relations = {}
        main_map = {}
        for canton in kantone:
            if not isinstance(canton, dict):
                continue
            c_vorlagen = [v for v in (canton.get("vorlagen") or []) if isinstance(v, dict)]
            # Only classify and import the canton that actually contains this commune.
            if not any(_find_commune_in_vorlage(v, target_bfs, is_national=False)[1] for v in c_vorlagen):
                continue
            c_rel, c_main = _classify_relations(c_vorlagen, is_national=False)
            relations.update(c_rel)
            main_map.update(c_main)
            for v in c_vorlagen:
                raw_items.append((canton, v))

    if not raw_items and is_national:
        raise ImportPayloadError("Bundesdatei enthält keine Vorlagen.")

    stats = {"created": 0, "updated": 0, "quarantined": 0, "skipped": 0}
    if not raw_items:
        # Cantonal file has no proposals for this commune's canton — not an error.
        return None, stats

    day, _ = VoteDay.objects.get_or_create(date=vote_date, defaults={"source": VoteDay.Source.BFS})
    url_field = "source_url_national" if is_national else "source_url_cantonal"
    if source_url and getattr(day, url_field) != source_url:
        setattr(day, url_field, source_url)
        day.save(update_fields=[url_field, "updated_at"])

    saved_by_ext_id = {}
    for canton_obj, vorlage in raw_items:
        ext_id = str(vorlage.get("vorlagenId") or "").strip()
        if not ext_id:
            stats["skipped"] += 1
            continue
        found_canton, commune_obj = _find_commune_in_vorlage(vorlage, target_bfs, is_national=is_national)
        canton_ref = found_canton if is_national else canton_obj
        if commune_obj is None:
            stats["skipped"] += 1
            continue

        relation = relations.get(ext_id, Proposal.Relation.NORMAL)
        is_coupled = relation in (
            Proposal.Relation.MAIN,
            Proposal.Relation.COUNTERPROPOSAL,
            Proposal.Relation.TIEBREAK,
        )
        staende = vorlage.get("staende") if isinstance(vorlage.get("staende"), dict) else {}
        results_data = []

        commune_res = _extract_result(
            commune_obj.get("resultat"), VoteResult.Scope.COMMUNE, commune_obj.get("geoLevelname")
        )
        if commune_res:
            results_data.append(commune_res)

        if canton_ref:
            canton_raw = canton_ref.get("resultat") if is_national else vorlage.get("resultat")
            canton_res = _extract_result(canton_raw, VoteResult.Scope.CANTON, canton_ref.get("geoLevelname"))
            if canton_res:
                results_data.append(canton_res)

        if is_national:
            nat_res = _extract_result(vorlage.get("resultat"), VoteResult.Scope.NATIONAL, "Schweiz")
            if nat_res:
                results_data.append(nat_res)

        validation_errors = _validate_results_list(results_data, is_coupled_ballot=is_coupled)
        defaults = {
            "source": Proposal.Source.BFS,
            "position": int(vorlage.get("reihenfolgeAnzeige") or 0),
            "title": _extract_title(vorlage)[:500],
            "relation": relation,
            "double_majority": bool(vorlage.get("doppeltesMehr", False)) if is_national else False,
            "cantons_yes_whole": staende.get("jaStaendeGanz") if is_national and staende else None,
            "cantons_yes_half": staende.get("jaStaendeHalb") if is_national and staende else None,
            "cantons_no_whole": staende.get("neinStaendeGanz") if is_national and staende else None,
            "cantons_no_half": staende.get("neinStaendeHalb") if is_national and staende else None,
            "overall_accepted": vorlage.get("vorlageAngenommen")
            if isinstance(vorlage.get("vorlageAngenommen"), bool)
            else None,
            "is_final": bool(vorlage.get("vorlageBeendet", False)),
            "is_provisional": vorlage.get("provisorisch") is True,
            "data_timestamp": data_timestamp,
            "is_example": False,
        }
        raw_snapshot = {
            "abstimmtag": payload.get("abstimmtag"),
            "timestamp": payload.get("timestamp"),
            "vorlagenId": ext_id,
            "results": results_data,
        }
        proposal, action = _quarantine_or_save_proposal(
            day=day,
            level=level,
            external_id=ext_id,
            defaults=defaults,
            results_data=results_data,
            validation_errors=validation_errors,
            raw_snapshot=raw_snapshot,
        )
        saved_by_ext_id[ext_id] = proposal
        stats[action] += 1

    _link_main_proposals(day, level, main_map, saved_by_ext_id)
    return day, stats


def _is_day_final_for_level(vote_date, level):
    day = VoteDay.objects.filter(date=vote_date).first()
    if not day:
        return False
    qs = day.proposals.filter(level=level, source=Proposal.Source.BFS)
    return qs.exists() and not qs.filter(Q_NOT_FINAL).exists()


Q_NOT_FINAL = Q(is_final=False) | Q(is_plausible=False)


def sync_votes(
    bfs_number,
    *,
    history=False,
    limit=2,
    target_date=None,
    delay=0.3,
    force=False,
    fetcher=http_fetch,
):
    """Discover vote dates from CKAN and import national + cantonal files."""
    summary = {"created": 0, "updated": 0, "quarantined": 0, "skipped": 0, "not_modified": 0, "errors": []}
    if settings.DEMO_FOLDER:
        return summary
    today = timezone.localdate()

    for source_kind, level in (
        (VoteSource.Kind.NATIONAL, Proposal.Level.NATIONAL),
        (VoteSource.Kind.CANTONAL, Proposal.Level.CANTONAL),
    ):
        source = _get_or_create_source(source_kind)
        try:
            resources = discover_resources(source_kind, fetcher=fetcher)
        except ImportPayloadError as exc:
            summary["errors"].append(f"{source_kind}: {exc}")
            continue

        # Record upcoming vote dates automatically so calendar and Sunday polling need no config.
        for vote_date, res_url in resources:
            if vote_date >= today:
                day, _ = VoteDay.objects.get_or_create(date=vote_date, defaults={"source": VoteDay.Source.BFS})
                url_field = "source_url_national" if level == Proposal.Level.NATIONAL else "source_url_cantonal"
                if not getattr(day, url_field):
                    setattr(day, url_field, res_url)
                    day.save(update_fields=[url_field, "updated_at"])

        if target_date is not None:
            selected = [(d, u) for d, u in resources if d == target_date]
        elif history:
            selected = resources
        else:
            # Prefer dates <= today; upcoming dates are already registered as VoteDays.
            past_or_today = [(d, u) for d, u in resources if d <= today]
            selected = past_or_today[:limit]

        etags = dict(source.etags or {})
        kind_ok = True
        for idx, (vote_date, res_url) in enumerate(selected):
            if not force and history and _is_day_final_for_level(vote_date, level):
                summary["skipped"] += 1
                continue
            if idx > 0 and history and delay > 0:
                time.sleep(delay)
            meta = etags.get(res_url, {}) if not force else {}
            try:
                status, payload, headers = fetcher(
                    res_url,
                    etag=meta.get("etag") or None,
                    last_modified=meta.get("last_modified") or None,
                )
            except ImportPayloadError as exc:
                kind_ok = False
                summary["errors"].append(f"{source_kind} {vote_date}: {exc}")
                logger.warning("Vote fetch failed for %s (%s): %s", vote_date, source_kind, exc)
                continue

            if status == 304:
                summary["not_modified"] += 1
                continue

            try:
                _day, stats = import_vote_payload(payload, bfs_number, level, source_url=res_url)
            except ImportPayloadError as exc:
                kind_ok = False
                summary["errors"].append(f"{source_kind} {vote_date}: {exc}")
                logger.warning("Vote payload rejected for %s (%s): %s", vote_date, source_kind, exc)
                continue

            for key in ("created", "updated", "quarantined", "skipped"):
                summary[key] += stats[key]
            if headers.get("etag") or headers.get("last_modified"):
                etags[res_url] = headers

        source.etags = etags
        source.last_checked_at = timezone.now()
        if kind_ok:
            source.last_success_at = timezone.now()
            source.last_error = ""
        else:
            source.last_error = "; ".join(summary["errors"][-3:])
        source.save(update_fields=["etags", "last_checked_at", "last_success_at", "last_error"])

    return summary
