import datetime as dt
import logging
from urllib.parse import urlencode

import httpx
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import tasks
from .forms import (
    PersonForm,
    BusinessForm, ContactForm, CsvImportForm, DiscoverForm, LeadFilterForm, LeadUpdateForm,
    NewCompaniesForm, OutreachForm, SuppressionForm, TemplateForm,
)
from .models import Business, CheckRun, Contact, Job, Lead, Opportunity, Person, MessageTemplate, OutreachMessage, Suppression
from .services import compliance, funnel, leads, outreach
from .services.companies_house import SIC_PRESETS, CompaniesHouse, confirm_business, rows_from_new_companies
from .services.importer import parse_csv, upsert_businesses
from .services.overpass import PRESETS
from .services.pdf import build_audit_pdf

log = logging.getLogger("scout.views")


def _queue_checks(request, ids):
    ids = list(ids)
    if not ids:
        return
    job = Job.objects.create(kind=Job.Kind.CHECK, label=f"Check {len(ids)} website(s)")
    tasks.check_businesses_task(ids, job_id=job.pk)
    job.refresh_from_db()
    if job.status == Job.Status.DONE:
        messages.success(request, job.message)
    elif job.status == Job.Status.FAILED:
        messages.error(request, job.message)
    else:
        messages.info(request, f"Queued {len(ids)} website check(s). Progress shows under Recent jobs on the Find businesses page.")


# ---------------------------------------------------------------------------
# Dashboard and leads
# ---------------------------------------------------------------------------

@login_required
def dashboard(request):
    counts = dict(Lead.objects.values_list("status").annotate(n=Count("id")))
    status_rows = [(value, label, counts.get(value, 0)) for value, label in Lead.Status.choices]
    today = timezone.localdate()
    context = {
        "status_rows": status_rows,
        "total": sum(counts.values()),
        "top_leads": Lead.objects.select_related("business")
        .filter(status__in=[Lead.Status.NEW, Lead.Status.AUDITED]).order_by("-score")[:10],
        "due": Lead.objects.select_related("business").filter(next_follow_up__lte=today)
        .exclude(status__in=[Lead.Status.WON, Lead.Status.LOST, Lead.Status.DO_NOT_CONTACT])[:10],
        "recent_runs": CheckRun.objects.select_related("business")[:8],
        "sent_today": OutreachMessage.objects.filter(sent_at__date=today).count(),
        "daily_limit": settings.SCOUT["DAILY_SEND_LIMIT"],
        "worker_mode": "immediate" if settings.HUEY.immediate else "background worker",
        "week": funnel.week_report(),
        "top_opportunities": Opportunity.objects.filter(status=Opportunity.Status.NEW).order_by("-score", "-posted_at")[:6],
        "calls": Lead.objects.select_related("business").filter(discovery_call_at__gte=timezone.now()).order_by("discovery_call_at")[:5],
    }
    return render(request, "scout/dashboard.html", context)


def decision_maker_links(business):
    """Search links to find decision-makers by hand. Nothing is collected automatically."""
    from urllib.parse import quote_plus

    name = business.name
    links = [
        ("Google: founders and leaders",
         "https://www.google.com/search?q=" + quote_plus(f'"{name}" (founder OR CEO OR CTO OR "managing director" OR "head of")')),
        ("LinkedIn: people at the company", "https://www.linkedin.com/search/results/people/?keywords=" + quote_plus(name)),
    ]
    if business.website:
        links.append(("Their website: about or team page",
                      "https://www.google.com/search?q=" + quote_plus(f"site:{business.domain} (about OR team OR leadership)")))
    if business.country == "GB" and business.company_number:
        links.append(("Companies House: directors",
                      f"https://find-and-update.company-information.service.gov.uk/company/{business.company_number}/officers"))
    return links


@login_required
def lead_list(request):
    form = LeadFilterForm(request.GET or None)
    qs = Lead.objects.select_related("business")
    if form.is_valid():
        d = form.cleaned_data
        if d.get("q"):
            qs = qs.filter(Q(business__name__icontains=d["q"]) | Q(business__website__icontains=d["q"]) | Q(business__city__icontains=d["q"]))
        if d.get("status"):
            qs = qs.filter(status=d["status"])
        if d.get("country"):
            qs = qs.filter(business__country=d["country"].upper())
        if d.get("category"):
            qs = qs.filter(business__category__icontains=d["category"])
        if d.get("min_score") is not None:
            qs = qs.filter(score__gte=d["min_score"])
        if d.get("due"):
            qs = qs.filter(next_follow_up__lte=timezone.localdate())
    page = Paginator(qs.order_by("-score", "business__name"), 50).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "scout/lead_list.html", {"form": form, "page": page, "querystring": params.urlencode()})


