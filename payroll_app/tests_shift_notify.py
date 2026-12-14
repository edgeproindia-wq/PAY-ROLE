import datetime

from django.urls import reverse

from .models import Notification, Shift
from .tests_attendance_control import Base


class ShiftNotifyTests(Base):
    def test_assigned_employee_with_login_gets_a_notification(self):
        sh = Shift.objects.create(company=self.c1, name='Night', start_time=datetime.time(21, 0), end_time=datetime.time(6, 0))
        self.assertTrue(self.e1.user_id)
        r = self.client.post(reverse('shift_assign'), {'shift': sh.pk, 'effective_from': '2026-12-15', 'employee': [self.e1.pk]})
        self.assertEqual(r.status_code, 302)
        n = Notification.objects.get(recipient_id=self.e1.user_id)
        self.assertIn('Night', n.message)
        self.assertIn('21:00-06:00', n.message)

    def test_employee_without_login_is_assigned_without_error_and_other_company_is_ignored(self):
        sh = Shift.objects.create(company=self.c1, name='Day', start_time=datetime.time(9, 0), end_time=datetime.time(18, 0))
        self.client.post(reverse('shift_assign'), {'shift': sh.pk, 'effective_from': '2026-12-15', 'employee': [self.b1.pk]})
        self.assertEqual(Notification.objects.count(), 0)
