from dataclasses import asdict

from django.conf import settings
from django.db.models import Q
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from scout import tasks
from scout.models import Business, Contact, Job, Lead, LeadEvent, Opportunity, OutreachMessage, Person, Suppression
from scout.services import compliance, funnel, leads

from .serializers import (
    BusinessSerializer, ContactSerializer, LeadSerializer, OpportunitySerializer, OutreachMessageSerializer,
    PersonSerializer, SuppressionSerializer,
)


class BusinessViewSet(viewsets.ModelViewSet):
    serializer_class = BusinessSerializer

    def get_queryset(self):
        qs = Business.objects.all()
        country = self.request.query_params.get("country")
        if country:
            qs = qs.filter(country=country.upper())
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(website__icontains=q))
        return qs

    def perform_create(self, serializer):
        serializer.save(source=Business.Source.MANUAL)


class LeadViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """Leads, highest score first.

    Filters: ?status=audited&country=GB&min_score=40&category=dentist
    """

    serializer_class = LeadSerializer
    http_method_names = ["get", "patch", "post", "head", "options"]

    def perform_update(self, serializer):
        old_status = serializer.instance.status
        leads.record_status_change(serializer.save(), old_status)

    def get_queryset(self):
        qs = Lead.objects.select_related("business").order_by("-score", "business__name")
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status=p["status"])
        if p.get("country"):
            qs = qs.filter(business__country=p["country"].upper())
        if p.get("category"):
            qs = qs.filter(business__category__icontains=p["category"])
        if p.get("min_score", "").isdigit():
            qs = qs.filter(score__gte=int(p["min_score"]))
        return qs

    @action(detail=True, methods=["post"])
    def check(self, request, pk=None):
        lead = self.get_object()
        job = Job.objects.create(kind=Job.Kind.CHECK, label=f"Check {lead.business.name}")
        tasks.check_businesses_task([lead.business_id], job_id=job.pk)
        if settings.HUEY.immediate:
            lead.refresh_from_db()
            return Response(LeadSerializer(lead, context={"request": request}).data)
        return Response({"queued": True}, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=["get"])
    def compliance(self, request, pk=None):
        """Pre-send checks: ?contact=<id>&channel=email&follow_up=true"""
        lead = self.get_object()
        contact = Contact.objects.filter(pk=request.query_params.get("contact") or None, business=lead.business).first()
        checks = compliance.evaluate(
            lead, contact,
            request.query_params.get("channel", "email"),
            request.query_params.get("follow_up") in ("1", "true", "yes"),
        )
        return Response({"can_send": compliance.can_send(checks), "checks": [asdict(c) for c in checks]})

    @action(detail=True, methods=["post"])
    def outreach(self, request, pk=None):
        """Log a message you sent. Refused (409) when a pre-send check blocks it."""
        lead = self.get_object()
        serializer = OutreachMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        contact = serializer.validated_data.get("contact")
        if contact and contact.business_id != lead.business_id:
            return Response({"contact": ["Contact belongs to another business."]}, status=400)
        checks = compliance.evaluate(
            lead, contact, serializer.validated_data.get("channel", "email"),
            serializer.validated_data.get("is_follow_up", False),
        )
        if not compliance.can_send(checks):
            return Response({"can_send": False, "checks": [asdict(c) for c in checks]}, status=status.HTTP_409_CONFLICT)
        message = leads.log_message(lead, OutreachMessage(**serializer.validated_data))
        return Response(OutreachMessageSerializer(message).data, status=status.HTTP_201_CREATED)


class ContactViewSet(viewsets.ModelViewSet):
    serializer_class = ContactSerializer

    def get_queryset(self):
        qs = Contact.objects.all()
        business = self.request.query_params.get("business")
        if business and business.isdigit():
            qs = qs.filter(business_id=int(business))
        return qs


class SuppressionViewSet(viewsets.ModelViewSet):
    serializer_class = SuppressionSerializer
    queryset = Suppression.objects.all()


class OpportunityViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin,
                         viewsets.GenericViewSet):
    """Opportunities, best first. Filters: ?kind=tender&status=new&source=world_bank&min_score=50"""

    serializer_class = OpportunitySerializer
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        qs = Opportunity.objects.order_by("-score", "-posted_at")
        p = self.request.query_params
        for field in ("kind", "status", "source"):
            if p.get(field):
                qs = qs.filter(**{field: p[field]})
        if p.get("min_score", "").isdigit():
            qs = qs.filter(score__gte=int(p["min_score"]))
        return qs

    def perform_update(self, serializer):
        from django.utils import timezone

        opp = serializer.save()
        if opp.status in (Opportunity.Status.INTERESTED, Opportunity.Status.IGNORED):
            if not opp.reviewed_at:
                opp.reviewed_at = timezone.now()
                opp.save(update_fields=["reviewed_at"])
            funnel.record(LeadEvent.Kind.RESEARCHED, opportunity=opp)


class PersonViewSet(viewsets.ModelViewSet):
    serializer_class = PersonSerializer

    def perform_create(self, serializer):
        serializer.instance = leads.add_person(Person(**serializer.validated_data))

    def get_queryset(self):
        qs = Person.objects.all()
        business = self.request.query_params.get("business")
        if business and business.isdigit():
            qs = qs.filter(business_id=int(business))
        return qs


class FunnelView(viewsets.ViewSet):
    """This week's funnel against your targets."""

    def list(self, request):
        report = funnel.week_report()
        return Response({
            "week_start": report["start"],
            "week_end": report["end"],
            "steps": [{k: r[k] for k in ("key", "label", "done", "target")} for r in report["rows"]],
        })
