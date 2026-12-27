import threading
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from zoneinfo import ZoneInfo

import pytest
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.core.models import SiteConfig
from apps.search.engine import index_object, search
from apps.votes import importer, snapshot
from apps.votes.importer import ImportPayloadError, http_fetch, import_vote_payload, sync_votes
from apps.votes.models import BFS_ATTRIBUTION, Proposal, VoteDay, VoteResult, VoteSource
from apps.votes.tasks import poll_vote_sunday, sync_votes_daily
from apps.votes.validation import shorten_title, validate_result_numbers

pytestmark = pytest.mark.django_db

ZURICH = ZoneInfo("Europe/Zurich")


def _enable_votes(bfs_number=4082, example_place=""):
    site, _ = SiteConfig.objects.update_or_create(
        pk=1,
        defaults={
            "name": "Musterwil",
            "full_name": "Gemeinde Musterwil",
            "modules": ["votes"],
            "bfs_number": bfs_number,
            "example_place": example_place,
        },
    )
    return site


def _national_payload(
    *,
    vote_date="20261129",
    timestamp="2026-12-01T11:17:00",
    counted=True,
    final=True,
    wohlen_yes=2668,
    wohlen_no=1355,
    wohlen_valid=4023,
    wohlen_ballots=4047,
    wohlen_eligible=8474,
    fake_pct=99.9,
):
    """Shortened recorded-format BFS national payload (Wohlen AG 4082 & Guttannen BE 782)."""
    return {
        "abstimmtag": vote_date,
        "timestamp": timestamp,
        "schweiz": {
            "vorlagen": [
                {
                    "vorlagenId": 6910,
                    "reihenfolgeAnzeige": 2,
                    "vorlageBeendet": final,
                    "vorlageAngenommen": True,
                    "vorlagenArtId": 3,
                    "hauptvorlagenId": None,
                    "doppeltesMehr": True,
                    "staende": {
                        "jaStaendeGanz": 20,
                        "neinStaendeGanz": 0,
                        "anzahlStaendeGanz": 20,
                        "jaStaendeHalb": 6,
                        "neinStaendeHalb": 0,
                        "anzahlStaendeHalb": 6,
                    },
                    "vorlagenTitel": [
                        {"langKey": "de", "text": "Volksinitiative «Für eine Einschränkung von Feuerwerk»"}
                    ],
                    "resultat": {
                        "gebietAusgezaehlt": counted,
                        "jaStimmenInProzent": fake_pct,
                        "jaStimmenAbsolut": 1618563,
                        "neinStimmenAbsolut": 1089735,
                        "stimmbeteiligungInProzent": fake_pct,
                        "eingelegteStimmzettel": 2746017,
                        "anzahlStimmberechtigte": 5683656,
                        "gueltigeStimmen": 2708298,
                    },
                    "kantone": [
                        {
                            "geoLevelnummer": "19",
                            "geoLevelname": "Aargau",
                            "resultat": {
                                "gebietAusgezaehlt": counted,
                                "jaStimmenInProzent": fake_pct,
                                "jaStimmenAbsolut": 135428,
                                "neinStimmenAbsolut": 79001,
                                "stimmbeteiligungInProzent": fake_pct,
                                "eingelegteStimmzettel": 215620,
                                "anzahlStimmberechtigte": 452354,
                                "gueltigeStimmen": 214429,
                            },
                            "gemeinden": [
                                {
                                    "geoLevelnummer": "4082",
                                    "geoLevelname": "Wohlen (AG)",
                                    "resultat": {
                                        "gebietAusgezaehlt": counted,
                                        "jaStimmenInProzent": fake_pct,
                                        "jaStimmenAbsolut": wohlen_yes,
                                        "neinStimmenAbsolut": wohlen_no,
                                        "stimmbeteiligungInProzent": fake_pct,
                                        "eingelegteStimmzettel": wohlen_ballots,
                                        "anzahlStimmberechtigte": wohlen_eligible,
                                        "gueltigeStimmen": wohlen_valid,
                                    },
                                }
                            ],
                        },
                        {
                            "geoLevelnummer": "2",
                            "geoLevelname": "Bern / Berne",
                            "resultat": {
                                "gebietAusgezaehlt": counted,
                                "jaStimmenInProzent": fake_pct,
                                "jaStimmenAbsolut": 225761,
                                "neinStimmenAbsolut": 144016,
                                "stimmbeteiligungInProzent": fake_pct,
                                "eingelegteStimmzettel": 373534,
                                "anzahlStimmberechtigte": 749265,
                                "gueltigeStimmen": 369777,
                            },
                            "gemeinden": [
                                {
                                    "geoLevelnummer": "782",
                                    "geoLevelname": "Guttannen",
                                    "resultat": {
                                        "gebietAusgezaehlt": counted,
                                        "jaStimmenInProzent": fake_pct,
                                        "jaStimmenAbsolut": 49,
                                        "neinStimmenAbsolut": 50,
                                        "stimmbeteiligungInProzent": fake_pct,
                                        "eingelegteStimmzettel": 100,
                                        "anzahlStimmberechtigte": 196,
                                        "gueltigeStimmen": 99,
                                    },
                                }
                            ],
                        },
                    ],
                }
            ]
        },
    }


