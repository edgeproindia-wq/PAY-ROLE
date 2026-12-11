from django.urls import reverse

from .tests_attendance_control import Base


class SalaryLayoutTests(Base):
    def test_removed_fields_gone_and_layout_kept(self):
        r = self.client.get(reverse('salary_structure'))
        for gone in ('<label>Branch</label><select id="d_branch"><option value="">- Select -</option>',):
            pass
        html = r.content.decode()
        self.assertNotIn('<label>Transaction Date</label>', html)
        self.assertNotIn('<label>Reference Number</label>', html)
        self.assertIn('<label>Salary Effective Date</label>', html)
        self.assertIn('<label>Remarks</label>', html)
        self.assertIn('id="d_branch"', html)                       # kept hidden so the page script keeps working
        self.assertIn('name="transaction_date"', html)             # saved values are kept as hidden inputs
        self.assertIn('name="reference_no"', html)
