"""Render message templates for a lead and build the required footer.

The app never sends email itself. You copy the message (or open it in your
mail app with the mailto link), send it from your own mailbox, then log it.
"""

import datetime as dt
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone

DEFAULT_TEMPLATES = [
    {
        "name": "First email: website issue",
        "is_follow_up": False,
        "subject": "{top_finding} on {business_name}'s website",
        "body": (
            "Hi team at {business_name},\n\n"
            "I was looking at businesses in {city} and noticed an issue on your website: "
            "{top_finding_detail}\n\n"
            "I put this and {other_count} other point(s) into a short, free check here:\n{audit_link}\n\n"
            "Happy to send the exact steps for whoever looks after your site, no charge.\n\n"
            "{sender_name}"
        ),
    },
    {
        "name": "First email: no website",
        "is_follow_up": False,
        "subject": "Quick question about {business_name}",
        "body": (
            "Hi team at {business_name},\n\n"
            "I found {business_name} on the map while looking at businesses in {city}, but could not "
            "find a website. Most customers now check a business online before they call or visit.\n\n"
            "If it would help, I can sketch a simple one-page site for you to look at, free, so you "
            "can decide whether it is worth doing.\n\n"
            "{sender_name}"
        ),
    },
    {
        "name": "Follow-up",
        "is_follow_up": True,
        "subject": "Re: {business_name}'s website",
        "body": (
            "Hi again,\n\n"
            "Just checking you saw my note about {top_finding_lower}. The free check is still here: "
            "{audit_link}\n\n"
            "If now is not a good time, no problem at all.\n\n"
            "{sender_name}"
        ),
    },
]


class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def audit_link(lead):
    return settings.SCOUT["SITE_BASE_URL"] + lead.audit_path


def context_for(lead):
    business = lead.business
    run = lead.latest_run
    findings = list(run.findings.all()) if run else []
    top = findings[0] if findings else None
    cfg = settings.SCOUT
    return {
        "business_name": business.name,
        "city": business.city or "your area",
        "top_finding": top.title if top else "A few quick wins",
        "top_finding_lower": (top.title[0].lower() + top.title[1:]) if top else "a few quick wins",
        "top_finding_detail": (top.detail or top.title) if top else "",
        "finding_count": len(findings),
        "other_count": max(len(findings) - 1, 0),
        "audit_link": audit_link(lead),
        "sender_name": cfg["SENDER_NAME"] or "{sender_name}",
        "website": business.website,
    }


def footer(country):
    cfg = settings.SCOUT
    lines = ["--"]
    who = cfg["SENDER_NAME"]
    if cfg["SENDER_BUSINESS"]:
        who = f"{who}, {cfg['SENDER_BUSINESS']}" if who else cfg["SENDER_BUSINESS"]
    for value in (who, cfg["SENDER_WEBSITE"], cfg["SENDER_ADDRESS"]):
        if value:
            lines.append(value)
    if (country or "").upper() == "US":
        lines.append("This email is a one-off business proposal (advertisement).")
    if cfg["PRIVACY_NOTICE_URL"]:
        lines.append(f"How I handle your details: {cfg['PRIVACY_NOTICE_URL']}")
    lines.append(cfg["OPT_OUT_LINE"])
    return "\n".join(lines)


def render(template, lead):
    """Return (subject, body) with the footer appended."""
    ctx = _SafeDict(context_for(lead))
    subject = template.subject.format_map(ctx)
    body = template.body.format_map(ctx).rstrip() + "\n\n" + footer(lead.business.country)
    return subject, body


def mailto(address, subject, body):
    return f"mailto:{quote(address)}?subject={quote(subject)}&body={quote(body)}"


def after_logged(lead, message):
    """Update the lead after a message is logged: status and next follow-up date."""
    from scout.models import Lead

    if lead.status in (Lead.Status.NEW, Lead.Status.AUDITED):
        lead.status = Lead.Status.CONTACTED
    follow_ups = lead.messages.filter(is_follow_up=True).count()
    if lead.status == Lead.Status.CONTACTED and follow_ups < settings.SCOUT["MAX_FOLLOW_UPS"]:
        lead.next_follow_up = timezone.localdate() + dt.timedelta(days=7)
    else:
        lead.next_follow_up = None
    lead.save()
