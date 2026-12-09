from django.test import TestCase
from django.urls import reverse

from .tests_audit import company, employee


class EmployeeDashboardLayoutTests(TestCase):
    def setUp(self):
        self.c = company('Balco')
        self.e = employee(self.c, 'BL1', 'bl1@ex.com', login='blemp')
        self.client.force_login(self.e.user)

    def test_cards_flow_in_balanced_columns_and_every_card_is_still_there(self):
        r = self.client.get(reverse('employee_home'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'MASONRY-COLUMNS')
        for title in ('Quick actions', 'My Payslips', 'Tax &amp; Documents', 'Announcements', 'Recent leave',
                      'Recent claims', 'My shift &amp; hours', 'My grievances', 'Loans &amp; insurance',
                      'Investment declarations', 'My profile'):
            self.assertContains(r, title)
        html = r.content.decode()
        self.assertLess(html.index('Quick actions'), html.index('My Payslips'))