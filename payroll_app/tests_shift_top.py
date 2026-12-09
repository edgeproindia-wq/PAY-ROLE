from django.test import TestCase
from django.urls import reverse

from .tests_audit import company, user


class AssignShiftsTopButtonTests(TestCase):
    def test_button_is_at_the_top_of_attendance_and_daily_hours(self):
        c = company('Topco')
        self.client.force_login(user('topown', 'COMPANY_OWNER', c))
        for name in ('attendance', 'hr_day_hours'):
            r = self.client.get(reverse(name))
            self.assertContains(r, 'id="assignShiftsTop"', msg_prefix=name)
            self.assertContains(r, reverse('shift_assign'), msg_prefix=name)