"""Background jobs (Huey). Run the worker with:

    python manage.py run_huey -k thread -w 4 -f

Each job records its progress in a Job row, so results and errors show in
the app (Find businesses page) instead of only in the worker window.
"""

import datetime as dt
import logging

from django.conf import settings
from django.utils import timezone
from huey import crontab
from huey.contrib.djhuey import db_periodic_task, db_task, lock_task
from huey.exceptions import TaskLockedException

from scout.models import Business, Job, Lead
from scout.services import digest, overpass
from scout.services.opportunities import collector
from scout.services.importer import upsert_businesses
from scout.services.runner import run_checks

log = logging.getLogger("scout.tasks")

ACTIVE_STATUSES = [Lead.Status.NEW, Lead.Status.AUDITED, Lead.Status.CONTACTED]

# Created at import time so `run_huey -f` knows about it and can clear it.
OVERPASS_LOCK = lock_task("overpass-search")


def _job(job_id):
    return Job.objects.filter(pk=job_id).first() if job_id else None


@db_task()
def check_businesses_task(business_ids, job_id=None):
    job = _job(job_id)
    if job:
        job.mark(Job.Status.RUNNING)
    try:
        saved = _check_with_progress(job, list(business_ids))
    except Exception as exc:
        log.exception("Website checks failed")
        if job:
            job.mark(Job.Status.FAILED, f"Checks stopped with an error: {exc}")
        return 0
    if job:
        job.mark(Job.Status.DONE, f"Checked {saved} website(s).")
    return saved


# Only one OpenStreetMap search runs at a time: public servers limit parallel
# queries per address. A second search waits (retries) until the first ends.
@db_task(retries=40, retry_delay=15)
def discover_task(area, key, value, country, limit, category, check_after=True, job_id=None, radius_km=10):
    job = _job(job_id)
    try:
        with OVERPASS_LOCK:
            return _discover(job, area, key, value, country, limit, category, check_after, radius_km)
    except TaskLockedException:
        if job:
            job.mark(Job.Status.QUEUED, "Waiting for another search to finish.")
        raise


def _discover(job, area, key, value, country, limit, category, check_after, radius_km=10):
    cfg = settings.SCOUT
    if job:
        job.mark(Job.Status.RUNNING, "Searching OpenStreetMap...")
    report = {}
    try:
        rows = overpass.fetch(
            area, key, value,
            country=country, limit=limit, category=category,
            endpoints=cfg["OVERPASS_URLS"], user_agent=cfg["USER_AGENT"], radius_km=radius_km,
            report=report,
        )
    except overpass.OverpassError as exc:
        if job:
            job.mark(Job.Status.FAILED, str(exc))
        return 0, 0
    created, updated, ids = upsert_businesses(rows, Business.Source.OSM)
    log.info("Discovery %s=%s in %s: %s new, %s updated", key, value, area, created, updated)
    source = f" Answered by {report['server']}." if report.get("server") else ""
    if report.get("failures"):
        source += " Other servers: " + "; ".join(report["failures"]) + "."
    if not rows:
        if job:
            job.mark(Job.Status.DONE, "No businesses found. Check the area spelling (as OpenStreetMap writes it) and the country "
                                      "code, try a bigger distance, or another business type. Some places are barely mapped." + source)
        return 0, 0
    if check_after and ids:
        _check_with_progress(job, ids, f"Found {len(rows)} ({created} new, {updated} updated). Leads are in the list now. ")
    if job:
        checked = " and checked their websites" if check_after and ids else ""
        job.mark(Job.Status.DONE, f"Found {len(rows)} businesses ({created} new, {updated} updated){checked}.{source}")
    return created, updated


def _check_with_progress(job, ids, prefix=""):
    """Check websites in small batches, updating the job so the page shows progress."""
    batch = max(4, settings.SCOUT["CHECK_CONCURRENCY"] * 2)
    done = 0
    for i in range(0, len(ids), batch):
        if job:
            job.mark(Job.Status.RUNNING, f"{prefix}Checking websites: {done} of {len(ids)} done...")
        done += run_checks(ids[i:i + batch])
    return done


@db_periodic_task(crontab(hour="2", minute="30"))
def nightly_recheck():
    """Re-check active leads whose last check is older than RECHECK_AFTER_DAYS."""
    cutoff = timezone.now() - dt.timedelta(days=settings.SCOUT["RECHECK_AFTER_DAYS"])
    ids = list(
        Lead.objects.filter(status__in=ACTIVE_STATUSES, last_checked_at__lt=cutoff)
        .values_list("business_id", flat=True)[:300]
    )
    if ids:
        run_checks(ids)
    return len(ids)


# ---------------------------------------------------------------------------
# Opportunity finder and daily digest
# ---------------------------------------------------------------------------

COLLECT_LOCK = lock_task("opportunity-collect")


@db_task(retries=20, retry_delay=30)
def collect_task(job_id=None, keys=None, manual=False):
    job = _job(job_id)
    try:
        with COLLECT_LOCK:
            if job:
                job.mark(Job.Status.RUNNING, "Reading opportunity sources...")
            try:
                results = collector.collect(keys=keys, manual=manual)
            except Exception as exc:
                log.exception("Collection failed")
                if job:
                    job.mark(Job.Status.FAILED, f"Collection stopped with an error: {exc}")
                return 0
            if job:
                job.mark(Job.Status.DONE, collector.summary(results))
            return sum(r.get("new", 0) for r in results)
    except TaskLockedException:
        if job:
            job.mark(Job.Status.QUEUED, "Waiting for another collection to finish.")
        raise


@db_periodic_task(crontab(minute="7"))
def hourly_tick():
    """Every hour: collect opportunities (each source decides if it is due) and send the digest once a day."""
    try:
        with COLLECT_LOCK:
            results = collector.collect()
    except TaskLockedException:
        results = []
    except Exception:
        log.exception("Scheduled collection failed")
        results = []
    if any(not r["skipped"] for r in results):
        Job.objects.create(kind=Job.Kind.COLLECT, label="Scheduled collection", status=Job.Status.DONE,
                           message=collector.summary(results), finished_at=timezone.now())
    if digest.due():
        result = digest.send()
        log.info("Digest: %s", "sent" if result.ok else result.error)