@login_required
@require_POST
def bulk_check(request):
    lead_ids = request.POST.getlist("lead")
    ids = Lead.objects.filter(pk__in=lead_ids).values_list("business_id", flat=True)
    if not lead_ids:
        messages.warning(request, "Select at least one lead.")
    _queue_checks(request, ids)
    return redirect(request.POST.get("next") or "scout:lead_list")


@login_required
def lead_detail(request, pk):
    lead = get_object_or_404(Lead.objects.select_related("business"), pk=pk)
    business = lead.business
    update_form = LeadUpdateForm(instance=lead)
    person_form = PersonForm()
    contact_form = ContactForm(initial={"source_url": (lead.latest_run.contact_page_url if lead.latest_run else "") or business.website})
    outreach_form = OutreachForm(lead=lead)
    checks = None
    old_status = lead.status  # read before a form writes new values onto the lead

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update":
            update_form = LeadUpdateForm(request.POST, instance=lead)
            if update_form.is_valid():
                lead = update_form.save(commit=False)
                leads.save_lead(lead, old_status=old_status)
                update_form.save_m2m()
                funnel.record_research(lead)
                messages.success(request, "Lead updated.")
                return redirect(lead)
        elif action == "add_contact":
            contact_form = ContactForm(request.POST)
            if contact_form.is_valid():
                contact = contact_form.save(commit=False)
                contact.business = business
                contact.save()
                funnel.record_research(lead)
                messages.success(request, "Contact added.")
                return redirect(lead)
        elif action == "add_person":
            person_form = PersonForm(request.POST)
            if person_form.is_valid():
                person = person_form.save(commit=False)
                person.business = business
                leads.add_person(person)
                messages.success(request, f"{person.name} added as a decision-maker.")
                return redirect(lead)
        elif action == "delete_person":
            Person.objects.filter(pk=request.POST.get("person_id"), business=business).delete()
            messages.success(request, "Decision-maker removed.")
            return redirect(lead)
        elif action == "delete_contact":
            Contact.objects.filter(pk=request.POST.get("contact_id"), business=business).delete()
            messages.success(request, "Contact removed.")
            return redirect(lead)
        elif action == "suppress_contact":
            contact = get_object_or_404(Contact, pk=request.POST.get("contact_id"), business=business)
            Suppression.objects.get_or_create(value=contact.value.lower(), defaults={"reason": f"Opted out ({business.name})"})
            leads.set_status(lead, Lead.Status.DO_NOT_CONTACT, next_follow_up=None)
            messages.success(request, f"{contact.value} added to the suppression list. Lead marked Do not contact.")
            return redirect(lead)
        elif action == "check_now":
            _queue_checks(request, [business.pk])
            return redirect(lead)
        elif action == "confirm_ch":
            return _confirm_companies_house(request, lead)
        elif action == "log_outreach":
            outreach_form = OutreachForm(request.POST, lead=lead)
            if outreach_form.is_valid():
                msg = outreach_form.save(commit=False)
                checks = compliance.evaluate(lead, msg.contact, msg.channel, msg.is_follow_up)
                if compliance.can_send(checks):
                    leads.log_message(lead, msg)
                    messages.success(request, "Outreach logged.")
                    return redirect(lead)
                messages.error(request, "Not logged: fix the blocking issues below first.")
        elif action == "mark_replied":
            msg = get_object_or_404(OutreachMessage, pk=request.POST.get("message_id"), lead=lead)
            msg.replied = True
            msg.save(update_fields=["replied"])
            leads.set_status(lead, Lead.Status.REPLIED, next_follow_up=None)
            messages.success(request, "Marked as replied.")
            return redirect(lead)

    run = lead.latest_run
    context = {
        "lead": lead,
        "business": business,
        "run": run,
        "findings": list(run.findings.all()) if run else [],
        "runs": business.check_runs.all()[:10],
        "contacts": business.contacts.all(),
        "outreach_messages": lead.messages.select_related("contact"),
        "update_form": update_form,
        "contact_form": contact_form,
        "outreach_form": outreach_form,
        "checks": checks,
        "audit_url": outreach.audit_link(lead),
        "has_ch_key": bool(settings.SCOUT["COMPANIES_HOUSE_API_KEY"]),
        "people": business.people.all(),
        "person_form": person_form,
        "search_links": decision_maker_links(business),
        "opportunities": lead.opportunities.all(),
    }
    return render(request, "scout/lead_detail.html", context)


