"""Runs the checker for businesses in the database and stores the results."""

import asyncio
import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from scout.models import Business, CheckRun, Finding, Lead

from .checker import check_many, get_cert_expiry
from .scoring import score_findings

log = logging.getLogger("scout.runner")


def run_checks(business_ids, *, transport=None, cert_lookup=get_cert_expiry, today=None):
    """Check the given businesses' websites. Returns the number of runs saved."""
    cfg = settings.SCOUT
    businesses = list(Business.objects.filter(pk__in=list(business_ids)))
    if not businesses:
        return 0

    items = [(b.pk, b.website) for b in businesses]
    reports = asyncio.run(
        check_many(
            items,
            user_agent=cfg["USER_AGENT"],
            timeout=cfg["CHECK_TIMEOUT"],
            concurrency=cfg["CHECK_CONCURRENCY"],
            pagespeed_enabled=cfg["PAGESPEED_ENABLED"],
            pagespeed_key=cfg["PAGESPEED_API_KEY"],
            transport=transport,
            cert_lookup=cert_lookup,
            today=today,
        )
    )

    saved = 0
    for business in businesses:
        report = reports.get(business.pk)
        if report is None:
            continue
        save_report(business, report)
        saved += 1
    log.debug("Saved %s check runs", saved)
    return saved


@transaction.atomic
def save_report(business, report):
    failed = report.skipped or (not report.findings and not report.reachable and report.checked_url)
    run = CheckRun.objects.create(
        business=business,
        status=CheckRun.Status.FAILED if failed else CheckRun.Status.DONE,
        checked_url=report.checked_url,
        final_url=report.final_url,
        http_status=report.http_status,
        reachable=report.reachable,
        https_ok=report.https_ok,
        ssl_expires=report.ssl_expires,
        response_ms=report.response_ms,
        pagespeed_mobile=report.pagespeed_mobile,
        contact_page_url=report.contact_page_url,
        notes="\n".join(report.notes),
    )
    Finding.objects.bulk_create(
        Finding(run=run, code=f.code, title=f.title, detail=f.detail, points=f.points)
        for f in report.findings
    )
    run.score = score_findings(report.findings)
    run.save(update_fields=["score"])

    lead, _ = Lead.objects.get_or_create(business=business)
    lead.last_checked_at = timezone.now()
    if run.status == CheckRun.Status.DONE:
        lead.score = run.score
        if lead.status == Lead.Status.NEW:
            lead.status = Lead.Status.AUDITED
    lead.save()
    return run
