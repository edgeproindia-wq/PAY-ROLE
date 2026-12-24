import io, os
from django.test import SimpleTestCase


class StatutoryFormEvenTests(SimpleTestCase):
    def test_template_has_even_field_styles(self):
        p = os.path.join(os.path.dirname(__file__), 'templates', 'statutory2', 'page.html')
        s = io.open(p, encoding='utf-8').read()
        self.assertIn('class="stat-form"', s)
        self.assertIn('.stat-form select', s)
        self.assertIn('height:42px', s)
