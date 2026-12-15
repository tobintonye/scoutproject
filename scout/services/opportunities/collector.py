"""Collect opportunities from every enabled source, score them and save the good ones."""

import datetime as dt
import logging
import re
import time

import httpx
from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from scout.models import Opportunity, SourceState

from .base import SourceError
from .registry import SOURCES
from .scoring import score

log = logging.getLogger("scout.opportunities")


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _duplicate_elsewhere(raw, source):
    """Same company and title already found by another source recently."""
    if not raw.company or not raw.title:
        return False
    recent = timezone.now() - dt.timedelta(days=30)
    candidates = Opportunity.objects.filter(first_seen_at__gte=recent).exclude(source=source).filter(
        company__iexact=raw.company.strip()
    ).values_list("title", flat=True)
    title = _norm(raw.title)
    return any(_norm(t) == title for t in candidates)


RETRY_AFTER_FAILURE_HOURS = 1
MANUAL_GAP_HOURS = 1


def next_allowed(source, state, now, manual=False):
    """When this source may be read again, or None if it may be read now.

    Automatic reads wait the source's full interval. A failed read waits only an
    hour, so a fix or a passing outage is picked up quickly. A read you start
    yourself ("Read now" or "Collect now") waits at most an hour, except for
    sources whose own rules limit reads (strict), which always wait the full
    interval.
    """
    if not state or not state.last_run_at:
        return None
    hours = source.min_hours
    if not state.last_ok:
        hours = min(hours, RETRY_AFTER_FAILURE_HOURS)
    if manual and not source.strict:
        hours = min(hours, MANUAL_GAP_HOURS)
    allowed = state.last_run_at + dt.timedelta(hours=hours)
    return allowed if allowed > now else None


def source_status(now=None):
    """One row per source for the pages: state, whether it failed, and when it can be read."""
    cfg = settings.SCOUT
    now = now or timezone.now()
    states = {st.source: st for st in SourceState.objects.all()}
    counts = dict(Opportunity.objects.values_list("source").annotate(n=Count("id")))
    rows = []
    for key, src in SOURCES.items():
        state = states.get(key)
        enabled = key in cfg["OPPORTUNITY_SOURCES"]
        missing = src.missing(cfg)
        ran = bool(state and state.last_run_at)
        rows.append({
            "key": key,
            "src": src,
            "enabled": enabled,
            "missing": missing,
            "state": state,
            "count": counts.get(key, 0),
            "failed": enabled and not missing and ran and not state.last_ok,
            "next_auto": next_allowed(src, state, now) if enabled and not missing else None,
            "next_manual": next_allowed(src, state, now, manual=True) if enabled and not missing else None,
            "can_read": enabled and not missing,
        })
    return rows


def overview(now=None):
    """What the Opportunities page needs to warn about."""
    rows = source_status(now)
    active = [r for r in rows if r["can_read"]]
    waits = [r["next_manual"] for r in active if r["next_manual"]]
    return {
        "failed": [r for r in rows if r["failed"]],
        "needs_key": [r for r in rows if r["enabled"] and r["missing"]],
        # Set only when Collect now would read nothing: the soonest it can read again.
        "collect_again_at": min(waits) if active and len(waits) == len(active) else None,
        "readable_now": sum(1 for r in active if not r["next_manual"]),
    }


@transaction.atomic
def _save(source_key, raw, value, matched, reasons, offer):
    defaults = {
        "kind": raw.kind,
        "title": raw.title or "Untitled",
        "company": raw.company,
        "url": raw.url[:800],
        "location": raw.location,
        "country": (raw.country or "")[:2].upper(),
        "remote": raw.remote,
        "posted_at": raw.posted_at,
        "deadline": raw.deadline,
        "value_text": raw.value_text,
        "description": raw.description,
        "matched": matched,
        "reasons": reasons,
        "score": value,
        "suggested_offer": offer,
    }
    obj, created = Opportunity.objects.get_or_create(source=source_key, external_id=raw.external_id[:200], defaults=defaults)
    if not created:
        for key, val in defaults.items():
            setattr(obj, key, val)
        obj.save()
    return created


