from django.test import TestCase
from django.urls import reverse


class AuthSplitTests(TestCase):
    def test_login_and_register_use_split_look(self):
        for name in ('login', 'company_register'):
            b = self.client.get(reverse(name)).content.decode()
            self.assertEqual(b.count('id="authSplit"'), 1, name)
            self.assertIn('class="checks"', b, name)
            self.assertIn('class="cardin"', b, name)
            self.assertNotIn('{%', b, name)

    def test_forms_still_there(self):
        b = self.client.get(reverse('login')).content.decode()
        self.assertIn('id="loginForm"', b)
        self.assertIn('Sign In', b)
        self.assertIn('Forgot password?', b)
        r = self.client.get(reverse('company_register')).content.decode()
        self.assertIn('<form', r)
