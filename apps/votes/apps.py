from celery.schedules import crontab
from django.apps import AppConfig


class VotesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.votes"
    verbose_name = "Abstimmungsresultate"
    content_models = ["VoteDay", "VoteSource"]
    content_loader = "apps.votes.loading.load_votes"
    assistant = "apps.votes.assistant"
    beat_schedule = {
        "votes-daily": {"task": "apps.votes.tasks.sync_votes_daily", "schedule": crontab(minute=20, hour=6)},
        "votes-sunday": {
            "task": "apps.votes.tasks.poll_vote_sunday",
            "schedule": crontab(minute="*/10", hour="11-20", day_of_week="sun"),
        },
    }
    role_permissions = {
        "kanzlei": [
            "votes.view_voteday",
            "votes.add_voteday",
            "votes.change_voteday",
            "votes.delete_voteday",
            "votes.view_proposal",
            "votes.add_proposal",
            "votes.change_proposal",
            "votes.delete_proposal",
            "votes.view_votesource",
        ],
    }