def collect(keys=None, client=None, now=None, sleep=time.sleep, respect_intervals=True, manual=False):
    """Run the sources. Returns a list of per-source result dicts.

    manual=True is for reads you start yourself: see next_allowed.
    """
    cfg = settings.SCOUT
    now = now or timezone.now()
    since = now - dt.timedelta(days=cfg["OPPORTUNITY_MAX_AGE_DAYS"])
    enabled = [k for k in cfg["OPPORTUNITY_SOURCES"] if k in SOURCES]
    keys = [k for k in (keys or enabled) if k in SOURCES]
    own_client = client is None
    client = client or httpx.Client(timeout=45, follow_redirects=True,
                                    headers={"User-Agent": cfg["USER_AGENT"], "Accept": "application/json"})
    results = []
    try:
        for key in keys:
            source = SOURCES[key]
            state, _ = SourceState.objects.get_or_create(source=key)
            missing = source.missing(cfg)
            if missing:
                results.append({"source": key, "ok": False, "skipped": True,
                                "message": "Needs " + " and ".join(missing) + " in .env (free)."})
                state.last_message = results[-1]["message"]
                state.last_ok = False
                state.save()
                continue
            wait_until = next_allowed(source, state, now, manual=manual) if respect_intervals else None
            if wait_until:
                when = f"{timezone.localtime(wait_until):%H:%M}"
                message = (f"Read recently; next read after {when}." if state.last_ok
                           else f"Failed last time; will try again after {when}.")
                results.append({"source": key, "ok": True, "skipped": True, "message": message,
                                "wait_until": wait_until})
                continue
            found = new = kept = 0
            try:
                raws = source.fetch(client, cfg, since, sleep)
                found = len(raws)
                for raw in raws:
                    if not raw.url or not raw.external_id:
                        continue
                    value, matched, reasons, offer, keep = score(raw, cfg, now)
                    if not keep or value < cfg["OPPORTUNITY_MIN_SCORE"]:
                        continue
                    exists = Opportunity.objects.filter(source=key, external_id=raw.external_id[:200]).exists()
                    if not exists and _duplicate_elsewhere(raw, key):
                        continue
                    kept += 1
                    new += _save(key, raw, value, matched, reasons, offer)
                message = f"Read {found}, kept {kept} that fit, {new} new."
                ok = True
            except SourceError as exc:
                message, ok = f"Failed: {exc}", False
            except Exception as exc:  # a bug in one source must not stop the others
                log.exception("Source %s crashed", key)
                message, ok = f"Failed with an unexpected error: {type(exc).__name__}: {exc}", False
            state.last_run_at = now
            state.last_ok = ok
            state.last_found = found
            state.last_new = new
            state.last_message = message
            state.save()
            log.info("Opportunity source %s: %s", key, message)
            results.append({"source": key, "ok": ok, "skipped": False, "message": message, "new": new})
    finally:
        if own_client:
            client.close()
    purge(now)
    return results


def purge(now=None):
    """Remove old or expired opportunities you never acted on. Interested and converted ones stay."""
    now = now or timezone.now()
    keep_days = settings.SCOUT["OPPORTUNITY_KEEP_DAYS"]
    untouched = Opportunity.objects.filter(status__in=[Opportunity.Status.NEW, Opportunity.Status.IGNORED])
    old = untouched.filter(first_seen_at__lt=now - dt.timedelta(days=keep_days))
    expired = untouched.filter(deadline__lt=now - dt.timedelta(days=1))
    deleted = old.delete()[0] + expired.delete()[0]
    return deleted


def summary(results):
    """One plain sentence about a collection, for the page and the terminal."""
    new = sum(r.get("new", 0) for r in results)
    read = [r for r in results if not r["skipped"]]
    failed = [r for r in read if not r["ok"]]
    waiting = [r for r in results if r.get("wait_until")]
    if not read and waiting:
        soonest = min(r["wait_until"] for r in waiting)
        text = ("Nothing was read: every source was read recently. "
                f"The next one can be read after {timezone.localtime(soonest):%H:%M}.")
    else:
        text = f"{new} new opportunit{'y' if new == 1 else 'ies'}."
        if waiting:
            text += f" {len(waiting)} source{'s' if len(waiting) != 1 else ''} skipped because read recently."
    if failed:
        text += " Failed: " + ", ".join(SOURCES[r["source"]].label for r in failed) + " (see Sources)."
    return text
