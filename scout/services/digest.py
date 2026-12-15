"""The daily email digest: best new opportunities, follow-ups due, upcoming calls and the week's funnel."""

import datetime as dt
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from scout.models import DigestLog, Lead, Opportunity

from . import funnel

log = logging.getLogger("scout.digest")

CLOSED = [Lead.Status.WON, Lead.Status.LOST, Lead.Status.DO_NOT_CONTACT]


def _url(name, *args):
    return settings.SCOUT["SITE_BASE_URL"] + reverse(name, args=args)


def build(now=None):
    """Return a dict with everything the digest shows."""
    cfg = settings.SCOUT
    now = now or timezone.now()
    today = timezone.localdate(now)
    opportunities = list(
        Opportunity.objects.filter(status=Opportunity.Status.NEW, digested_at__isnull=True,
                                   score__gte=cfg["OPPORTUNITY_MIN_SCORE"])
        .order_by("-score", "-posted_at")[: cfg["DIGEST_SIZE"]]
    )
    for opp in opportunities:
        opp.link = _url("scout:opportunity_detail", opp.pk)
    follow_ups = list(Lead.objects.select_related("business").filter(next_follow_up__lte=today).exclude(status__in=CLOSED)[:15])
    for lead in follow_ups:
        lead.link = _url("scout:lead_detail", lead.pk)
    calls = list(Lead.objects.select_related("business").filter(
        discovery_call_at__date__gte=today, discovery_call_at__date__lte=today + dt.timedelta(days=1)
    ).order_by("discovery_call_at"))
    for lead in calls:
        lead.link = _url("scout:lead_detail", lead.pk)
    return {
        "today": today,
        "opportunities": opportunities,
        "follow_ups": follow_ups,
        "calls": calls,
        "week": funnel.week_report(),
        "inbox_link": _url("scout:opportunity_list"),
        "funnel_link": _url("scout:funnel"),
    }


def send(now=None, recipient=None):
    """Send the digest. Returns the DigestLog row (ok=False with an error if it could not be sent)."""
    now = now or timezone.now()
    recipient = recipient or settings.SCOUT["DIGEST_TO"]
    if not recipient:
        return DigestLog.objects.create(recipient="", ok=False, error="Set DIGEST_TO in .env to receive the digest.")
    data = build(now)
    subject = f"Client finder: {len(data['opportunities'])} new opportunities, {len(data['follow_ups'])} follow-ups due"
    text = render_to_string("scout/email/digest.txt", data)
    html = render_to_string("scout/email/digest.html", data)
    message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [recipient])
    message.attach_alternative(html, "text/html")
    try:
        message.send()
    except Exception as exc:
        log.exception("Digest could not be sent")
        return DigestLog.objects.create(recipient=recipient, ok=False, error=f"{type(exc).__name__}: {exc}"[:2000])
    Opportunity.objects.filter(pk__in=[o.pk for o in data["opportunities"]]).update(digested_at=now)
    return DigestLog.objects.create(recipient=recipient, opportunities=len(data["opportunities"]), ok=True)


def due(now=None):
    """True when today's digest has not been sent and it is past DIGEST_HOUR."""
    now = now or timezone.now()
    local = timezone.localtime(now)
    if local.hour < settings.SCOUT["DIGEST_HOUR"] or not settings.SCOUT["DIGEST_TO"]:
        return False
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return not DigestLog.objects.filter(sent_at__gte=start, ok=True).exists()
