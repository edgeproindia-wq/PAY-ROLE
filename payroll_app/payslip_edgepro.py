"""Payslip in the EdgePro portal layout (navy company bar, grid tables, NET PAY row)."""
import base64 as _b64
import calendar
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .amount_words import rupees_in_words
from .payslip_classic import CENT, ZERO, _amt, _d, _month_start

NAVY = colors.HexColor('#0F1B3D')
BLUE = colors.HexColor('#0B4F9E')
HEAD_BG = colors.HexColor('#EAF0F7')
NET_BG = colors.HexColor('#E8F0FA')
GRID = colors.HexColor('#CBD2DC')
GREY = colors.HexColor('#5B6677')
INK = colors.HexColor('#1F2937')
FOOT_BG = colors.HexColor('#F7F8FA')

DEFAULT_HEAD = {
    'name': 'EDGEPRO AXIS INDIA PRIVATE LIMITED',
    'lines': ['No-2/5, Durgabavani Square, Near Hosur Railway Station,',
              'Denkanikotta Road, Hosur - 635 109'],
    'cin': 'CIN : U82990TN2025PTC178708',
    'email': 'info@edgeproindia.com',
    'hr': 'hr@edgeproindia.com',
}


def _g(x):
    return f'{Decimal(x):g}' if x == x.to_integral() else f'{x:.2f}'


def attendance_counts(line, start, dim):
    """(P, A, H, L, WO) for the month. Falls back to paid days / LOP when no attendance is recorded."""
    lop = _d(line.lop_days)
    paid = Decimal(dim) - lop
    try:
        from .models import Attendance
        end = start.replace(day=dim)
        recs = list(Attendance.objects.filter(employee=line.employee, date__gte=start, date__lte=end)
                    .values_list('status', flat=True))
    except Exception:
        recs = []
    if recs:
        p = Decimal(recs.count('PRESENT'))
        a = Decimal(recs.count('ABSENT'))
        h = Decimal(recs.count('HALF_DAY'))
        l = Decimal(recs.count('LEAVE'))
        wo = max(ZERO, Decimal(dim) - p - a - h - l)
        return p, a, h, l, wo
    return paid, lop, ZERO, ZERO, ZERO