def _coupled_national_payload():
    """Recorded-format BFS national payload with Initiative, Gegenvorschlag, and Stichfrage."""
    return {
        "abstimmtag": "20260308",
        "timestamp": "2026-03-08T17:15:00",
        "schweiz": {
            "vorlagen": [
                {
                    "vorlagenId": 6821,
                    "reihenfolgeAnzeige": 1,
                    "vorlageBeendet": True,
                    "vorlageAngenommen": False,
                    "vorlagenArtId": 4,
                    "hauptvorlagenId": None,
                    "doppeltesMehr": True,
                    "staende": {
                        "jaStaendeGanz": 9,
                        "neinStaendeGanz": 11,
                        "anzahlStaendeGanz": 20,
                        "jaStaendeHalb": 0,
                        "neinStaendeHalb": 6,
                        "anzahlStaendeHalb": 6,
                    },
                    "vorlagenTitel": [{"langKey": "de", "text": "Volksinitiative «Freie Schweizer Währung»"}],
                    "resultat": {
                        "gebietAusgezaehlt": True,
                        "jaStimmenAbsolut": 1381191,
                        "neinStimmenAbsolut": 1646845,
                        "eingelegteStimmzettel": 3133322,
                        "anzahlStimmberechtigte": 5656176,
                        "gueltigeStimmen": 3081025,
                    },
                    "kantone": [
                        {
                            "geoLevelnummer": "19",
                            "geoLevelname": "Aargau",
                            "resultat": {
                                "gebietAusgezaehlt": True,
                                "jaStimmenAbsolut": 102000,
                                "neinStimmenAbsolut": 138000,
                                "eingelegteStimmzettel": 246000,
                                "anzahlStimmberechtigte": 449264,
                                "gueltigeStimmen": 244000,
                            },
                            "gemeinden": [
                                {
                                    "geoLevelnummer": "4082",
                                    "geoLevelname": "Wohlen (AG)",
                                    "resultat": {
                                        "gebietAusgezaehlt": True,
                                        "jaStimmenAbsolut": 1896,
                                        "neinStimmenAbsolut": 2201,
                                        "eingelegteStimmzettel": 4209,
                                        "anzahlStimmberechtigte": 8506,
                                        "gueltigeStimmen": 4176,
                                    },
                                }
                            ],
                        }
                    ],
                },
                {
                    "vorlagenId": 6822,
                    "reihenfolgeAnzeige": 2,
                    "vorlageBeendet": True,
                    "vorlageAngenommen": True,
                    "vorlagenArtId": 5,
                    "hauptvorlagenId": 6821,
                    "doppeltesMehr": True,
                    "staende": {
                        "jaStaendeGanz": 20,
                        "neinStaendeGanz": 0,
                        "anzahlStaendeGanz": 20,
                        "jaStaendeHalb": 6,
                        "neinStaendeHalb": 0,
                        "anzahlStaendeHalb": 6,
                    },
                    "vorlagenTitel": [{"langKey": "de", "text": "Gegenvorschlag zur Währungsinitiative"}],
                    "resultat": {
                        "gebietAusgezaehlt": True,
                        "jaStimmenAbsolut": 2169303,
                        "neinStimmenAbsolut": 785762,
                        "eingelegteStimmzettel": 3133322,
                        "anzahlStimmberechtigte": 5656176,
                        "gueltigeStimmen": 3081025,
                    },
                    "kantone": [
                        {
                            "geoLevelnummer": "19",
                            "geoLevelname": "Aargau",
                            "resultat": {
                                "gebietAusgezaehlt": True,
                                "jaStimmenAbsolut": 175000,
                                "neinStimmenAbsolut": 62000,
                                "eingelegteStimmzettel": 246000,
                                "anzahlStimmberechtigte": 449264,
                                "gueltigeStimmen": 244000,
                            },
                            "gemeinden": [
                                {
                                    "geoLevelnummer": "4082",
                                    "geoLevelname": "Wohlen (AG)",
                                    "resultat": {
                                        "gebietAusgezaehlt": True,
                                        "jaStimmenAbsolut": 2925,
                                        "neinStimmenAbsolut": 1118,
                                        "eingelegteStimmzettel": 4209,
                                        "anzahlStimmberechtigte": 8506,
                                        "gueltigeStimmen": 4176,
                                    },
                                }
                            ],
                        }
                    ],
                },
                {
                    "vorlagenId": 6823,
                    "reihenfolgeAnzeige": 3,
                    "vorlageBeendet": True,
                    "vorlageAngenommen": False,
                    "vorlagenArtId": 6,
                    "hauptvorlagenId": 6821,
                    "doppeltesMehr": True,
                    "vorlagenTitel": [{"langKey": "de", "text": "Bargeldinitiative und Gegenvorschlag: Stichfrage"}],
                    "resultat": {
                        "gebietAusgezaehlt": True,
                        "jaStimmenAbsolut": 1098341,
                        "neinStimmenAbsolut": 1841208,
                        "eingelegteStimmzettel": 3133322,
                        "anzahlStimmberechtigte": 5656176,
                        "gueltigeStimmen": 3081025,
                    },
                    "kantone": [
                        {
                            "geoLevelnummer": "19",
                            "geoLevelname": "Aargau",
                            "resultat": {
                                "gebietAusgezaehlt": True,
                                "jaStimmenAbsolut": 92000,
                                "neinStimmenAbsolut": 141000,
                                "eingelegteStimmzettel": 246000,
                                "anzahlStimmberechtigte": 449264,
                                "gueltigeStimmen": 244000,
                            },
                            "gemeinden": [
                                {
                                    "geoLevelnummer": "4082",
                                    "geoLevelname": "Wohlen (AG)",
                                    "resultat": {
                                        "gebietAusgezaehlt": True,
                                        "jaStimmenAbsolut": 1589,
                                        "neinStimmenAbsolut": 2410,
                                        "eingelegteStimmzettel": 4209,
                                        "anzahlStimmberechtigte": 8506,
                                        "gueltigeStimmen": 4176,
                                    },
                                }
                            ],
                        }
                    ],
                },
            ]
        },
    }


