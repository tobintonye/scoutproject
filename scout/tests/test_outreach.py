import datetime as dt

from django.test import TestCase
from django.utils import timezone

from scout.models import Business, Lead, MessageTemplate, OutreachMessage, Suppression
from scout.services import compliance
from scout.services.compliance import BLOCK, WARN
from scout.services.outreach import footer, mailto, render
from scout.services.runner import run_checks

from .helpers import OLD_HTML, SENDER, make_business, make_contact, scout_settings, site_transport


def levels(checks):
    return [c.level for c in checks]


def blocked(checks):
    return [c.message for c in checks if c.level == BLOCK]


@scout_settings(**SENDER)
class ComplianceTests(TestCase):
    def setUp(self):
        self.business = make_business(company_type=Business.CompanyType.LIMITED)
        self.lead = self.business.lead
        self.contact = make_contact(self.business)

    def test_uk_limited_generic_inbox_passes(self):
        checks = compliance.evaluate(self.lead, self.contact)
        self.assertTrue(compliance.can_send(checks), checks)
        self.assertNotIn(WARN, levels(checks))

    def test_uk_sole_trader_blocked(self):
        self.business.company_type = Business.CompanyType.SOLE_TRADER
        self.business.save()
        self.assertIn("PECR", blocked(compliance.evaluate(self.lead, self.contact))[0])

    def test_uk_unknown_type_warns(self):
        self.business.company_type = Business.CompanyType.UNKNOWN
        self.business.save()
        checks = compliance.evaluate(self.lead, self.contact)
        self.assertTrue(compliance.can_send(checks))
        self.assertTrue(any("Companies House" in c.message for c in checks if c.level == WARN))

    def test_named_address_warns(self):
        contact = make_contact(self.business, value="jane.doe@brightsmile.example", person_name="Jane Doe")
        checks = compliance.evaluate(self.lead, contact)
        self.assertTrue(any("UK GDPR" in c.message for c in checks))

    def test_suppressed_email_and_domain(self):
        Suppression.objects.create(value="INFO@brightsmile.example")
        self.assertFalse(compliance.can_send(compliance.evaluate(self.lead, self.contact)))
        Suppression.objects.all().delete()
        Suppression.objects.create(value="brightsmile.example")
        self.assertFalse(compliance.can_send(compliance.evaluate(self.lead, self.contact)))

    def test_missing_contact_blocked(self):
        self.assertFalse(compliance.can_send(compliance.evaluate(self.lead, None)))

    def test_do_not_contact(self):
        self.lead.status = Lead.Status.DO_NOT_CONTACT
        self.lead.save()
        self.assertFalse(compliance.can_send(compliance.evaluate(self.lead, self.contact)))

    def test_canada_requires_address_from_own_site(self):
        self.business.country = "CA"
        self.business.save()
        directory = make_contact(self.business, value="hello@brightsmile.example", source_url="https://www.yellowpages.ca/bus/123")
        self.assertIn("CASL", blocked(compliance.evaluate(self.lead, directory))[0])
        self.assertTrue(compliance.can_send(compliance.evaluate(self.lead, self.contact)))

    def test_australia_requires_address_from_own_site(self):
        self.business.country = "AU"
        self.business.save()
        directory = make_contact(self.business, value="hello@brightsmile.example", source_url="https://directory.example.au/x")
        self.assertIn("Spam Act", blocked(compliance.evaluate(self.lead, directory))[0])

    def test_unconfigured_country_warns(self):
        self.business.country = "KE"
        self.business.save()
        checks = compliance.evaluate(self.lead, self.contact)
        self.assertTrue(compliance.can_send(checks))
        self.assertTrue(any("KE" in c.message for c in checks))

    def test_follow_up_rules(self):
        self.assertFalse(compliance.can_send(compliance.evaluate(self.lead, self.contact, is_follow_up=True)))
        OutreachMessage.objects.create(lead=self.lead, contact=self.contact)
        self.assertTrue(compliance.can_send(compliance.evaluate(self.lead, self.contact, is_follow_up=True)))
        OutreachMessage.objects.create(lead=self.lead, contact=self.contact, is_follow_up=True)
        OutreachMessage.objects.create(lead=self.lead, contact=self.contact, is_follow_up=True)
        self.assertFalse(compliance.can_send(compliance.evaluate(self.lead, self.contact, is_follow_up=True)))

    @scout_settings(**SENDER, DAILY_SEND_LIMIT=1)
    def test_daily_limit(self):
        other = make_business(name="Other", website="https://other.example/")
        OutreachMessage.objects.create(lead=other.lead, sent_at=timezone.now())
        self.assertTrue(any("Daily limit" in m for m in blocked(compliance.evaluate(self.lead, self.contact))))

    @scout_settings(SENDER_NAME="", SENDER_ADDRESS="")
    def test_sender_details_required(self):
        self.assertTrue(any("SENDER_NAME" in m for m in blocked(compliance.evaluate(self.lead, self.contact))))

    def test_contact_from_other_business_blocked(self):
        other = make_business(name="Other", website="https://other.example/")
        self.assertFalse(compliance.can_send(compliance.evaluate(other.lead, self.contact)))


