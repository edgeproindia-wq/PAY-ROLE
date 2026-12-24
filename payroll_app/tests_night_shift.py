import datetime

from .biometric_models import BiometricPunch
from .models import Attendance
from .tests_biometric import BioBase, ts


class NightShiftTests(BioBase):
    def rec(self, emp, days_ago):
        d = datetime.date.fromisoformat(ts(days_ago, 9)[:10])
        return Attendance.objects.get(employee=emp, date=d)

    def test_after_midnight_punch_closes_previous_day(self):
        self.send([{'id': 'EPRO0076', 'time': ts(2, 10, 0)}, {'id': 'EPRO0076', 'time': ts(1, 0, 50)}, {'id': 'EPRO0076', 'time': ts(1, 10, 1)}])
        a, b = self.rec(self.e76, 2), self.rec(self.e76, 1)
        self.assertEqual((a.check_in, a.check_out), (datetime.time(10, 0), datetime.time(0, 50)))
        self.assertEqual((b.check_in, b.check_out), (datetime.time(10, 1), None))

    def test_existing_wrong_record_is_corrected_by_next_sync(self):
        self.send([{'id': 'EPRO0076', 'time': ts(1, 0, 50)}])
        self.send([{'id': 'EPRO0076', 'time': ts(2, 10, 0)}])
        self.send([{'id': 'EPRO0076', 'time': ts(1, 10, 1)}])
        a, b = self.rec(self.e76, 2), self.rec(self.e76, 1)
        self.assertEqual(a.check_out, datetime.time(0, 50))
        self.assertEqual(b.check_in, datetime.time(10, 1))

    def test_normal_day_is_unchanged(self):
        self.send([{'id': 'EPRO0076', 'time': ts(1, 9)}, {'id': 'EPRO0076', 'time': ts(1, 18)}])
        a = self.rec(self.e76, 1)
        self.assertEqual((a.check_in, a.check_out), (datetime.time(9), datetime.time(18)))

    def test_early_arrival_after_a_closed_day_stays_on_its_own_day(self):
        self.send([{'id': 'EPRO0076', 'time': ts(2, 9)}, {'id': 'EPRO0076', 'time': ts(2, 18)},
                   {'id': 'EPRO0076', 'time': ts(1, 2)}, {'id': 'EPRO0076', 'time': ts(1, 11)}])
        a, b = self.rec(self.e76, 2), self.rec(self.e76, 1)
        self.assertEqual((a.check_in, a.check_out), (datetime.time(9), datetime.time(18)))
        self.assertEqual((b.check_in, b.check_out), (datetime.time(2), datetime.time(11)))
