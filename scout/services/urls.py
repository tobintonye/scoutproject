"""Small URL helpers shared by the importer, checker and compliance rules."""

from urllib.parse import urlsplit


def normalize_url(value):
    """Return a URL with a scheme, or "" for empty input.

    "example.com" -> "https://example.com"
    """
    value = (value or "").strip()
    if not value:
        return ""
    if value.startswith("//"):
        value = "https:" + value
    if "://" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    if not parts.netloc:
        return ""
    path = parts.path or "/"
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}{query}"


def domain_of(value):
    """Return the host without "www.", e.g. "https://www.Example.com/x" -> "example.com"."""
    if not value:
        return ""
    if "@" in value and "://" not in value:  # an email address
        return value.rsplit("@", 1)[-1].strip().lower()
    host = urlsplit(normalize_url(value)).hostname or ""
    host = host.lower()
    return host[4:] if host.startswith("www.") else host


def same_site(url_a, url_b):
    """True when both URLs belong to the same registrable-ish domain.

    Uses a suffix match so that "contact.example.com" counts as example.com.
    """
    a, b = domain_of(url_a), domain_of(url_b)
    if not a or not b:
        return False
    return a == b or a.endswith("." + b) or b.endswith("." + a)
