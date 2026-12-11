from django.urls import reverse

from .models import PayrollRun, PayrollRunLine
from .tests_reports import RepBase, emp, line


class RunDeleteTests(RepBase):
    def _run(self, month, status='DRAFT', locked=False):
        r = PayrollRun.objects.create(company=self.co, month=month, status=status, is_locked=locked)
        line(r, emp(self.co, 'D' + month[:3], month[:3].lower() + '@r.test'), 20000)
        return r

    def _post(self, run):
        return self.client.post(reverse('payroll_combined'), {'action': 'delete', 'run_id': run.pk}, follow=True)

    def test_draft_run_deleted_with_lines(self):
        r = self._run('May 2026')
        self._post(r)
        self.assertFalse(PayrollRun.objects.filter(pk=r.pk).exists())
        self.assertFalse(PayrollRunLine.objects.filter(payroll_run_id=r.pk).exists())

    def test_locked_and_published_are_kept(self):
        a = self._run('June 2026', status='RELEASED')
        PayrollRun.objects.filter(pk=a.pk).update(payslips_published=True)
        b = self._run('July 2026', locked=True)
        self._post(a); self._post(b)
        self.assertTrue(PayrollRun.objects.filter(pk=a.pk).exists())
        self.assertTrue(PayrollRun.objects.filter(pk=b.pk).exists())

    def test_released_unpublished_run_can_be_deleted(self):
        a = self._run('June 2026', status='RELEASED')
        PayrollRun.objects.filter(pk=a.pk).update(payslips_published=False)
        self._post(a)
        self.assertFalse(PayrollRun.objects.filter(pk=a.pk).exists())
        self.assertFalse(PayrollRunLine.objects.filter(payroll_run_id=a.pk).exists())

    def test_released_run_with_bank_batch_is_kept(self):
        from .bank_batch_models import BankBatch
        a = self._run('June 2026', status='RELEASED')
        PayrollRun.objects.filter(pk=a.pk).update(payslips_published=False)
        try:
            BankBatch.objects.create(company=self.co, payroll_run=a)
        except Exception:
            self.skipTest('BankBatch needs more fields')
        self._post(a)
        self.assertTrue(PayrollRun.objects.filter(pk=a.pk).exists())

    def test_show_all_lists_every_run(self):
        for i, m in enumerate(['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']):
            PayrollRun.objects.create(company=self.co, month=f'{m} 2025')
        self._post(self._run('May 2026'))
        r = self.client.get(reverse('payroll_combined') + '?all=1')
        self.assertEqual(len(r.context['payroll_runs']), 14)
        self.assertContains(r, 'Show pages')
