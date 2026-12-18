"""Home page footer: the Contact column shows the phone (call, SMS, WhatsApp) and the email as working links."""
from django.test import TestCase, override_settings
from django.urls import reverse


class FooterContactTests(TestCase):
    def body(self):
        return self.client.get(reverse('landing')).content.decode()

    def test_footer_has_clickable_phone_and_email(self):
        b = self.body()
        self.assertIn('href="tel:+919150998099"', b)
        self.assertIn('href="sms:+919150998099"', b)
        self.assertIn('href="https://wa.me/919150998099"', b)
        self.assertIn('href="mailto:edgeproindia@gmail.com"', b)
        self.assertIn('+91 91509 98099', b)

    def test_rendered_page_has_no_template_tags(self):
        b = self.body()
        self.assertNotIn('{%', b)
        self.assertNotIn('{{', b)

    @override_settings(PUBLIC_CONTACT_EMAIL='hello@company.example', PUBLIC_CONTACT_PHONE='+91 80000 00000')
    def test_settings_still_override(self):
        b = self.body()
        self.assertIn('mailto:hello@company.example', b)
        self.assertIn('tel:+918000000000', b)
        self.assertNotIn('919150998099', b)

    @override_settings(PUBLIC_CONTACT_EMAIL='', PUBLIC_CONTACT_PHONE='')
    def test_empty_settings_show_no_broken_links(self):
        b = self.body()
        self.assertNotIn('wa.me/"', b)
        self.assertNotIn('tel:"', b)
