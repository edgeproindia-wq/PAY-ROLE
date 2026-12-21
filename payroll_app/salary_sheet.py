"""Salary sheet in the Namma layout (Employee code ... Total CTC) for one payroll run, and the two "Namma Sheet" salary templates.

Template rule (same as the sheet): Basic = 50% of Gross, HRA = 50% of Basic (25% of Gross), Other Allowance = the rest (25% of Gross).
Monthly CTC = Gross + employer PF. PF wage ceiling 25,000 (in force from 17 Sep 2026): employer PF is 3,000 once Basic reaches 25,000.
"""
import re
from decimal import Decimal
from io import BytesIO

from django.http import HttpResponse
from django.urls import path

from .audit import log_action
from .permissions import company_owner_required

HIGH_NAME = 'Namma Sheet (Gross 50,000 and above)'
LOW_NAME = 'Namma Sheet (Gross below 50,000)'
HIGH_FORMULA = '(CTC - 3000) * 0.5'      # PF capped: employer PF = 12% of 25,000 = 3,000
LOW_FORMULA = 'CTC * 0.5 / 1.06'          # PF on the whole Basic: Gross = CTC - 12% of Basic


def ensure_templates(company):
    """Create the two Namma Sheet templates for a company when they are missing. Never changes an existing one."""
    from .salary_mgmt_models import SalaryComponent, SalaryTemplate, SalaryTemplateLine
    comps = {c.code: c for c in SalaryComponent.objects.filter(company=company, is_active=True, code__in=['BASIC', 'HRA', 'SPECIAL'])}
    if set(comps) != {'BASIC', 'HRA', 'SPECIAL'}:
        return 0
    made = 0
    for name, formula, text in ((HIGH_NAME, HIGH_FORMULA, 'Basic 50% of Gross, HRA 50% of Basic, Other Allowance (Special) the rest. For Gross of 50,000 and above (PF capped at 25,000).'),
                                (LOW_NAME, LOW_FORMULA, 'Basic 50% of Gross, HRA 50% of Basic, Other Allowance (Special) the rest. For Gross below 50,000 (PF on the whole Basic).')):
        if SalaryTemplate.objects.filter(company=company, name=name).exists():
            continue
        t = SalaryTemplate.objects.create(company=company, name=name, description=text)
        SalaryTemplateLine.objects.create(template=t, component=comps['BASIC'], calc_type='FORMULA', value=0, formula=formula, sort_order=10)
        SalaryTemplateLine.objects.create(template=t, component=comps['HRA'], calc_type='PERCENT_BASIC', value=50, formula='', sort_order=20)
        SalaryTemplateLine.objects.create(template=t, component=comps['SPECIAL'], calc_type='BALANCE', value=0, formula='', sort_order=90)
        made += 1
    return made


HEAD = ['Employee code', 'Option', 'Bank Type HDFC (Yes/No/ICICI)', 'Account Number', 'IFSC (if other than HDFC)', 'Name', 'Location',
        'GROSS', 'Basic', 'Total leaves', 'LOP', 'Basic pay after LOP', 'HRA', 'Other Allowance', 'PF Employee (12% of Basic)',
        'PF Employer', 'PT', 'TDS', 'Deduction', 'Net Salary', 'Advance salary', 'Reimbursement', 'Over Time', 'Actual Net', 'Total CTC']


def _bank_type(name):
    n = (name or '').strip().upper()
    if not n:
        return ''
    if 'HDFC' in n:
        return 'Yes'
    return 'ICICI' if 'ICICI' in n else 'No'


def build_salary_sheet(run):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = 'Sheet1'
    for i, h in enumerate(HEAD, 1):
        c = ws.cell(row=2, column=i, value=h)
        c.font = Font(bold=True)
        c.alignment = Alignment(wrap_text=True, vertical='center')
    lines = list(run.lines.select_related('employee').order_by('employee__employee_code'))
    first = 3
    for n, ln in enumerate(lines):
        r = first + n
        e = ln.employee
        hdfc = 'HDFC' in (e.bank_name or '').upper()
        basic, hra = Decimal(ln.basic), Decimal(ln.hra)
        gross = Decimal(ln.gross_salary)
        other = gross - basic - hra
        ws.cell(r, 1, e.employee_code)
        ws.cell(r, 3, _bank_type(e.bank_name))
        ws.cell(r, 4, e.bank_account_no or '').number_format = '@'
        ws.cell(r, 5, '' if hdfc else (e.ifsc_code or ''))
        ws.cell(r, 6, e.full_name if not callable(getattr(e, 'full_name', None)) else e.full_name())
        ws.cell(r, 7, e.department)
        ws.cell(r, 8, float(gross))
        ws.cell(r, 9, float(basic))
        ws.cell(r, 10, float(ln.lop_days))
        ws.cell(r, 11, f'=I{r}*(J{r}/30)')
        ws.cell(r, 12, f'=I{r}-K{r}')
        ws.cell(r, 13, f'=IF(I{r}=0,0,L{r}*{float(hra)}/I{r})')
        ws.cell(r, 14, f'=IF(I{r}=0,0,L{r}*{float(other)}/I{r})')
        ws.cell(r, 15, float(ln.pf))
        ws.cell(r, 16, f'=ROUND(MIN(L{r},25000)*12%,0)')
        ws.cell(r, 17, float(ln.professional_tax))
        ws.cell(r, 18, float(ln.tds))
        ws.cell(r, 19, float(Decimal(ln.esi) + Decimal(ln.insurance_deduction) + Decimal(ln.other_deductions)))
        ws.cell(r, 20, f'=L{r}+M{r}+N{r}-O{r}-Q{r}-R{r}-S{r}')
        ws.cell(r, 21, float(Decimal(ln.advance_deduction) + Decimal(ln.loan_deduction)))
        ws.cell(r, 22, float(Decimal(ln.reimbursements) + Decimal(ln.arrears)))
        ws.cell(r, 23, float(ln.other_earnings))
        ws.cell(r, 24, f'=T{r}-U{r}+V{r}+W{r}')
        ws.cell(r, 25, f'=L{r}+M{r}+N{r}+P{r}')
    last = max(first, first + len(lines) - 1)
    for col in 'KNOPQRSTVWXY':
        ws[f'{col}1'] = f'=SUM({col}{first}:{col}{last})'
        ws[f'{col}1'].font = Font(bold=True)
    for i in range(1, len(HEAD) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 16
    ws.column_dimensions['F'].width = 26
    ws.row_dimensions[2].height = 45
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


@company_owner_required
def payroll_run_download_salary_sheet(request, pk):
    from .views import _get_run_scoped
    run = _get_run_scoped(request, pk)
    resp = HttpResponse(build_salary_sheet(run), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    safe = re.sub(r'[^A-Za-z0-9]+', '_', run.month).strip('_')
    resp['Content-Disposition'] = f'attachment; filename="Salary_{safe}.xlsx"'
    log_action(request, 'OTHER', run, details='Downloaded salary sheet (Excel)')
    return resp


urlpatterns = [path('payroll_run/<int:pk>/download/salary-sheet/', payroll_run_download_salary_sheet, name='payroll_run_download_salary_sheet')]
