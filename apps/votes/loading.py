from datetime import datetime, time

from django.utils import timezone

from apps.core.loading import switch_on, to_date

from . import snapshot
from .models import Proposal, VoteDay, VoteResult


def load_votes(source):
    rows = source.read("votes")
    if not rows:
        return
    switch_on("votes")
    Proposal.objects.filter(is_example=True).delete()
    VoteDay.objects.filter(is_example=True, proposals=None).delete()
    snapshot.load(source.folder / snapshot.FILE)  # first, so that an invented vote joins a real Sunday
    for row in rows:
        day_date = to_date(row["date"])
        day, _ = VoteDay.objects.get_or_create(
            date=day_date, defaults={"source": VoteDay.Source.DEMO, "is_example": True}
        )
        by_key = {}
        pending_links = []
        for i, p_data in enumerate(row.get("proposals", [])):
            results = p_data.pop("results", [])
            key = p_data.pop("key", f"p-{i}")
            main_key = p_data.pop("main", None)
            ts_raw = p_data.pop("data_timestamp", None)
            proposal = Proposal(
                day=day,
                source=Proposal.Source.DEMO,
                position=i,
                is_example=True,
                data_timestamp=timezone.make_aware(datetime.fromisoformat(ts_raw))
                if ts_raw
                else timezone.make_aware(datetime.combine(day_date, time(16, 30))),
                **p_data,
            )
            proposal.save()
            by_key[key] = proposal
            if main_key:
                pending_links.append((proposal, main_key))
            for r_data in results:
                res = VoteResult(proposal=proposal, **r_data)
                res.full_clean()
                res.save()
        for proposal, main_key in pending_links:
            proposal.main_proposal = by_key[main_key]
            proposal.save(update_fields=["main_proposal"])
