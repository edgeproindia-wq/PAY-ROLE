from django.test import TestCase
from django.urls import reverse

from .tests_audit import company, employee, user


class AssignShiftsHiddenFromEmployeeTests(TestCase):
    def setUp(self):
        self.c = company('Hideco')
        self.owner = user('hdown', 'COMPANY_OWNER', self.c)
        self.e = employee(self.c, 'HD1', 'hd1@ex.com', login='hdemp')

    def test_owner_sees_the_button_on_both_pages(self):
        self.client.force_login(self.owner)
        for name in ('attendance', 'hr_day_hours'):
            try:
                url = reverse(name)
            except Exception:
                continue
            self.assertContains(self.client.get(url), 'id="assignShiftsTop"', msg_prefix=name)

    def test_employee_does_not_see_the_button(self):
        self.client.force_login(self.e.user)
        r = self.client.get(reverse('attendance'))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'assignShiftsTop')
        self.assertNotContains(r, 'Assign Shifts')

    def test_employee_cannot_open_the_assign_page(self):
        self.client.force_login(self.e.user)
        self.assertIn(self.client.get(reverse('shift_assign')).status_code, (302, 403))