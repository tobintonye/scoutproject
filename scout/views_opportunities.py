"""Opportunities inbox, sources and digest status, and the weekly funnel."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import tasks
from .forms import ConvertForm, OpportunityFilterForm
from .models import Business, DigestLog, Job, Lead, LeadEvent, Opportunity
from .services import digest, funnel
from .services.opportunities import collector
from .services.opportunities.registry import SOURCES


def _safe_next(request, fallback):
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return fallback


@login_required
def opportunity_list(request):
    params = request.GET.copy()
    if "status" not in params:
        params["status"] = "open"
    form = OpportunityFilterForm(params)
    qs = Opportunity.objects.all()
    if form.is_valid():
        d = form.cleaned_data
        if d.get("q"):
            qs = qs.filter(Q(title__icontains=d["q"]) | Q(company__icontains=d["q"]) | Q(description__icontains=d["q"]))
        if d.get("kind"):
            qs = qs.filter(kind=d["kind"])
        if d.get("source"):
            qs = qs.filter(source=d["source"])
        if d.get("status") == "open":
            qs = qs.filter(status__in=[Opportunity.Status.NEW, Opportunity.Status.INTERESTED])
        elif d.get("status"):
            qs = qs.filter(status=d["status"])
        if d.get("min_score") is not None:
            qs = qs.filter(score__gte=d["min_score"])
    page = Paginator(qs.order_by("-score", "-posted_at", "-pk"), 30).get_page(request.GET.get("page"))
    query = params.copy()
    query.pop("page", None)
    today_start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    by_kind = dict(
        Opportunity.objects.filter(status=Opportunity.Status.NEW).values_list("kind").annotate(n=Count("id"))
    )
    last_job = Job.objects.filter(kind=Job.Kind.COLLECT).first()
    return render(request, "scout/opportunities/list.html", {
        "overview": collector.overview(),
        "form": form,
        "page": page,
        "querystring": query.urlencode(),
        "new_today": Opportunity.objects.filter(first_seen_at__gte=today_start).count(),
        "kind_counts": [(label, by_kind.get(value, 0), value) for value, label in Opportunity.Kind.choices],
        "last_job": last_job,
        "collecting": bool(last_job and last_job.active),
        "worker_mode": "immediate" if settings.HUEY.immediate else "background worker",
        "has_any": Opportunity.objects.exists(),
    })


@login_required
def opportunity_detail(request, pk):
    opp = get_object_or_404(Opportunity, pk=pk)
    form = ConvertForm(initial={"company": opp.company, "country": opp.country, "city": _city_guess(opp)})
    return render(request, "scout/opportunities/detail.html", {"opp": opp, "form": form, "source": SOURCES.get(opp.source)})


def _city_guess(opp):
    """Use the location as the city only when it is not just a country or 'worldwide'."""
    from .services.opportunities.sources import COUNTRY_NAMES

    location = (opp.location or "").split(",")[0].strip()
    if not location or opp.remote or opp.kind == Opportunity.Kind.TENDER:
        return ""
    if location.lower() in COUNTRY_NAMES or location.lower() in ("worldwide", "anywhere", "remote", "europe"):
        return ""
    return location[:120]


@login_required
@require_POST
def opportunity_action(request, pk):
    opp = get_object_or_404(Opportunity, pk=pk)
    action = request.POST.get("action")
    new_status = {
        "interested": Opportunity.Status.INTERESTED,
        "ignore": Opportunity.Status.IGNORED,
        "reopen": Opportunity.Status.NEW,
    }.get(action)
    if new_status and opp.status != Opportunity.Status.CONVERTED:
        opp.status = new_status
        if new_status != Opportunity.Status.NEW:
            opp.reviewed_at = opp.reviewed_at or timezone.now()
            funnel.record(LeadEvent.Kind.RESEARCHED, opportunity=opp)
        opp.save(update_fields=["status", "reviewed_at"])
    return redirect(_safe_next(request, reverse("scout:opportunity_list")))


@login_required
@require_POST
def opportunity_convert(request, pk):
    opp = get_object_or_404(Opportunity, pk=pk)
    if opp.lead_id:
        return redirect(opp.lead)
    form = ConvertForm(request.POST)
    if not form.is_valid():
        return render(request, "scout/opportunities/detail.html",
                      {"opp": opp, "form": form, "source": SOURCES.get(opp.source)}, status=400)
    d = form.cleaned_data
    business = Business.objects.filter(name__iexact=d["company"].strip(), country=d["country"]).first()
    if business is None:
        business = Business.objects.create(
            name=d["company"].strip(), country=d["country"], city=d["city"], website=d["website"],
            category=opp.get_kind_display(), source=Business.Source.OPPORTUNITY,
            source_ref=f"{opp.source}:{opp.external_id}"[:120],
        )
    elif d["website"] and not business.website:
        business.website = d["website"]
        business.save()
    lead = business.lead
    opp.lead = lead
    opp.status = Opportunity.Status.CONVERTED
    opp.reviewed_at = opp.reviewed_at or timezone.now()
    opp.save(update_fields=["lead", "status", "reviewed_at"])
    note = f"From {opp.source_label}: {opp.title}\n{opp.url}"
    if note not in lead.notes:
        lead.notes = (lead.notes + "\n\n" if lead.notes else "") + note
    if opp.score > lead.score:
        lead.score = opp.score
    lead.save()
    funnel.record_research(lead)
    if d["check_website"] and business.website:
        job = Job.objects.create(kind=Job.Kind.CHECK, label=f"Check {business.name}")
        tasks.check_businesses_task([business.pk], job_id=job.pk)
    messages.success(request, f"{business.name} is now a lead. Next: find the decision-maker.")
    return redirect(lead)


@login_required
@require_POST
def collect_now(request):
    _start_collection(request, keys=None, label="Collection started by you")
    return redirect("scout:opportunity_list")


@login_required
@require_POST
def read_source_now(request, key):
    source = SOURCES.get(key)
    if not source:
        messages.error(request, "Unknown source.")
    else:
        _start_collection(request, keys=[key], label=f"{source.label}: read by you")
    return redirect(_safe_next(request, reverse("scout:sources")))


def _start_collection(request, keys, label):
    if Job.objects.filter(kind=Job.Kind.COLLECT, status__in=[Job.Status.QUEUED, Job.Status.RUNNING]).exists():
        messages.info(request, "A collection is already running. Refresh in a minute to see the result.")
        return
    job = Job.objects.create(kind=Job.Kind.COLLECT, label=label)
    tasks.collect_task(job_id=job.pk, keys=keys, manual=True)
    job.refresh_from_db()
    if job.status == Job.Status.DONE:
        messages.success(request, "Finished. " + job.message)
    elif job.status == Job.Status.FAILED:
        messages.error(request, job.message)
    else:
        messages.info(request, "Started. Results appear when it finishes; refresh in a minute.")


@login_required
def sources(request):
    cfg = settings.SCOUT
    rows = collector.source_status()
    return render(request, "scout/opportunities/sources.html", {
        "rows": rows,
        "digest_to": cfg["DIGEST_TO"],
        "digest_hour": cfg["DIGEST_HOUR"],
        "email_ready": bool(settings.EMAIL_HOST),
        "logs": DigestLog.objects.all()[:5],
        "worker_mode": "immediate" if settings.HUEY.immediate else "background worker",
    })


@login_required
@require_POST
def send_digest_now(request):
    log = digest.send()
    if log.ok:
        if settings.EMAIL_HOST:
            messages.success(request, f"Digest sent to {log.recipient} with {log.opportunities} opportunities.")
        else:
            messages.warning(request, "No email server is set, so the digest was printed in the server window instead. "
                                      "Set the EMAIL_ settings in .env to receive it by email.")
    else:
        messages.error(request, "Digest not sent: " + log.error)
    return redirect("scout:sources")


@login_required
def funnel_view(request):
    weeks = funnel.history(6)
    pipeline = (
        Lead.objects.exclude(status__in=[Lead.Status.LOST, Lead.Status.DO_NOT_CONTACT])
        .filter(status__in=[Lead.Status.CALL_BOOKED, Lead.Status.PROPOSAL_SENT, Lead.Status.WON])
        .select_related("business").order_by("status", "-updated_at")
    )
    return render(request, "scout/funnel.html", {
        "current": weeks[0],
        "history": weeks,
        "pipeline": pipeline,
        "won_value": [(c or "", v) for c, v in _won_totals()],
    })


def _won_totals():
    totals = {}
    for lead in Lead.objects.filter(status=Lead.Status.WON, deal_value__isnull=False):
        totals[lead.deal_currency] = totals.get(lead.deal_currency, 0) + lead.deal_value
    return sorted(totals.items())
