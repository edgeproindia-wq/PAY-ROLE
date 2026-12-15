from django.urls import reverse
from payroll_app.tests_attendance_control import Base


class SalaryTablesEvenTests(Base):
    def test_number_tables_use_even_columns(self):
        for name in ('sm_ctc', 'sm_ctc_annual', 'sm_gross', 'sm_employer', 'sm_net'):
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 200, name)
            b = r.content.decode()
            self.assertIn('class="sm-data"', b, name)
            self.assertIn('<th class="num">', b, name)
