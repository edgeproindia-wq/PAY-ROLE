import datetime

from django.test import TestCase
from django.urls import reverse

from .attendance_list import page_links
from .models import Attendance
from .tests import make_company, make_employee, make_user

T = datetime.time


class ListTests(TestCase):
    def setUp(self):
        self.co = make_company('List Co')
        self.owner = make_user('list_owner', 'COMPANY_OWNER', self.co)
        self.e1 = make_employee(self.co, 'L1', 'l1@r.test')
        self.e2 = make_employee(self.co, 'L2', 'l2@r.test')
        for n in range(1, 4):
            Attendance.objects.create(employee=self.e1, date=datetime.date(2026, 10, n), status='PRESENT', check_in=T(9, 0), check_out=T(18, 0))
        Attendance.objects.create(employee=self.e2, date=datetime.date(2026, 10, 2), status='ABSENT')
        self.client.force_login(self.owner)

    def test_links_are_compact(self):
        self.assertEqual(page_links(1, 179), [1, 2, 3, 0, 179])
        self.assertEqual(page_links(90, 179), [1, 0, 88, 89, 90, 91, 92, 0, 179])
        self.assertEqual(page_links(1, 1), [1])

    def test_date_filter(self):
        r = self.client.get(reverse('attendance'), {'d': '2026-10-02'})
        self.assertEqual(r.context['records'].paginator.count, 2)

    def test_status_and_name_filter(self):
        r = self.client.get(reverse('attendance'), {'st': 'ABSENT'})
        self.assertEqual(r.context['records'].paginator.count, 1)
        r = self.client.get(reverse('attendance'), {'q': 'l1'})
        self.assertEqual(r.context['records'].paginator.count, 3)

    def test_bad_values_are_ignored_and_page_renders(self):
        r = self.client.get(reverse('attendance'), {'d': 'x', 'st': 'zzz', 'per': '7', 'page': 'junk'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'attFilterForm')
        self.assertEqual(r.context['records'].paginator.count, 4)

    def test_per_page(self):
        r = self.client.get(reverse('attendance'), {'per': '25'})
        self.assertEqual(r.context['records'].paginator.per_page, 25)
