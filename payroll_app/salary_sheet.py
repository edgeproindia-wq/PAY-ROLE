"""Salary sheet (Excel and PDF) in the Namma layout (Employee code ... Total CTC) for one payroll run, and the two "Namma Sheet" salary templates.

Template rule (same as the sheet): Basic = 50% of Gross, HRA = 50% of Basic (25% of Gross), Other Allowance = the rest (25% of Gross).
Monthly CTC = Gross + employer PF. PF wage ceiling 25,000 (in force from 17 Sep 2026): employer PF is 3,000 once Basic reaches 25,000.
"""
import re
from decimal import ROUND_HALF_UP, Decimal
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
        'PF Employer (12% of Basic)', 'PT', 'TDS', 'Deduction', 'Net Salary', 'Advance salary', 'Reimbursement', 'Over Time', 'Actual Net', 'Total CTC']
MONEY_COLS = range(8, 26)          # H..Y
PDF_SKIP = (1, 3, 4)               # Option, Account Number, IFSC are left out of the PDF (columns B, D, E): bank details stay in the Excel


def _bank_type(name):
    n = (name or '').strip().upper()
    if not n:
        return ''
    if 'HDFC' in n:
        return 'Yes'
    return 'ICICI' if 'ICICI' in n else 'No'


def _r(x):
    return Decimal(x).quantize(Decimal('1'), rounding=ROUND_HALF_UP)


def line_values(ln):
    """One employee row of the sheet, worked out with the sheet's own rules. Inputs come from the payroll run line."""
    e = ln.employee
    basic, hra = Decimal(ln.basic), Decimal(ln.hra)
    gross = Decimal(ln.gross_salary)
    other = gross - basic - hra
    leaves = Decimal(ln.lop_days)
    lop = basic * leaves / 30
    after = basic - lop
    m = after * hra / basic if basic else Decimal('0')
    n = after * other / basic if basic else Decimal('0')
    pf_er = _r(min(after, Decimal('25000')) * Decimal('0.12'))
    pf_ee = Decimal(ln.pf)
    pt, tds = Decimal(ln.professional_tax), Decimal(ln.tds)
    ded = Decimal(ln.esi) + Decimal(ln.insurance_deduction) + Decimal(ln.other_deductions)
    adv = Decimal(ln.advance_deduction) + Decimal(ln.loan_deduction)
    reimb = Decimal(ln.reimbursements) + Decimal(ln.arrears)
    ot = Decimal(ln.other_earnings)
    net = after + m + n - pf_ee - pt - tds - ded
    return {'code': e.employee_code, 'bank': _bank_type(e.bank_name), 'acc': e.bank_account_no or '',
            'ifsc': '' if 'HDFC' in (e.bank_name or '').upper() else (e.ifsc_code or ''),
            'name': e.full_name if not callable(getattr(e, 'full_name', None)) else e.full_name(), 'loc': e.department,
            'gross': gross, 'basic': basic, 'hra': hra, 'other': other, 'leaves': leaves, 'lop': lop, 'after': after, 'm': m, 'n': n,
            'pf_ee': pf_ee, 'pf_er': pf_er, 'pt': pt, 'tds': tds, 'ded': ded, 'net': net, 'adv': adv, 'reimb': reimb, 'ot': ot,
            'actual': net - adv + reimb + ot, 'ctc': after + m + n + pf_er}


def _lines(run):
    return list(run.lines.select_related('employee').order_by('employee__employee_code'))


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
    lines = _lines(run)
    first = 3
    for k, ln in enumerate(lines):
        r = first + k
        v = line_values(ln)
        hra, other = float(v['hra']), float(v['other'])
        ws.cell(r, 1, v['code'])
        ws.cell(r, 3, v['bank'])
        ws.cell(r, 4, v['acc']).number_format = '@'
        ws.cell(r, 5, v['ifsc'])
        ws.cell(r, 6, v['name'])
        ws.cell(r, 7, v['loc'])
        ws.cell(r, 8, float(v['gross']))
        ws.cell(r, 9, float(v['basic']))
        ws.cell(r, 10, float(v['leaves']))
        ws.cell(r, 11, f'=I{r}*(J{r}/30)')
        ws.cell(r, 12, f'=I{r}-K{r}')
        ws.cell(r, 13, f'=IF(I{r}=0,0,L{r}*{hra}/I{r})')
        ws.cell(r, 14, f'=IF(I{r}=0,0,L{r}*{other}/I{r})')
        ws.cell(r, 15, float(v['pf_ee']))
        ws.cell(r, 16, f'=ROUND(MIN(L{r},25000)*12%,0)')
        ws.cell(r, 17, float(v['pt']))
        ws.cell(r, 18, float(v['tds']))
        ws.cell(r, 19, float(v['ded']))
        ws.cell(r, 20, f'=L{r}+M{r}+N{r}-O{r}-Q{r}-R{r}-S{r}')
        ws.cell(r, 21, float(v['adv']))
        ws.cell(r, 22, float(v['reimb']))
        ws.cell(r, 23, float(v['ot']))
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


