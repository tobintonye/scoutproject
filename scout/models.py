import uuid

from django.db import models
from django.urls import reverse
from django.utils import timezone


class Business(models.Model):
    class Source(models.TextChoices):
        OSM = "osm", "OpenStreetMap"
        CSV = "csv", "CSV import"
        COMPANIES_HOUSE = "ch", "Companies House"
        MANUAL = "manual", "Added by hand"
        OPPORTUNITY = "opportunity", "From an opportunity"

    class CompanyType(models.TextChoices):
        UNKNOWN = "unknown", "Unknown"
        LIMITED = "limited", "Limited company"
        LLP = "llp", "LLP"
        SOLE_TRADER = "sole_trader", "Sole trader"
        PARTNERSHIP = "partnership", "Ordinary partnership"
        OTHER = "other", "Other organisation"

    name = models.CharField(max_length=255)
    category = models.CharField(max_length=100, blank=True)
    address = models.CharField(max_length=500, blank=True)
    city = models.CharField(max_length=120, blank=True)
    country = models.CharField(max_length=2, help_text="Two-letter ISO code, e.g. GB, NG, US")
    phone = models.CharField(max_length=60, blank=True)
    website = models.URLField(max_length=500, blank=True)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    source_ref = models.CharField(max_length=120, blank=True, help_text="ID in the source, e.g. node/123")
    company_type = models.CharField(max_length=20, choices=CompanyType.choices, default=CompanyType.UNKNOWN)
    company_number = models.CharField(max_length=20, blank=True)
    raw = models.JSONField(default=dict, blank=True, help_text="Original tags or record from the source")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "businesses"
        constraints = [
            models.UniqueConstraint(
                fields=["source", "source_ref"],
                condition=~models.Q(source_ref=""),
                name="unique_source_ref",
            )
        ]

    def __str__(self):
        return self.name

    @property
    def domain(self):
        from scout.services.urls import domain_of

        return domain_of(self.website)

    def save(self, *args, **kwargs):
        self.country = (self.country or "").upper()
        super().save(*args, **kwargs)
        Lead.objects.get_or_create(business=self)


class CheckRun(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="check_runs")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    checked_url = models.CharField(max_length=500, blank=True)
    final_url = models.CharField(max_length=500, blank=True)
    http_status = models.PositiveIntegerField(null=True, blank=True)
    reachable = models.BooleanField(default=False)
    https_ok = models.BooleanField(default=False)
    ssl_expires = models.DateField(null=True, blank=True)
    response_ms = models.PositiveIntegerField(null=True, blank=True)
    pagespeed_mobile = models.PositiveSmallIntegerField(null=True, blank=True)
    contact_page_url = models.CharField(max_length=500, blank=True)
    notes = models.TextField(blank=True)
    score = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Check of {self.business} at {self.created_at:%Y-%m-%d %H:%M}"


class Finding(models.Model):
    run = models.ForeignKey(CheckRun, on_delete=models.CASCADE, related_name="findings")
    code = models.CharField(max_length=40)
    title = models.CharField(max_length=200)
    detail = models.TextField(blank=True)
    points = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["-points", "code"]

    def __str__(self):
        return self.title

    @property
    def info(self):
        from scout.services.findings import FINDINGS

        return FINDINGS.get(self.code)


