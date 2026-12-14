from django.urls import reverse

from .tests_attendance_control import Base


class ShiftEvenTests(Base):
    def test_assign_page_has_even_buttons_script_and_keeps_controls(self):
        r = self.client.get(reverse('shift_assign'))
        self.assertContains(r, 'id="saEven"')
        self.assertContains(r, 'Review shift allowance')
        self.assertContains(r, 'saTopBtn')
