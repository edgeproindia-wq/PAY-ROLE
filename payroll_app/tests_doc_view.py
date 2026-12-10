from django.test import TestCase
from django.urls import reverse

from .models import EmployeeDocument
from .tests_audit import company, employee


class EmployeeDocumentViewTests(TestCase):
    def setUp(self):
        self.c = company('Docview')
        self.e1 = employee(self.c, 'DV1', 'dv1@ex.com', login='dv1')
        self.e2 = employee(self.c, 'DV2', 'dv2@ex.com', login='dv2')

    def doc(self, emp, ctype='application/pdf', dtype='FORM16', status='VERIFIED'):
        return EmployeeDocument.objects.create(company=self.c, employee=emp, doc_type=dtype, financial_year='2025-26',
                                               title='t', file_name='Form16.pdf', content_type=ctype, data=b'%PDF-1.4 x',
                                               size=10, status=status)

    def test_form16_and_form22_are_always_listed_even_before_they_are_issued(self):
        self.client.force_login(self.e1.user)
        r = self.client.get(reverse('employee_home'))
        self.assertContains(r, 'Form 16')
        self.assertContains(r, 'Form 22')
        self.assertContains(r, 'Not issued yet')
        self.assertNotContains(r, 'ep-view-btn')

    def test_view_and_download_buttons_appear_once_issued(self):
        d = self.doc(self.e1)
        self.client.force_login(self.e1.user)
        r = self.client.get(reverse('employee_home'))
        self.assertContains(r, 'ep-view-btn')
        self.assertContains(r, reverse('employee_document_download', args=[d.pk]) + '?view=1')
        self.assertContains(r, '>Download</a>')

    def test_view_opens_inline_and_download_is_an_attachment(self):
        d = self.doc(self.e1)
        self.client.force_login(self.e1.user)
        url = reverse('employee_document_download', args=[d.pk])
        self.assertTrue(self.client.get(url + '?view=1')['Content-Disposition'].startswith('inline'))
        self.assertTrue(self.client.get(url)['Content-Disposition'].startswith('attachment'))
        self.assertEqual(self.client.get(url + '?view=1')['X-Content-Type-Options'], 'nosniff')

    def test_other_file_types_are_never_shown_inline(self):
        d = self.doc(self.e1, ctype='text/html', dtype='OTHER')
        self.client.force_login(self.e1.user)
        self.assertTrue(self.client.get(reverse('employee_document_download', args=[d.pk]) + '?view=1')['Content-Disposition'].startswith('attachment'))

    def test_a_colleague_or_draft_cannot_be_viewed(self):
        d = self.doc(self.e1)
        draft = self.doc(self.e1, status='DRAFT')
        self.client.force_login(self.e2.user)
        self.assertEqual(self.client.get(reverse('employee_document_download', args=[d.pk]) + '?view=1').status_code, 404)
        self.client.force_login(self.e1.user)
        self.assertEqual(self.client.get(reverse('employee_document_download', args=[draft.pk]) + '?view=1').status_code, 404)