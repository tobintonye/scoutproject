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
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.MANUAL)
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
        CALL_BOOKED = "call_booked", "Call booked"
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
