"""Score an opportunity from 0 to 100 for how well it fits you, with the reasons.

Tune the numbers here. Every point added or removed comes with a reason
shown in the app, so a score is never a mystery.
"""

import datetime as dt

from .base import contains_any

BASE = {"dev_hiring": 20, "manual_work": 20, "tender": 20, "help_request": 30}

CONTRACT_WORDS = ["contract", "contractor", "freelance", "freelancer", "part-time", "part time", "consultant",
                  "consultancy", "project-based", "fixed-term", "temporary", "short-term", "b2b"]
REMOTE_OK_WORDS = ["worldwide", "anywhere", "global", "africa", "nigeria", "emea", "any location", "any country",
                   "remote-first", "fully remote", "100% remote"]
RESTRICTED_WORDS = ["us only", "usa only", "u.s. only", "united states only", "uk only", "eu only", "europe only",
                    "must be based in", "must reside in", "must be located in", "only applicants from",
                    "us citizens", "security clearance", "us-based", "canada only"]
AUTOMATION_HINTS = ["excel", "spreadsheet", "spreadsheets", "manual", "invoice", "invoices", "invoicing",
                    "paperwork", "copy and paste", "data entry", "reconciliation", "reports", "scheduling",
                    "filing", "typing"]
BAD_WORDS = ["internship", "intern", "unpaid", "equity only", "commission only", "volunteer"]

OFFERS = {
    "dev_hiring": "Offer to start on contract now while they recruit, or to take a defined piece of the backend work.",
    "manual_work": "Offer to automate this work with a small tool or integration, priced below a year of the role's salary.",
    "tender": "Check eligibility and the deadline, then bid, or partner with a registered local firm.",
    "help_request": "Reply directly with a short, specific proposal and one relevant example of your work.",
}


def score(raw, cfg, now=None):
    """Returns (score, matched_keywords, reasons, suggested_offer, keep).

    keep is False when the opportunity should not be stored (too old, closed,
    or irrelevant).
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    text = f"{raw.title}\n{raw.company}\n{raw.location}\n{raw.extra.get('job_type', '')}\n{raw.description}"
    head = f"{raw.title} {raw.location} {raw.extra.get('job_type', '')}"
    points = BASE.get(raw.kind, 20)
    reasons = [f"+{points} {raw.kind.replace('_', ' ')} signal"]
    matched = []

    def add(amount, reason):
        nonlocal points
        points += amount
        reasons.append(f"{'+' if amount >= 0 else ''}{amount} {reason}")

    skills = contains_any(text, cfg["SKILL_KEYWORDS"])
    if raw.kind in ("dev_hiring", "help_request"):
        if not skills and raw.kind == "dev_hiring":
            return 0, [], ["no match with your skills"], "", False
        if skills:
            matched += skills
            add(min(32, 8 * len(skills)), "matches your skills: " + ", ".join(skills[:4]))
        if contains_any(head + " " + raw.description[:600], CONTRACT_WORDS):
            add(12, "contract or freelance work")
    elif raw.kind == "manual_work":
        tasks = contains_any(text, cfg["MANUAL_WORK_TERMS"])
        hints = contains_any(text, AUTOMATION_HINTS)
        if not tasks and not hints:
            return 0, [], ["no manual work found"], "", False
        matched += tasks + [h for h in hints if h not in tasks]
        if tasks:
            add(min(30, 10 * len(tasks)), "manual role: " + ", ".join(tasks[:3]))
        if hints:
            add(min(15, 5 * len(hints)), "automatable tasks: " + ", ".join(hints[:4]))
    elif raw.kind == "tender":
        terms = contains_any(text, cfg["TENDER_TERMS"])
        if not terms:
            return 0, [], ["not a software tender"], "", False
        matched += terms
        add(min(32, 8 * len(terms)), "software scope: " + ", ".join(terms[:4]))
        if skills:
            matched += [s for s in skills if s not in matched]
            add(min(12, 4 * len(skills)), "mentions your stack")

    location_text = f"{raw.location} {raw.title} {raw.description[:800]}"
    if raw.kind != "tender":
        if contains_any(location_text, RESTRICTED_WORDS) and not contains_any(location_text, REMOTE_OK_WORDS):
            add(-15, "limited to applicants in certain countries")
        elif raw.remote or contains_any(location_text, REMOTE_OK_WORDS):
            add(10, "remote or open worldwide")
    if raw.country in ("NG",) or contains_any(raw.location, ["nigeria", "africa"]):
        add(10, "in Nigeria or Africa")

    if contains_any(head, BAD_WORDS):
        add(-25, "internship, unpaid or commission-only")

    if raw.posted_at:
        age = (now - raw.posted_at).total_seconds() / 86400
        if age > cfg["OPPORTUNITY_MAX_AGE_DAYS"]:
            return 0, matched, ["too old"], "", False
        if age <= 3:
            add(10, "posted in the last 3 days")
        elif age <= 7:
            add(5, "posted this week")

    if raw.deadline:
        days_left = (raw.deadline - now).total_seconds() / 86400
        if days_left < 0:
            return 0, matched, ["deadline passed"], "", False
        if days_left < 4:
            add(-10, "deadline in under 4 days")

    final = max(0, min(100, points))
    return final, sorted(set(matched)), reasons, OFFERS.get(raw.kind, ""), True