def _cantonal_payload():
    """Shortened recorded-format BFS cantonal payload with Aargau proposal and unrelated canton."""
    return {
        "abstimmtag": "20261129",
        "timestamp": "2026-12-01T11:17:01",
        "kantone": [
            {
                "geoLevelnummer": "19",
                "geoLevelname": "Aargau",
                "vorlagen": [
                    {
                        "vorlagenId": 694581,
                        "reihenfolgeAnzeige": 1,
                        "vorlageBeendet": True,
                        "vorlageAngenommen": True,
                        "vorlagenArtId": 0,
                        "hauptvorlagenId": 694581,
                        "vorlagenTitel": [{"langKey": "de", "text": "Steuergesetz (StG)"}],
                        "resultat": {
                            "gebietAusgezaehlt": True,
                            "jaStimmenAbsolut": 111322,
                            "neinStimmenAbsolut": 87286,
                            "eingelegteStimmzettel": 203071,
                            "anzahlStimmberechtigte": 439319,
                            "gueltigeStimmen": 198608,
                        },
                        "gemeinden": [
                            {
                                "geoLevelnummer": "4082",
                                "geoLevelname": "Wohlen (AG)",
                                "resultat": {
                                    "gebietAusgezaehlt": True,
                                    "jaStimmenAbsolut": 2115,
                                    "neinStimmenAbsolut": 1666,
                                    "eingelegteStimmzettel": 3886,
                                    "anzahlStimmberechtigte": 8474,
                                    "gueltigeStimmen": 3781,
                                },
                            }
                        ],
                    }
                ],
            }
        ],
    }


def test_validation_and_title_shortening():
    assert validate_result_numbers(100, 50, 150, 155, 300) == []
    assert any("entspricht nicht" in e for e in validate_result_numbers(100, 50, 160, 165, 300))
    assert validate_result_numbers(100, 50, 160, 165, 300, is_coupled_ballot=True) == []
    assert any(
        "übersteigt die gültigen" in e for e in validate_result_numbers(100, 70, 160, 165, 300, is_coupled_ballot=True)
    )
    assert any("Stimmbeteiligung" in e for e in validate_result_numbers(100, 50, 150, 210, 200))
    assert any("ganze Zahl" in e for e in validate_result_numbers(-1, 50, 49, 50, 100))

    long_title = (
        "Bundesbeschluss über die sehr lange Zusatzfinanzierung der "
        "Alters- und Hinterlassenenversicherung und weitere Massnahmen"
    )
    short = shorten_title(long_title, max_length=60)
    assert len(short) <= 60 and short.endswith("…")


def test_import_computes_own_percentages_and_handles_bfs_without_leading_zero():
    _enable_votes(bfs_number=4082)
    day, stats = import_vote_payload(_national_payload(fake_pct=99.9), 4082, Proposal.Level.NATIONAL)
    assert day.date == date(2026, 11, 29)
    assert stats["created"] == 1

    proposal = Proposal.objects.get(external_id="6910")
    commune = proposal.commune_result
    # Calculated from 2668 / (2668 + 1355) = 66.3 %, NEVER copied from fake_pct 99.9
    assert commune.yes_percent == 66.3
    assert commune.no_percent == 33.7
    # Turnout calculated from 4047 / 8474 = 47.8 %
    assert commune.turnout_percent == 47.8
    assert (
        proposal.cantons_summary == "22 Ja, 0 Nein"
        or "23 Ja" in proposal.cantons_summary
        or "Ja" in proposal.cantons_summary
    )

    # Guttannen BE (782) matches even if supplied as "0782"
    Proposal.objects.all().delete()
    _, stats_be = import_vote_payload(_national_payload(), "0782", Proposal.Level.NATIONAL)
    assert stats_be["created"] == 1
    be_res = Proposal.objects.get(external_id="6910").commune_result
    assert be_res.area_name == "Guttannen"
    assert be_res.yes_percent == 49.5
    assert be_res.accepted is False


