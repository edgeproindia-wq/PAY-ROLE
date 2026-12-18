"""Home page top bar has a Call button that dials the site contact number."""
from django.test import TestCase, override_settings
from django.urls import reverse


class NavCallTests(TestCase):
    def body(self):
        return self.client.get(reverse('landing')).content.decode()

    def test_call_button_in_top_bar(self):
        b = self.body()
        top = b[b.index('<header class="nav">'):b.index('</header>')]
        self.assertIn('href="tel:+919150998099"', top)
        self.assertIn('nav-call', top)
        self.assertNotIn('{%', b)

    @override_settings(PUBLIC_CONTACT_PHONE='+91 80000 00000')
    def test_number_follows_setting(self):
        b = self.body()
        self.assertIn('tel:+918000000000', b)

    @override_settings(PUBLIC_CONTACT_PHONE='')
    def test_no_button_without_number(self):
        b = self.body()
        top = b[b.index('<header class="nav">'):b.index('</header>')]
        self.assertNotIn('nav-call', top)
