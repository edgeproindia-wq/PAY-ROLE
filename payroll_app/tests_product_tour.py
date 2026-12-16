from django.test import TestCase
from django.urls import reverse


class ProductTourTests(TestCase):
    def test_tour_page_is_public_with_all_payroll_tabs(self):
        r = self.client.get(reverse('product_tour'))
        self.assertEqual(r.status_code, 200)
        b = r.content.decode()
        self.assertIn('Take a tour of Namma Payroll', b)
        self.assertIn('Sample data for illustration', b)
        self.assertIn('tour-data', b)
        for t in ('Payroll Setup', 'Attendance', 'Leave', 'Pay Processing', 'Benefits', 'Tax &amp; Compliance', 'Settlement &amp; Payments', 'Reports', 'Dashboards'):
            self.assertIn('>%s</button>' % t, b, t)
        self.assertNotIn('{%', b)
        self.assertNotIn('{{', b)

    def test_overview_cards(self):
        b = self.client.get(reverse('product_tour')).content.decode()
        self.assertEqual(b.count('class="ovc"'), 9)
        self.assertIn('Tour overview', b)
        self.assertIn('Pay Processing - Overview', b)

    def test_autoplay_controls(self):
        b = self.client.get(reverse('product_tour')).content.decode()
        self.assertIn('id="pl"', b)
        self.assertIn('pfill', b)

    def test_no_banned_wording(self):
        b = self.client.get(reverse('product_tour')).content.decode().lower()
        for w in ('trusted by', 'testimonial', 'customers love', 'goodbooks', 'preserve-3d', 'perspective', 'rotatex', 'translatez', 'translate3d'):
            self.assertNotIn(w, b, w)

    def test_every_tab_has_items(self):
        from payroll_app.product_tour import TABS
        self.assertEqual(len(TABS), 9)
        for t in TABS:
            self.assertGreaterEqual(len(t['items']), 3, t['id'])
            for it in t['items']:
                self.assertTrue(it['title'] and it['text'] and it['screen'].get('type'))

    def test_landing_links_to_tour(self):
        b = self.client.get(reverse('landing')).content.decode()
        self.assertIn(reverse('product_tour'), b)
        self.assertIn('Take a tour', b)