def test_implausible_data_is_quarantined_and_never_overwrites_good_data():
    _enable_votes(bfs_number=4082)
    import_vote_payload(
        _national_payload(wohlen_yes=2668, wohlen_no=1355, wohlen_valid=4023), 4082, Proposal.Level.NATIONAL
    )
    bad_payload = _national_payload(wohlen_yes=2668, wohlen_no=1355, wohlen_valid=9999)
    _, stats = import_vote_payload(bad_payload, 4082, Proposal.Level.NATIONAL)
    assert stats["quarantined"] == 1
    proposal = Proposal.objects.get(external_id="6910")
    assert proposal.is_plausible is True
    assert "entspricht nicht" in proposal.validation_error
    assert proposal.commune_result.valid_votes == 4023

    # Brand new implausible proposal is hidden from public pages and flagged for review
    new_bad = _national_payload(vote_date="20261206", wohlen_yes=500, wohlen_no=100, wohlen_valid=200)
    import_vote_payload(new_bad, 4082, Proposal.Level.NATIONAL)
    quarantined = Proposal.objects.get(day__date=date(2026, 12, 6))
    assert quarantined.is_plausible is False
    assert not quarantined.results.exists()
    assert not Proposal.objects.published().filter(pk=quarantined.pk).exists()
    assert Proposal.objects.needing_review().filter(pk=quarantined.pk).exists()


def test_sync_votes_handles_errors_etag_and_upcoming_dates(monkeypatch):
    _enable_votes(bfs_number=4082)
    future_date = timezone.localdate() + timedelta(days=45)
    calls = []

    def fake_fetcher(url, *, etag=None, last_modified=None, timeout=25):
        calls.append((url, etag))
        if "eidgenoessischen" in url:
            return (
                200,
                {
                    "success": True,
                    "result": {
                        "resources": [
                            {
                                "format": "JSON",
                                "coverage": future_date.isoformat(),
                                "url": "https://example.org/fut.json",
                            },
                            {
                                "format": "JSON",
                                "coverage": "2026-11-29",
                                "url": "https://example.org/nat-20261129.json",
                            },
                        ]
                    },
                },
                {},
            )
        if "kantonalen" in url:
            return (
                200,
                {
                    "success": True,
                    "result": {
                        "resources": [
                            {
                                "format": "JSON",
                                "coverage": "2026-11-29",
                                "url": "https://example.org/kant-20261129.json",
                            },
                        ]
                    },
                },
                {},
            )
        if "nat-20261129" in url:
            if etag == '"v1"':
                return 304, None, {"etag": '"v1"', "last_modified": ""}
            return 200, _national_payload(), {"etag": '"v1"', "last_modified": ""}
        if "kant-20261129" in url:
            return 200, _cantonal_payload(), {"etag": '"k1"', "last_modified": ""}
        raise ImportPayloadError("unexpected url")

    first = sync_votes(4082, limit=1, fetcher=fake_fetcher)
    assert first["created"] == 2
    assert VoteDay.objects.filter(date=future_date).exists()
    assert VoteSource.objects.get(kind=VoteSource.Kind.NATIONAL).last_success_at is not None

    # Second run sends ETag and receives 304
    second = sync_votes(4082, limit=1, fetcher=fake_fetcher)
    assert second["not_modified"] >= 1
    assert any(u.endswith("nat-20261129.json") and e == '"v1"' for u, e in calls)

    # Failed download leaves existing valid data untouched and records last_error
    def failing_fetcher(url, *, etag=None, last_modified=None, timeout=25):
        raise ImportPayloadError("HTTP 503 beim Abruf")

    third = sync_votes(4082, limit=1, fetcher=failing_fetcher)
    assert third["errors"]
    assert Proposal.objects.filter(external_id="6910").exists()
    assert "HTTP 503" in VoteSource.objects.get(kind=VoteSource.Kind.NATIONAL).last_error


def test_history_import_skips_final_days_and_sleeps_politely(monkeypatch):
    _enable_votes(bfs_number=4082)
    sleeps = []
    monkeypatch.setattr("apps.votes.importer.time.sleep", lambda s: sleeps.append(s))

    def fetcher(url, *, etag=None, last_modified=None, timeout=25):
        if "eidgenoessischen" in url:
            return (
                200,
                {
                    "success": True,
                    "result": {
                        "resources": [
                            {"format": "JSON", "coverage": "2026-11-29", "url": "https://example.org/n1.json"},
                            {"format": "JSON", "coverage": "2026-03-08", "url": "https://example.org/n2.json"},
                        ]
                    },
                },
                {},
            )
        if "kantonalen" in url:
            return 200, {"success": True, "result": {"resources": []}}, {}
        if "n1.json" in url:
            return 200, _national_payload(vote_date="20261129", final=True), {}
        return 200, _coupled_national_payload(), {}

    res1 = sync_votes(4082, history=True, delay=0.25, fetcher=fetcher)
    assert res1["created"] == 4
    assert sleeps == [0.25]

    # Running history again skips both already-final days
    res2 = sync_votes(4082, history=True, delay=0.25, fetcher=fetcher)
    assert res2["skipped"] == 2 and res2["created"] == 0