def _confirm_companies_house(request, lead):
    try:
        api = CompaniesHouse(settings.SCOUT["COMPANIES_HOUSE_API_KEY"])
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(lead)
    try:
        match = confirm_business(lead.business, api)
    except httpx.HTTPError as exc:
        messages.error(request, f"Companies House lookup failed: {exc}")
        return redirect(lead)
    finally:
        api.close()
    if match:
        messages.success(request, f"Matched {match.get('title')} ({match.get('company_number')}), type: {lead.business.get_company_type_display()}.")
    else:
        messages.warning(request, "No exact name match on Companies House. Check by hand, or set the company type yourself.")
    return redirect(lead)


@login_required
def compose_preview(request, pk):
    """HTMX: fill subject and body from a template and show the compliance checks."""
    lead = get_object_or_404(Lead.objects.select_related("business"), pk=pk)
    template = MessageTemplate.objects.filter(pk=request.GET.get("template") or None).first()
    contact = Contact.objects.filter(pk=request.GET.get("contact") or None, business=lead.business).first()
    channel = request.GET.get("channel") or "email"
    is_follow_up = request.GET.get("is_follow_up") in ("on", "true", "1")
    subject = body = ""
    if template:
        subject, body = outreach.render(template, lead)
        is_follow_up = is_follow_up or template.is_follow_up
    checks = compliance.evaluate(lead, contact, channel, is_follow_up)
    mailto = outreach.mailto(contact.value, subject, body) if contact and contact.kind == "email" and template else ""
    return render(request, "scout/partials/compose.html", {
        "subject": subject, "body": body, "checks": checks, "mailto": mailto, "has_template": bool(template),
    })


@login_required
def business_create(request):
    form = BusinessForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        business = form.save(commit=False)
        business.source = Business.Source.MANUAL
        business.save()
        funnel.record_research(business.lead)
        messages.success(request, "Business added.")
        if request.POST.get("check_after"):
            _queue_checks(request, [business.pk])
        return redirect(business.lead)
    return render(request, "scout/form_page.html", {"form": form, "title": "Add a business", "submit": "Add business", "check_after": True})


@login_required
def business_edit(request, pk):
    business = get_object_or_404(Business, pk=pk)
    form = BusinessForm(request.POST or None, instance=business)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Business updated.")
        return redirect(business.lead)
    return render(request, "scout/form_page.html", {"form": form, "title": f"Edit {business.name}", "submit": "Save"})


# ---------------------------------------------------------------------------
# Discovery and imports
# ---------------------------------------------------------------------------

@login_required
def discover(request):
    form = DiscoverForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        if d.get("preset"):
            key, value, label = PRESETS[d["preset"]]
            category = d["preset"]
        else:
            key, value = d["tag"]
            category = value
        label = f"{PRESETS[d['preset']][2] if d.get('preset') else f'{key}={value}'} in {d['area']}, {d['country']}"
        if Job.objects.filter(kind=Job.Kind.DISCOVER, label=label, status__in=[Job.Status.QUEUED, Job.Status.RUNNING]).exists():
            messages.warning(request, "That search is already queued or running. Its result will show below.")
            return redirect("scout:discover")
        job = Job.objects.create(kind=Job.Kind.DISCOVER, label=label)
        tasks.discover_task(d["area"], key, value, d["country"], d["limit"], category, d["check_after"],
                            job_id=job.pk, radius_km=10 if d["radius_km"] is None else d["radius_km"])
        job.refresh_from_db()
        if job.status == Job.Status.DONE:
            messages.success(request, job.message)
            return redirect(f"{reverse('scout:lead_list')}?{urlencode({'category': category})}")
        if job.status == Job.Status.FAILED:
            messages.error(request, job.message)
        else:
            messages.info(request, "Search queued. This page refreshes until it finishes.")
        return redirect("scout:discover")
    jobs = Job.objects.all()[:10]
    return render(request, "scout/discover.html", {
        "form": form,
        "jobs": jobs,
        "refresh": any(j.active for j in jobs),
    })


@login_required
def jobs_partial(request):
    """Just the Recent jobs table, polled by the Find businesses page while jobs run."""
    jobs = Job.objects.all()[:10]
    return render(request, "scout/partials/jobs.html", {"jobs": jobs, "refresh": any(j.active for j in jobs)})


