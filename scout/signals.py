"""Record funnel steps automatically as you work."""

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from scout.models import Lead, LeadEvent, OutreachMessage, Person
from scout.services import funnel

STATUS_STEPS = {
    Lead.Status.CALL_BOOKED: LeadEvent.Kind.DISCOVERY,
    Lead.Status.PROPOSAL_SENT: LeadEvent.Kind.PROPOSAL,
    Lead.Status.WON: LeadEvent.Kind.WON,
}
# Reaching a later stage implies the earlier ones happened.
IMPLIED = {
    LeadEvent.Kind.WON: [LeadEvent.Kind.PROPOSAL, LeadEvent.Kind.DISCOVERY],
    LeadEvent.Kind.PROPOSAL: [LeadEvent.Kind.DISCOVERY],
}


@receiver(pre_save, sender=Lead)
def remember_old_status(sender, instance, **kwargs):
    instance._old_status = (
        Lead.objects.filter(pk=instance.pk).values_list("status", flat=True).first() if instance.pk else None
    )


@receiver(post_save, sender=Lead)
def lead_status_steps(sender, instance, created, **kwargs):
    old = getattr(instance, "_old_status", None)
    if instance.status != old and instance.status in STATUS_STEPS:
        step = STATUS_STEPS[instance.status]
        funnel.record(step, lead=instance)
        for earlier in IMPLIED.get(step, []):
            funnel.record(earlier, lead=instance)


@receiver(post_save, sender=Person)
def person_added(sender, instance, created, **kwargs):
    if created and hasattr(instance.business, "lead"):
        funnel.record_research(instance.business.lead)
        funnel.record(LeadEvent.Kind.DECISION_MAKER, lead=instance.business.lead)


@receiver(post_save, sender=OutreachMessage)
def message_logged(sender, instance, created, **kwargs):
    if created:
        funnel.record_research(instance.lead)
        funnel.record(LeadEvent.Kind.FOLLOW_UP if instance.is_follow_up else LeadEvent.Kind.MESSAGE, lead=instance.lead)
