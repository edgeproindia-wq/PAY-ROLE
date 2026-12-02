"""Real PDF payslip generation (ReportLab)."""
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, Image

from .models import CompanySettings

RS = 'Rs. '  # the built-in PDF fonts have no rupee glyph


from .amount_words import rupees_in_words  # noqa: E402


def _money(v):
    return f"- {RS}{abs(v):,.2f}" if v < 0 else f"{RS}{v:,.2f}"


import calendar
import datetime as _dt
import os

from django.conf import settings as _dj

from reportlab.lib.styles import ParagraphStyle

# Letterhead used when the company's own settings have no address filled in.
DEFAULT_HEAD_OFFICE = {
    'name': 'EDGEPRO AXIS INDIA PRIVATE LIMITED',
    'lines': ['No-2/5, Durgabavani Square, Near Hosur', 'Railway Station, Denkanikotta Road,',
              'Hosur- 635 109', 'CIN: U82990TN2025PTC178708', 'Email: info@edgeproindia.com'],
}
HR_EMAIL = 'hr@edgeproindia.com'
BLUE = colors.HexColor('#1f4e9c')
RED = colors.HexColor('#c00000')


def _amt(v):
    return f"{v:,.2f}"


def _month_dates(label):
    """'September 2026' -> (date(2026,9,1), date(2026,9,30)); None if unparsable."""
    for fmt in ('%B %Y', '%b %Y'):
        try:
            d = _dt.datetime.strptime(label.strip(), fmt).date()
            return d, d.replace(day=calendar.monthrange(d.year, d.month)[1])
        except (ValueError, AttributeError):
            continue
    return None, None


def _attendance_summary(emp, start, end):
    """P / A / H / L / WO counts for the month (WO = Sundays)."""
    from .models import Attendance
    if not start:
        return ''
    recs = Attendance.objects.filter(employee=emp, date__range=(start, end))
    c = {k: 0 for k in ('PRESENT', 'ABSENT', 'HALF_DAY', 'LEAVE')}
    for r in recs:
        if r.status in c:
            c[r.status] += 1
    wo = sum(1 for d in range(start.day, end.day + 1)
             if _dt.date(start.year, start.month, d).weekday() == 6)
    return (f"P : {c['PRESENT']:.2f}  A : {c['ABSENT']:.2f}  H : {c['HALF_DAY']:.2f}  "
            f"L : {c['LEAVE']:.2f}  WO : {wo:.2f}")


def _frame(canvas, doc):
    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor('#999999'))
    canvas.setLineWidth(0.6)
    w, h = A4
    canvas.rect(10 * mm, 10 * mm, w - 20 * mm, h - 20 * mm)
    canvas.restoreState()


