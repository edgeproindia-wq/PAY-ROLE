from django.urls import reverse

from .tests_attendance_control import Base


class SalaryFullscreenTests(Base):
    def test_popup_is_full_screen(self):
        html = self.client.get(reverse('salary_structure')).content.decode()
        self.assertIn('sal-fullscreen', html)
        self.assertIn('#addSalModal .modal-box.sal{ max-width:none; width:100vw; height:100vh;', html)
        self.assertIn('id="addSalForm"', html)
