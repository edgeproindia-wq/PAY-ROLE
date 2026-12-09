import datetime

from django.test import TestCase
from django.urls import reverse

from .models import Attendance, Notification
from .tests_audit import company, employee, user

D = datetime.date


class MarkAbsentTests(TestCase):
    def setUp(self):
        self.c = company('Absco')
        self.owner = user('absown', 'COMPANY_OWNER', self.c)
        self.e = employee(self.c, 'AB1', 'ab1@ex.com', login='abemp')
        self.other = employee(company('Elsewhere2'), 'ZZ1', 'zz1@ex.com', login='zzemp')
        self.client.force_login(self.owner)
        self.url = reverse('mark_absent')

    def post(self, **kw):
        data = {'employee': self.e.pk, 'from_date': '2026-12-10', 'to_date': '2026-12-12', 'reason': 'No information'}
        data.update(kw)
        return self.client.post(self.url, data)

    def test_marks_every_date_absent_and_tells_the_employee(self):
        self.post()
        recs = Attendance.objects.filter(employee=self.e)
        self.assertEqual(sorted(r.date for r in recs), [D(2026, 12, 10), D(2026, 12, 11), D(2026, 12, 12)])
        self.assertTrue(all(r.status == 'ABSENT' and r.remarks == 'No information' for r in recs))
        self.assertTrue(Notification.objects.filter(recipient=self.e.user, message__contains='marked absent').exists())

    def test_one_date_only_when_to_is_empty(self):
        self.post(to_date='')
        self.assertEqual(Attendance.objects.filter(employee=self.e).count(), 1)

    def test_an_existing_present_record_becomes_absent_without_times(self):
        import datetime as dt
        Attendance.objects.create(employee=self.e, date=D(2026, 12, 10), status='PRESENT', check_in=dt.time(9), check_out=dt.time(18))
        self.post(to_date='2026-12-10')
        r = Attendance.objects.get(employee=self.e, date=D(2026, 12, 10))
        self.assertEqual((r.status, r.check_in, r.check_out), ('ABSENT', None, None))

    def test_approved_leave_is_not_overwritten(self):
        Attendance.objects.create(employee=self.e, date=D(2026, 12, 11), status='LEAVE')
        self.post()
        self.assertEqual(Attendance.objects.get(employee=self.e, date=D(2026, 12, 11)).status, 'LEAVE')
        self.assertEqual(Attendance.objects.filter(employee=self.e, status='ABSENT').count(), 2)

    def test_another_companys_employee_cannot_be_marked(self):
        self.post(employee=self.other.pk)
        self.assertFalse(Attendance.objects.filter(employee=self.other).exists())

    def test_bad_dates_are_refused(self):
        self.post(from_date='2026-12-12', to_date='2026-12-10')
        self.post(from_date='2026-12-01', to_date='2027-02-01')
        self.assertEqual(Attendance.objects.count(), 0)

    def test_an_employee_cannot_use_it(self):
        self.client.force_login(self.e.user)
        self.post()
        self.assertEqual(Attendance.objects.count(), 0)

    def test_leave_page_shows_mark_absent_for_hr_and_new_request_for_employees(self):
        r = self.client.get(reverse('leave_management'))
        self.assertContains(r, 'Mark Absent')
        self.assertNotContains(r, '+ New Leave Request')
        self.client.force_login(self.e.user)
        r = self.client.get(reverse('leave_management'))
        self.assertContains(r, '+ New Leave Request')
        self.assertNotContains(r, 'markAbsentModal')