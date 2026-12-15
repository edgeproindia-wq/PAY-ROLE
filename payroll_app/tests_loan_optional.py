from decimal import Decimal
from django.urls import reverse
from .models_features import Loan
from .tests_attendance_control import Base


class LoanOptionalFieldsTests(Base):
    def post(self, **kw):
        data = {'employee': self.e1.pk, 'loan_amount': '50000', 'interest_rate': '6', 'tenure_months': '2', 'start_date': '2027-01-01', 'notes': ''}
        data.update(kw)
        return self.client.post(reverse('hr_loans'), data)

    def test_empty_reference_and_emi_are_filled_in(self):
        self.assertEqual(self.post().status_code, 302)
        loan = Loan.objects.get()
        self.assertTrue(loan.reference_no.startswith('LN-'))
        self.assertEqual(loan.emi_amount, Decimal('25187.66'))

    def test_second_loan_gets_the_next_reference_and_typed_values_are_kept(self):
        self.post()
        self.post(emi_amount='20000', reference_no='MY-1')
        self.assertEqual(sorted(Loan.objects.values_list('reference_no', flat=True))[1:], ['MY-1'])
        self.assertEqual(Loan.objects.get(reference_no='MY-1').emi_amount, Decimal('20000'))
        self.post()
        self.assertEqual(Loan.objects.count(), 3)
        self.assertEqual(len(set(Loan.objects.values_list('reference_no', flat=True))), 3)

    def test_zero_interest_emi_is_amount_over_months(self):
        self.post(interest_rate='0', tenure_months='4')
        self.assertEqual(Loan.objects.get().emi_amount, Decimal('12500.00'))
