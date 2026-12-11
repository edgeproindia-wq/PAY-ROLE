"""Payslip in the 'classic' layout: company letterhead, employee block, Earnings / Deductions with an Amount column (what was
paid this month) and a Gross Salary column (the full-month figure), employer contribution, amount in words.
Reads the payroll line only; nothing is changed or recalculated."""
import calendar
import datetime as _dt
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .amount_words import rupees_in_words

ZERO = Decimal('0')
CENT = Decimal('0.01')
EDGEPRO = {
    'lines': ['Plot #101, Himagiri City,', 'Phase 2, Bagalur Road,', 'Hosur,Krishnagiri - 635103'],
    'cin': 'CIN: U82990TN2025PTC178708',
    'email': 'info@edgeproindia.com',
}
EPS_RATE = Decimal('0.0833')
EPS_WAGE_CAP = Decimal('15000')


def _d(v):
    try:
        return Decimal(str(v if v is not None else 0))
    except Exception:
        return ZERO


def _amt(v):
    return f'{_d(v):,.2f}'


def _whole(v):
    return Decimal(v).quantize(Decimal('1'), rounding=ROUND_HALF_UP)


def _month_start(label):
    for fmt in ('%B %Y', '%b %Y'):
        try:
            return _dt.datetime.strptime((label or '').strip(), fmt).date()
        except (ValueError, AttributeError):
            continue
    return None


def _fin_year(start):
    if not start:
        return ''
    y = start.year if start.month >= 4 else start.year - 1
    return f'{y}-{(y + 1) % 100:02d}'


def _short_date(d):
    return f'{d.day}-{d:%b-%y}' if d else ''


def _employer_share(line, company):
    """(EPF share, EPS share, ESI share) the employer pays, from the employee's PF / ESI amounts. Whole rupees."""
    from .models import CompanySettings
    cs = CompanySettings.objects.filter(company=company).first() if company else None
    acc = None
    try:
        from .accounting_models import AccountingSettings
        acc = AccountingSettings.objects.filter(company=company).first() if company else None
    except Exception:
        pass
    emp_pct = _d(getattr(cs, 'pf_percentage', 0)) if cs else ZERO
    pf = _d(line.pf)
    epf = eps = esi = ZERO
    if pf > 0 and emp_pct > 0:
        er_pct = _d(getattr(acc, 'employer_pf_percent', 0)) if acc else ZERO
        er_pct = er_pct or emp_pct
        wage = pf * 100 / emp_pct
        total = _whole(wage * er_pct / 100)
        eps = min(_whole(min(wage, EPS_WAGE_CAP) * EPS_RATE), total)
        epf = total - eps
    esi_pct = _d(getattr(cs, 'esi_percentage', 0)) if cs else ZERO
    er_esi = _d(getattr(acc, 'employer_esi_percent', 0)) if acc else ZERO
    if _d(line.esi) > 0 and esi_pct > 0 and er_esi > 0:
        esi = (_d(line.esi) * er_esi / esi_pct).quantize(CENT, rounding=ROUND_HALF_UP)
    return epf, eps, esi


