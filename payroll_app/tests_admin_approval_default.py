from django.test import TestCase
from django.conf import settings


class AdminApprovalDefaultTests(TestCase):
    def test_default_requires_admin_approval(self):
        self.assertTrue(settings.REQUIRE_ADMIN_APPROVAL)
