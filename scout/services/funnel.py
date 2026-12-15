"""The client acquisition funnel: recording steps and counting them per week.

Steps are recorded once per lead (or per opportunity for research), so the
weekly numbers count businesses, not clicks.
"""

import datetime as dt

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from scout.models import LeadEvent

STEPS = [
    (LeadEvent.Kind.RESEARCHED, "researched"),
    (LeadEvent.Kind.PROBLEM, "problem"),
    (LeadEvent.Kind.DECISION_MAKER, "decision_maker"),
    (LeadEvent.Kind.MESSAGE, "message"),
    (LeadEvent.Kind.FOLLOW_UP, "follow_up"),
    (LeadEvent.Kind.DISCOVERY, "discovery"),
    (LeadEvent.Kind.PROPOSAL, "proposal"),
    (LeadEvent.Kind.WON, "won"),
]
SHORT = {
    "researched": "Researched", "problem": "Problems", "decision_maker": "People", "message": "Messages",
    "follow_up": "Follow-ups", "discovery": "Calls", "proposal": "Proposals", "won": "Won",
}


def record(kind, lead=None, opportunity=None):
    """Record a funnel step unless this lead (or opportunity) already reached it."""
    if lead is None and opportunity is None:
        return None
    exists = LeadEvent.objects.filter(kind=kind)
    if lead is not None:
        exists = exists.filter(lead=lead)
    else:
        exists = exists.filter(opportunity=opportunity, lead__isnull=True)
    if exists.exists():
        return None
    return LeadEvent.objects.create(kind=kind, lead=lead, opportunity=opportunity)


def record_research(lead):
    """A lead was worked on by hand. Also counts its problem as identified if one is known."""
    record(LeadEvent.Kind.RESEARCHED, lead=lead)
    if lead.score > 0 or lead.opportunities.exists():
        record(LeadEvent.Kind.PROBLEM, lead=lead)


def week_start(day=None):
    day = day or timezone.localdate()
    return day - dt.timedelta(days=day.weekday())


def _bounds(start):
    tz = timezone.get_current_timezone()
    begin = timezone.make_aware(dt.datetime.combine(start, dt.time.min), tz)
    return begin, begin + dt.timedelta(days=7)


def counts_for_week(start):
    begin, end = _bounds(start)
    events = LeadEvent.objects.filter(at__gte=begin, at__lt=end)
    result = {}
    for kind, _ in STEPS:
        rows = events.filter(kind=kind)
        result[kind] = rows.filter(lead__isnull=False).values("lead").distinct().count() + rows.filter(
            Q(lead__isnull=True) & Q(opportunity__isnull=False)
        ).count()
    return result


def targets():
    return settings.SCOUT["FUNNEL_TARGETS"]


def week_report(start=None):
    start = start or week_start()
    counts = counts_for_week(start)
    goal = targets()
    rows = []
    for kind, key in STEPS:
        target = goal.get(key, 0)
        done = counts[kind]
        rows.append({
            "kind": kind,
            "key": key,
            "label": LeadEvent.Kind(kind).label,
            "short": SHORT[key],
            "done": done,
            "target": target,
            "percent": min(100, round(done * 100 / target)) if target else 0,
        })
    return {"start": start, "end": start + dt.timedelta(days=6), "rows": rows}


def history(weeks=6):
    current = week_start()
    return [week_report(current - dt.timedelta(weeks=i)) for i in range(weeks)]
