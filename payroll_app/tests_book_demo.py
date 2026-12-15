from django.test import TestCase
from django.urls import reverse
from .models import DemoRequest


class BookDemoPageTests(TestCase):
    def test_page_has_new_layout(self):
        r = self.client.get(reverse('request_demo'))
        self.assertContains(r, 'Book an Interactive Demo')
        self.assertContains(r, 'IN (+91)')
        self.assertContains(r, 'Book a Demo')

    def test_name_is_optional_and_is_filled_from_the_email(self):
        r = self.client.post(reverse('request_demo'), {'email': 'hr@acme.com', 'company_name': 'Acme', 'phone': '9876543210'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(DemoRequest.objects.get().full_name, 'hr')

    def test_spam_trap_blocks_bots(self):
        self.client.post(reverse('request_demo'), {'email': 'b@bot.com', 'company_name': 'Bot', 'phone': '9876543210', 'website': 'http://spam'})
        self.assertEqual(DemoRequest.objects.count(), 0)

    def test_company_email_and_phone_are_still_required(self):
        r = self.client.post(reverse('request_demo'), {'full_name': 'X'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(DemoRequest.objects.count(), 0)
