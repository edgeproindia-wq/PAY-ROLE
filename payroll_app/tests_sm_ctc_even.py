from django.urls import reverse
from payroll_app.tests_attendance_control import Base


class CtcBreakupEvenTests(Base):
    def test_breakup_table_uses_even_columns(self):
        r = self.client.get(reverse('sm_breakup'), {'employee': self.e1.pk})
        self.assertEqual(r.status_code, 200)
        b = r.content.decode()
        self.assertIn('class="sm-ctc"', b)
        self.assertIn('<th class="num">Monthly</th>', b)
        self.assertIn('<th class="num">Annual</th>', b)