class Lead(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "New"
        AUDITED = "audited", "Audited"
        CONTACTED = "contacted", "Contacted"
        REPLIED = "replied", "Replied"
        CALL_BOOKED = "call_booked", "Discovery call booked"
        PROPOSAL_SENT = "proposal_sent", "Proposal sent"
        WON = "won", "Won"
        LOST = "lost", "Lost"
        DO_NOT_CONTACT = "do_not_contact", "Do not contact"

    business = models.OneToOneField(Business, on_delete=models.CASCADE, related_name="lead")
    score = models.PositiveSmallIntegerField(default=0, db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW, db_index=True)
    next_follow_up = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    audit_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    discovery_call_at = models.DateTimeField(null=True, blank=True, help_text="Date and time of the discovery call")
    deal_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                     help_text="Expected or agreed project value")
    deal_currency = models.CharField(max_length=3, default="USD", blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-score", "business__name"]

    def __str__(self):
        return f"Lead: {self.business}"

    def get_absolute_url(self):
        return reverse("scout:lead_detail", args=[self.pk])

    @property
    def latest_run(self):
        return self.business.check_runs.filter(status=CheckRun.Status.DONE).first()

    @property
    def audit_path(self):
        return reverse("scout:audit", args=[self.audit_token])


class Contact(models.Model):
    class Kind(models.TextChoices):
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone"
        WHATSAPP = "whatsapp", "WhatsApp"
        FORM = "form", "Contact form"
        LINKEDIN = "linkedin", "LinkedIn"

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="contacts")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.EMAIL)
    value = models.CharField(max_length=255)
    person_name = models.CharField(max_length=120, blank=True, help_text="Leave blank for generic inboxes")
    source_url = models.URLField(max_length=500, help_text="Page where this contact detail was published")
    basis = models.CharField(
        max_length=255,
        blank=True,
        help_text="Why you may contact them, e.g. 'published on own contact page'",
    )
    captured_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["kind", "value"]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.value}"

    @property
    def is_generic_inbox(self):
        from scout.services.compliance import is_generic_inbox

        return self.kind == self.Kind.EMAIL and is_generic_inbox(self.value)


class MessageTemplate(models.Model):
    name = models.CharField(max_length=120, unique=True)
    subject = models.CharField(max_length=200)
    body = models.TextField(
        help_text="Placeholders: {business_name} {city} {top_finding} {top_finding_detail} "
        "{finding_count} {audit_link} {sender_name}"
    )
    is_follow_up = models.BooleanField(default=False)

    class Meta:
        ordering = ["is_follow_up", "name"]

    def __str__(self):
        return self.name


class OutreachMessage(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "email", "Email"
        LINKEDIN = "linkedin", "LinkedIn"
        PHONE = "phone", "Phone call"
        WHATSAPP = "whatsapp", "WhatsApp"
        IN_PERSON = "in_person", "In person"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="messages")
    contact = models.ForeignKey(Contact, on_delete=models.SET_NULL, null=True, blank=True)
    channel = models.CharField(max_length=12, choices=Channel.choices, default=Channel.EMAIL)
    subject = models.CharField(max_length=200, blank=True)
    body = models.TextField(blank=True)
    template = models.ForeignKey(MessageTemplate, on_delete=models.SET_NULL, null=True, blank=True)
    is_follow_up = models.BooleanField(default=False)
    sent_at = models.DateTimeField(default=timezone.now)
    replied = models.BooleanField(default=False)

    class Meta:
        ordering = ["-sent_at"]

    def __str__(self):
        return f"{self.get_channel_display()} to {self.lead.business} on {self.sent_at:%Y-%m-%d}"


class Suppression(models.Model):
    value = models.CharField(
        max_length=255,
        unique=True,
        help_text="An email address, or a domain like example.com to block everyone there",
    )
    reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.value

    def save(self, *args, **kwargs):
        self.value = self.value.strip().lower()
        super().save(*args, **kwargs)


class Job(models.Model):
    """A background job (search, import, website checks) so its result shows in the app."""

    class Kind(models.TextChoices):
        DISCOVER = "discover", "OpenStreetMap search"
        CHECK = "check", "Website checks"
        COLLECT = "collect", "Opportunity collection"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    label = models.CharField(max_length=255)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.label} ({self.get_status_display()})"

    @property
    def active(self):
        return self.status in (self.Status.QUEUED, self.Status.RUNNING)

    def mark(self, status, message=""):
        self.status = status
        if message:
            self.message = message[:2000]
        if status in (self.Status.DONE, self.Status.FAILED):
            self.finished_at = timezone.now()
        self.save(update_fields=["status", "message", "finished_at"])


