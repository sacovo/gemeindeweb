"""Vote results for AI assistants."""

from django.urls import reverse

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled
from apps.mcp.tools import READ_ONLY_ANNOTATIONS, abs_url, date_arg, envelope, int_arg, render_result

from .models import BFS_ATTRIBUTION, DATASETS, Proposal, VoteDay
from .queries import proposals_for_day, published_proposals_qs


def tool_get_vote_results(request, site, args):
    target_date = date_arg(args, "date")
    year = int_arg(args, "year", None, min_value=1900, max_value=2100) if args.get("year") is not None else None
    limit = int_arg(args, "limit", 10, min_value=1, max_value=20)

    qs = published_proposals_qs().filter(results__isnull=False).distinct().order_by("-day__date", "level", "position")
    if target_date:
        day = VoteDay.objects.filter(date=target_date).first()
        proposals = proposals_for_day(day)[:limit] if day else []
        url_path = day.get_absolute_url() if day else reverse("votes")
    elif year:
        proposals = list(qs.filter(day__date__year=year)[:limit])
        url_path = reverse("votes")
    else:
        latest = VoteDay.objects.filter(proposals__in=qs).order_by("-date").first()
        proposals = proposals_for_day(latest)[:limit] if latest else []
        url_path = latest.get_absolute_url() if latest else reverse("votes")

    items = []
    latest_ts = None
    bfs_levels = {p.level for p in proposals if p.source == Proposal.Source.BFS}
    for p in proposals:
        if p.data_timestamp and (latest_ts is None or p.data_timestamp > latest_ts):
            latest_ts = p.data_timestamp
        scopes = {}
        for scope_key, attr in (
            ("commune", "commune_result"),
            ("canton", "canton_result"),
            ("national", "national_result"),
        ):
            res = getattr(p, attr)
            if res:
                scopes[scope_key] = {
                    "area_name": res.area_name,
                    "counted": res.counted,
                    "yes_votes": res.yes_votes,
                    "no_votes": res.no_votes,
                    "yes_percent": res.yes_percent,
                    "turnout_percent": res.turnout_percent,
                    "outcome": res.outcome_text,
                }
        items.append(
            {
                "date": p.day.date.isoformat(),
                "level": p.get_level_display(),
                "relation": p.get_relation_display(),
                "title": p.display_title,
                "official_title": p.title,
                "is_interim": p.is_interim,
                "outcome": p.outcome_label,
                "origin": p.origin(site) or None,
                "cantons_summary": p.cantons_summary or None,
                "data_timestamp": p.data_timestamp.isoformat() if p.data_timestamp else None,
                "results": scopes,
                "url": abs_url(request, p.get_absolute_url()),
            }
        )

    payload = {"proposals": items}
    if bfs_levels:
        payload["attribution"] = BFS_ATTRIBUTION
        payload["datasets"] = [data for level, data in DATASETS.items() if level in bfs_levels]
    body = envelope(
        request,
        site,
        payload,
        url_path=url_path,
        data_date=latest_ts.date() if latest_ts else None,
    )
    return render_result(body, f"{len(items)} Abstimmungsvorlagen gefunden.")


def _proposal_hit(pk):
    if not is_enabled("votes"):
        return None
    proposal = Proposal.objects.published().select_related("day").filter(pk=pk).first()
    return proposal and {
        "title": proposal.display_title,
        "summary": proposal.origin(SiteConfig.load()),
        "date": proposal.day.date.isoformat(),
        "url": proposal.get_absolute_url(),
    }


TOOLS = [
    {
        "name": "get_vote_results",
        "position": 90,
        "title": "Get vote results",
        "description": (
            "Return published national, cantonal, and municipal vote results for the latest voting day, "
            "a specific ISO date, or a year."
        ),
        "german_summary": "Zeigt veröffentlichte Abstimmungsresultate der Gemeinde.",
        "requires_module": "votes",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Optional voting date in YYYY-MM-DD format."},
                "year": {"type": "integer", "minimum": 1900, "maximum": 2100},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
        "handler": tool_get_vote_results,
    },
]
SEARCH_HITS = {"votes.proposal": _proposal_hit}
