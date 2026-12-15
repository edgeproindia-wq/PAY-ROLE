from django.test import TestCase
from django.urls import reverse


class HeroBackgroundTests(TestCase):
    def test_hero_has_the_animated_background_and_still_has_its_text(self):
        b = self.client.get(reverse('landing')).content.decode()
        self.assertIn('class="hero hx"', b)
        self.assertIn('hx-bg', b)
        self.assertIn('prefers-reduced-motion', b)
        self.assertIn('Modern Payroll Management', b)
        self.assertIn('href="%s"' % reverse('request_demo'), b)