def build_payslip_pdf(line):
    emp = line.employee
    run = line.payroll_run
    company = emp.company
    cs = CompanySettings.objects.filter(company=company).first() if company else None
    company_name = (cs.company_name if cs and cs.company_name != 'My Company' else None) or (company.name if company else 'Company')
    addr = (cs.address if cs else '') or (company.address if company else '')
    if addr:
        head_lines = [addr]
    else:
        head_lines = DEFAULT_HEAD_OFFICE['lines']
    start, end = _month_dates(run.month)
    short_month = start.strftime('%b %Y') if start else run.month
    period = f"{start:%d %b} to {end:%d %b %Y}" if start else run.month
    working_days = (line.days_in_month or 0) - float(line.lop_days or 0)

    base = getSampleStyleSheet()['Normal']
    n = ParagraphStyle('n', parent=base, fontName='Helvetica', fontSize=8, leading=10)
    nb = ParagraphStyle('nb', parent=n, fontName='Helvetica-Bold')
    title = ParagraphStyle('t', parent=n, fontName='Helvetica-Bold', fontSize=9.5, leading=12)
    right = ParagraphStyle('r', parent=title, alignment=2)
    center = ParagraphStyle('c', parent=n, fontName='Helvetica-Bold', fontSize=11, leading=14)
    red = ParagraphStyle('red', parent=n, fontName='Helvetica-Bold', textColor=RED, alignment=1, fontSize=7.5)
    serif_b = 'Times-Bold'

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f'Payslip {line.payslip_number}')
    W = A4[0] - 28 * mm

    logo_path = os.path.join(_dj.BASE_DIR, 'static', 'img', 'company_logo.png')
    if os.path.exists(logo_path):
        logo = Image(logo_path, width=52 * mm, height=12 * mm, kind='proportional')
    else:
        logo = [Paragraph('<font size="20" color="#1f4e9c"><b>EDGEPRO</b></font>', ParagraphStyle('l1', parent=n, leading=24)),
                Paragraph('<font size="6" color="#1f4e9c">AXIS INDIA PRIVATE LIMITED</font>', ParagraphStyle('l2', parent=n, leading=8))]
    top = Table([[logo, Paragraph('PAYSLIP', right)]], colWidths=[W * 0.6, W * 0.4])
    top.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                             ('LINEBELOW', (0, 0), (-1, 0), 0.6, colors.HexColor('#999999'))]))

    name_row = Table([[Paragraph(company_name.upper(), title),
                       Paragraph(f'For the Month of {short_month}', right)]], colWidths=[W * 0.6, W * 0.4])
    name_row.setStyle(TableStyle([('LINEBELOW', (0, 0), (-1, 0), 0.6, colors.HexColor('#999999'))]))
    head = [Paragraph('<b>HEAD OFFICE</b>', n)] + [Paragraph(x, n) for x in head_lines]

    def sec(left, rightt):
        t = Table([[Paragraph(left, center), Paragraph(rightt, center)]], colWidths=[W * 0.5, W * 0.5])
        t.setStyle(TableStyle([('LINEBELOW', (0, 0), (-1, 0), 0.6, colors.HexColor('#999999')),
                               ('LINEABOVE', (0, 0), (-1, 0), 0.6, colors.HexColor('#999999')),
                               ('TOPPADDING', (0, 0), (-1, -1), 5), ('BOTTOMPADDING', (0, 0), (-1, -1), 5)]))
        return t

    info = [
        ['Employee ID', emp.employee_code, 'Account Number', emp.bank_account_no or '-'],
        ['Employee Name', emp.full_name, 'IFSC Code', emp.ifsc_code or '-'],
        ['Designation', emp.designation, 'PF UAN NO', getattr(emp, 'uan_number', '') or '-'],
        ['Joining Date', emp.date_of_joining.strftime('%d-%m-%Y'), 'PAN Number', emp.pan_number or ''],
        ['Work Location', getattr(emp, 'work_location', '') or (emp.department or '-'), 'Pay Period', period],
        [_attendance_summary(emp, start, end), '', 'Working Days', f'{working_days:.2f}'],
    ]
    info = [[Paragraph(str(c), n) for c in r] for r in info]
    it = Table(info, colWidths=[W * 0.2, W * 0.3, W * 0.2, W * 0.3])
    it.setStyle(TableStyle([('SPAN', (0, 5), (1, 5)), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                            ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))

    earnings = [('Basic Salary', line.basic), ('House Rent Allowance', line.hra),
                ('Allowance', line.conveyance + line.special_allowance)]
    if line.lop_amount:
        earnings.append(('Less: Loss of Pay', -line.lop_amount))
    other = getattr(line, 'other_earnings', 0) or 0
    not_joined = line.gross_salary - line.lop_amount + line.arrears + line.reimbursements + other - line.total_earnings
    if not_joined > 0:
        earnings.append(('Less: Days before joining', -not_joined))
    if line.arrears:
        earnings.append(('Arrears', line.arrears))
    earnings += [('Reimbursement', line.reimbursements), ('Incentives', other)]
    deductions = [('Provident Fund', line.pf), ('Professional Tax', getattr(line, 'professional_tax', 0)),
                  ('TDS', line.tds), ('Advance', getattr(line, 'loan_deduction', 0))]
    if line.esi:
        deductions.append(('ESI', line.esi))
    for label, value in (('Insurance', getattr(line, 'insurance_deduction', 0)),
                         ('Other Deductions', getattr(line, 'other_deductions', 0))):
        if value:
            deductions.append((label, value))
    hdr = ParagraphStyle('h', parent=n, fontName=serif_b)
    hdr_r = ParagraphStyle('hr', parent=hdr, alignment=2)
    rows = [[Paragraph('Earnings', hdr), Paragraph('Amount (INR)', hdr_r),
             Paragraph('Deductions', hdr), Paragraph('Amount (INR)', hdr_r)]]
    rs = ParagraphStyle('rs', parent=n, fontName=serif_b, alignment=2)
    rsr = ParagraphStyle('rsr', parent=rs, textColor=RED)
    for i in range(max(len(earnings), len(deductions))):
        e = earnings[i] if i < len(earnings) else ('', None)
        d = deductions[i] if i < len(deductions) else ('', None)
        rows.append([Paragraph(e[0], n), Paragraph(_amt(e[1]) if e[1] is not None else '', rs),
                     Paragraph(d[0], n), Paragraph(_amt(d[1]) if d[1] is not None else '', rsr)])
    rows.append([Paragraph('Total Earnings', hdr), Paragraph(_amt(line.total_earnings), rs),
                 Paragraph('Total Deductions', hdr), Paragraph(_amt(line.total_deductions), rsr)])
    sal = Table(rows, colWidths=[W * 0.28, W * 0.22, W * 0.28, W * 0.22])
    grey = colors.HexColor('#999999')
    sal.setStyle(TableStyle([('LINEABOVE', (0, 0), (-1, 0), 0.6, grey), ('LINEBELOW', (0, 0), (-1, 0), 0.6, grey),
                             ('LINEABOVE', (0, -1), (-1, -1), 0.6, grey), ('LINEBELOW', (0, -1), (-1, -1), 0.6, grey),
                             ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                             ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))

    net = ParagraphStyle('net', parent=n, fontName='Helvetica-Bold', textColor=BLUE, alignment=2, fontSize=8.5)
    words = rupees_in_words(line.net_pay).replace('Rupees ', '', 1)
    words = words[:-5] if words.endswith(' Only') else words
    if 'Hundred ' in words:
        i = words.rindex('Hundred ') + len('Hundred ')
        words = words[:i] + 'and ' + words[i:]
    sign = Table([[Paragraph('<b>Employee Signature</b>', ParagraphStyle('s', parent=n, fontName=serif_b, alignment=1)),
                   Paragraph('<b>Authorized Signature</b>', ParagraphStyle('s2', parent=n, fontName=serif_b, alignment=1))]],
                 colWidths=[W * 0.5, W * 0.5], rowHeights=[22 * mm])
    sign.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                              ('LINEABOVE', (0, 0), (-1, 0), 0.6, grey), ('LINEBELOW', (0, 0), (-1, 0), 0.6, grey)]))
    story = [top, Spacer(1, 3 * mm), name_row, Spacer(1, 2 * mm)] + head + [Spacer(1, 3 * mm),
             sec('Employee Information', 'Payment Information'), it,
             Paragraph('<b>Salary Breakdown</b>', ParagraphStyle('sb', parent=center, alignment=1)),
             Spacer(1, 2 * mm), sal, Spacer(1, 2 * mm),
             Paragraph(f'NET PAY : {_amt(line.net_pay)}', net), Spacer(1, 2 * mm),
             Paragraph(f'<b>In Words : {words} Rupees</b>', n), Spacer(1, 3 * mm), sign, Spacer(1, 4 * mm),
             Paragraph(f'<b>For {company_name.upper()}.</b>', ParagraphStyle('f', parent=n, alignment=2, fontName='Helvetica-Bold')),
             Spacer(1, 6 * mm),
             Paragraph('This is Computer Generated Slip , No Signature Required.', red),
             Paragraph(f'Any Discrepancy in This statement to be notified only on HR manager {HR_EMAIL} for timely action.', red)]
    doc.build(story, onFirstPage=_frame, onLaterPages=_frame)
    return buf.getvalue()
