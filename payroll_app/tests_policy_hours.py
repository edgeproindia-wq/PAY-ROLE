import datetime

from django.test import TestCase

from .attendance_models import AttendancePolicy
from .models import Company
from . import policy_hours_fix as fix


def t(h, m):
    return datetime.time(h, m)


class PolicyHoursTests(TestCase):
    def test_epro_standard_hours_become_10_to_20_and_other_company_is_untouched(self):
        epro = Company.objects.create(name='EPRO')
        other = Company.objects.create(name='Other Co')
        AttendancePolicy.objects.create(company=epro, late_grace_minutes=15)
        AttendancePolicy.objects.create(company=other)
        fix.apply(Company, AttendancePolicy)
        p = AttendancePolicy.objects.get(company=epro)
        self.assertEqual((p.standard_start, p.standard_end, p.late_grace_minutes), (t(10, 0), t(20, 0), 15))
        o = AttendancePolicy.objects.get(company=other)
        self.assertEqual((o.standard_start, o.standard_end), (t(9, 30), t(18, 30)))

    def test_creates_the_rules_when_missing_and_second_run_changes_nothing(self):
        Company.objects.create(name='EPRO')
        fix.apply(Company, AttendancePolicy)
        self.assertEqual(AttendancePolicy.objects.count(), 1)
        self.assertEqual(fix.apply(Company, AttendancePolicy), ['standard hours already 10:00-20:00'])

    def test_no_epro_company_is_a_quiet_no_op(self):
        self.assertIn('nothing was changed', fix.apply(Company, AttendancePolicy)[0])

