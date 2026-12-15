from django.contrib import admin

from .models import Business, CheckRun, Contact, Finding, Job, Lead, MessageTemplate, OutreachMessage, Person, Suppression
from .services import leads


class FindingInline(admin.TabularInline):
    model = Finding
    extra = 0


class ContactInline(admin.TabularInline):
    model = Contact
    extra = 0


@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "city", "country", "website", "company_type", "source")
    list_filter = ("country", "source", "company_type", "category")
    search_fields = ("name", "website", "city", "company_number")
    inlines = [ContactInline]


@admin.register(CheckRun)
class CheckRunAdmin(admin.ModelAdmin):
    list_display = ("business", "status", "score", "http_status", "https_ok", "pagespeed_mobile", "created_at")
    list_filter = ("status", "https_ok")
    inlines = [FindingInline]


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = ("business", "score", "status", "next_follow_up", "last_checked_at")
    list_filter = ("status", "business__country")
    search_fields = ("business__name",)

    def save_model(self, request, obj, form, change):
        # The form has already written the new status onto obj, so read the old one from the database.
        old_status = Lead.objects.filter(pk=obj.pk).values_list("status", flat=True).first() if change else None
        leads.save_lead(obj, old_status=old_status)


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    list_display = ("name", "role", "business")
    search_fields = ("name", "business__name")
    readonly_fields = ("created_at",)

    def save_model(self, request, obj, form, change):
        if change:
            super().save_model(request, obj, form, change)
        else:
            leads.add_person(obj)


@admin.register(OutreachMessage)
class OutreachMessageAdmin(admin.ModelAdmin):
    """Messages added here skip the pre-send checks: prefer logging them on the lead page."""

    list_display = ("lead", "channel", "sent_at", "is_follow_up", "replied")

    def save_model(self, request, obj, form, change):
        if change:
            super().save_model(request, obj, form, change)
        else:
            leads.log_message(obj.lead, obj)


admin.site.register(Contact)
admin.site.register(MessageTemplate)
admin.site.register(Suppression)


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ("label", "kind", "status", "created_at", "finished_at")
    list_filter = ("kind", "status")
