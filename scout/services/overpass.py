"""Find businesses in OpenStreetMap through the Overpass API.

Data (c) OpenStreetMap contributors, licensed under the ODbL. The app shows
this attribution wherever OSM data appears.

Default servers, in the order tried (set OVERPASS_URLS in .env to change them):
- ovp.dresel.systems: free, no key, one database per continent. Any URL on
  this host is rewritten to the right continent for the country searched
  (its main /api/ path holds Europe only).
- overpass.private.coffee: worldwide data, no rate limit; tell them before
  large-scale use.
A server that fails is tried last for the next 15 minutes.
The main overpass-api.de server is for OSM community use and its policy
discourages apps like this one, so it is not in the default list.
"""

import logging
import re
import time
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup

from .regions import DRESEL_PATHS, continent_of
from .urls import normalize_url

log = logging.getLogger("scout.overpass")

# label -> (tag key, tag value)
PRESETS = {
    "dentist": ("amenity", "dentist", "Dentists"),
    "doctors": ("amenity", "doctors", "Doctors and GP practices"),
    "clinic": ("amenity", "clinic", "Clinics"),
    "pharmacy": ("amenity", "pharmacy", "Pharmacies"),
    "veterinary": ("amenity", "veterinary", "Vets"),
    "accountant": ("office", "accountant", "Accountants"),
    "lawyer": ("office", "lawyer", "Law firms"),
    "estate_agent": ("office", "estate_agent", "Estate and letting agents"),
    "insurance": ("office", "insurance", "Insurance brokers"),
    "logistics": ("office", "logistics", "Logistics companies"),
    "school": ("amenity", "school", "Schools"),
    "college": ("amenity", "college", "Colleges and training centres"),
    "driving_school": ("amenity", "driving_school", "Driving schools"),
    "hairdresser": ("shop", "hairdresser", "Hairdressers"),
    "beauty": ("shop", "beauty", "Beauty salons"),
    "car_repair": ("shop", "car_repair", "Car repair garages"),
    "plumber": ("craft", "plumber", "Plumbers"),
    "electrician": ("craft", "electrician", "Electricians"),
    "restaurant": ("amenity", "restaurant", "Restaurants"),
    "hotel": ("tourism", "hotel", "Hotels"),
    "guest_house": ("tourism", "guest_house", "Guest houses"),
    "gym": ("leisure", "fitness_centre", "Gyms"),
}

PRESET_CHOICES = [(k, v[2]) for k, v in PRESETS.items()]


