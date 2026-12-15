from django.test import TestCase
from django.urls import reverse


class LandingSuiteCardsTests(TestCase):
    def body(self):
        return self.client.get(reverse('landing')).content.decode()

    def test_four_module_cards_and_ecosystem_are_there(self):
        b = self.body()
        for text in ('Everything connected, nothing re-typed', 'Monthly Payroll', 'Attendance &amp; Shifts', 'Employee Portal', 'Bank Files &amp; Accounting'):
            self.assertIn(text, b, text)

    def test_illustrations_are_labelled_as_samples_and_hidden_from_screen_readers(self):
        b = self.body()
        self.assertGreaterEqual(b.count('Sample data for illustration'), 2)
        self.assertIn('class="su-row showcase-row" aria-hidden="true"', b)

    def test_page_keeps_its_anchors_and_has_no_invented_customers(self):
        b = self.body()
        for anchor in ('features', 'how', 'modules', 'security', 'faq'):
            self.assertIn('id="%s"' % anchor, b)
        for word in ('Trusted by', 'testimonial'):
            self.assertNotIn(word, b)
