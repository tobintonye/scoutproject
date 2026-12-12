from django.contrib import admin

from .models import Business, CheckRun, Contact, Finding, Job, Lead, MessageTemplate, OutreachMessage, Suppression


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


admin.site.register(Contact)
admin.site.register(MessageTemplate)
admin.site.register(OutreachMessage)
admin.site.register(Suppression)


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ("label", "kind", "status", "created_at", "finished_at")
    list_filter = ("kind", "status")
