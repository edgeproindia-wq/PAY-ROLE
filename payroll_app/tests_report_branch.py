from django.test import TestCase
from django.urls import reverse

from .org_models import Branch, EmployeeAllocation
from .tests import make_company, make_employee, make_user


class ReportBranchTests(TestCase):
    def setUp(self):
        self.co = make_company('Br Co')
        self.owner = make_user('br_owner', 'COMPANY_OWNER', self.co)
        self.hosur = Branch.objects.create(company=self.co, name='Hosur')
        self.hubli = Branch.objects.create(company=self.co, name='Hubli')
        self.a = make_employee(self.co, 'BR001', 'br1@x.test')
        self.b = make_employee(self.co, 'BR002', 'br2@x.test')
        self.c = make_employee(self.co, 'BR003', 'br3@x.test')
        EmployeeAllocation.objects.create(employee=self.a, branch=self.hosur)
        EmployeeAllocation.objects.create(employee=self.b, branch=self.hubli)
        self.client.force_login(self.owner)

    def get(self, **kw):
        return self.client.get(reverse('attendance_report'), dict({'month': '2026-09'}, **kw))

    def codes(self, r):
        return sorted(row[0][0] for row in r.context['rows'])

    def test_branch_filter_shows_only_that_branch(self):
        self.assertEqual(self.codes(self.get(branch=str(self.hosur.pk))), ['BR001'])

    def test_no_branch_and_all_branches(self):
        self.assertEqual(self.codes(self.get(branch='none')), ['BR003'])
        r = self.get()
        self.assertEqual(self.codes(r), ['BR001', 'BR002', 'BR003'])
        self.assertContains(r, 'All branches')
        self.assertContains(r, 'Hubli')

    def test_downloads_are_named_for_the_branch(self):
        for fmt in ('xlsx', 'pdf'):
            r = self.get(branch=str(self.hubli.pk), export=fmt)
            self.assertEqual(r.status_code, 200)
            self.assertIn('Hubli', r['Content-Disposition'])