@login_required
def import_csv(request):
    form = CsvImportForm(request.POST or None, request.FILES or None)
    errors = []
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        if upload.size > 5_000_000:
            messages.error(request, "File is larger than 5 MB.")
        else:
            text = upload.read().decode("utf-8-sig", errors="replace")
            rows, errors = parse_csv(text)
            if rows:
                created, updated, ids = upsert_businesses(rows, Business.Source.CSV)
                messages.success(request, f"Imported {created} new and updated {updated} businesses.")
                if form.cleaned_data["check_after"]:
                    _queue_checks(request, ids)
                if not errors:
                    return redirect("scout:lead_list")
    return render(request, "scout/import_csv.html", {"form": form, "errors": errors})


@login_required
def new_companies(request):
    form = NewCompaniesForm(request.POST or None)
    key = settings.SCOUT["COMPANIES_HOUSE_API_KEY"]
    if request.method == "POST" and form.is_valid():
        if not key:
            messages.error(request, "Set COMPANIES_HOUSE_API_KEY in .env first.")
            return redirect("scout:new_companies")
        d = form.cleaned_data
        sic = d["sic_codes"].replace(" ", "") or (SIC_PRESETS[d["sic_group"]][0] if d["sic_group"] else "")
        start, end = form.date_range()
        api = CompaniesHouse(key)
        try:
            items = api.new_companies(start, end, sic, d["size"])
        except httpx.HTTPError as exc:
            messages.error(request, f"Companies House request failed: {exc}")
            return redirect("scout:new_companies")
        finally:
            api.close()
        category = SIC_PRESETS[d["sic_group"]][1] if d["sic_group"] else ""
        rows = rows_from_new_companies(items, category)
        created, updated, ids = upsert_businesses(rows, Business.Source.COMPANIES_HOUSE)
        messages.success(request, f"Found {len(rows)} companies: {created} new, {updated} updated. Those without a website score as 'No website'.")
        _queue_checks(request, ids)
        return redirect(f"{reverse('scout:lead_list')}?{urlencode({'category': category})}")
    return render(request, "scout/new_companies.html", {"form": form, "has_key": bool(key)})


# ---------------------------------------------------------------------------
# Templates and suppression list
# ---------------------------------------------------------------------------

@login_required
def template_list(request):
    return render(request, "scout/template_list.html", {"templates": MessageTemplate.objects.all()})


@login_required
def template_edit(request, pk=None):
    instance = get_object_or_404(MessageTemplate, pk=pk) if pk else None
    form = TemplateForm(request.POST or None, instance=instance)
    if request.method == "POST":
        if request.POST.get("delete") and instance:
            instance.delete()
            messages.success(request, "Template deleted.")
            return redirect("scout:template_list")
        if form.is_valid():
            form.save()
            messages.success(request, "Template saved.")
            return redirect("scout:template_list")
    return render(request, "scout/template_edit.html", {"form": form, "instance": instance})


@login_required
def suppression_list(request):
    form = SuppressionForm(request.POST or None)
    if request.method == "POST":
        if request.POST.get("remove"):
            Suppression.objects.filter(pk=request.POST["remove"]).delete()
            messages.success(request, "Removed from the suppression list.")
            return redirect("scout:suppression_list")
        if form.is_valid():
            form.save()
            messages.success(request, "Added to the suppression list.")
            return redirect("scout:suppression_list")
    return render(request, "scout/suppression_list.html", {"form": form, "items": Suppression.objects.all()})


# ---------------------------------------------------------------------------
# Public audit page (no login; the UUID link is the key)
# ---------------------------------------------------------------------------

def _audit_lead(token):
    lead = Lead.objects.select_related("business").filter(audit_token=token).first()
    if not lead or lead.status == Lead.Status.DO_NOT_CONTACT or not lead.latest_run:
        raise Http404
    return lead


def audit(request, token):
    lead = _audit_lead(token)
    run = lead.latest_run
    response = render(request, "scout/audit.html", {
        "lead": lead, "business": lead.business, "run": run, "findings": list(run.findings.all()),
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def audit_pdf(request, token):
    lead = _audit_lead(token)
    response = HttpResponse(build_audit_pdf(lead), content_type="application/pdf")
    safe = "".join(c for c in lead.business.name if c.isalnum() or c in " -_").strip() or "website-check"
    response["Content-Disposition"] = f'inline; filename="Website check - {safe}.pdf"'
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