@scout_settings(**SENDER, SITE_BASE_URL="https://scout.example")
class RenderTests(TestCase):
    def setUp(self):
        self.business = make_business(website="https://old.example/")
        run_checks([self.business.pk], transport=site_transport({"old.example": OLD_HTML}), cert_lookup=None,
                   today=dt.date(2026, 12, 11))
        self.lead = Lead.objects.get(business=self.business)

    def test_render_fills_placeholders_and_footer(self):
        template = MessageTemplate.objects.get(name="First email: website issue")
        subject, body = render(template, self.lead)
        self.assertIn("Bright Smile Dental", subject)
        self.assertIn("Site is not set up for phones", subject)
        self.assertIn(f"https://scout.example/audit/{self.lead.audit_token}/", body)
        self.assertIn("1 Test Road, Port Harcourt", body)
        self.assertIn("no thanks", body)
        self.assertIn("https://tobintonye.github.io/privacy", body)
        self.assertNotIn("{", body)

    def test_unknown_placeholder_left_visible(self):
        template = MessageTemplate(name="x", subject="Hi {nope}", body="{business_name}")
        subject, _ = render(template, self.lead)
        self.assertEqual(subject, "Hi {nope}")

    def test_us_footer_marks_advertisement(self):
        self.assertIn("advertisement", footer("US"))
        self.assertNotIn("advertisement", footer("GB"))

    def test_mailto(self):
        link = mailto("info@x.example", "Hello there", "Line 1\nLine 2")
        self.assertTrue(link.startswith("mailto:info%40x.example?subject=Hello%20there&body=Line%201%0ALine%202"))


class RunnerTests(TestCase):
    def test_run_checks_saves_findings_and_updates_lead(self):
        business = make_business(website="https://old.example/")
        missing = make_business(name="No Site Ltd", website="")
        saved = run_checks([business.pk, missing.pk], transport=site_transport({"old.example": OLD_HTML}),
                           cert_lookup=None, today=dt.date(2026, 12, 11))
        self.assertEqual(saved, 2)
        lead = Lead.objects.get(business=business)
        self.assertEqual(lead.score, 50)
        self.assertEqual(lead.status, Lead.Status.AUDITED)
        self.assertEqual(lead.latest_run.findings.count(), 4)
        self.assertEqual(Lead.objects.get(business=missing).score, 40)

    def test_robots_skip_is_failed_run_and_keeps_score(self):
        business = make_business(website="https://private.example/")
        transport = site_transport({"private.example": OLD_HTML}, robots={"private.example": "User-agent: *\nDisallow: /"})
        run_checks([business.pk], transport=transport, cert_lookup=None)
        lead = Lead.objects.get(business=business)
        self.assertIsNone(lead.latest_run)
        self.assertEqual(lead.score, 0)
        self.assertEqual(lead.status, Lead.Status.NEW)
