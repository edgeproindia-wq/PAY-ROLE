from django.test import TestCase
from django.urls import reverse


class ProductTourTests(TestCase):
    def test_tour_page_is_public_and_has_tours(self):
        r = self.client.get(reverse('product_tour'))
        self.assertEqual(r.status_code, 200)
        b = r.content.decode()
        self.assertIn('Interactive Product Tours', b)
        self.assertIn('Sample data for illustration', b)
        self.assertIn('id="q"', b)
        self.assertIn('tour-data', b)
        for t in ('Payroll', 'Attendance', 'Self-service'):
            self.assertIn('data-p="%s"' % t, b)
        self.assertNotIn('{%', b)
        self.assertNotIn('{{', b)

    def test_no_banned_wording(self):
        b = self.client.get(reverse('product_tour')).content.decode().lower()
        for w in ('trusted by', 'testimonial', 'customers love', 'preserve-3d', 'perspective', 'rotatex', 'translatez', 'translate3d'):
            self.assertNotIn(w, b, w)

    def test_every_tour_has_steps(self):
        from payroll_app.product_tour import TOURS, PRODUCTS
        self.assertTrue(TOURS)
        for t in TOURS:
            self.assertIn(t['product'], PRODUCTS)
            self.assertGreaterEqual(len(t['steps']), 3)

    def test_landing_links_to_tour(self):
        b = self.client.get(reverse('landing')).content.decode()
        self.assertIn(reverse('product_tour'), b)
        self.assertIn('Take a tour', b)
