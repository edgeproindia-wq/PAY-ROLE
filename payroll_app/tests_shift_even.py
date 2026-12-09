from django.test import TestCase
from django.urls import reverse

from .tests_audit import company, user


class AssignPageLayoutTests(TestCase):
    def test_controls_have_one_size(self):
        c = company('Evenco')
        self.client.force_login(user('evenown', 'COMPANY_OWNER', c))
        r = self.client.get(reverse('shift_assign'))
        self.assertContains(r, 'class="fx sa"')
        self.assertContains(r, 'height:42px')