import json

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import PayrollRun, PayrollRunLine
from .tests_company_isolation import make_company, make_employee, make_released_run, make_user


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class BulkEmailPayslipTests(TestCase):
    def setUp(self):
        self.co = make_company('Mail Co Pvt Ltd')
        self.owner = make_user('mailowner', 'COMPANY_OWNER', self.co)
        self.e1 = make_employee(self.co, 'ML1', 'Asha', 'Rao')
        self.e2 = make_employee(self.co, 'ML2', 'Bala', 'Kumar')
        self.run1, self.l1 = make_released_run(self.co, self.e1, 'PS-ML-1')
        self.run2, self.l2 = make_released_run(self.co, self.e2, 'PS-ML-2', 'September 2026')
        self.e1.email, self.e2.email = 'asha@real.com', 'bala@no-email.invalid'
        self.e1.save(); self.e2.save()
        self.client.force_login(self.owner)

    def ajax(self, line, to=''):
        return self.client.post(reverse('email_payslip'), {'line_id': line.pk, 'to_email': to}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def test_page_has_search_filters_and_select_all(self):
        r = self.client.get(reverse('email_payslip'))
        for text in ('name="q"', 'name="month"', 'name="mail"', 'id="selAll"', 'Send selected'):
            self.assertContains(r, text)

    def test_search_filters_by_name_and_code(self):
        r = self.client.get(reverse('email_payslip'), {'q': 'Asha'})
        self.assertEqual([l.pk for l in r.context['lines']], [self.l1.pk])
        r = self.client.get(reverse('email_payslip'), {'q': 'ML2'})
        self.assertEqual([l.pk for l in r.context['lines']], [self.l2.pk])

    def test_full_name_with_a_space_is_found(self):
        r = self.client.get(reverse('email_payslip'), {'q': 'asha rao'})
        self.assertEqual([l.pk for l in r.context['lines']], [self.l1.pk])

    def test_filter_by_missing_email(self):
        r = self.client.get(reverse('email_payslip'), {'mail': 'missing'})
        self.assertEqual([l.pk for l in r.context['lines']], [self.l2.pk])
        r = self.client.get(reverse('email_payslip'), {'mail': 'ok'})
        self.assertEqual([l.pk for l in r.context['lines']], [self.l1.pk])

    def test_ajax_send_returns_json_and_sends_with_pdf(self):
        j = json.loads(self.ajax(self.l1).content)
        self.assertTrue(j['ok'])
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['asha@real.com'])
        self.assertTrue(mail.outbox[0].attachments[0][1].startswith(b'%PDF'))

    def test_ajax_without_real_address_fails_cleanly_then_works_with_typed_one(self):
        self.assertFalse(json.loads(self.ajax(self.l2).content)['ok'])
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(json.loads(self.ajax(self.l2, 'bala@real.com').content)['ok'])
        self.assertEqual(mail.outbox[0].to, ['bala@real.com'])

    def test_other_company_payslip_cannot_be_emailed(self):
        other = make_company('Other Mail Co')
        self.client.force_login(make_user('mailother', 'COMPANY_OWNER', other))
        self.assertEqual(self.ajax(self.l1).status_code, 404)
        self.assertEqual(len(mail.outbox), 0)