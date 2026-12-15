from django import template

from scout.services.scoring import score_band

register = template.Library()


@register.filter
def band(score):
    return score_band(score or 0)


@register.filter
def priority(points):
    points = points or 0
    if points >= 25:
        return "p-high"
    if points >= 15:
        return "p-mid"
    return ""


@register.filter
def status_badge(status):
    return {
        "won": "ok",
        "replied": "accent",
        "call_booked": "accent",
        "proposal_sent": "accent",
        "do_not_contact": "hot",
        "lost": "",
    }.get(status, "")
