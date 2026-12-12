"""UK Companies House API (free key from developer.company-information.service.gov.uk).

Used for two things:
1. Confirming whether a UK business is a limited company or LLP. Under PECR
   you may send B2B marketing email to these without prior consent; sole
   traders and ordinary partnerships are treated like individuals.
2. The New Business Watcher: companies incorporated recently.

Default rate limit: 600 requests per 5 minutes per key.
"""

import re

import httpx

BASE_URL = "https://api.company-information.service.gov.uk"

# Handy SIC code groups for the New Business Watcher form.
SIC_PRESETS = {
    "dental": ("86230", "Dental practices"),
    "medical": ("86210,86220,86900", "Medical practices and clinics"),
    "accounting": ("69201,69202,69203", "Accounting and bookkeeping"),
    "legal": ("69101,69102,69109", "Legal services"),
    "property": ("68310,68320", "Estate and letting agents"),
    "education": ("85590,85600", "Training and education"),
    "logistics": ("49410,52290,53202", "Freight, logistics and couriers"),
    "construction": ("41201,41202,43999", "Construction"),
    "hair_beauty": ("96020", "Hair and beauty"),
    "restaurants": ("56101,56102", "Restaurants and takeaways"),
}
SIC_CHOICES = [(k, v[1]) for k, v in SIC_PRESETS.items()]

_SUFFIXES = re.compile(r"\b(limited|ltd|plc|llp|lp|the|uk|co|company)\b", re.I)


def map_company_type(ch_type):
    """Map a Companies House company_type to our CompanyType value."""
    t = (ch_type or "").lower()
    if t == "llp":
        return "llp"
    if t in {"ltd", "plc"} or t.startswith("private-limited"):
        return "limited"
    return "other" if t else "unknown"


def normalize_name(name):
    name = (name or "").lower().replace("&", " and ")
    name = re.sub(r"[^a-z0-9 ]+", " ", name)
    name = _SUFFIXES.sub(" ", name)
    return " ".join(name.split())


class CompaniesHouse:
    def __init__(self, api_key, client=None):
        if not api_key:
            raise ValueError("Set COMPANIES_HOUSE_API_KEY in .env to use Companies House.")
        self.client = client or httpx.Client(base_url=BASE_URL, auth=(api_key, ""), timeout=30)

    def close(self):
        self.client.close()

    def search(self, name, limit=10):
        resp = self.client.get("/search/companies", params={"q": name, "items_per_page": limit})
        resp.raise_for_status()
        return resp.json().get("items", [])

    def find_match(self, name, postcode=""):
        """Return the best exact-name match (active companies first), or None."""
        target = normalize_name(name)
        if not target:
            return None
        matches = [i for i in self.search(name) if normalize_name(i.get("title")) == target]
        if postcode:
            pc = postcode.replace(" ", "").lower()
            by_pc = [i for i in matches if pc in (i.get("address_snippet") or "").replace(" ", "").lower()]
            matches = by_pc or matches
        matches.sort(key=lambda i: i.get("company_status") != "active")
        return matches[0] if matches else None

    def new_companies(self, incorporated_from, incorporated_to, sic_codes, size=100):
        params = {
            "incorporated_from": incorporated_from.isoformat(),
            "incorporated_to": incorporated_to.isoformat(),
            "company_status": "active",
            "size": size,
        }
        if sic_codes:
            params["sic_codes"] = sic_codes
        resp = self.client.get("/advanced-search/companies", params=params)
        if resp.status_code == 404:  # no results
            return []
        resp.raise_for_status()
        return resp.json().get("items", [])


def rows_from_new_companies(items, category=""):
    rows = []
    for item in items:
        addr = item.get("registered_office_address") or {}
        address = ", ".join(p for p in [addr.get("address_line_1"), addr.get("address_line_2"), addr.get("postal_code")] if p)
        rows.append(
            {
                "name": (item.get("company_name") or "").strip()[:255],
                "country": "GB",
                "city": (addr.get("locality") or "")[:120],
                "address": address[:500],
                "category": category or ",".join(item.get("sic_codes") or []),
                "company_number": item.get("company_number", ""),
                "company_type": map_company_type(item.get("company_type")),
                "source_ref": item.get("company_number", ""),
                "raw": item,
            }
        )
    return [r for r in rows if r["name"]]


def confirm_business(business, api):
    """Look the business up and record its type and number. Returns the match or None."""
    postcode = ""
    m = re.search(r"[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}", business.address or "", re.I)
    if m:
        postcode = m.group(0)
    match = api.find_match(business.name, postcode)
    if match:
        business.company_type = map_company_type(match.get("company_type"))
        business.company_number = match.get("company_number", "")
        business.save(update_fields=["company_type", "company_number", "updated_at"])
    return match
