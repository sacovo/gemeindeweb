from django.db import IntegrityError, models
from django.db.models import F
from django.utils import timezone


class ToolCallStat(models.Model):
    """Daily call counter per MCP tool. Never stores questions, arguments, or addresses."""

    date = models.DateField("Datum", db_index=True)
    tool = models.CharField("Werkzeug", max_length=64)
    count = models.PositiveIntegerField("Aufrufe", default=0)

    class Meta:
        ordering = ["-date", "tool"]
        verbose_name = "KI-Aufrufstatistik"
        verbose_name_plural = "KI-Aufrufstatistik"
        constraints = [
            models.UniqueConstraint(fields=["date", "tool"], name="unique_mcp_stat_date_tool"),
        ]

    def __str__(self):
        return f"{self.date:%d.%m.%Y} {self.tool}: {self.count}"


def record_tool_call(tool_name, day=None):
    """Atomically increment the daily call count for a single tool."""
    day = day or timezone.localdate()
    name = (tool_name or "")[:64]
    updated = ToolCallStat.objects.filter(date=day, tool=name).update(count=F("count") + 1)
    if updated:
        return
    try:
        ToolCallStat.objects.create(date=day, tool=name, count=1)
    except IntegrityError:
        ToolCallStat.objects.filter(date=day, tool=name).update(count=F("count") + 1)