def build_classic_payslip(line):
    from .models import CompanySettings
    from . import pdf as _legacy
    emp = line.employee
    run = line.payroll_run
    company = emp.company
    cs = CompanySettings.objects.filter(company=company).first() if company else None
    company_name = (cs.company_name if cs and cs.company_name != 'My Company' else None) or (company.name if company else 'Company')
    is_edgepro = 'edgepro' in company_name.lower().replace(' ', '')
    start = _month_start(run.month)
    month_label = start.strftime('%B-%Y') if start else run.month
    fy = _fin_year(start)
    addr = ((cs.address if cs else '') or (company.address if company else '') or '').strip()
    head = []
    if addr:
        head += [addr]
    elif is_edgepro:
        head += EDGEPRO['lines']
    if is_edgepro:
        head.append(EDGEPRO['cin'])
    email = EDGEPRO['email'] if is_edgepro else ((getattr(company, 'contact_email', '') if company else '') or '')
    if email:
        head.append('E-Mail : ' + email)

    base = getSampleStyleSheet()['Normal']
    n = ParagraphStyle('n', parent=base, fontName='Helvetica', fontSize=8.5, leading=10.5)
    nb = ParagraphStyle('nb', parent=n, fontName='Helvetica-Bold')
    nr = ParagraphStyle('nr', parent=n, alignment=2)
    nbr = ParagraphStyle('nbr', parent=nb, alignment=2)
    small = ParagraphStyle('sm', parent=n, fontSize=6.8, leading=8.5)
    ctr = ParagraphStyle('ctr', parent=n, alignment=1)
    ctrb = ParagraphStyle('ctrb', parent=ctr, fontName='Helvetica-Bold')

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f'Payslip {line.payslip_number}')
    W = A4[0] - 28 * mm

    # ---- letterhead: logo on the left, company details centred
    import base64 as _b64
    logo = ''
    try:
        if cs and getattr(cs, 'logo_data', ''):
            from PIL import Image as _PI
            raw = _b64.b64decode(cs.logo_data)
            iw, ih = _PI.open(BytesIO(raw)).size
            sc = min(34 * mm / iw, 12 * mm / ih)
            logo = Image(BytesIO(raw), width=iw * sc, height=ih * sc)
            logo.hAlign = 'LEFT'
        elif is_edgepro:
            logo = Image(BytesIO(_b64.b64decode(_legacy._LOGO_B64)), width=34 * mm, height=34 * mm * 0.5, kind='proportional')
            logo.hAlign = 'LEFT'
    except Exception:
        logo = ''
    title_line = company_name.upper() + (f' - {fy}' if fy else '')
    centre = [Paragraph(f'<b>{title_line}</b>', ParagraphStyle('h', parent=ctr, fontSize=10, leading=13))] + [Paragraph(x, ctr) for x in head]
    top = Table([[logo, centre, '']], colWidths=[W * 0.2, W * 0.6, W * 0.2])
    top.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (0, 0), 0)]))

    heading = [Paragraph('<b>Pay Slip</b>', ParagraphStyle('p1', parent=ctr, fontSize=11, leading=14)),
               Paragraph(f'<b>for {month_label}</b>', ParagraphStyle('p2', parent=ctr, fontSize=8, leading=10)),
               Paragraph(f'<b>{emp.full_name}</b>', ParagraphStyle('p3', parent=ctr, fontSize=11, leading=14))]

    # ---- employee block
    al = getattr(emp, 'org_allocation', None)
    branch = ''
    try:
        branch = al.branch.name if al is not None and al.branch_id else ''
    except Exception:
        branch = ''
    location = branch or getattr(emp, 'work_location', '') or ''
    bank = ''
    if emp.bank_account_no:
        bank = emp.bank_account_no + (f', {emp.bank_name} (India)' if emp.bank_name else '')
    g = lambda name: getattr(emp, name, '') or ''
    left = [('Employee Number', emp.employee_code), ('Function', emp.department), ('Designation', emp.designation),
            ('Location', location), ('Bank Details', bank), ('Date of joining', _short_date(emp.date_of_joining))]
    right = [('Tax Regime', g('tax_regime') or g('income_tax_regime')), ('Income Tax Number (PAN)', emp.pan_number),
             ('Universal Account Number (UAN)', g('uan_number') or g('uan')), ('PF account number', g('pf_account_number') or g('pf_number')),
             ('ESI Number', g('esi_number') or g('esic_number')), ('PR Account Number (PRAN)', g('pran_number') or g('pran'))]
    rows = []
    for (a, b), (c, d) in zip(left, right):
        rows.append([Paragraph(a, n), Paragraph(f': {b}' if b else ':', small if a == 'Bank Details' else n),
                     Paragraph(c, small if len(c) > 22 else n), Paragraph(f': {d}' if d else ':', n)])
    info = Table(rows, colWidths=[W * 0.17, W * 0.33, W * 0.28, W * 0.22])
    info.setStyle(TableStyle([('LINEABOVE', (0, 0), (-1, 0), 0.8, colors.black), ('LINEBELOW', (0, -1), (-1, -1), 0.6, colors.black),
                              ('TOPPADDING', (0, 0), (-1, -1), 1.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5),
                              ('LEFTPADDING', (0, 0), (-1, -1), 2)]))

    # ---- attendance
    dim = int(line.days_in_month or 0)
    lop = _d(line.lop_days)
    paid_days = Decimal(dim) - lop
    att_rows = [[Paragraph('<b>Attendance Details</b>', n), Paragraph('<b>Value</b>', nbr)],
                [Paragraph('PRESENT', n), Paragraph(f'{paid_days:g} Days', nr)]]
    if lop > 0:
        att_rows.append([Paragraph('LOP', n), Paragraph(f'{lop:g} Days', nr)])
    att = Table(att_rows, colWidths=[W * 0.27, W * 0.12], hAlign='LEFT')
    att.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 0.6, colors.black), ('LINEBELOW', (0, 0), (-1, 0), 0.6, colors.black),
                             ('LINEAFTER', (0, 0), (0, -1), 0.6, colors.black)]))

    # ---- earnings (Amount = paid this month, Gross Salary = full month)
    basic, hra, other_allow = _d(line.basic), _d(line.hra), _d(line.conveyance) + _d(line.special_allowance)
    arrears, reimb, other_earn = _d(line.arrears), _d(line.reimbursements), _d(getattr(line, 'other_earnings', 0))
    full_fixed = basic + hra + other_allow
    paid_fixed = _d(line.total_earnings) - arrears - reimb - other_earn
    paid_fixed = max(ZERO, min(paid_fixed, full_fixed)) if full_fixed else paid_fixed
    f = (paid_fixed / full_fixed) if full_fixed else Decimal(1)
    p_basic = (basic * f).quantize(CENT, rounding=ROUND_HALF_UP)
    p_hra = (hra * f).quantize(CENT, rounding=ROUND_HALF_UP)
    p_other = paid_fixed - p_basic - p_hra
    earn = [('Basic Pay', p_basic, basic), ('HRA', p_hra, hra), ('Other Allowance', p_other, other_allow)]
    if arrears:
        earn.append(('Arrears', arrears, arrears))
    if reimb:
        earn.append(('Reimbursement', reimb, reimb))
    _sa = min(_d(getattr(line, 'shift_allowance', 0)), other_earn)
    if _sa:
        earn.append(('Shift Allowance', _sa, _sa))
    if other_earn - _sa:
        earn.append(('Incentives / Other Earnings', other_earn - _sa, other_earn - _sa))
    ded = [('Employee Contribution EPF', _d(line.pf)), ('Employee Contribution ESI', _d(line.esi)),
           ('PT', _d(getattr(line, 'professional_tax', 0))), ('TDS', _d(line.tds)), ('Loan EMI', _d(getattr(line, 'loan_deduction', 0))),
           ('Salary Advance Recovery', _d(getattr(line, 'advance_deduction', 0))), ('Insurance', _d(getattr(line, 'insurance_deduction', 0))),
           ('Other Deductions', _d(getattr(line, 'other_deductions', 0)))]
    ded = [(a, b, b) for a, b in ded if b]
    hdr = [Paragraph('<b>Earnings</b>', n), Paragraph('<b>Amount</b>', nbr), Paragraph('<b>Gross Salary</b>', ParagraphStyle('gs', parent=nbr, fontSize=7.5)),
           Paragraph('<b>Deductions</b>', n), Paragraph('<b>Amount</b>', nbr), Paragraph('<b>Gross Salary</b>', ParagraphStyle('gs2', parent=nbr, fontSize=7.5))]
    body = [hdr]
    for i in range(max(len(earn), len(ded), 1)):
        e = earn[i] if i < len(earn) else ('', None, None)
        d = ded[i] if i < len(ded) else ('', None, None)
        body.append([Paragraph(e[0], n), Paragraph(_amt(e[1]) if e[1] is not None else '', nr), Paragraph(_amt(e[2]) if e[2] is not None else '', nr),
                     Paragraph(d[0], n), Paragraph(_amt(d[1]) if d[1] is not None else '', nr), Paragraph(_amt(d[2]) if d[2] is not None else '', nr)])
    gross_total = full_fixed + arrears + reimb + other_earn
    body.append([Paragraph('<b>Total Earnings</b>', n), Paragraph(f'<b>{_amt(line.total_earnings)}</b>', nr), Paragraph(f'<b>{_amt(gross_total)}</b>', nr),
                 Paragraph('<b>Total Deductions</b>', n), Paragraph(f'<b>{_amt(line.total_deductions)}</b>', nr), Paragraph(f'<b>{_amt(line.total_deductions)}</b>', nr)])
    net_txt = f'Rs.&nbsp;{_amt(line.net_pay)}'
    body.append(['', '', '', Paragraph('<b>Net Amount</b>', n), Paragraph(f'<b>{net_txt}</b>', nr), Paragraph(f'<b>{net_txt}</b>', nr)])
    cw = [W * 0.18, W * 0.125, W * 0.125, W * 0.255, W * 0.13, W * 0.13]
    sal = Table(body, colWidths=cw, hAlign='LEFT')
    last = len(body) - 1
    sal.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, last - 1), 0.6, colors.black), ('LINEBELOW', (0, 0), (-1, 0), 0.6, colors.black),
        ('LINEAFTER', (0, 0), (0, last - 1), 0.6, colors.black), ('LINEAFTER', (1, 0), (1, last - 1), 0.6, colors.black),
        ('LINEAFTER', (2, 0), (2, last - 1), 0.6, colors.black), ('LINEAFTER', (3, 0), (3, last - 1), 0.6, colors.black),
        ('LINEAFTER', (4, 0), (4, last - 1), 0.6, colors.black),
        ('LINEABOVE', (0, last - 1), (-1, last - 1), 0.6, colors.black),
        ('BOX', (3, last), (-1, last), 0.6, colors.black), ('LINEAFTER', (3, last), (4, last), 0.6, colors.black),
        ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))

    # ---- employer contribution
    epf, eps, esi = _employer_share(line, company)
    emp_block = None
    if epf or eps or esi:
        er = [[Paragraph('<b>Employer Contribution</b>', n), Paragraph('<b>Amount</b>', nbr), Paragraph('<b>Gross Salary</b>', ParagraphStyle('gs3', parent=nbr, fontSize=7.5))]]
        items = [('Employer Contribution EPF', epf), ('Employer Pension Scheme', eps), ('Employer Contribution ESI', esi)]
        items = [(a, b) for a, b in items if b]
        for a, b in items:
            er.append([Paragraph(a, n), Paragraph(_amt(b), nr), Paragraph(_amt(b), nr)])
        tot = sum((b for _a, b in items), ZERO)
        er.append([Paragraph('<b>Total</b>', n), Paragraph(f'<b>{_amt(tot)}</b>', nr), Paragraph(f'<b>{_amt(tot)}</b>', nr)])
        emp_block = Table(er, colWidths=[W * 0.24, cw[1], cw[2]], hAlign='LEFT')
        emp_block.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 0.6, colors.black), ('LINEBELOW', (0, 0), (-1, 0), 0.6, colors.black),
                                       ('LINEABOVE', (0, -1), (-1, -1), 0.6, colors.black), ('LINEAFTER', (0, 0), (1, -1), 0.6, colors.black),
                                       ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2)]))

    words = rupees_in_words(line.net_pay)
    words = words.replace('Rupees ', '', 1) if words.startswith('Rupees ') else words
    words = words.replace(' Rupees', '', 1)
    if not words.endswith('Only'):
        words += ' Only'
    story = [top, Spacer(1, 2 * mm)] + heading + [Spacer(1, 1.5 * mm), info, Spacer(1, 4 * mm), att, Spacer(1, 1.5 * mm), sal, Spacer(1, 1.5 * mm)]
    if emp_block is not None:
        story += [emp_block]
    story += [Spacer(1, 1.5 * mm), Paragraph('Amount (in words):', small), Paragraph(f'INR {words}', n), Spacer(1, 4 * mm),
              Paragraph('NOTE : THIS IS A COMPUTER GENERATED PAYSLIP AND NO SIGNATURE IS REQUIRED.', ParagraphStyle('nt', parent=n, leftIndent=8))]
    doc.build(story)
    return buf.getvalue()
