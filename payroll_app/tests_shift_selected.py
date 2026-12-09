from django.test import TestCase
from django.urls import reverse

from .tests_audit import company, user


class SelectedBoxTests(TestCase):
    def test_selected_ids_box_is_on_the_page(self):
        c = company('Selco')
        self.client.force_login(user('selown', 'COMPANY_OWNER', c))
        r = self.client.get(reverse('shift_assign'))
        self.assertContains(r, 'id="selectedBox"')
        self.assertContains(r, 'Selected employees')
        self.assertContains(r, 'function chips()')