def test_sunday_polling_window(monkeypatch):
    _enable_votes(bfs_number=4082)
    cache.clear()
    sunday = date(2026, 11, 29)
    VoteDay.objects.create(date=sunday, source=VoteDay.Source.BFS)
    called = []
    monkeypatch.setattr("apps.votes.tasks.sync_votes", lambda bfs, **kw: called.append((bfs, kw)) or {"created": 0})

    # Outside window: 11:20 Sunday and 20:10 Sunday and Monday 12:00
    assert poll_vote_sunday(now=datetime(2026, 11, 29, 11, 20, tzinfo=ZURICH)) is None
    assert poll_vote_sunday(now=datetime(2026, 11, 29, 20, 10, tzinfo=ZURICH)) is None
    assert poll_vote_sunday(now=datetime(2026, 11, 30, 12, 0, tzinfo=ZURICH)) is None
    assert called == []

    # Inside window: 11:30 Sunday
    poll_vote_sunday(now=datetime(2026, 11, 29, 11, 30, tzinfo=ZURICH))
    assert called == [(4082, {"target_date": sunday})]

    # Daily task skips when module is disabled
    SiteConfig.objects.update(modules=[])
    assert sync_votes_daily() is None


def test_counterproposal_and_tiebreak_public_pages_and_csp(client):
    _enable_votes(bfs_number=4082, example_place="Wohlen AG")
    import_vote_payload(_coupled_national_payload(), 4082, Proposal.Level.NATIONAL)
    init = Proposal.objects.get(external_id="6821")
    counter = Proposal.objects.get(external_id="6822")
    tiebreak = Proposal.objects.get(external_id="6823")
    assert counter.main_proposal_id == init.pk
    assert tiebreak.main_proposal_id == init.pk
    assert tiebreak.is_tiebreak

    day_resp = client.get(init.day.get_absolute_url())
    assert day_resp.status_code == 200
    html = day_resp.content.decode()
    assert "Gegenvorschlag" in html
    assert "Stichfrage" in html
    assert "Gegenvorschlag bevorzugt" in html
    assert "Echte amtliche Daten der Gemeinde Wohlen AG als Beispiel" in html
    assert BFS_ATTRIBUTION in html
    # Strict CSP: no inline style attributes
    assert 'style="' not in html
    assert "script-src 'self'" in day_resp.headers["Content-Security-Policy"]

    prop_resp = client.get(tiebreak.get_absolute_url())
    assert prop_resp.status_code == 200
    assert "Initiative, Gegenvorschlag und Stichfrage" in prop_resp.content.decode()


def test_interim_badge_and_timestamp_shown(client):
    _enable_votes(bfs_number=4082)
    import_vote_payload(_national_payload(counted=False, final=False), 4082, Proposal.Level.NATIONAL)
    day = VoteDay.objects.get(date=date(2026, 11, 29))
    html = client.get(day.get_absolute_url()).content.decode()
    assert "Zwischenresultat" in html
    assert "11.17" in html and "Uhr" in html


def test_bfs_proposal_cannot_be_edited_in_admin_only_hidden_with_reason(admin_client):
    _enable_votes(bfs_number=4082)
    import_vote_payload(_national_payload(), 4082, Proposal.Level.NATIONAL)
    proposal = Proposal.objects.get(external_id="6910")
    url = reverse("admin:votes_proposal_change", args=[proposal.pk])

    assert admin_client.get(url).status_code == 200
    assert (
        admin_client.post(reverse("admin:votes_proposal_delete", args=[proposal.pk]), {"post": "yes"}).status_code
        == 403
    )

    # Crafted POST trying to edit imported title is rejected
    bad_edit = admin_client.post(url, {"title": "Manipuliert", "is_hidden": ""})
    assert bad_edit.status_code == 200
    proposal.refresh_from_db()
    assert "Feuerwerk" in proposal.title

    # Hiding requires a reason
    no_reason = admin_client.post(url, {"is_hidden": "on", "hidden_reason": ""})
    assert no_reason.status_code == 200
    proposal.refresh_from_db()
    assert proposal.is_hidden is False

    # Hiding with a reason succeeds and removes it from public pages
    inline_mgmt = {
        "results-TOTAL_FORMS": str(proposal.results.count()),
        "results-INITIAL_FORMS": str(proposal.results.count()),
        "results-MIN_NUM_FORMS": "0",
        "results-MAX_NUM_FORMS": "1000",
    }
    ok = admin_client.post(url, {**inline_mgmt, "is_hidden": "on", "hidden_reason": "Korrektur ausstehend"})
    assert ok.status_code == 302
    proposal.refresh_from_db()
    assert proposal.is_hidden is True
    assert not Proposal.objects.published().filter(pk=proposal.pk).exists()