def _quote(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


PLACE_TYPES = "^(city|town|village|suburb|quarter|neighbourhood)$"


def clean_place_name(name):
    """Tidy a typed place name so it matches the map's spelling.

    Map names are matched exactly, capitals included. Names typed all in
    lowercase or all in capitals ("port harcourt", "LAGOS") are turned into
    normal capitalisation; anything else is kept as typed ("McAllen").
    """
    name = " ".join((name or "").split())
    if name and (name.islower() or name.isupper()):
        name = re.sub(r"(^|[\s/\-(])([a-z])", lambda m: m.group(1) + m.group(2).upper(), name.lower())
    return name


def _name_filter(name):
    return f'["name"={_quote(clean_place_name(name))}]'


def build_query(area, key, value, country="", limit=200, timeout=60, radius_km=10):
    """Overpass QL for every node/way/relation with key=value in or near a named place.

    Two searches are combined, so it works however the place is mapped:
    1. inside an administrative boundary with that exact name, and
    2. within radius_km of a place point (city, town, suburb...) with that name.
    The second covers cities that spread over several boundaries (Port Harcourt
    covers parts of four local government areas) or whose boundary is named
    differently. A country code keeps both inside that country, which avoids
    mixing up places that share a name (Manchester, UK vs USA).
    """
    country_filter = ""
    lines = [f"[out:json][timeout:{int(timeout)}];"]
    if country:
        lines.append(f'area["ISO3166-1"={_quote(country.upper())}]["admin_level"="2"]->.c;')
        country_filter = "(area.c)"
    lines.append(f'area{_name_filter(area)}["boundary"="administrative"]->.a;')
    if radius_km:
        # Kept outside the union so the place points are not returned as results.
        lines.append(f'node["place"~"{PLACE_TYPES}"]{_name_filter(area)}{country_filter}->.p;')
    tag = f'nwr[{_quote(key)}={_quote(value)}]["name"]'
    lines.append("(")
    lines.append(f"  {tag}(area.a){country_filter};")
    if radius_km:
        lines.append(f"  {tag}(around.p:{int(radius_km * 1000)});")
    lines.append(");")
    lines.append(f"out center tags {int(limit)};")
    return "\n".join(lines)


def parse_elements(data, *, country, area="", category=""):
    """Turn an Overpass JSON response into rows for the importer."""
    rows = []
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        if not name:
            continue
        website = tags.get("website") or tags.get("contact:website") or tags.get("url") or ""
        phone = tags.get("phone") or tags.get("contact:phone") or tags.get("contact:mobile") or ""
        street = " ".join(p for p in [tags.get("addr:housenumber", ""), tags.get("addr:street", "")] if p)
        address = ", ".join(p for p in [street, tags.get("addr:postcode", "")] if p)
        rows.append(
            {
                "name": name[:255],
                "category": category,
                "address": address[:500],
                "city": (tags.get("addr:city") or area)[:120],
                "country": country.upper(),
                "phone": phone.split(";")[0].strip()[:60],
                "website": normalize_url(website.split(";")[0])[:500],
                "source_ref": f"{el.get('type')}/{el.get('id')}",
                "raw": tags,
            }
        )
    return rows


class OverpassError(Exception):
    """Every Overpass server failed. The message says what each one answered."""


RETRY_STATUSES = {429, 502, 503, 504}


class BadAnswer(Exception):
    """The server answered, but not with usable results (error page or query error).

    retry_here: True when waiting and asking the same server again may help
    (rate limit, busy, timeout). False when that server cannot run the query,
    so the next server should be tried straight away.
    """

    def __init__(self, message, retry_here=False):
        super().__init__(message)
        self.retry_here = retry_here


BUSY_WORDS = ("rate_limited", "rate limit", "too many", "timeout", "timed out", "try again", "dispatcher", "busy")


def _error_page_text(text):
    """Pull the human-readable message out of an Overpass HTML/XML error page."""
    try:
        soup = BeautifulSoup(text, "html.parser")
        parts = [p.get_text(" ", strip=True) for p in soup.find_all("p")]
        message = " ".join(p for p in parts if p) or soup.get_text(" ", strip=True)
    except Exception:
        message = text
    message = " ".join((message or "").split()).replace(" :", ":")
    marker = message.lower().find("error")
    if marker > 0:
        message = message[marker:]
    return message[:240]


def _snippet(text, size=160):
    return " ".join((text or "").split())[:size]


def _read(resp):
    """Return the JSON data, or raise BadAnswer if the server sent something else.

    Overpass servers sometimes answer 200 with an HTML or XML error page
    (busy, rate limited, maintenance), or with JSON whose "remark" says the
    query failed (timeout, out of memory). Both mean "try again or elsewhere",
    not "no businesses here".
    """
    try:
        data = resp.json()
    except ValueError:
        message = _error_page_text(resp.text) or "empty answer"
        busy = any(word in message.lower() for word in BUSY_WORDS)
        raise BadAnswer(f"sent an error page: {message}", retry_here=busy)
    remark = str(data.get("remark") or "")
    if any(word in remark.lower() for word in ("error", "timed out", "timeout", "out of memory", "abort")):
        busy = any(word in remark.lower() for word in BUSY_WORDS)
        raise BadAnswer(f"query failed on the server ({_snippet(remark)})", retry_here=busy)
    if "elements" not in data:
        raise BadAnswer("answer had no results list")
    return data


def _plain_reason(exc):
    if isinstance(exc, BadAnswer):
        return str(exc)
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return {
            429: "too many requests (429)",
            502: "server overloaded (502)",
            503: "server unavailable (503)",
            504: "query timed out on the server (504)",
        }.get(code, f"HTTP {code}")
    if isinstance(exc, httpx.TimeoutException):
        return "no answer in time"
    if isinstance(exc, httpx.HTTPError):
        return f"connection failed ({type(exc).__name__})"
    return str(exc)


# Servers that failed recently are tried last for a while, so one broken
# server does not slow every search down. Kept per process.
COOLDOWN_SECONDS = 15 * 60
_cooldown = {}


def _mark_failed(endpoint):
    _cooldown[endpoint] = time.time() + COOLDOWN_SECONDS


def _order_by_health(endpoints):
    now = time.time()
    healthy = [e for e in endpoints if _cooldown.get(e, 0) <= now]
    resting = [e for e in endpoints if _cooldown.get(e, 0) > now]
    return healthy + resting


def resolve_endpoints(endpoints, country=""):
    """Point regional servers at the right continent; drop them if the country is unknown.

    Returns a list of (endpoint, note) pairs. Notes explain skipped servers.
    """
    if isinstance(endpoints, str):
        endpoints = [e.strip() for e in endpoints.split(",") if e.strip()]
    resolved, notes = [], []
    continent = continent_of(country)
    for endpoint in endpoints:
        parts = urlsplit(endpoint)
        if parts.hostname == "ovp.dresel.systems":
            if not continent:
                notes.append(f"ovp.dresel.systems skipped: no region known for country '{country or '?'}'")
                continue
            endpoint = f"{parts.scheme}://{parts.netloc}{DRESEL_PATHS[continent]}"
        if endpoint not in resolved:
            resolved.append(endpoint)
    return resolved, notes


def fetch(area, key, value, *, country="", limit=200, endpoints, user_agent, category="",
          client=None, attempts=3, sleep=time.sleep, radius_km=10, report=None):
    """Run the query and return importer rows.

    Tries each endpoint in order. Busy answers (429, 502, 503, 504), error
    pages, failed queries and timeouts are retried with a growing pause before
    moving to the next endpoint. Raises OverpassError if all of them fail.

    report: optional dict, filled with "server" (the one that answered) and
    "failures" (what went wrong on the others), for showing in the app.
    """
    area = clean_place_name(area)
    endpoints, notes = resolve_endpoints(endpoints, country)
    endpoints = _order_by_health(endpoints)
    query = build_query(area, key, value, country, limit, radius_km=radius_km)
    own_client = client is None
    client = client or httpx.Client(timeout=120, headers={"User-Agent": user_agent})
    failures = list(notes)
    if report is not None:
        report["failures"] = failures
        report["server"] = ""
    try:
        for endpoint in endpoints:
            host = urlsplit(endpoint).hostname
            label = host + (urlsplit(endpoint).path.replace("/interpreter", "") if host == "ovp.dresel.systems" else "")
            for attempt in range(1, attempts + 1):
                try:
                    resp = client.post(endpoint, data={"data": query})
                    resp.raise_for_status()
                    data = _read(resp)
                    rows = parse_elements(data, country=country, area=area, category=category or value)
                    log.info("Overpass %s answered with %s businesses", label, len(rows))
                    if report is not None:
                        report["server"] = label
                    _cooldown.pop(endpoint, None)
                    return rows
                except (httpx.HTTPError, BadAnswer) as exc:
                    if isinstance(exc, BadAnswer):
                        retryable = exc.retry_here
                    else:
                        retryable = isinstance(exc, (httpx.TimeoutException, httpx.TransportError)) or (
                            isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in RETRY_STATUSES
                        )
                    log.warning("Overpass %s attempt %s failed: %s", label, attempt, _plain_reason(exc))
                    if not retryable or attempt == attempts:
                        failures.append(f"{label}: {_plain_reason(exc)}")
                        _mark_failed(endpoint)
                        break
                    sleep(5 * attempt)
    finally:
        if own_client:
            client.close()
    if not endpoints:
        failures.append("no map server configured for this country")
    raise OverpassError("All OpenStreetMap servers failed. " + "; ".join(failures) + ". Try again in a few minutes.")
