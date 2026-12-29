"""The Take a tour pages use the application's own colours (navy and green), not the old teal."""
from django.test import TestCase
from django.urls import reverse


class TourColourTests(TestCase):
    def test_the_tour_uses_the_application_colours(self):
        from .product_tour import TABS
        urls = [reverse('product_tour'), reverse('product_tour_detail', args=[TABS[0]['id']])]
        for url in urls:
            r = self.client.get(url, follow=True)
            self.assertEqual(r.status_code, 200)
            b = r.content.decode().lower()
            self.assertIn('--teal:#147d39', b)
            for old in ('#0e9fb0', '#0b7f8d', '#0b3a4d', '#bfeaf1', '14,159,176', '#e8f7f9'):
                self.assertNotIn(old, b, old)
