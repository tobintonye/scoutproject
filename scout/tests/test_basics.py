from django.test import SimpleTestCase

from scout.services.findings import FINDINGS
from scout.services.scoring import score_band, score_findings
from scout.services.urls import domain_of, normalize_url, same_site


class UrlHelperTests(SimpleTestCase):
    def test_normalize_adds_scheme_and_path(self):
        self.assertEqual(normalize_url("Example.com"), "https://example.com/")
        self.assertEqual(normalize_url("http://Example.com/about?x=1"), "http://example.com/about?x=1")
        self.assertEqual(normalize_url(""), "")
        self.assertEqual(normalize_url("   "), "")

    def test_domain_of(self):
        self.assertEqual(domain_of("https://www.Example.co.uk/contact"), "example.co.uk")
        self.assertEqual(domain_of("info@Example.com"), "example.com")
        self.assertEqual(domain_of(""), "")

    def test_same_site(self):
        self.assertTrue(same_site("https://www.example.com/contact", "example.com"))
        self.assertTrue(same_site("https://shop.example.com", "https://example.com"))
        self.assertFalse(same_site("https://yell.com/biz/example", "https://example.com"))
        self.assertFalse(same_site("", "https://example.com"))


class ScoringTests(SimpleTestCase):
    def test_sum_and_cap(self):
        self.assertEqual(score_findings([{"points": 20}, {"points": 15}]), 35)
        self.assertEqual(score_findings([{"points": 40}, {"points": 35}, {"points": 25}, {"points": 20}]), 100)
        self.assertEqual(score_findings([]), 0)

    def test_bands(self):
        self.assertEqual(score_band(60), "hot")
        self.assertEqual(score_band(30), "warm")
        self.assertEqual(score_band(5), "cold")

    def test_catalogue_complete(self):
        for code, info in FINDINGS.items():
            self.assertEqual(code, info.code)
            self.assertTrue(info.why and info.fix and info.title)
            self.assertGreater(info.points, 0)