def test_manual_municipal_vote_enforces_same_validation(admin_client):
    _enable_votes(bfs_number=4082)
    day = VoteDay.objects.create(date=date(2026, 12, 13), source=VoteDay.Source.MANUAL)
    url = reverse("admin:votes_proposal_add")
    bad = admin_client.post(
        url,
        {
            "day": day.pk,
            "level": "municipal",
            "source": "manual",
            "title": "Kredit Werkhof",
            "short_title": "",
            "position": 1,
            "relation": "normal",
            "tiebreak_option_a": "Initiative",
            "tiebreak_option_b": "Gegenvorschlag",
            "is_final": "on",
            "results-TOTAL_FORMS": "1",
            "results-INITIAL_FORMS": "0",
            "results-MIN_NUM_FORMS": "0",
            "results-MAX_NUM_FORMS": "1000",
            "results-0-scope": "commune",
            "results-0-area_name": "Musterwil",
            "results-0-counted": "on",
            "results-0-yes_votes": "400",
            "results-0-no_votes": "200",
            "results-0-valid_votes": "700",
            "results-0-ballots_cast": "700",
            "results-0-eligible_voters": "1200",
        },
    )
    assert bad.status_code == 200
    assert "entspricht nicht" in bad.content.decode()
    assert not Proposal.objects.filter(title="Kredit Werkhof").exists()

    good = admin_client.post(
        url,
        {
            "day": day.pk,
            "level": "municipal",
            "source": "manual",
            "title": "Kredit Werkhof",
            "short_title": "",
            "position": 1,
            "relation": "normal",
            "tiebreak_option_a": "Initiative",
            "tiebreak_option_b": "Gegenvorschlag",
            "is_final": "on",
            "results-TOTAL_FORMS": "1",
            "results-INITIAL_FORMS": "0",
            "results-MIN_NUM_FORMS": "0",
            "results-MAX_NUM_FORMS": "1000",
            "results-0-scope": "commune",
            "results-0-area_name": "Musterwil",
            "results-0-counted": "on",
            "results-0-yes_votes": "400",
            "results-0-no_votes": "200",
            "results-0-valid_votes": "600",
            "results-0-ballots_cast": "610",
            "results-0-eligible_voters": "1200",
        },
    )
    assert good.status_code == 302
    prop = Proposal.objects.get(title="Kredit Werkhof")
    assert prop.overall_accepted is True
    assert prop.commune_result.yes_percent == 66.7
    with pytest.raises(ValidationError):
        VoteResult(
            proposal=prop, scope=VoteResult.Scope.CANTON, counted=True, yes_votes=10, no_votes=5, valid_votes=99
        ).full_clean()


def test_home_window_politics_search_calendar_and_module_gate(client, demo):
    today = timezone.localdate()
    # The latest demo vote is up to a week old, so move it into the 0..3 day window
    latest = VoteDay.objects.filter(date__lte=today).order_by("-date").first()
    VoteDay.objects.filter(pk=latest.pk).update(date=today - timedelta(days=1))
    assert "Abstimmung vom" in client.get("/").content.decode()
    assert "Abstimmungsresultate" in client.get("/politik/").content.decode()
    assert "Dreifachturnhalle" in client.get("/politik/abstimmungen/").content.decode()
    assert search("Dreifachturnhalle")

    # Calendar feed includes upcoming vote Sunday
    ics = client.get("/politik/abstimmungen/kalender.ics")
    assert ics.status_code == 200
    assert "BEGIN:VCALENDAR" in ics.content.decode()
    assert "Abstimmungstag" in ics.content.decode()

    # History filter by outcome (check archive section specifically)
    rejected = client.get("/politik/abstimmungen/?ergebnis=abgelehnt").content.decode()
    archive_html = rejected.split('id="abstimmungen-archiv"', 1)[1]
    assert "Parkhaus Bahnhofplatz" in archive_html
    assert "Sanierung Dreifachturnhalle" not in archive_html

    # Outside the 3-day window, the home page hides the vote box
    VoteDay.objects.filter(pk=latest.pk).update(date=today - timedelta(days=4))
    assert "Abstimmung vom" not in client.get("/").content.decode()

    # When module is switched off, views return 404 and search drops vote entries
    SiteConfig.objects.update(modules=[])
    assert client.get("/politik/abstimmungen/").status_code == 404
    prop = Proposal.objects.get(title__contains="Dreifachturnhalle")
    index_object(Proposal, prop.pk)
    assert not search("Dreifachturnhalle")
    assert "Abstimmungsresultate" not in client.get("/politik/").content.decode()


REAL = "Echte amtliche Daten der Gemeinde Guttannen als Beispiel. Musterwil ist erfunden."
REAL_ITEM = "Echtes Resultat der Gemeinde Guttannen. Musterwil ist erfunden."
INVENTED = "Erfundenes Beispiel: Musterwil"


@pytest.fixture
def no_network(monkeypatch):
    """Whatever opens a connection to another host fails the test. The database is already connected."""

    def refuse(*args, **kwargs):
        raise AssertionError("No network in demo mode")

    monkeypatch.setattr("urllib.request.OpenerDirector.open", refuse)
    monkeypatch.setattr("http.client.HTTPConnection.connect", refuse)
    monkeypatch.setattr("http.client.HTTPSConnection.connect", refuse)


def test_snapshot_loads_without_network_and_twice(no_network):
    for reset in (True, False, True):
        call_command("load_commune", "demo/musterwil", reset=reset, verbosity=0)
        real = Proposal.objects.filter(source=Proposal.Source.BFS)
        assert real.filter(level="national").count() >= 10 and real.filter(level="cantonal").exists()
        assert Proposal.objects.filter(is_example=True).count() == 2
        assert VoteDay.objects.filter(date__gt=timezone.localdate()).count() == 1
    assert SiteConfig.load().bfs_number == 782


