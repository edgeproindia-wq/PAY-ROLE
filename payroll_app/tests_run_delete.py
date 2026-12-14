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

    def test_locked_and_published_released_run_is_deleted(self):
        a = self._run('June 2026', status='RELEASED', locked=True)
        PayrollRun.objects.filter(pk=a.pk).update(payslips_published=True)
        self._post(a)
        self.assertFalse(PayrollRun.objects.filter(pk=a.pk).exists())
        self.assertFalse(PayrollRunLine.objects.filter(payroll_run_id=a.pk).exists())

    def test_sent_bank_batch_blocks_delete_but_pending_batch_does_not(self):
        from .bank_batch_models import BankBatch
        a = self._run('June 2026', status='RELEASED')
        b = self._run('July 2026', status='RELEASED')
        BankBatch.objects.create(company=self.co, payroll_run=a, reference='B1', status=BankBatch.SENT)
        BankBatch.objects.create(company=self.co, payroll_run=b, reference='B2', status=BankBatch.PENDING_APPROVAL)
        self._post(a); self._post(b)
        self.assertTrue(PayrollRun.objects.filter(pk=a.pk).exists())
        self.assertFalse(PayrollRun.objects.filter(pk=b.pk).exists())

    def test_posted_journal_is_reversed_and_kept_when_run_deleted(self):
        import datetime
        from .accounting_models import JournalEntry
        a = self._run('June 2026', status='RELEASED')
        je = JournalEntry.objects.create(company=self.co, payroll_run=a, kind='SALARY', voucher_no='V1', entry_date=datetime.date(2026, 6, 30))
        self._post(a)
        self.assertFalse(PayrollRun.objects.filter(pk=a.pk).exists())
        je.refresh_from_db()
        self.assertEqual(je.status, 'REVERSED')
        self.assertIsNone(je.payroll_run_id)
        self.assertIn('deleted', je.narration)

    def test_show_all_lists_every_run(self):
        for i, m in enumerate(['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']):
            PayrollRun.objects.create(company=self.co, month=f'{m} 2025')
        self._post(self._run('May 2026'))
        r = self.client.get(reverse('payroll_combined') + '?all=1')
        self.assertEqual(len(r.context['payroll_runs']), 14)
        self.assertContains(r, 'Show pages')