def build_edgepro_payslip(line):
    from .models import CompanySettings
    from . import pdf as _legacy
    emp = line.employee
    run = line.payroll_run
    company = emp.company
    cs = CompanySettings.objects.filter(company=company).first() if company else None
    company_name = (cs.company_name if cs and cs.company_name != 'My Company' else None) or (company.name if company else 'Company')
    is_edgepro = 'edgepro' in company_name.lower().replace(' ', '')
    start = _month_start(run.month)
    month_txt = start.strftime('%b %Y') if start else run.month
    dim = int(line.days_in_month or (calendar.monthrange(start.year, start.month)[1] if start else 30))

    addr = ((cs.address if cs else '') or (company.address if company else '') or '').strip()
    head = []
    if addr:
        head += [x.strip() for x in addr.replace('\r', '').split('\n') if x.strip()]
    elif is_edgepro:
        head += DEFAULT_HEAD['lines']
    if is_edgepro:
        head.append(DEFAULT_HEAD['cin'])
    email = DEFAULT_HEAD['email'] if is_edgepro else ((getattr(company, 'contact_email', '') if company else '') or '')
    if email:
        head.append('Email: ' + email)
    hr_mail = DEFAULT_HEAD['hr'] if is_edgepro else (email or 'HR')

    base = getSampleStyleSheet()['Normal']
    lab = ParagraphStyle('lab', parent=base, fontName='Helvetica', fontSize=8, leading=10, textColor=GREY)
    val = ParagraphStyle('val', parent=lab, fontName='Helvetica-Bold', textColor=INK)
    num = ParagraphStyle('num', parent=lab, textColor=INK, alignment=2)
    numb = ParagraphStyle('numb', parent=num, fontName='Helvetica-Bold')
    sec = ParagraphStyle('sec', parent=lab, fontName='Helvetica-Bold', fontSize=7.5, textColor=colors.HexColor('#334155'))
    secr = ParagraphStyle('secr', parent=sec, alignment=2)
    txt = ParagraphStyle('txt', parent=lab, textColor=INK)
    addr_h = ParagraphStyle('ah', parent=lab, fontName='Helvetica-Bold', fontSize=7, textColor=GREY)
    addr_s = ParagraphStyle('as', parent=lab, fontSize=7, leading=11)
    ctr = ParagraphStyle('ctr', parent=lab, alignment=1)
    ctrb = ParagraphStyle('ctrb', parent=ctr, fontName='Helvetica-Bold', textColor=INK)

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=f'Payslip {line.payslip_number}')
    W = A4[0] - 28 * mm
    half = W / 2

    # ---- logo + PAYSLIP
    logo = ''
    try:
        if cs and getattr(cs, 'logo_data', ''):
            from PIL import Image as _PI
            raw = _b64.b64decode(cs.logo_data)
            iw, ih = _PI.open(BytesIO(raw)).size
            sc = min(46 * mm / iw, 15 * mm / ih)
            logo = Image(BytesIO(raw), width=iw * sc, height=ih * sc)
            logo.hAlign = 'LEFT'
        elif is_edgepro:
            logo = Image(BytesIO(_b64.b64decode(_legacy._LOGO_B64)), width=46 * mm, height=46 * mm * 0.5, kind='proportional')
            logo.hAlign = 'LEFT'
    except Exception:
        logo = ''
    title = ParagraphStyle('t', parent=lab, fontName='Helvetica-Bold', fontSize=11, leading=14, textColor=BLUE, alignment=2,
                           wordSpace=0)
    pay_title = Paragraph('<font size="11"><b>P A Y S L I P</b></font>', title)

    # ---- employee / payment info
    al = getattr(emp, 'org_allocation', None)
    branch = ''
    try:
        branch = al.branch.name if al is not None and al.branch_id else ''
    except Exception:
        branch = ''
    location = (branch or getattr(emp, 'work_location', '') or '').upper()
    acct = ''
    if emp.bank_account_no:
        a = str(emp.bank_account_no).strip()
        acct = 'X' * max(len(a) - 4, 0) + a[-4:] if len(a) > 4 else a
    g = lambda name: getattr(emp, name, '') or ''
    doj = emp.date_of_joining.strftime('%d-%m-%Y') if emp.date_of_joining else ''
    if start:
        period = f"{start:%d %b} to {start.replace(day=dim):%d %b %Y}"
    else:
        period = run.month
    p, a_, h, l, wo = attendance_counts(line, start, dim) if start else (Decimal(dim) - _d(line.lop_days), _d(line.lop_days), ZERO, ZERO, ZERO)
    lop = _d(line.lop_days)
    paid_days = Decimal(dim) - lop
    att = f'P : {p:.2f} A : {a_:.2f} H : {h:.2f} L : {l:.2f} WO : {wo:.2f}'
    try:
        from .payroll_engine import parse_month as _pm
        _per = _pm(run.month)
        d0 = emp.date_of_joining
        if _per and d0 and (d0.year, d0.month) == (_per[0].year, _per[0].month) and d0.day > 1:
            att += f' &nbsp; Days before joining : {d0.day - 1:g}'
    except Exception:
        pass

    def P(s, st):
        return Paragraph(str(s) if s is not None else '', st)

    info_rows = [
        [P('Employee ID', lab), P(emp.employee_code, val), P('Account Number', lab), P(acct, val)],
        [P('Employee Name', lab), P(emp.full_name, val), P('IFSC Code', lab), P(g('ifsc_code'), val)],
        [P('Designation', lab), P(emp.designation, val), P('PF UAN No.', lab), P(g('uan_number') or g('uan'), val)],
        [P('Date of Joining', lab), P(doj, val), P('PAN Number', lab), P(emp.pan_number, val)],
        [P('Work Location', lab), P(location, val), P('Pay Period', lab), P(period, val)],
        [P(att, lab), '', P('Paid Days', lab), P(f'{paid_days:.2f}', val)],
    ]

    # ---- earnings / deductions
    basic, hra, other_allow = _d(line.basic), _d(line.hra), _d(line.conveyance) + _d(line.special_allowance)
    arrears, reimb, other_earn = _d(line.arrears), _d(line.reimbursements), _d(getattr(line, 'other_earnings', 0))
    full_fixed = basic + hra + other_allow
    paid_fixed = _d(line.total_earnings) - arrears - reimb - other_earn
    paid_fixed = max(ZERO, min(paid_fixed, full_fixed)) if full_fixed else paid_fixed
    f = (paid_fixed / full_fixed) if full_fixed else Decimal(1)
    p_basic = (basic * f).quantize(CENT, rounding=ROUND_HALF_UP)
    p_hra = (hra * f).quantize(CENT, rounding=ROUND_HALF_UP)
    p_other = paid_fixed - p_basic - p_hra
    earn = [('Basic Salary', p_basic), ('House Rent Allowance', p_hra), ('Allowance', p_other), ('Arrears', arrears)]
    sa = min(_d(getattr(line, 'shift_allowance', 0)), other_earn)
    if sa:
        earn.append(('Shift Allowance', sa))
    earn.append(('Incentives', other_earn - sa))
    if reimb:
        earn.append(('Reimbursement', reimb))
    ded = [('Provident Fund', _d(line.pf), True)]
    opt = [('ESI', _d(line.esi)), ('Professional Tax', _d(getattr(line, 'professional_tax', 0))), ('TDS', _d(line.tds)),
           ('Loan EMI', _d(getattr(line, 'loan_deduction', 0))), ('Advance', _d(getattr(line, 'advance_deduction', 0))),
           ('Insurance', _d(getattr(line, 'insurance_deduction', 0))), ('Other Deductions', _d(getattr(line, 'other_deductions', 0)))]
    always = {'Professional Tax', 'TDS', 'Advance'}
    ded += [(k, v, k in always) for k, v in opt if v or k in always]
    n_rows = max(len(earn), len(ded))
    sal = [[P('EARNINGS', sec), P('AMOUNT (INR)', secr), P('DEDUCTIONS', sec), P('AMOUNT (INR)', secr)]]
    for i in range(n_rows):
        e = earn[i] if i < len(earn) else ('', None)
        d = ded[i] if i < len(ded) else ('', None, True)
        sal.append([P(e[0], txt), P(_amt(e[1]) if e[1] is not None else '', num),
                    P(d[0], txt), P(_amt(d[1]) if d[1] is not None else '', num)])
    sal.append([P('<b>Total Earnings</b>', txt), P(f'<b>{_amt(line.total_earnings)}</b>', num),
                P('<b>Total Deductions</b>', txt), P(f'<b>{_amt(line.total_deductions)}</b>', num)])

    words = rupees_in_words(line.net_pay)
    words = words.replace('Rupees ', '', 1) if words.startswith('Rupees ') else words
    words = words.replace(' Rupees', '', 1)
    if words.endswith(' Only'):
        words = words[:-5]
    words = words + ' Rupees'

    cw4 = [half * 0.5, half * 0.5, half * 0.5, half * 0.5]
    rows = []
    styles = [
        ('BOX', (0, 0), (-1, -1), 0.6, GRID),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 8), ('RIGHTPADDING', (0, 0), (-1, -1), 8),
    ]

    def add(row, bg=None, h=None, pad=5):
        i = len(rows)
        rows.append(row)
        if bg is not None:
            styles.append(('BACKGROUND', (0, i), (-1, i), bg))
        styles.append(('TOPPADDING', (0, i), (-1, i), pad))
        styles.append(('BOTTOMPADDING', (0, i), (-1, i), pad))
        styles.append(('LINEBELOW', (0, i), (-1, i), 0.5, GRID))
        return i

    # row 0: logo | PAYSLIP
    i = add([logo, '', pay_title, ''], pad=8)
    styles += [('SPAN', (0, i), (1, i)), ('SPAN', (2, i), (3, i)), ('LINEBELOW', (0, i), (-1, i), 2, NAVY)]
    # navy bar
    i = add([Paragraph(f'<font color="white"><b>{company_name.upper()}</b></font>', ParagraphStyle('nb', parent=lab, fontSize=8.5)), '',
             Paragraph(f'<font color="white"><b>For the Month of {month_txt}</b></font>', ParagraphStyle('nb2', parent=lab, fontSize=8.5)), ''],
            bg=NAVY, pad=7)
    styles += [('SPAN', (0, i), (1, i)), ('SPAN', (2, i), (3, i))]
    # address
    addr_cell = [Paragraph('HEAD OFFICE', addr_h)] + [Paragraph(x, addr_s) for x in head]
    i = add([addr_cell, '', '', ''], pad=6)
    styles += [('SPAN', (0, i), (1, i)), ('SPAN', (2, i), (3, i)), ('VALIGN', (0, i), (-1, i), 'TOP')]
    # info header
    i = add([P('EMPLOYEE INFORMATION', sec), '', P('PAYMENT INFORMATION', sec), ''], bg=HEAD_BG, pad=6)
    styles += [('SPAN', (0, i), (1, i)), ('SPAN', (2, i), (3, i))]
    for r in info_rows:
        i = add(r, pad=6)
    styles += [('SPAN', (0, i), (1, i))]
    # salary breakdown
    i = add([P('SALARY BREAKDOWN', sec), '', '', ''], bg=HEAD_BG, pad=6)
    styles += [('SPAN', (0, i), (3, i))]
    first_sal = len(rows)
    for k, r in enumerate(sal):
        i = add(r, bg=(FOOT_BG if k == 0 else None), pad=5.5)
    last_sal = i
    styles += [('LINEAFTER', (1, first_sal), (1, last_sal), 0.5, GRID)]
    # net pay
    net_txt = f'NET PAY : {_amt(line.net_pay)}'
    i = add([Paragraph(f'<font color="#0B4F9E"><b>{net_txt}</b></font>', ParagraphStyle('np', parent=lab, fontSize=10, leading=13, alignment=2)), '', '', ''],
            bg=NET_BG, pad=7)
    styles += [('SPAN', (0, i), (3, i))]
    i = add([Paragraph(f'<i>In Words : {words}</i>', lab), '', '', ''], pad=6)
    styles += [('SPAN', (0, i), (3, i))]
    i = add([P('<b>Employee Signature</b>', ctrb), '', P('<b>Authorised Signatory</b>', ctrb), ''], pad=6)
    styles += [('SPAN', (0, i), (1, i)), ('SPAN', (2, i), (3, i))]
    sig = i + 1
    i = add(['', '', '', ''], pad=21)
    styles += [('SPAN', (0, i), (1, i)), ('SPAN', (2, i), (3, i))]
    i = add(['', '', P(f'For {company_name.upper()}', ctr), ''], pad=6)
    styles += [('SPAN', (0, i), (1, i)), ('SPAN', (2, i), (3, i))]
    styles += [('LINEAFTER', (1, sig - 1), (1, i), 0.5, GRID)]
    foot = [Paragraph('This is a computer-generated payslip and does not require a signature.', ParagraphStyle('f', parent=ctr, fontSize=7, leading=11)),
            ]
    i = add([[Paragraph('This is a computer-generated payslip and does not require a signature.', ParagraphStyle('f1', parent=ctr, fontSize=7, leading=11)),
              Paragraph(f'Any discrepancy in this statement should be reported to the HR Manager at {hr_mail} for timely action.',
                        ParagraphStyle('f2', parent=ctr, fontSize=7, leading=11))], '', '', ''], bg=FOOT_BG, pad=6)
    styles += [('SPAN', (0, i), (3, i))]
    # vertical divider between the two halves for the info block
    info_first = 4
    styles += [('LINEAFTER', (1, info_first), (1, info_first + len(info_rows)), 0.5, GRID),
               ('LINEAFTER', (0, info_first + 1), (0, info_first + len(info_rows)), 0.5, GRID),
               ('LINEAFTER', (2, info_first + 1), (2, info_first + len(info_rows)), 0.5, GRID),
               ('LINEAFTER', (1, 0), (1, 3), 0.5, GRID)]
    # salary: separators between label and amount columns
    styles += [('LINEAFTER', (0, first_sal), (0, last_sal), 0.5, GRID), ('LINEAFTER', (2, first_sal), (2, last_sal), 0.5, GRID)]

    t = Table(rows, colWidths=cw4)
    t.setStyle(TableStyle(styles))
    story = [t]

    try:
        from .payslip_classic import ytd_figures
        y = ytd_figures(line)
    except Exception:
        y = None
    if y and y['months']:
        s = ParagraphStyle('y', parent=lab, fontSize=7.5, leading=10)
        story += [Spacer(1, 3 * mm), Paragraph(
            '<b>Year to date (FY %s, %d month%s)</b> : Total Earnings %s &nbsp;|&nbsp; Provident Fund %s &nbsp;|&nbsp; Professional Tax %s &nbsp;|&nbsp; '
            'Income Tax (TDS) %s &nbsp;|&nbsp; Total Deductions %s &nbsp;|&nbsp; Net Pay %s' % (
                y['fy'], y['months'], '' if y['months'] == 1 else 's', _amt(y['gross']), _amt(y['pf']), _amt(y['pt']),
                _amt(y['tds']), _amt(y['deductions']), _amt(y['net'])), s)]
    doc.build(story)
    return buf.getvalue()
