import json

import httpx
from django.conf import settings
from django.test import override_settings

from scout.models import Business, Contact

MODERN_HTML = """<!doctype html><html><head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="WordPress 6.6.2">
<script src="/wp-includes/js/jquery/jquery.min.js?ver=3.7.1"></script>
</head><body>
<a href="/contact-us/">Contact us</a>
<footer>&copy; 2026 Bright Smile Dental</footer>
</body></html>"""

OLD_HTML = """<html><head>
<meta name="generator" content="WordPress 5.2.4">
<script src="/wp-includes/js/jquery/jquery.js?ver=1.12.4"></script>
<script src="/wp-includes/js/jquery/jquery-migrate.min.js?ver=3.4.1"></script>
</head><body>
<a href="/about">About</a>
<p>Copyright &copy; 2015 - 2019 Old Practice Ltd</p>
</body></html>"""


def scout_settings(**overrides):
    values = dict(settings.SCOUT)
    values.update(overrides)
    return override_settings(SCOUT=values)


def html_response(request, html, status=200):
    return httpx.Response(status, headers={"content-type": "text/html; charset=utf-8"}, text=html, request=request)


def site_transport(routes, robots=None):
    """MockTransport answering by host. routes: {host: callable(request) -> Response or html str}."""

    def handler(request):
        host = request.url.host
        if request.url.path == "/robots.txt":
            body = (robots or {}).get(host)
            if body is None:
                return httpx.Response(404, request=request)
            return httpx.Response(200, text=body, request=request)
        if host == "www.googleapis.com":
            return httpx.Response(200, json=json.loads(routes["pagespeed"]), request=request)
        route = routes.get(host)
        if route is None:
            raise httpx.ConnectError("[Errno -2] Name or service not known", request=request)
        result = route(request) if callable(route) else route
        if isinstance(result, str):
            return html_response(request, result)
        return result

    return httpx.MockTransport(handler)


def make_business(**kw):
    defaults = dict(name="Bright Smile Dental", country="GB", city="Manchester", website="https://brightsmile.example/")
    defaults.update(kw)
    return Business.objects.create(**defaults)


def make_contact(business, **kw):
    defaults = dict(
        kind=Contact.Kind.EMAIL,
        value="info@brightsmile.example",
        source_url="https://brightsmile.example/contact-us/",
        basis="published on own contact page",
    )
    defaults.update(kw)
    return Contact.objects.create(business=business, **defaults)


SENDER = dict(SENDER_NAME="Tonye Tobin", SENDER_ADDRESS="1 Test Road, Port Harcourt, Nigeria",
              SENDER_WEBSITE="https://tobintonye.github.io", PRIVACY_NOTICE_URL="https://tobintonye.github.io/privacy")
