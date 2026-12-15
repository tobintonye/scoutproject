"""Shared pieces for opportunity sources."""

import datetime as dt
import re
import time
from dataclasses import dataclass, field

import httpx
from bs4 import BeautifulSoup
from django.utils import timezone


class SourceError(Exception):
    """A source could not be read. The message is shown on the Sources page."""


@dataclass
class RawOpportunity:
    external_id: str
    kind: str
    title: str
    url: str
    company: str = ""
    location: str = ""
    country: str = ""
    remote: bool = False
    posted_at: dt.datetime | None = None
    deadline: dt.datetime | None = None
    value_text: str = ""
    description: str = ""
    extra: dict = field(default_factory=dict)


def clean_text(html_or_text, limit=6000):
    """Plain text from HTML, whitespace tidied, cut to a sensible length."""
    if not html_or_text:
        return ""
    text = str(html_or_text)
    if "<" in text and ">" in text:
        soup = BeautifulSoup(text, "html.parser")
        for tag in soup.find_all(["p", "br", "li", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6"]):
            tag.insert_before("\n")
            tag.insert_after("\n")
        text = soup.get_text(" ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r" ([,.;:!?)])", r"\1", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit]


def first_line(text, limit=200):
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return ""


def parse_date(value):
    """Best-effort parse of the date formats these sources use. Returns an aware datetime or None."""
    if value in (None, "", 0):
        return None
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
    text = str(value).strip()
    if text.isdigit():
        return parse_date(int(text))
    candidates = [text, text.replace("Z", "+00:00")]
    for candidate in candidates:
        try:
            parsed = dt.datetime.fromisoformat(candidate)
            return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed, dt.timezone.utc)
        except ValueError:
            pass
    formats = ("%a, %d %b %Y %H:%M:%S %z", "%Y-%m-%d %H:%M:%S", "%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y", "%d %b %Y")
    for fmt in formats:
        for candidate in (text, text[:10], text[:11]):
            try:
                parsed = dt.datetime.strptime(candidate.strip(), fmt)
            except ValueError:
                continue
            return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed, dt.timezone.utc)
    return None


def get_json(client, url, params=None, pause=0.0, sleep=time.sleep):
    """GET a JSON document with readable errors."""
    if pause:
        sleep(pause)
    try:
        resp = client.get(url, params=params)
    except httpx.TimeoutException:
        raise SourceError("no answer in time")
    except httpx.HTTPError as exc:
        raise SourceError(f"connection failed ({type(exc).__name__})")
    if resp.status_code in (403, 429):
        raise SourceError(f"rate limited or refused (HTTP {resp.status_code}); it will be tried again later")
    if resp.status_code == 401:
        raise SourceError("the API key was rejected (HTTP 401); check it in .env")
    if resp.status_code >= 400:
        raise SourceError(f"HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError:
        raise SourceError("answer was not JSON: " + " ".join(resp.text.split())[:120])


def contains_any(text, words):
    text = (text or "").lower()
    return [w for w in words if re.search(r"(?<![a-z0-9])" + re.escape(w.lower()) + r"(?![a-z0-9])", text)]
