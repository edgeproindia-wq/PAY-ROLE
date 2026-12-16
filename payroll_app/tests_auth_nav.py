from django.test import TestCase
from django.urls import reverse


class AuthNavTests(TestCase):
    def test_login_has_site_bar(self):
        b = self.client.get(reverse('login')).content.decode()
        self.assertIn('id="authNav"', b)
        self.assertIn(reverse('landing'), b)
        self.assertIn('>Home</a>', b)
        self.assertNotIn('Take a tour', b)
        self.assertNotIn('Request a demo', b)
        self.assertEqual(b.count('<header'), 1)

    def test_register_has_site_bar(self):
        b = self.client.get(reverse('company_register')).content.decode()
        self.assertIn('id="authNav"', b)
        self.assertIn('>Home</a>', b)
        self.assertNotIn('Take a tour', b)
        self.assertEqual(b.count('<header'), 1)
        self.assertNotIn('class="topbar"', b)

    def test_no_raw_template_tags(self):
        for n in ('login', 'company_register'):
            b = self.client.get(reverse(n)).content.decode()
            self.assertNotIn('{%', b)
            self.assertNotIn('{{', b)
