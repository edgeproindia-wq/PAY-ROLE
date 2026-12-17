from django.test import TestCase
from django.urls import reverse


class TourStickyTests(TestCase):
    def test_menu_and_tabs_stay_on_top_and_modules_land_below_them(self):
        b = self.client.get(reverse('product_tour_detail', args=['leave'])).content.decode()
        self.assertIn('.nav{background:#fff;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:30}', b)
        self.assertIn('position:sticky;top:67px;z-index:20', b)
        self.assertIn('scroll-margin-top:132px', b)
        self.assertIn('<header class="nav">', b)
