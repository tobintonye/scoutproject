"""Website checker.

Checks one homepage per business, politely:
- reads robots.txt first and skips the site if it asks crawlers to stay out,
- sends a User-Agent that says who you are,
- fetches only the homepage (plus the free PageSpeed API, if enabled),
- limits how many sites are checked at once.

The network-facing pieces (HTTP clients, certificate lookup, PageSpeed) are
passed in, so tests can run without the internet.
"""

import asyncio
import datetime as dt
import logging
import re
import socket
import ssl
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from . import findings as F

log = logging.getLogger("scout.checker")

PAGESPEED_ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
SLOW_MOBILE_THRESHOLD = 50
SSL_WARNING_DAYS = 14
OLD_COPYRIGHT_YEARS = 3
MAX_HTML_BYTES = 2_000_000

# Minimum major versions considered current. Raise these as new versions ship.
MIN_CMS_MAJOR = {"wordpress": 6, "joomla": 4, "drupal": 9}
MIN_JQUERY_MAJOR = 3

CONTACT_WORDS = re.compile(
    r"contact|book|booking|appointment|reserve|schedule|enquir|inquir|get in touch|quote",
    re.I,
)
CONTACT_HREFS = re.compile(r"wa\.me|whatsapp|calendly|setmore|fresha|booksy|acuityscheduling|simplybook", re.I)
COPYRIGHT_RE = re.compile(
    r"(?:©|\(c\)|copyright)\D{0,40}?((?:19|20)\d{2})(?:\s*[-–—/]\s*((?:19|20)\d{2}))?",
    re.I,
)
JQUERY_RES = [
    re.compile(r"jquery[-.](\d+)\.(\d+)", re.I),
    re.compile(r"/jquery/(\d+)\.(\d+)", re.I),
    re.compile(r"jquery(?:\.min)?\.js\?ver=(\d+)\.(\d+)", re.I),
]
GENERATOR_RE = re.compile(r"(wordpress|joomla|drupal)\D*(\d+)(?:\.(\d+))?", re.I)


@dataclass
class FindingResult:
    code: str
    title: str
    detail: str = ""
    points: int = 0

    @classmethod
    def make(cls, code, detail=""):
        info = F.FINDINGS[code]
        return cls(code=code, title=info.title, detail=detail, points=info.points)


@dataclass
class SiteReport:
    checked_url: str = ""
    final_url: str = ""
    http_status: int | None = None
    reachable: bool = False
    https_ok: bool = False
    ssl_expires: dt.date | None = None
    response_ms: int | None = None
    pagespeed_mobile: int | None = None
    contact_page_url: str = ""
    skipped: bool = False
    notes: list = field(default_factory=list)
    findings: list = field(default_factory=list)

    def add(self, code, detail=""):
        if not any(f.code == code for f in self.findings):
            self.findings.append(FindingResult.make(code, detail))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def is_ssl_error(exc):
    """True when an httpx error was caused by a certificate or TLS problem."""
    seen = set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLError):
            return True
        text = str(current).lower()
        if any(k in text for k in ("certificate", "ssl", "tls", "handshake")):
            return True
        current = current.__cause__ or current.__context__
    return False


def get_cert_expiry(host, port=443, timeout=10):
    """Return the expiry date of the certificate a host serves, or None."""
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                not_after = tls.getpeercert().get("notAfter")
        if not not_after:
            return None
        return dt.datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), dt.timezone.utc).date()
    except (OSError, ssl.SSLError, ValueError):
        return None


async def fetch_pagespeed(client, url, api_key=""):
    """Return the PageSpeed Insights mobile performance score (0 to 100) or None."""
    params = {"url": url, "strategy": "mobile", "category": "performance"}
    if api_key:
        params["key"] = api_key
    try:
        resp = await client.get(PAGESPEED_ENDPOINT, params=params, timeout=90)
        if resp.status_code != 200:
            log.info("PageSpeed returned %s for %s", resp.status_code, url)
            return None
        score = resp.json()["lighthouseResult"]["categories"]["performance"]["score"]
        return None if score is None else round(float(score) * 100)
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        log.info("PageSpeed failed for %s: %s", url, exc)
        return None


def _years_in(text):
    years = []
    for match in COPYRIGHT_RE.finditer(text):
        years.extend(int(y) for y in match.groups() if y)
    return years


