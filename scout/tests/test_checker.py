import asyncio
import datetime as dt
import json

import httpx
from django.test import SimpleTestCase

from scout.services import findings as F
from scout.services.checker import analyze_html, check_many, is_ssl_error

from .helpers import MODERN_HTML, OLD_HTML, html_response, site_transport

TODAY = dt.date(2026, 12, 11)


def run(items, transport, **kw):
    kw.setdefault("cert_lookup", None)
    return asyncio.run(check_many(items, user_agent="TestScout", transport=transport, today=TODAY, **kw))


def codes(report):
    return {f.code for f in report.findings}


class AnalyzeHtmlTests(SimpleTestCase):
    def test_modern_page_is_clean(self):
        found, contact = analyze_html(MODERN_HTML, "https://brightsmile.example/", TODAY)
        self.assertEqual(found, [])
        self.assertEqual(contact, "https://brightsmile.example/contact-us/")

    def test_old_page(self):
        found, _ = analyze_html(OLD_HTML, "https://old.example/", TODAY)
        found = dict(found)
        self.assertIn(F.NO_MOBILE_VIEWPORT, found)
        self.assertIn("2019", found[F.OLD_COPYRIGHT])
        self.assertIn("WordPress 5.2", found[F.OUTDATED_TECH])
        self.assertIn("jQuery 1.12", found[F.OUTDATED_TECH])
        self.assertIn(F.NO_CONTACT_PATH, found)

    def test_whatsapp_link_counts_as_contact_path(self):
        html = '<meta name="viewport" content="x"><a href="https://wa.me/2348000000000">Chat</a>'
        found, _ = analyze_html(html, "https://x.example/", TODAY)
        self.assertNotIn(F.NO_CONTACT_PATH, dict(found))

    def test_form_counts_as_contact_path(self):
        html = '<meta name="viewport" content="x"><form><input type="email"><textarea></textarea></form>'
        found, _ = analyze_html(html, "https://x.example/", TODAY)
        self.assertNotIn(F.NO_CONTACT_PATH, dict(found))

    def test_future_years_ignored(self):
        html = '<meta name="viewport" content="x"><a href="/contact">c</a><p>© 2031</p><p>© 2016</p>'
        found, _ = analyze_html(html, "https://x.example/", TODAY)
        self.assertIn(F.OLD_COPYRIGHT, dict(found))


class SslErrorDetectionTests(SimpleTestCase):
    def test_detects_certificate_errors(self):
        self.assertTrue(is_ssl_error(httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")))
        self.assertFalse(is_ssl_error(httpx.ConnectError("[Errno -2] Name or service not known")))


class CheckManyTests(SimpleTestCase):
    def test_healthy_site(self):
        transport = site_transport({"brightsmile.example": MODERN_HTML})
        report = run([(1, "https://brightsmile.example/")], transport)[1]
        self.assertTrue(report.reachable)
        self.assertTrue(report.https_ok)
        self.assertEqual(report.http_status, 200)
        self.assertEqual(report.findings, [])

    def test_no_website(self):
        report = run([(1, "")], site_transport({}))[1]
        self.assertEqual(codes(report), {F.NO_WEBSITE})

    def test_site_down(self):
        report = run([(1, "https://gone.example/")], site_transport({}))[1]
        self.assertEqual(codes(report), {F.SITE_DOWN})
        self.assertFalse(report.reachable)

    def test_server_error(self):
        transport = site_transport({"broken.example": lambda r: html_response(r, "oops", 500)})
        report = run([(1, "https://broken.example/")], transport)[1]
        self.assertEqual(codes(report), {F.SITE_DOWN})
        self.assertEqual(report.http_status, 500)

    def test_http_only_site(self):
        def route(request):
            if request.url.scheme == "https":
                raise httpx.ConnectError("[Errno 111] Connection refused", request=request)
            return html_response(request, MODERN_HTML)

        report = run([(1, "https://plain.example/")], site_transport({"plain.example": route}))[1]
        self.assertIn(F.NO_HTTPS, codes(report))
        self.assertTrue(report.reachable)
        self.assertFalse(report.https_ok)

    def test_bad_certificate(self):
        state = {"failed": False}

        def route(request):
            if not state["failed"]:
                state["failed"] = True
                raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate has expired", request=request)
            return html_response(request, MODERN_HTML)

        report = run([(1, "https://expired.example/")], site_transport({"expired.example": route}))[1]
        self.assertIn(F.SSL_INVALID, codes(report))
        self.assertTrue(report.reachable)
        self.assertFalse(report.https_ok)

    def test_old_site_scores(self):
        report = run([(1, "https://old.example/")], site_transport({"old.example": OLD_HTML}))[1]
        self.assertEqual(
            codes(report),
            {F.NO_MOBILE_VIEWPORT, F.OLD_COPYRIGHT, F.OUTDATED_TECH, F.NO_CONTACT_PATH},
        )

    def test_robots_disallow_skips(self):
        transport = site_transport({"private.example": MODERN_HTML}, robots={"private.example": "User-agent: *\nDisallow: /\n"})
        report = run([(1, "https://private.example/")], transport)[1]
        self.assertTrue(report.skipped)
        self.assertEqual(report.findings, [])

    def test_certificate_expiring_soon(self):
        transport = site_transport({"soon.example": MODERN_HTML})
        report = run([(1, "https://soon.example/")], transport, cert_lookup=lambda host: TODAY + dt.timedelta(days=5))[1]
        self.assertIn(F.SSL_EXPIRING, codes(report))
        self.assertEqual(report.ssl_expires, TODAY + dt.timedelta(days=5))

    def test_slow_mobile_from_pagespeed(self):
        routes = {
            "slow.example": MODERN_HTML,
            "pagespeed": json.dumps({"lighthouseResult": {"categories": {"performance": {"score": 0.32}}}}),
        }
        report = run([(1, "https://slow.example/")], site_transport(routes), pagespeed_enabled=True)[1]
        self.assertEqual(report.pagespeed_mobile, 32)
        self.assertIn(F.SLOW_MOBILE, codes(report))

    def test_one_failure_does_not_stop_batch(self):
        def explode(request):
            raise RuntimeError("unexpected")

        transport = site_transport({"ok.example": MODERN_HTML, "bad.example": explode})
        with self.assertLogs("scout.checker", level="ERROR"):
            results = run([(1, "https://ok.example/"), (2, "https://bad.example/")], transport)
        self.assertTrue(results[1].reachable)
        self.assertIn("Checker error", results[2].notes[0])
