import os
from unittest import mock
from django.test import SimpleTestCase, override_settings
from .hrms_imports import email_status


class BrevoStatusTests(SimpleTestCase):
    @override_settings(EMAIL_BACKEND='config.brevo_backend.BrevoEmailBackend')
    def test_brevo_with_key_is_configured(self):
        with mock.patch.dict(os.environ, {'BREVO_API_KEY': 'x'}):
            st = email_status()
        self.assertEqual(st['state'], 'Configured (Brevo)')
        self.assertNotIn('smtp.gmail.com', str(st['rows']))

    @override_settings(EMAIL_BACKEND='config.brevo_backend.BrevoEmailBackend')
    def test_brevo_without_key_is_not_configured(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('BREVO_API_KEY', None)
            st = email_status()
        self.assertEqual(st['state'], 'Not configured')

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend')
    def test_console_backend_still_warns(self):
        self.assertEqual(email_status()['state'], 'Emails are not sent')
