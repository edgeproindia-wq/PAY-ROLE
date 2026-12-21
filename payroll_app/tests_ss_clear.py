import io

from django.urls import reverse
from openpyxl import load_workbook

from .models import SalaryStructure
from .salary_history_models import SalaryRevision
from .tests_ss_bulk import BulkBase
import datetime


class ClearTests(BulkBase):
    def setUp(self):
        super().setUp()
        for e in (self.e1, self.e2, self.foreign):
            SalaryStructure.objects.create(employee=e, basic=20000, hra=10000)
        SalaryRevision.objects.create(employee=self.e1, effective_from=datetime.date(2026, 4, 1), basic=1)
        SalaryRevision.objects.create(employee=self.foreign, effective_from=datetime.date(2026, 4, 1), basic=1)

    def test_page_shows_counts_and_button_is_on_salary_structure_page(self):
        r = self.client.get(reverse('salary_structure_clear'))
        self.assertContains(r, '2 salary structure(s)')
        self.assertContains(self.client.get(reverse('salary_structure')), reverse('salary_structure_clear'))

    def test_wrong_phrase_deletes_nothing(self):
        self.client.post(reverse('salary_structure_clear'), {'confirm': 'delete'})
        self.assertEqual(SalaryStructure.objects.count(), 3)

    def test_tick_box_works_and_phrase_is_not_case_sensitive(self):
        self.client.post(reverse('salary_structure_clear'), {'confirm': ' delete  all '})
        self.assertEqual(SalaryStructure.objects.filter(employee__company=self.co).count(), 0)

    def test_checkbox_clears(self):
        self.client.post(reverse('salary_structure_clear'), {'sure': '1'})
        self.assertEqual(SalaryStructure.objects.filter(employee__company=self.co).count(), 0)

    def test_right_phrase_clears_only_own_company(self):
        self.client.post(reverse('salary_structure_clear'), {'confirm': 'DELETE ALL'})
        self.assertEqual(list(SalaryStructure.objects.values_list('employee__employee_code', flat=True)), ['BKF'])
        self.assertFalse(SalaryRevision.objects.filter(employee__company=self.co).exists())
        self.assertTrue(SalaryRevision.objects.filter(employee=self.foreign).exists())
        self.assertTrue(type(self.e1).objects.filter(pk=self.e1.pk).exists())

    def test_backup_has_own_company_only(self):
        r = self.client.get(reverse('salary_structure_clear_backup'))
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual([c.value for c in ws['A']], ['Employee ID', 'BK1', 'BK2'])

    def test_employee_cannot_open_it(self):
        self.client.logout()
        self.client.force_login(self.e1.user) if self.e1.user else None
        self.assertIn(self.client.post(reverse('salary_structure_clear'), {'confirm': 'DELETE ALL'}).status_code, (302, 403, 404))
        self.assertEqual(SalaryStructure.objects.count(), 3)
