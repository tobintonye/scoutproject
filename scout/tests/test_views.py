import datetime as dt
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from scout.models import Business, Contact, Job, Lead, MessageTemplate, OutreachMessage, Suppression
from scout.services.overpass import OverpassError
from scout.services.runner import run_checks

from .helpers import OLD_HTML, SENDER, make_business, make_contact, scout_settings, site_transport


def fake_run_checks(ids, **kw):
    return run_checks(ids, transport=site_transport({"old.example": OLD_HTML}), cert_lookup=None, today=dt.date(2026, 12, 11))


class ImmediateHueyMixin:
    def setUp(self):
        super().setUp()
        self._was_immediate = settings.HUEY.immediate
        settings.HUEY.immediate = True
        self.user = User.objects.create_user("tonye", password="pw-12345-long")
        self.client.force_login(self.user)

    def tearDown(self):
        settings.HUEY.immediate = self._was_immediate
        super().tearDown()


@scout_settings(**SENDER)
class PageTests(ImmediateHueyMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.business = make_business(website="https://old.example/", company_type=Business.CompanyType.LIMITED)
        fake_run_checks([self.business.pk])
        self.lead = Lead.objects.get(business=self.business)

    def test_login_required(self):
        self.client.logout()
        response = self.client.get(reverse("scout:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_main_pages_render(self):
        for name in ["dashboard", "lead_list", "discover", "import_csv", "new_companies", "template_list",
                     "template_create", "suppression_list", "business_create"]:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(f"scout:{name}")).status_code, 200)
        self.assertContains(self.client.get(self.lead.get_absolute_url()), "Site is not set up for phones")

    def test_lead_list_filters(self):
        make_business(name="Lagos Academy", country="NG", website="")
        response = self.client.get(reverse("scout:lead_list"), {"country": "NG"})
        self.assertContains(response, "Lagos Academy")
        self.assertNotContains(response, "Bright Smile Dental")
        response = self.client.get(reverse("scout:lead_list"), {"min_score": 45})
        self.assertContains(response, "Bright Smile Dental")
        self.assertNotContains(response, "Lagos Academy")

    def test_add_contact_and_log_outreach(self):
        url = self.lead.get_absolute_url()
        self.client.post(url, {"action": "add_contact", "kind": "email", "value": "Info@old.example",
                               "person_name": "", "source_url": "https://old.example/contact", "basis": "own site"})
        contact = Contact.objects.get(business=self.business)
        self.assertEqual(contact.value, "info@old.example")

        template = MessageTemplate.objects.get(name="First email: website issue")
        preview = self.client.get(reverse("scout:compose_preview", args=[self.lead.pk]),
                                  {"template": template.pk, "contact": contact.pk, "channel": "email"})
        self.assertContains(preview, "mailto:info%40old.example")
        self.assertContains(preview, "No problems found")

        response = self.client.post(url, {"action": "log_outreach", "channel": "email", "contact": contact.pk,
                                          "template": template.pk, "subject": "Hi", "body": "Body"})
        self.assertEqual(response.status_code, 302)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, Lead.Status.CONTACTED)
        self.assertEqual(self.lead.next_follow_up, dt.date.today() + dt.timedelta(days=7))

        msg = OutreachMessage.objects.get(lead=self.lead)
        self.client.post(url, {"action": "mark_replied", "message_id": msg.pk})
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, Lead.Status.REPLIED)

    def test_blocked_outreach_not_logged(self):
        self.business.company_type = Business.CompanyType.SOLE_TRADER
        self.business.save()
        contact = make_contact(self.business, value="info@old.example", source_url="https://old.example/contact")
        response = self.client.post(self.lead.get_absolute_url(), {"action": "log_outreach", "channel": "email",
                                                                   "contact": contact.pk, "subject": "Hi", "body": "B"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PECR")
        self.assertFalse(OutreachMessage.objects.exists())

    def test_opt_out_suppresses(self):
        contact = make_contact(self.business, value="info@old.example", source_url="https://old.example/contact")
        self.client.post(self.lead.get_absolute_url(), {"action": "suppress_contact", "contact_id": contact.pk})
        self.assertTrue(Suppression.objects.filter(value="info@old.example").exists())
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, Lead.Status.DO_NOT_CONTACT)

    @mock.patch("scout.tasks.run_checks", side_effect=fake_run_checks)
    def test_check_now(self, patched):
        self.client.post(self.lead.get_absolute_url(), {"action": "check_now"})
        patched.assert_called_once_with([self.business.pk])
        self.assertEqual(self.business.check_runs.count(), 2)

    def test_audit_page_public_and_pdf(self):
        self.client.logout()
        response = self.client.get(reverse("scout:audit", args=[self.lead.audit_token]))
        self.assertContains(response, "Why it matters")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        pdf = self.client.get(reverse("scout:audit_pdf", args=[self.lead.audit_token]))
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_audit_hidden_after_opt_out(self):
        self.lead.status = Lead.Status.DO_NOT_CONTACT
        self.lead.save()
        self.client.logout()
        self.assertEqual(self.client.get(reverse("scout:audit", args=[self.lead.audit_token])).status_code, 404)

    @mock.patch("scout.tasks.run_checks", side_effect=fake_run_checks)
    def test_csv_import(self, patched):
        upload = SimpleUploadedFile("leads.csv", b"name,country,website\nNew Clinic,GB,https://old.example/\nBad,XXX,\n")
        response = self.client.post(reverse("scout:import_csv"), {"file": upload, "check_after": "on"})
        self.assertContains(response, "Line 3")
        self.assertTrue(patched.called)

    @mock.patch("scout.tasks.run_checks", side_effect=fake_run_checks)
    @mock.patch("scout.services.overpass.fetch")
    def test_discover(self, fetch, patched):
        fetch.return_value = [{"name": "Map Dental", "country": "GB", "city": "Leeds", "website": "", "source_ref": "node/9"}]
        response = self.client.post(reverse("scout:discover"), {"area": "Leeds", "country": "gb", "preset": "dentist",
                                                                 "radius_km": 15, "limit": 10, "check_after": "on"}, follow=True)
        self.assertContains(response, "Found 1 businesses (1 new, 0 updated) and checked their websites.")
        self.assertEqual(fetch.call_args.args[:3], ("Leeds", "amenity", "dentist"))
        self.assertEqual(fetch.call_args.kwargs["radius_km"], 15)
        self.assertEqual(Lead.objects.get(business__name="Map Dental").score, 40)
        self.assertEqual(Job.objects.get(kind="discover").status, "done")

    @mock.patch("scout.services.overpass.fetch", side_effect=OverpassError("All OpenStreetMap servers failed. x: server overloaded (502)."))
    def test_discover_failure_is_shown(self, fetch):
        response = self.client.post(reverse("scout:discover"), {"area": "Leeds", "country": "GB", "preset": "dentist",
                                                                 "limit": 10}, follow=True)
        self.assertContains(response, "server overloaded (502)")
        self.assertEqual(Job.objects.get(kind="discover").status, "failed")

    def test_duplicate_search_not_queued_twice(self):
        Job.objects.create(kind="discover", label="Dentists in Leeds, GB", status="queued")
        with mock.patch("scout.tasks.discover_task") as task:
            response = self.client.post(reverse("scout:discover"), {"area": "Leeds", "country": "GB", "preset": "dentist",
                                                                     "limit": 10}, follow=True)
        task.assert_not_called()
        self.assertContains(response, "already queued or running")
        self.assertContains(response, 'data-active="1"')
        partial = self.client.get(reverse("scout:jobs_partial"))
        self.assertContains(partial, "Dentists in Leeds, GB")
        self.assertNotContains(partial, "<html")

    def test_lowercase_area_is_tidied(self):
        with mock.patch("scout.tasks.discover_task") as task:
            self.client.post(reverse("scout:discover"), {"area": "port harcourt", "country": "ng", "preset": "school", "limit": 5})
        self.assertEqual(task.call_args.args[0], "Port Harcourt")
        self.assertEqual(Job.objects.get(kind="discover").label, "Schools in Port Harcourt, NG")

    def test_discover_custom_tag_validation(self):
        response = self.client.post(reverse("scout:discover"), {"area": "Leeds", "country": "GB", "preset": "",
                                                                 "custom_tag": "nonsense", "limit": 10})
        self.assertContains(response, "custom tag")

    def test_template_and_suppression_crud(self):
        self.client.post(reverse("scout:template_create"), {"name": "Mine", "subject": "S {business_name}", "body": "B"})
        t = MessageTemplate.objects.get(name="Mine")
        self.client.post(reverse("scout:template_edit", args=[t.pk]), {"delete": "1"})
        self.assertFalse(MessageTemplate.objects.filter(name="Mine").exists())
        self.client.post(reverse("scout:suppression_list"), {"value": " Example.COM ", "reason": "asked"})
        self.assertTrue(Suppression.objects.filter(value="example.com").exists())