class Person(models.Model):
    """A decision-maker at a business: founder, CTO, operations manager..."""

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="people")
    name = models.CharField(max_length=160)
    role = models.CharField(max_length=160, blank=True)
    profile_url = models.URLField(max_length=500, blank=True, help_text="Their LinkedIn or team-page profile")
    source_url = models.URLField(max_length=500, help_text="Page where you found them")
    notes = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "people"

    def __str__(self):
        return f"{self.name} ({self.role})" if self.role else self.name


class Opportunity(models.Model):
    """A public signal that an organisation has a problem software can solve."""

    class Kind(models.TextChoices):
        DEV_HIRING = "dev_hiring", "Hiring developers"
        MANUAL_WORK = "manual_work", "Manual work to automate"
        TENDER = "tender", "Tender"
        HELP_REQUEST = "help_request", "Request for help"

    class Status(models.TextChoices):
        NEW = "new", "New"
        INTERESTED = "interested", "Interested"
        IGNORED = "ignored", "Ignored"
        CONVERTED = "converted", "Converted to lead"

    source = models.CharField(max_length=30, db_index=True)
    external_id = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=Kind.choices, db_index=True)
    title = models.CharField(max_length=300)
    company = models.CharField(max_length=200, blank=True)
    url = models.URLField(max_length=800)
    location = models.CharField(max_length=200, blank=True)
    country = models.CharField(max_length=2, blank=True)
    remote = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True)
    deadline = models.DateTimeField(null=True, blank=True)
    value_text = models.CharField(max_length=120, blank=True, help_text="Salary, budget or contract value as published")
    description = models.TextField(blank=True)
    matched = models.JSONField(default=list, blank=True)
    reasons = models.JSONField(default=list, blank=True)
    score = models.PositiveSmallIntegerField(default=0, db_index=True)
    suggested_offer = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW, db_index=True)
    lead = models.ForeignKey(Lead, on_delete=models.SET_NULL, null=True, blank=True, related_name="opportunities")
    first_seen_at = models.DateTimeField(default=timezone.now, db_index=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    digested_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-score", "-posted_at"]
        verbose_name_plural = "opportunities"
        constraints = [models.UniqueConstraint(fields=["source", "external_id"], name="unique_opportunity_per_source")]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("scout:opportunity_detail", args=[self.pk])

    @property
    def source_label(self):
        from scout.services.opportunities.registry import SOURCES

        src = SOURCES.get(self.source)
        return src.label if src else self.source


class SourceState(models.Model):
    """Last run of each opportunity source, shown on the Sources page."""

    source = models.CharField(max_length=30, unique=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_ok = models.BooleanField(default=False)
    last_found = models.PositiveIntegerField(default=0)
    last_new = models.PositiveIntegerField(default=0)
    last_message = models.TextField(blank=True)

    def __str__(self):
        return self.source


class LeadEvent(models.Model):
    """One step of the funnel reached by a lead, used for the weekly numbers."""

    class Kind(models.TextChoices):
        RESEARCHED = "researched", "Businesses researched"
        PROBLEM = "problem", "Problems identified"
        DECISION_MAKER = "decision_maker", "Decision-makers found"
        MESSAGE = "message", "Personal messages sent"
        FOLLOW_UP = "follow_up", "Follow-ups sent"
        DISCOVERY = "discovery", "Discovery calls booked"
        PROPOSAL = "proposal", "Proposals sent"
        WON = "won", "Paid projects won"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, null=True, blank=True, related_name="events")
    opportunity = models.ForeignKey(Opportunity, on_delete=models.CASCADE, null=True, blank=True, related_name="events")
    kind = models.CharField(max_length=20, choices=Kind.choices, db_index=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.get_kind_display()} at {self.at:%Y-%m-%d}"


class DigestLog(models.Model):
    sent_at = models.DateTimeField(default=timezone.now)
    recipient = models.CharField(max_length=255)
    opportunities = models.PositiveIntegerField(default=0)
    ok = models.BooleanField(default=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-sent_at"]
