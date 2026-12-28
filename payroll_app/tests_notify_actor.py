"""A notification goes to the other login, never to the person who did the action."""
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from .models import Notification
from .notify_actor import NotifyActorMiddleware, acting_as
from .tests import make_company, make_user


class NotifyActorTests(TestCase):
    def setUp(self):
        self.co = make_company('Notify Co')
        self.owner = make_user('na_owner', 'COMPANY_OWNER', self.co)
        self.hr = make_user('na_hr', 'PAYROLL_ADMIN', self.co)
        self.emp = make_user('na_emp', 'EMPLOYEE', self.co)

    def send_to(self, *users):
        Notification.objects.bulk_create([Notification(recipient=u, message='x') for u in users])

    def test_the_person_doing_the_action_is_not_notified_but_the_others_are(self):
        with acting_as(self.owner):
            self.send_to(self.owner, self.hr, self.emp)
        got = set(Notification.objects.values_list('recipient__username', flat=True))
        self.assertEqual(got, {'na_hr', 'na_emp'})

    def test_create_follows_the_same_rule(self):
        with acting_as(self.hr):
            Notification.objects.create(recipient=self.hr, message='mine')
            Notification.objects.create(recipient=self.owner, message='theirs')
        self.assertEqual(list(Notification.objects.values_list('recipient__username', flat=True)), ['na_owner'])

    def test_nothing_changes_when_nobody_is_signed_in(self):
        self.send_to(self.owner, self.hr)
        self.assertEqual(Notification.objects.count(), 2)

    def test_the_middleware_uses_the_signed_in_user_of_the_request(self):
        rf = RequestFactory()

        def view(request):
            self.send_to(self.owner, self.emp)
            return HttpResponse('ok')
        request = rf.get('/')
        request.user = self.emp
        NotifyActorMiddleware(view)(request)
        self.assertEqual(list(Notification.objects.values_list('recipient__username', flat=True)), ['na_owner'])
        self.send_to(self.emp)                           # after the request the rule is off again
        self.assertEqual(Notification.objects.filter(recipient=self.emp).count(), 1)

    def test_a_leave_request_by_an_employee_reaches_the_owner_and_not_the_employee(self):
        from .tests import make_employee
        from .models import LeaveRequest
        import datetime
        e = make_employee(self.co, 'EPRO0900', 'na900@t.test')
        e.user = self.emp
        e.save()
        with acting_as(self.emp):
            LeaveRequest.objects.create(employee=e, leave_type='CASUAL', from_date=datetime.date(2026, 12, 30), to_date=datetime.date(2026, 12, 30), reason='x')
        self.assertTrue(Notification.objects.filter(recipient=self.owner).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.emp).exists())