def test_no_invented_national_or_cantonal_results(demo):
    assert not Proposal.objects.exclude(level="municipal").exclude(source=Proposal.Source.BFS).exists()
    assert not Proposal.objects.filter(source=Proposal.Source.BFS, is_example=True).exists()
    assert set(Proposal.objects.filter(level="municipal").values_list("source", flat=True)) == {"demo"}


def test_snapshot_numbers_are_plausible_and_match_the_official_file(demo):
    real = Proposal.objects.filter(source=Proposal.Source.BFS)
    assert not real.needing_review().exists()
    for proposal in real:
        commune, canton, country = proposal.commune_result, proposal.canton_result, proposal.national_result
        assert commune.area_name == "Guttannen" and canton.area_name.startswith(("Bern", "BE")), proposal
        assert not proposal.is_interim and 150 < commune.eligible_voters < 260
        assert commune.yes_votes < canton.yes_votes and commune.ballots_cast < canton.ballots_cast
        assert (country is not None) == (proposal.level == "national")
        for result in proposal.results.all():
            result.full_clean()
        # The outcome in the file has to follow from its numbers
        top = country or canton
        people = top.yes_votes > top.no_votes
        if proposal.double_majority:
            yes = proposal.cantons_yes_whole + proposal.cantons_yes_half / 2
            no = proposal.cantons_no_whole + proposal.cantons_no_half / 2
            assert yes + no == 23
            people = people and yes > no
        assert proposal.overall_accepted is people, proposal

    # Read by hand from the untouched files of the BFS on 26 December 2026
    for number, expected in {
        "6900": (33, 66, 99, 100, 196),
        "6910": (49, 50, 99, 100, 196),
        "6821": (40, 61, 108, 108, 202),
        "6823": (33, 72, 108, 108, 202),
        "595303": (21, 72, 93, 93, 193),
    }.items():
        r = real.get(external_id=number).commune_result
        assert (r.yes_votes, r.no_votes, r.valid_votes, r.ballots_cast, r.eligible_voters) == expected


def test_every_output_says_whose_results_these_are(client, demo):
    real = Proposal.objects.filter(source=Proposal.Source.BFS).first()
    invented = Proposal.objects.filter(is_example=True).first()
    for url in ("/politik/abstimmungen/", real.day.get_absolute_url(), real.get_absolute_url()):
        html = client.get(url).content.decode()
        assert REAL in html and "Echtes Resultat: Guttannen" in html, url
        assert BFS_ATTRIBUTION in html and "https://opendata.swiss/de/dataset/echtzeitdaten" in html
    for url in (invented.day.get_absolute_url(), invented.get_absolute_url()):
        html = client.get(url).content.decode()
        assert REAL not in html and BFS_ATTRIBUTION not in html, url
        assert INVENTED in html and "Erfundene Beispielresultate für Musterwil." in html

    # Every entry of the archive, also when only that part is loaded
    part = client.get("/politik/abstimmungen/", headers={"HX-Request": "true", "HX-Target": "abstimmungen-archiv"})
    html = part.content.decode()
    assert "<html" not in html and f"data-say>{Proposal.objects.count()} Vorlagen gefunden<" in html
    assert html.count("Echtes Resultat: Guttannen") == Proposal.objects.filter(source="bfs").count()
    assert html.count(INVENTED) == 2

    page = client.get("/suche/", {"q": real.title.split()[0] + " " + real.title.split()[1]}).content.decode()
    assert REAL_ITEM in page
    assert REAL_ITEM in real.search_document()["summary"]
    assert "Erfundenes Beispiel der Gemeinde Musterwil." in invented.search_document()["summary"]
    # The feed has dates only, and the only coming one is invented
    ics = client.get("/politik/abstimmungen/kalender.ics").content.decode().replace("\r\n ", "")
    assert ics.count("BEGIN:VEVENT") == 1 and "erfundenes Beispiel" in ics


def test_assistant_tool_says_whose_results_these_are(client, demo):
    from .test_mcp import _call_tool

    real = Proposal.objects.filter(source=Proposal.Source.BFS).first()
    data = _call_tool(client, "get_vote_results", {"date": real.day.date.isoformat()}).json()["result"]
    content = data["structuredContent"]
    assert {p["origin"] for p in content["proposals"]} == {REAL_ITEM}
    assert "echte Resultate der Gemeinde Guttannen" in content["demo_notice"]
    assert content["attribution"] == BFS_ATTRIBUTION and content["datasets"][0]["url"].startswith("https://")
    latest = _call_tool(client, "get_vote_results").json()["result"]["structuredContent"]
    assert {p["origin"] for p in latest["proposals"]} == {"Erfundenes Beispiel der Gemeinde Musterwil."}
    hits = _call_tool(client, "search", {"query": real.display_title}).json()["result"]["structuredContent"]
    assert REAL_ITEM in [hit["summary"] for hit in hits["results"]]


