"""Home page uses the logo colours (navy and green) and still has no template tags or banned words."""
from django.test import TestCase
from django.urls import reverse


class LogoColorTests(TestCase):
    def body(self):
        return self.client.get(reverse('landing')).content.decode()

    def test_logo_colour_block_present_once(self):
        b = self.body()
        self.assertEqual(b.count('id="logoColors"'), 1)
        self.assertIn('--teal:#1f9d55', b)
        self.assertIn('#032442', b)

    def test_page_is_clean(self):
        b = self.body()
        self.assertNotIn('{%', b)
        self.assertNotIn('{{', b)
        for bad in ('Trusted by', 'testimonial', 'customers love', 'preserve-3d', 'rotateX', 'rotateY', 'translateZ', 'translate3d'):
            self.assertNotIn(bad, b)
        self.assertIn('Sample data for illustration', b)
