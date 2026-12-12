"""Pre-send checks: suppression list, limits and per-country outreach rules.

This is a practical safety net, not legal advice. It blocks the clear
mistakes (opted-out contacts, UK sole traders, scraped addresses for Canada
and Australia, too many follow-ups) and warns about things to confirm.
"""

from dataclasses import dataclass

from django.conf import settings
from django.utils import timezone

from scout.models import Contact, Lead, OutreachMessage, Suppression

from .urls import domain_of, same_site

BLOCK, WARN, INFO = "block", "warn", "info"

GENERIC_LOCAL_PARTS = {
    "info", "hello", "hi", "contact", "contactus", "enquiries", "enquiry", "inquiries", "inquiry",
    "office", "admin", "reception", "mail", "sales", "bookings", "booking", "appointments",
    "team", "support", "help", "general", "frontdesk", "practice", "clinic",
}
EU_COUNTRIES = {
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV",
    "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE",
}


@dataclass
class Check:
    level: str
    message: str


def is_generic_inbox(email):
    local = (email or "").split("@", 1)[0].strip().lower()
    return local in GENERIC_LOCAL_PARTS


def is_suppressed(*values):
    """True when any email or its domain (or any URL's domain) is on the suppression list."""
    keys = set()
    for v in values:
        if not v:
            continue
        v = v.strip().lower()
        if "@" in v and "://" not in v:
            keys.add(v)
        d = domain_of(v)
        if d:
            keys.add(d)
    return bool(keys) and Suppression.objects.filter(value__in=keys).exists()


def can_send(checks):
    return not any(c.level == BLOCK for c in checks)


def evaluate(lead, contact=None, channel="email", is_follow_up=False):
    """Return a list of Check results for sending one message."""
    cfg = settings.SCOUT
    business = lead.business
    checks = []

    if lead.status == Lead.Status.DO_NOT_CONTACT:
        checks.append(Check(BLOCK, "This lead is marked Do not contact."))

    if not cfg["SENDER_NAME"] or not cfg["SENDER_ADDRESS"]:
        checks.append(Check(BLOCK, "Set SENDER_NAME and SENDER_ADDRESS in .env. Every message must say who you are and include a postal address."))

    if channel != "in_person" and contact is None:
        checks.append(Check(BLOCK, "Add a contact (with the page where it was published) before logging outreach."))

    if contact is not None and contact.business_id != business.pk:
        checks.append(Check(BLOCK, "That contact belongs to a different business."))

    if is_suppressed(contact.value if contact else "", business.website):
        checks.append(Check(BLOCK, "This contact or domain is on your suppression list (they opted out)."))

    sent = lead.messages.all()
    if is_follow_up:
        follow_ups = sent.filter(is_follow_up=True).count()
        if not sent.filter(is_follow_up=False).exists():
            checks.append(Check(BLOCK, "Send a first message before a follow-up."))
        if follow_ups >= cfg["MAX_FOLLOW_UPS"]:
            checks.append(Check(BLOCK, f"Already sent {follow_ups} follow-ups. Stop here; the limit is {cfg['MAX_FOLLOW_UPS']}."))
        if sent.filter(replied=True).exists():
            checks.append(Check(WARN, "They have replied. Answer their reply instead of sending a template follow-up."))
    elif sent.filter(is_follow_up=False).exists():
        checks.append(Check(WARN, "A first message was already logged. Use a follow-up instead."))

    today_start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    today_count = OutreachMessage.objects.filter(sent_at__gte=today_start).count()
    if today_count >= cfg["DAILY_SEND_LIMIT"]:
        checks.append(Check(BLOCK, f"Daily limit of {cfg['DAILY_SEND_LIMIT']} messages reached. Keep volume low."))

    if channel == "email" and contact is not None:
        if contact.kind != Contact.Kind.EMAIL:
            checks.append(Check(BLOCK, "Choose an email contact for an email message."))
        checks.extend(_country_rules(business, contact))

    if channel == "whatsapp":
        checks.append(Check(WARN, "Only message a number the business publishes for enquiries. Send once and stop if there is no reply."))
    if channel == "phone" and business.country == "GB":
        checks.append(Check(WARN, "Screen the number against the TPS and CTPS do-not-call registers first."))

    if not cfg["PRIVACY_NOTICE_URL"]:
        checks.append(Check(WARN, "Set PRIVACY_NOTICE_URL in .env so every message links your privacy notice."))

    if not any(c.level in (BLOCK, WARN) for c in checks):
        checks.append(Check(INFO, "No problems found. Keep it personal and short."))
    return checks


def _country_rules(business, contact):
    checks = []
    country = business.country
    own_site = same_site(contact.source_url, business.website) if business.website else False
    named = bool(contact.person_name) or not is_generic_inbox(contact.value)

    if country == "GB":
        if business.company_type in ("sole_trader", "partnership"):
            checks.append(Check(BLOCK, "PECR: sole traders and ordinary partnerships are treated like individuals. Do not email them without prior consent."))
        elif business.company_type == "unknown":
            checks.append(Check(WARN, "PECR: confirm on Companies House that this is a limited company or LLP before emailing."))
        elif business.company_type == "other":
            checks.append(Check(WARN, "PECR: check what kind of organisation this is before emailing."))
        if named:
            checks.append(Check(WARN, "UK GDPR: this is a named person's address. Prefer a generic inbox, and link your privacy notice."))
    elif country == "US":
        checks.append(Check(INFO, "CAN-SPAM: honest subject line, footer marks it as an advertisement, includes your address and opt-out. Honour opt-outs within 10 business days."))
    elif country == "CA":
        if not own_site:
            checks.append(Check(BLOCK, "CASL: implied consent only covers an address the business published itself. The source page is not on their own website."))
        if not contact.basis:
            checks.append(Check(WARN, "CASL: record the basis (e.g. 'published on own contact page, no opt-out notice') for your records."))
        checks.append(Check(WARN, "CASL: the message must relate to the recipient's business role."))
    elif country == "AU":
        if not own_site:
            checks.append(Check(BLOCK, "Spam Act: use only an address the business published itself, collected by hand. Harvested lists are illegal."))
        checks.append(Check(WARN, "Spam Act: inferred consent from a published address is narrow. Make sure the offer clearly relates to their business."))
    elif country == "NG":
        checks.append(Check(WARN, "NDPA: record your legitimate interest assessment in the lead notes, and tell them where you found their details."))
    elif country in EU_COUNTRIES:
        checks.append(Check(WARN, f"{country}: several EU countries require prior consent even for B2B email. Check the national rules before sending."))
    else:
        checks.append(Check(WARN, f"No rules configured for {country or 'this country'}. Check the local law before sending."))
    if not contact.source_url:
        checks.append(Check(BLOCK, "Record the page where this address was published."))
    return checks
