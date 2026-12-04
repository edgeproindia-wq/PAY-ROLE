"""Undo for edits: the old values are kept, "Undo change" puts them back, payroll changes are never offered."""
from django.test import TestCase
from django.urls import reverse

from .models_undo import DeletedRecord
from .salary_mgmt import SalaryTemplate
from .tests import make_company, make_employee, make_user


class UndoEditTests(TestCase):
    def setUp(self):
        self.co = make_company('Edit Undo Co')
        self.owner = make_user('euowner', 'COMPANY_OWNER', self.co)
        self.client.force_login(self.owner)
        self.t = SalaryTemplate.objects.create(company=self.co, name='Engineer')

    def toggle(self):
        self.client.get(reverse('sm_templates'))
        return self.client.post(reverse('sm_templates'), {'action': 'toggle', 'pk': self.t.pk})

    def test_toggle_is_offered_for_undo_and_undo_restores_old_value(self):
        self.assertTrue(self.t.is_active)
        self.toggle()
        self.t.refresh_from_db()
        self.assertFalse(self.t.is_active)
        rec = DeletedRecord.objects.get(company=self.co)
        self.assertEqual(rec.kind, 'EDIT')
        page = self.client.get(reverse('sm_templates'))
        self.assertContains(page, 'id="undoBar"')
        self.assertContains(page, 'Changed')
        self.assertContains(page, 'Undo change')
        r = self.client.post(reverse('undo_restore', args=[rec.batch]), follow=True)
        self.t.refresh_from_db()
        self.assertTrue(self.t.is_active)
        self.assertContains(r, 'Change undone')
        self.assertEqual(SalaryTemplate.objects.filter(company=self.co, name='Engineer').count(), 1)

    def test_nothing_changed_means_no_undo_bar(self):
        self.client.get(reverse('sm_templates'))
        self.client.post(reverse('sm_templates'), {'action': 'add', 'name': ''})      # nothing is saved
        self.assertFalse(DeletedRecord.objects.filter(company=self.co).exists())

    def test_undo_after_record_was_deleted_is_refused_politely(self):
        self.toggle()
        rec = DeletedRecord.objects.get(company=self.co)
        SalaryTemplate.objects.filter(pk=self.t.pk).delete()
        r = self.client.post(reverse('undo_restore', args=[rec.batch]), follow=True)
        self.assertContains(r, 'deleted since')
        self.assertFalse(SalaryTemplate.objects.filter(pk=self.t.pk).exists())

    def test_recycle_bin_shows_changed_rows(self):
        self.toggle()
        page = self.client.get(reverse('recycle_bin'))
        self.assertContains(page, 'Undo change')

    def test_other_company_cannot_undo_my_change(self):
        self.toggle()
        rec = DeletedRecord.objects.get(company=self.co)
        other = make_user('euother', 'COMPANY_OWNER', make_company('Other Edit Co'))
        self.client.force_login(other)
        self.client.post(reverse('undo_restore', args=[rec.batch]))
        self.t.refresh_from_db()
        self.assertFalse(self.t.is_active)

    def test_delete_still_works_and_shows_deleted(self):
        self.client.get(reverse('sm_templates'))
        self.client.post(reverse('sm_templates'), {'action': 'delete', 'pk': self.t.pk})
        rec = DeletedRecord.objects.get(company=self.co)
        self.assertEqual(rec.kind, 'DELETE')
        self.assertContains(self.client.get(reverse('sm_templates')), 'Deleted')
