"""Undo for deletes: the copy is kept, Undo puts it back, and risky deletes are not offered."""
from django.test import TestCase
from django.urls import reverse

from .models import Employee, PayrollRun, PayrollRunLine, SalaryStructure, User
from .models_undo import DeletedRecord
from .salary_mgmt import SalaryTemplate
from .tests import make_company, make_employee, make_user


class UndoTests(TestCase):
    def setUp(self):
        self.co = make_company('Undo Co')
        self.owner = make_user('uowner', 'COMPANY_OWNER', self.co)
        self.other_co = make_company('Other Undo Co')
        self.other = make_user('uother', 'COMPANY_OWNER', self.other_co)
        self.client.force_login(self.owner)

    def delete_template(self, name='ESS'):
        t = SalaryTemplate.objects.create(company=self.co, name=name)
        self.client.get(reverse('sm_templates'))
        r = self.client.post(reverse('sm_templates'), {'action': 'delete', 'pk': t.pk})
        self.assertEqual(r.status_code, 302)
        return t

    def test_delete_is_copied_and_undo_restores_it(self):
        t = self.delete_template()
        self.assertFalse(SalaryTemplate.objects.filter(pk=t.pk).exists())
        rec = DeletedRecord.objects.get(company=self.co)
        self.assertIn('ESS', rec.summary)
        page = self.client.get(reverse('sm_templates'))
        self.assertContains(page, 'id="undoBar"')                                  # the Undo bar shows once
        self.assertNotContains(self.client.get(reverse('sm_templates')), 'id="undoBar"')
        r = self.client.post(reverse('undo_restore', args=[rec.batch]), follow=True)
        self.assertTrue(SalaryTemplate.objects.filter(pk=t.pk, name='ESS').exists())
        rec.refresh_from_db()
        self.assertIsNotNone(rec.restored_at)
        self.assertContains(r, 'Restored')

    def test_restore_twice_does_nothing_and_does_not_duplicate(self):
        t = self.delete_template()
        batch = DeletedRecord.objects.get(company=self.co).batch
        self.client.post(reverse('undo_restore', args=[batch]))
        self.client.post(reverse('undo_restore', args=[batch]))
        self.assertEqual(SalaryTemplate.objects.filter(company=self.co, name='ESS').count(), 1)

    def test_recycle_bin_lists_only_own_company(self):
        self.delete_template('Mine')
        self.client.force_login(self.other)
        page = self.client.get(reverse('recycle_bin'))
        self.assertNotContains(page, 'Mine')
        batch = DeletedRecord.objects.get(company=self.co).batch
        self.client.post(reverse('undo_restore', args=[batch]))                      # another company cannot restore it
        self.assertFalse(SalaryTemplate.objects.filter(company=self.co, name='Mine').exists())

    def test_employee_delete_can_be_undone_and_login_comes_back(self):
        e = make_employee(self.co, 'UN1', 'un1@example.com')
        SalaryStructure.objects.create(employee=e, basic=20000, hra=8000, conveyance=1600, special_allowance=10400)
        login = make_user('un1login', 'EMPLOYEE', self.co)
        e.user = login
        e.save()
        r = self.client.post(reverse('employee_delete', args=[e.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Employee.objects.filter(pk=e.pk).exists())
        login.refresh_from_db()
        self.assertFalse(login.is_active)
        batch = DeletedRecord.objects.filter(company=self.co).first().batch
        self.client.post(reverse('undo_restore', args=[batch]))
        self.assertTrue(Employee.objects.filter(pk=e.pk, employee_code='UN1').exists())
        self.assertTrue(SalaryStructure.objects.filter(employee_id=e.pk).exists())
        login.refresh_from_db()
        self.assertTrue(login.is_active)

    def test_nothing_copied_when_a_delete_is_refused(self):
        e = make_employee(self.co, 'UN2', 'un2@example.com')
        run = PayrollRun.objects.create(company=self.co, month='2026-09', status='DRAFT')
        PayrollRunLine.objects.create(payroll_run=run, employee=e, basic=1000, hra=0, conveyance=0, special_allowance=0, gross_salary=1000, net_pay=1000)
        self.client.post(reverse('employee_delete', args=[e.pk]))
        self.assertTrue(Employee.objects.filter(pk=e.pk).exists())
        self.assertEqual(DeletedRecord.objects.count(), 0)

    def test_old_copies_are_removed_and_pages_still_load(self):
        self.delete_template()
        DeletedRecord.objects.update(deleted_at='2020-01-01T00:00:00Z')
        page = self.client.get(reverse('recycle_bin'))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(DeletedRecord.objects.count(), 0)
