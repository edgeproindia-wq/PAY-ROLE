import datetime

from django.test import TestCase
from django.urls import reverse

from .models_phase4 import Shift
from .tests_audit import company, employee, user


class AssignPageTests(TestCase):
    def setUp(self):
        self.c = company('Shiftco')
        self.owner = user('shown', 'COMPANY_OWNER', self.c)
        self.e1 = employee(self.c, 'S1', 's1@ex.com')
        Shift.objects.create(company=self.c, name='Day', start_time=datetime.time(9), end_time=datetime.time(18), break_minutes=60, grace_minutes=10)
        self.client.force_login(self.owner)

    def test_assign_page_has_search_department_filter_and_counts(self):
        r = self.client.get(reverse('shift_assign'))
        for word in ('id="empSearch"', 'id="deptFilter"', 'Only people with no shift', 'Tick all shown', 'Step 3. Save'):
            self.assertContains(r, word)
        self.assertContains(r, 'S1')

    def test_shifts_page_points_to_the_bulk_page(self):
        self.assertContains(self.client.get(reverse('hr_shifts')), reverse('shift_assign'))

    def test_assign_shifts_button_is_at_the_top_of_the_shifts_and_attendance_pages(self):
        url = reverse('shift_assign')
        self.assertContains(self.client.get(reverse('hr_shifts')), f'href="{url}" style="float:right">Assign Shifts')
        self.assertContains(self.client.get(reverse('ac_policy')), f'<a class="btn btn-primary" href="{url}">Assign Shifts</a>')