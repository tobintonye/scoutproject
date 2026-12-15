"""Actions on a lead that also move the weekly funnel.

Pages, the API and the admin call these instead of saving the models
directly, so every funnel step is recorded in one visible place. There are
no Django signals: if you add a new way to change a lead, call one of these.

    add_person(person)                     decision-maker found
    log_message(lead, message)             message or follow-up sent
    save_lead(lead, old_status=...)        discovery call, proposal, won
"""

from scout.models import Lead, LeadEvent

from . import funnel, outreach

# Lead statuses that count as a funnel step.
STATUS_STEPS = {
    Lead.Status.CALL_BOOKED: LeadEvent.Kind.DISCOVERY,
    Lead.Status.PROPOSAL_SENT: LeadEvent.Kind.PROPOSAL,
    Lead.Status.WON: LeadEvent.Kind.WON,
}
# Reaching a later step means the earlier ones happened too.
IMPLIED = {
    LeadEvent.Kind.WON: [LeadEvent.Kind.PROPOSAL, LeadEvent.Kind.DISCOVERY],
    LeadEvent.Kind.PROPOSAL: [LeadEvent.Kind.DISCOVERY],
}


def lead_of(business):
    """The business's lead, or None."""
    try:
        return business.lead
    except Lead.DoesNotExist:
        return None


def add_person(person):
    """Save a new decision-maker (business already set) and count the step."""
    person.save()
    lead = lead_of(person.business)
    if lead:
        funnel.record_research(lead)
        funnel.record(LeadEvent.Kind.DECISION_MAKER, lead=lead)
    return person


def log_message(lead, message):
    """Save a message you sent, update the lead's status and follow-up date, and count the step.

    Run the compliance checks before calling this: it does not check again.
    """
    message.lead = lead
    message.save()
    outreach.after_logged(lead, message)
    funnel.record_research(lead)
    kind = LeadEvent.Kind.FOLLOW_UP if message.is_follow_up else LeadEvent.Kind.MESSAGE
    funnel.record(kind, lead=lead)
    return message


def record_status_change(lead, old_status):
    """Count the funnel step for a new status. Call after the lead is saved."""
    if lead.status == old_status or lead.status not in STATUS_STEPS:
        return
    step = STATUS_STEPS[lead.status]
    funnel.record(step, lead=lead)
    for earlier in IMPLIED.get(step, []):
        funnel.record(earlier, lead=lead)


def save_lead(lead, *, old_status):
    """Save a lead whose fields you changed and count any new funnel step.

    old_status is the status before your change. With a ModelForm, read it
    before binding the form: validation writes the new values onto the lead.
    """
    lead.save()
    record_status_change(lead, old_status)
    return lead


def set_status(lead, status, **fields):
    """Change a lead's status (and any other fields given), save, and count the step."""
    old_status = lead.status
    lead.status = status
    for name, value in fields.items():
        setattr(lead, name, value)
    return save_lead(lead, old_status=old_status)