def build_salary_pdf(run):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    base = getSampleStyleSheet()['Normal']
    cell = ParagraphStyle('c', parent=base, fontName='Helvetica', fontSize=6.5, leading=8)
    head = ParagraphStyle('h', parent=cell, fontName='Helvetica-Bold', textColor=colors.white)
    cols = [i for i in range(len(HEAD)) if i not in PDF_SKIP]
    keys = ['code', None, 'bank', None, None, 'name', 'loc', 'gross', 'basic', 'leaves', 'lop', 'after', 'm', 'n', 'pf_ee', 'pf_er', 'pt',
            'tds', 'ded', 'net', 'adv', 'reimb', 'ot', 'actual', 'ctc']
    rows = [[Paragraph(HEAD[i], head) for i in cols]]
    tot = {k: Decimal('0') for k in keys if k}
    for ln in _lines(run):
        v = line_values(ln)
        out = []
        for i in cols:
            k = keys[i]
            x = v[k]
            if isinstance(x, Decimal):
                if k != 'leaves':
                    tot[k] += x
                x = ('%g' % float(x)) if k == 'leaves' else f'{x:,.0f}'
            out.append(Paragraph(str(x), cell))
        rows.append(out)
    totals = []
    for i in cols:
        k = keys[i]
        totals.append(Paragraph('<b>Total</b>' if i == 0 else (f'<b>{tot[k]:,.0f}</b>' if k in tot and k != 'leaves' and i >= 10 else ''), cell))
    rows.append(totals)
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A3), leftMargin=8 * mm, rightMargin=8 * mm, topMargin=10 * mm, bottomMargin=10 * mm,
                            title=f'Salary {run.month}')
    W = landscape(A3)[0] - 16 * mm
    t = Table(rows, colWidths=[W / len(cols)] * len(cols), repeatRows=1)
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#15803d')), ('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#9ca3af')),
                           ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#f3f4f6')),
                           ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#f9fafb')])]))
    title = ParagraphStyle('t', parent=base, fontName='Helvetica-Bold', fontSize=13, leading=17)
    doc.build([Paragraph(f'Salary Sheet - {run.month}', title), Spacer(1, 3 * mm), t])
    return buf.getvalue()


def _name(run):
    return re.sub(r'[^A-Za-z0-9]+', '_', run.month).strip('_')


@company_owner_required
def payroll_run_download_salary_sheet(request, pk):
    from .views import _get_run_scoped
    run = _get_run_scoped(request, pk)
    resp = HttpResponse(build_salary_sheet(run), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="Salary_{_name(run)}.xlsx"'
    log_action(request, 'OTHER', run, details='Downloaded salary sheet (Excel)')
    return resp


@company_owner_required
def payroll_run_download_salary_pdf(request, pk):
    from .views import _get_run_scoped
    run = _get_run_scoped(request, pk)
    resp = HttpResponse(build_salary_pdf(run), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="Salary_{_name(run)}.pdf"'
    log_action(request, 'OTHER', run, details='Downloaded salary sheet (PDF)')
    return resp


urlpatterns = [path('payroll_run/<int:pk>/download/salary-sheet/', payroll_run_download_salary_sheet, name='payroll_run_download_salary_sheet'),
               path('payroll_run/<int:pk>/download/salary-sheet-pdf/', payroll_run_download_salary_pdf, name='payroll_run_download_salary_pdf')]
