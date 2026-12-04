"""The Recycle Bin (dustbin) is reachable from Settings and from the Organisation menu."""
from django.test import TestCase
from django.urls import reverse

from .tests import make_company, make_user


class RecycleLinkTests(TestCase):
    def setUp(self):
        self.co = make_company('Bin Co')
        self.owner = make_user('binowner', 'COMPANY_OWNER', self.co)
        self.client.force_login(self.owner)

    def test_settings_page_has_recycle_bin_card(self):
        page = self.client.get(reverse('settings'))
        self.assertContains(page, 'id="recycleBinCard"')
        self.assertContains(page, 'Open Recycle Bin')
        self.assertContains(page, reverse('recycle_bin'))

    def test_recycle_bin_page_opens(self):
        self.assertEqual(self.client.get(reverse('recycle_bin')).status_code, 200)
