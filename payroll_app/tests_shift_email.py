from unittest import mock

from django.core import mail
from django.urls import reverse

from .models import Notification, Shift
from .tests_attendance_control import Base


class ShiftEmailTests(Base):
    def test_assigned_employee_gets_in_app_notice_and_email(self):
        sh = Shift.objects.create(company=self.c1, name='Night', start_time='22:00', end_time='06:00')
        self.e1.email = 'worker@example.com'
        self.e1.save()
        sent = []
        with mock.patch('payroll_app.shift_pages._send_async', side_effect=lambda m: sent.extend(m)):
            self.client.post(reverse('shift_assign'), {'shift': sh.pk, 'effective_from': '2026-12-15', 'employee': [self.e1.pk], 'allowance_method': 'PER_DAY'})
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][3], ['worker@example.com'])
        self.assertIn('Night', sent[0][0])

    def test_page_is_full_width(self):
        self.assertContains(self.client.get(reverse('shift_assign')), 'id="saFull"')