def analyze_html(html, base_url, today):
    """Inspect page HTML. Returns (list of (code, detail), contact_page_url)."""
    out = []
    soup = BeautifulSoup(html, "html.parser")

    viewport = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
    if not viewport:
        out.append((F.NO_MOBILE_VIEWPORT, "No viewport meta tag, so phones show the desktop layout."))

    years = _years_in(soup.get_text(" "))
    years = [y for y in years if y <= today.year]
    if years:
        newest = max(years)
        if today.year - newest >= OLD_COPYRIGHT_YEARS:
            out.append((F.OLD_COPYRIGHT, f"Footer copyright year is {newest}."))

    outdated = []
    generator = soup.find("meta", attrs={"name": re.compile(r"^generator$", re.I)})
    if generator and generator.get("content"):
        m = GENERATOR_RE.search(generator["content"])
        if m:
            cms, major = m.group(1).lower(), int(m.group(2))
            if major < MIN_CMS_MAJOR[cms]:
                outdated.append(f"{m.group(1)} {major}{'.' + m.group(3) if m.group(3) else ''}")
    jquery = None
    for script in soup.find_all("script", src=True):
        src = script["src"]
        if "migrate" in src.lower():
            continue
        for rx in JQUERY_RES:
            m = rx.search(src)
            if m:
                jquery = (int(m.group(1)), int(m.group(2)))
                break
        if jquery:
            break
    if jquery and jquery[0] < MIN_JQUERY_MAJOR:
        outdated.append(f"jQuery {jquery[0]}.{jquery[1]}")
    if outdated:
        out.append((F.OUTDATED_TECH, "Detected: " + ", ".join(outdated) + "."))

    contact_page = ""
    has_path = False
    for form in soup.find_all("form"):
        if form.find("textarea") or form.find("input", attrs={"type": re.compile("email", re.I)}):
            has_path = True
            break
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(" ", strip=True)
        if CONTACT_HREFS.search(href):
            has_path = True
        if href.lower().startswith(("mailto:", "tel:", "javascript:")):
            continue
        if CONTACT_WORDS.search(href) or CONTACT_WORDS.search(text):
            has_path = True
            if not contact_page and re.search(r"contact", href + " " + text, re.I):
                contact_page = urljoin(base_url, href)
    if not has_path:
        out.append((F.NO_CONTACT_PATH, "No contact form, contact page, booking link or WhatsApp link on the homepage."))

    return out, contact_page


async def _robots_allows(client, origin, url, user_agent):
    try:
        resp = await client.get(origin + "/robots.txt", timeout=10)
    except httpx.HTTPError:
        return True
    if resp.status_code != 200:
        return True
    parser = RobotFileParser()
    parser.parse(resp.text.splitlines())
    return parser.can_fetch(user_agent, url)


async def _get(client, url):
    start = time.perf_counter()
    resp = await client.get(url)
    elapsed = int((time.perf_counter() - start) * 1000)
    return resp, elapsed


# ---------------------------------------------------------------------------
# Main entry points
# ---------------------------------------------------------------------------

