from decimal import Decimal

from django.urls import reverse

from .models import SalaryStructure
from .tests_ss_bulk import BulkBase


class SalaryListColumnsTests(BulkBase):
    def test_list_shows_the_sheet_columns_with_the_right_figures(self):
        SalaryStructure.objects.create(employee=self.e1, basic=Decimal('43500'), hra=Decimal('21750'), special_allowance=Decimal('21750'))
        r = self.client.get(reverse('salary_structure'))
        self.assertEqual(r.status_code, 200)
        for h in ('Gross', 'Basic', 'HRA', 'Other Allowance', 'PF Employee', 'PF Employer', 'Net Salary', 'Total CTC'):
            self.assertContains(r, '<th>%s</th>' % h)
        sx = r.context['structures'][0].sx
        self.assertEqual(sx['other'], Decimal('21750'))
        self.assertEqual(sx['pf_ee'], Decimal('3000.00'))                     # 12% of the 25,000 PF wage ceiling
        self.assertEqual(sx['ctc'], Decimal('87000') + Decimal('3000.00'))

    def test_edit_and_delete_buttons_are_still_there(self):
        s = SalaryStructure.objects.create(employee=self.e1, basic=20000, hra=10000, special_allowance=10000)
        r = self.client.get(reverse('salary_structure'))
        self.assertContains(r, reverse('salary_structure_edit', args=[s.pk]))
        self.assertContains(r, reverse('salary_structure_delete', args=[s.pk]))
