from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape


class ProductTourTests(TestCase):
    def test_tour_page_is_public_with_all_payroll_tabs(self):
        r = self.client.get(reverse('product_tour'))
        self.assertEqual(r.status_code, 200)
        b = r.content.decode()
        self.assertIn('Interactive Product Tours', b)
        self.assertIn('id="q"', b)
        self.assertIn('id="mf"', b)
        self.assertIn('container wide', b)
        self.assertNotIn('id="panel"', b)
        for t in ('Payroll Setup', 'Attendance', 'Leave', 'Pay Processing', 'Benefits', 'Tax &amp; Compliance', 'Settlement &amp; Payments', 'Reports', 'Dashboards', 'Organisation Setup', 'Salary Structure', 'Accounting', 'Integrations', 'Security &amp; Admin'):
            self.assertIn('%s - Overview' % t, b, t)
        self.assertNotIn('{%', b)
        self.assertNotIn('{{', b)

    def test_overview_cards(self):
        b = self.client.get(reverse('product_tour')).content.decode()
        self.assertEqual(b.count('class="ovc"'), 14)
        self.assertIn(reverse('product_tour_detail', args=['setup']), b)
        self.assertIn('Pay Processing - Overview', b)

    def test_each_card_opens_its_own_tour_page(self):
        from payroll_app.product_tour import TABS
        for tab in TABS:
            r = self.client.get(reverse('product_tour_detail', args=[tab['id']]))
            self.assertEqual(r.status_code, 200, tab['id'])
            b = r.content.decode()
            self.assertIn(escape(tab['heading']), b)
            self.assertEqual(b.count('class="msec '), 14, tab['id'])
            self.assertEqual(b.count('<a class="tab'), 14, tab['id'])
            self.assertIn('href="#m-%s"' % tab['id'], b)
            self.assertIn('id="m-%s"' % tab['id'], b)
            self.assertNotIn('class="ovc"', b)
            self.assertNotIn('{%', b)
        self.assertEqual(self.client.get('/tour/nothing-here/').status_code, 404)

    def test_autoplay_controls(self):
        b = self.client.get(reverse('product_tour_detail', args=['leave'])).content.decode()
        self.assertIn('class="btn btn-outline pl"', b)
        self.assertIn('Sample data for illustration', b)
        self.assertIn('tour-data', b)
        self.assertIn('pfill', b)

    def test_no_banned_wording(self):
        b = self.client.get(reverse('product_tour')).content.decode().lower()
        for w in ('trusted by', 'testimonial', 'customers love', 'goodbooks', 'preserve-3d', 'perspective', 'rotatex', 'translatez', 'translate3d'):
            self.assertNotIn(w, b, w)

    def test_every_tab_has_items(self):
        from payroll_app.product_tour import TABS
        self.assertEqual(len(TABS), 14)
        for t in TABS:
            self.assertGreaterEqual(len(t['items']), 3, t['id'])
            for it in t['items']:
                self.assertTrue(it['title'] and it['text'] and it['screen'].get('type'))

    def test_landing_links_to_tour(self):
        b = self.client.get(reverse('landing')).content.decode()
        self.assertIn(reverse('product_tour'), b)
        self.assertIn('Take a tour', b)

    def test_screenshots_exist_and_are_used(self):
        import os
        from django.conf import settings
        from payroll_app.product_tour import SHOTS
        self.assertGreaterEqual(len(SHOTS), 20)
        for k in SHOTS:
            self.assertTrue(os.path.exists(os.path.join(settings.BASE_DIR, 'static', 'tour', k + '.webp')), k)
        b = self.client.get(reverse('product_tour_detail', args=['setup'])).content.decode()
        self.assertIn('/static/tour/setup-0.webp', b)