async def check_website(
    url,
    client,
    insecure_client,
    *,
    user_agent="WebsiteHealthScout",
    today=None,
    cert_lookup=None,
    pagespeed=None,
):
    """Check one website and return a SiteReport.

    client / insecure_client: httpx.AsyncClient (the second skips certificate
    verification, used only to inspect sites whose certificate is broken).
    cert_lookup: callable(host) -> date | None, run in a thread.
    pagespeed: async callable(url) -> int | None.
    """
    today = today or dt.date.today()
    report = SiteReport(checked_url=url or "")

    if not url:
        report.add(F.NO_WEBSITE, "The listing has no website address.")
        return report

    parts = urlsplit(url)
    host = parts.hostname or ""
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    https_url = f"https://{parts.netloc}{path}"
    http_url = f"http://{parts.netloc}{path}"

    if not await _robots_allows(client, f"https://{parts.netloc}", https_url, user_agent):
        report.skipped = True
        report.notes.append("Skipped: the site's robots.txt asks crawlers not to fetch this page.")
        return report

    resp = None
    elapsed = None
    error = None
    try:
        resp, elapsed = await _get(client, https_url)
    except httpx.HTTPError as exc:
        if is_ssl_error(exc):
            report.add(F.SSL_INVALID, "Browsers reject the certificate: " + str(exc)[:200])
            try:
                resp, elapsed = await _get(insecure_client, https_url)
            except httpx.HTTPError as exc2:
                error = exc2
        else:
            error = exc

    if resp is None:
        try:
            resp, elapsed = await _get(client, http_url)
        except httpx.HTTPError as exc:
            error = exc

    if resp is None:
        report.add(F.SITE_DOWN, f"Could not connect: {str(error)[:200] or type(error).__name__}.")
        return report

    report.final_url = str(resp.url)
    report.http_status = resp.status_code
    report.response_ms = elapsed
    final_scheme = urlsplit(report.final_url).scheme

    if resp.status_code >= 400:
        report.add(F.SITE_DOWN, f"The homepage returns an error (HTTP {resp.status_code}).")
        return report

    report.reachable = True
    report.https_ok = final_scheme == "https" and not any(f.code == F.SSL_INVALID for f in report.findings)
    if final_scheme != "https":
        report.add(F.NO_HTTPS, "The site loads over plain HTTP and does not redirect to HTTPS.")

    if report.https_ok and cert_lookup:
        final_host = urlsplit(report.final_url).hostname or host
        expires = await asyncio.to_thread(cert_lookup, final_host)
        report.ssl_expires = expires
        if expires:
            days_left = (expires - today).days
            if days_left < 0:
                report.add(F.SSL_INVALID, f"The certificate expired on {expires:%d %B %Y}.")
            elif days_left <= SSL_WARNING_DAYS:
                report.add(F.SSL_EXPIRING, f"The certificate expires on {expires:%d %B %Y} ({days_left} days).")

    content_type = resp.headers.get("content-type", "")
    if "html" in content_type or not content_type:
        html = resp.text[:MAX_HTML_BYTES]
        results, contact_page = analyze_html(html, report.final_url, today)
        for code, detail in results:
            report.add(code, detail)
        report.contact_page_url = contact_page
    else:
        report.notes.append(f"Homepage is not HTML ({content_type}); content checks skipped.")

    if pagespeed:
        score = await pagespeed(report.final_url)
        report.pagespeed_mobile = score
        if score is not None and score < SLOW_MOBILE_THRESHOLD:
            report.add(F.SLOW_MOBILE, f"Google PageSpeed mobile performance score: {score}/100.")

    return report


def build_clients(user_agent, timeout, transport=None):
    """Create the verified and unverified async clients used by check_many."""
    common = dict(
        headers={"User-Agent": user_agent, "Accept": "text/html,application/xhtml+xml"},
        timeout=httpx.Timeout(timeout),
        follow_redirects=True,
        max_redirects=8,
    )
    if transport is not None:
        return (
            httpx.AsyncClient(transport=transport, **common),
            httpx.AsyncClient(transport=transport, **common),
        )
    return httpx.AsyncClient(verify=True, **common), httpx.AsyncClient(verify=False, **common)


async def check_many(items, *, user_agent, timeout=15, concurrency=8, pagespeed_enabled=False,
                     pagespeed_key="", transport=None, cert_lookup=get_cert_expiry, today=None):
    """Check many sites. items: iterable of (key, url). Returns {key: SiteReport}."""
    client, insecure = build_clients(user_agent, timeout, transport)
    semaphore = asyncio.Semaphore(max(1, concurrency))
    results = {}

    async def pagespeed(url):
        return await fetch_pagespeed(client, url, pagespeed_key)

    async def run(key, url):
        async with semaphore:
            try:
                results[key] = await check_website(
                    url, client, insecure,
                    user_agent=user_agent,
                    today=today,
                    cert_lookup=cert_lookup,
                    pagespeed=pagespeed if pagespeed_enabled else None,
                )
            except Exception as exc:  # one bad site must not stop the batch
                log.exception("Check failed for %s", url)
                report = SiteReport(checked_url=url or "")
                report.notes.append(f"Checker error: {exc}")
                results[key] = report

    try:
        await asyncio.gather(*(run(k, u) for k, u in items))
    finally:
        await client.aclose()
        await insecure.aclose()
    return results
