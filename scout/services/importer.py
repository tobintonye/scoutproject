"""Create or update Business rows from discovery sources and CSV files."""

import csv
import io

from django.db import transaction

from scout.models import Business

from .urls import domain_of, normalize_url

CSV_COLUMNS = ["name", "country", "website", "phone", "city", "address", "category", "company_number"]
REQUIRED = ["name", "country"]


def _find_existing(row, source):
    ref = row.get("source_ref")
    if ref:
        found = Business.objects.filter(source=source, source_ref=ref).first()
        if found:
            return found
    domain = domain_of(row.get("website", ""))
    if domain:
        for candidate in Business.objects.filter(country=row["country"], website__icontains=domain):
            if candidate.domain == domain:
                return candidate
    return Business.objects.filter(
        name__iexact=row["name"], city__iexact=row.get("city", ""), country=row["country"]
    ).first()


@transaction.atomic
def upsert_businesses(rows, source):
    """Returns (created, updated, ids). Never overwrites a filled field with a blank one.

    ids lists every business created or matched, so callers can check them.
    """
    created = updated = 0
    ids = []
    fields = ["category", "address", "city", "phone", "website", "company_number", "company_type"]
    for row in rows:
        row = dict(row)
        row["country"] = (row.get("country") or "").upper()[:2]
        row["website"] = normalize_url(row.get("website", ""))
        existing = _find_existing(row, source)
        if existing:
            changed = False
            for f in fields:
                new = row.get(f)
                fill_blank = new and not getattr(existing, f)
                better_type = f == "company_type" and new and existing.company_type == "unknown" and new != "unknown"
                if fill_blank or better_type:
                    setattr(existing, f, new)
                    changed = True
            if changed:
                existing.save()
                updated += 1
            ids.append(existing.pk)
            continue
        business = Business.objects.create(
            name=row["name"],
            category=row.get("category", ""),
            address=row.get("address", ""),
            city=row.get("city", ""),
            country=row["country"],
            phone=row.get("phone", ""),
            website=row["website"],
            source=source,
            source_ref=row.get("source_ref", ""),
            company_number=row.get("company_number", ""),
            company_type=row.get("company_type") or Business.CompanyType.UNKNOWN,
            raw=row.get("raw") or {},
        )
        ids.append(business.pk)
        created += 1
    return created, updated, ids


def parse_csv(text):
    """Returns (rows, errors). Column names are case-insensitive."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames:
        return [], ["The file is empty."]
    header = {h: (h or "").strip().lower() for h in reader.fieldnames}
    missing = [c for c in REQUIRED if c not in header.values()]
    if missing:
        return [], [f"Missing required column(s): {', '.join(missing)}."]
    rows, errors = [], []
    for line_no, raw in enumerate(reader, start=2):
        row = {header[k]: (v or "").strip() for k, v in raw.items() if k is not None and header[k] in CSV_COLUMNS}
        if not row.get("name"):
            errors.append(f"Line {line_no}: name is empty, skipped.")
            continue
        country = row.get("country", "").upper()
        if len(country) != 2 or not country.isalpha():
            errors.append(f"Line {line_no}: country must be a two-letter code like GB or NG, skipped.")
            continue
        row["country"] = country
        rows.append(row)
    return rows, errors
