"""Collect opportunities from every enabled source, score them and save the good ones."""

import datetime as dt
import logging
import re
import time

import httpx
from django.conf import settings
from django.db import transaction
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


def next_allowed(source, state, now):
    if not state or not state.last_run_at:
        return None
    allowed = state.last_run_at + dt.timedelta(hours=source.min_hours)
    return allowed if allowed > now else None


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


def collect(keys=None, client=None, now=None, sleep=time.sleep, respect_intervals=True):
    """Run the sources. Returns a list of per-source result dicts."""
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
            wait_until = next_allowed(source, state, now) if respect_intervals else None
            if wait_until:
                results.append({"source": key, "ok": True, "skipped": True,
                                "message": f"Read recently; next read after {timezone.localtime(wait_until):%H:%M}."})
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
    new = sum(r.get("new", 0) for r in results)
    failed = [r["source"] for r in results if not r["ok"] and not r["skipped"]]
    text = f"{new} new opportunit{'y' if new == 1 else 'ies'}."
    if failed:
        text += " Failed: " + ", ".join(SOURCES[f].label for f in failed) + " (see Sources)."
    return text
