import datetime

from django.test import TestCase

from .models import Company
from .models_phase4 import Shift
from . import shift_times_fix as fix


def t(h, m):
    return datetime.time(h, m)


class ShiftTimesTests(TestCase):
    def setUp(self):
        self.epro = Company.objects.create(name='EPRO')
        self.other = Company.objects.create(name='Other Co')
        for c in (self.epro, self.other):
            Shift.objects.create(company=c, name='First Shift', start_time=t(6, 30), end_time=t(14, 30))
            Shift.objects.create(company=c, name='Second Shift', start_time=t(14, 30), end_time=t(0, 30))

    def test_sets_the_three_shifts_for_epro_only(self):
        fix.apply(Company, Shift)
        g = lambda c, n: Shift.objects.get(company=c, name=n)
        self.assertEqual((g(self.epro, 'First Shift').start_time, g(self.epro, 'First Shift').end_time), (t(6, 0), t(14, 30)))
        self.assertEqual((g(self.epro, 'Second Shift').start_time, g(self.epro, 'Second Shift').end_time), (t(14, 30), t(23, 0)))
        self.assertEqual((g(self.epro, 'General Shift').start_time, g(self.epro, 'General Shift').end_time), (t(10, 0), t(20, 0)))
        self.assertEqual(g(self.other, 'First Shift').start_time, t(6, 30))      # another company is not touched
        self.assertEqual(g(self.other, 'Second Shift').end_time, t(0, 30))
        self.assertFalse(Shift.objects.filter(company=self.other, name='General Shift').exists())

    def test_running_twice_changes_nothing_more(self):
        fix.apply(Company, Shift)
        again = fix.apply(Company, Shift)
        self.assertTrue(all('already' in m for m in again))
        self.assertEqual(Shift.objects.filter(company=self.epro).count(), 3)

    def test_keeps_grace_and_active(self):
        s = Shift.objects.get(company=self.epro, name='First Shift')
        s.grace_minutes, s.active = 15, False
        s.save()
        fix.apply(Company, Shift)
        s.refresh_from_db()
        self.assertEqual((s.grace_minutes, s.active), (15, False))

    def test_no_epro_company_is_a_quiet_no_op(self):
        Company.objects.filter(name='EPRO').delete()
        self.assertIn('nothing was changed', fix.apply(Company, Shift)[0])