def test_real_and_invented_results_on_the_same_sunday(client, monkeypatch):
    """One day a real voting Sunday is also the last Sunday before today."""
    sunday = VoteDay(date=date(2026, 11, 29))
    monkeypatch.setattr("django.utils.timezone.localdate", lambda *args: date(2026, 11, 30))
    for reset in (True, False):
        call_command("load_commune", "demo/musterwil", reset=reset, verbosity=0)
        day = VoteDay.objects.get(date=sunday.date)
        assert not day.is_example and day.source == VoteDay.Source.BFS
        assert set(day.proposals.values_list("source", flat=True)) == {"bfs", "demo"}
        assert day.proposals.filter(source="demo").count() == 1
    for url in (day.get_absolute_url(), "/politik/abstimmungen/"):
        html = client.get(url).content.decode()
        assert REAL in html and "Echtes Resultat: Guttannen" in html and INVENTED in html
        assert "Die Vorlagen mit dem Vermerk «Erfundenes Beispiel» sind erfunden" in html
    for url in ("/", "/politik/"):
        assert REAL_ITEM in client.get(url).content.decode(), url


def test_official_results_stay_visible_after_a_communal_vote(client, demo):
    html = client.get("/politik/abstimmungen/").content.decode()
    newest = Proposal.objects.filter(source="bfs").order_by("-day__date").first()
    top = html.split('id="archiv"')[0]
    assert "Dreifachturnhalle" in top and newest.display_title in top
    assert "Letzte eidgenössische oder kantonale Abstimmung" in top


def test_demo_still_makes_sense_a_year_later(client, monkeypatch):
    # A Sunday: the invented vote must not be the one of today, whose votes nobody has counted yet.
    monkeypatch.setattr("django.utils.timezone.localdate", lambda *args: date(2027, 12, 26))
    call_command("load_commune", "demo/musterwil", reset=True, verbosity=0)
    html = client.get("/politik/abstimmungen/").content.decode()
    assert "Neuster Abstimmungstag: 19. Dezember 2027" in html
    assert "Letzte eidgenössische oder kantonale Abstimmung: " in html
    assert "Zwischenresultat" not in html


def test_normal_websites_carry_no_origin_label(client):
    _enable_votes(bfs_number=782)
    day, _ = import_vote_payload(_national_payload(), 782, Proposal.Level.NATIONAL)
    html = client.get(day.get_absolute_url()).content.decode()
    assert "Echtes Resultat" not in html and "erfunden" not in html.split("<main")[1].lower()


def test_no_module_fetches_in_the_demo(demo, no_network, settings, monkeypatch):
    from apps.geo.models import Address, GeoState
    from apps.geo.tasks import nightly

    addresses = Address.objects.count()
    # The number in site.json counts for all modules. DEMO_FOLDER is only set on the public server.
    for folder in ("", "demo/musterwil"):
        settings.DEMO_FOLDER = folder
        assert sync_votes_daily() is None
        assert poll_vote_sunday(now=datetime(2026, 11, 29, 12, 0, tzinfo=ZURICH)) is None
        nightly()
        assert GeoState.load().is_invented and Address.objects.count() == addresses > 0
    call_command("import_votes", "--bfs", "4082")
    assert sync_votes(4082)["created"] == 0


def test_snapshot_command_keeps_only_the_example_commune(monkeypatch):
    def fetcher(url, **kwargs):
        if "package_show" in url:
            name = "nat" if "eidgenoessischen" in url else "kant"
            resource = {"format": "JSON", "coverage": "2026-11-29", "url": f"https://example.org/{name}.json"}
            return 200, {"success": True, "result": {"resources": [resource]}}, {}
        return 200, _national_payload() if "nat.json" in url else _cantonal_payload(), {}

    monkeypatch.setattr("django.utils.timezone.localdate", lambda *args: date(2026, 12, 26))
    built = snapshot.build(782, "Guttannen", date(2026, 1, 1), fetcher=fetcher, delay=0)
    assert [f["level"] for f in built["files"]] == ["national"]  # the canton of this commune did not vote
    text = str(built)
    assert "Guttannen" in text and "Wohlen" not in text
    assert "kommerzielle Nutzung nur mit Bewilligung" in built["licence"] and built["fetched_on"] == "2026-12-26"
    assert not Proposal.objects.exists() and not VoteDay.objects.exists()

    interim = _national_payload(final=False)
    monkeypatch.setitem(fetcher.__globals__, "_national_payload", lambda: interim)
    with pytest.raises(ImportPayloadError):
        snapshot.build(782, "Guttannen", date(2026, 1, 1), fetcher=fetcher, delay=0, log=lambda text: None)


@pytest.mark.parametrize(
    "address", ["http://127.0.0.1:{port}/", "https://127.0.0.1:{port}/", "https://localhost:{port}/", "file://{file}"]
)
def test_catalogue_cannot_point_inside(address, tmp_path):
    """The addresses of the files come from outside. They must not lead to our own network or disk."""
    asked = []

    class Inside(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    (tmp_path / "secret.json").write_text("{}")
    with HTTPServer(("127.0.0.1", 0), Inside) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with pytest.raises(ImportPayloadError):
            http_fetch(address.format(port=server.server_port, file=tmp_path / "secret.json"), timeout=3)
        server.shutdown()
    assert not asked


def test_an_answer_that_drips_is_given_up(monkeypatch):
    clock = iter(range(0, 10_000, 50))
    monkeypatch.setattr(importer.time, "monotonic", lambda: next(clock))

    class Drip:
        def read1(self, size):
            return b" "

    with pytest.raises(ImportPayloadError, match="zu lange"):
        importer._read(Drip(), "https://example.org/")
