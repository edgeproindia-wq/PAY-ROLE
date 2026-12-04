import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .models import CompanySettings
from .pdf import build_payslip_pdf
from .tests_company_isolation import make_company, make_employee, make_released_run, make_user


def png(color=(20, 70, 160), size=(400, 90)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    return buf.getvalue()


class CompanyLogoTests(TestCase):
    def setUp(self):
        self.co = make_company('Logo Works Pvt Ltd')
        self.owner = make_user('logoowner', 'COMPANY_OWNER', self.co)
        self.client.force_login(self.owner)
        self.emp = make_employee(self.co, 'LG1', 'Lina', 'Logo')
        _run, self.line = make_released_run(self.co, self.emp, 'PS-LOGO-1')

    def upload(self, data, name='logo.png', **extra):
        self.client.get(reverse('settings'))          # the page remembers the version it showed, like a real visit
        post = {'company_name': 'Logo Works Pvt Ltd', 'address': 'Hosur', 'pan_number': '', 'gst_number': '', 'pf_percentage': '12',
                'esi_percentage': '0.75', 'casual_leave_days': 12, 'sick_leave_days': 12, 'earned_leave_days': 15}
        post.update(extra)
        if data is not None:
            post['logo'] = SimpleUploadedFile(name, data, content_type='image/png')
        return self.client.post(reverse('settings'), post)

    def test_settings_page_can_take_a_logo(self):
        r = self.client.get(reverse('settings'))
        self.assertContains(r, 'multipart/form-data')
        self.assertContains(r, 'Company logo (for payslips)')

    def test_upload_saves_logo_and_page_shows_it(self):
        self.assertEqual(self.upload(png()).status_code, 302)
        cs = CompanySettings.objects.get(company=self.co)
        self.assertTrue(cs.logo_data)
        self.assertContains(self.client.get(reverse('settings')), 'data:image/png;base64,')

    def test_logo_appears_on_the_payslip_pdf(self):
        before = build_payslip_pdf(self.line)
        self.upload(png())
        after = build_payslip_pdf(self.line.__class__.objects.get(pk=self.line.pk))
        self.assertTrue(after.startswith(b'%PDF'))
        self.assertGreater(len(after), len(before))

    def test_not_a_picture_is_refused(self):
        r = self.upload(b'this is not a picture', name='x.png')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'not a PNG or JPG')
        self.assertFalse(CompanySettings.objects.get(company=self.co).logo_data)

    def test_too_big_is_refused(self):
        r = self.upload(b'0' * (2 * 1024 * 1024 + 1))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'too big')

    def test_saving_settings_again_keeps_the_logo_and_remove_clears_it(self):
        self.upload(png())
        self.upload(None)
        self.assertTrue(CompanySettings.objects.get(company=self.co).logo_data)
        self.upload(None, remove_logo='on')
        self.assertFalse(CompanySettings.objects.get(company=self.co).logo_data)

    def test_other_company_does_not_get_this_logo(self):
        other = make_company('Other Mills Pvt Ltd')
        self.upload(png())
        self.assertFalse(CompanySettings.objects.filter(company=other).exclude(logo_data='').exists())
