"""PDF download of a payroll run (Payroll Run Detail page): company logo, month, status and one row per employee with totals."""
import base64
from decimal import Decimal
from io import BytesIO

from django.http import HttpResponse
from django.urls import path
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .audit import log_action
from .models import CompanySettings
from .permissions import company_owner_required

GREEN = colors.HexColor('#15803d')
GREY = colors.HexColor('#9ca3af')


def _inr(v):
    """25000 -> 25,000.00 ; 1250000 -> 12,50,000.00 (Indian grouping)."""
    v = Decimal(v or 0).quantize(Decimal('0.01'))
    sign = '-' if v < 0 else ''
    whole, frac = f'{abs(v):.2f}'.split('.')
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ','.join(parts) + ',' + tail
    return f'{sign}{whole}.{frac}'


def build_payroll_run_pdf(run):
    company = run.company
    cs = CompanySettings.objects.filter(company=company).first() if company else None
    name = (cs.company_name if cs and cs.company_name != 'My Company' else None) or (company.name if company else 'Company')
    base = getSampleStyleSheet()['Normal']
    n = ParagraphStyle('n', parent=base, fontName='Helvetica', fontSize=8.5, leading=11)
    small = ParagraphStyle('s', parent=n, fontSize=8, textColor=colors.HexColor('#4b5563'))
    title = ParagraphStyle('t', parent=n, fontName='Helvetica-Bold', fontSize=15, leading=19)
    right = ParagraphStyle('r', parent=n, alignment=2)
    right_b = ParagraphStyle('rb', parent=right, fontName='Helvetica-Bold')
    head = ParagraphStyle('h', parent=n, fontName='Helvetica-Bold', textColor=colors.white)
    head_r = ParagraphStyle('hr', parent=head, alignment=2)
    bold = ParagraphStyle('b', parent=n, fontName='Helvetica-Bold')

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=14 * mm, title=f'Payroll {run.month}')
    W = landscape(A4)[0] - 24 * mm

    logo = Paragraph(f'<font size="15" color="#1f4e9c"><b>{name}</b></font>', n)
    if cs and cs.logo_data:
        try:
            from PIL import Image as _PI
            raw = base64.b64decode(cs.logo_data)
            iw, ih = _PI.open(BytesIO(raw)).size
            k = min(55 * mm / iw, 15 * mm / ih)
            logo = Image(BytesIO(raw), width=iw * k, height=ih * k)
            logo.hAlign = 'LEFT'
        except Exception:
            pass
    top = Table([[logo, [Paragraph(f'Payroll Report - {run.month}', ParagraphStyle('tt', parent=title, alignment=2)),
                         Paragraph(f'Status: {run.get_status_display()} &nbsp;|&nbsp; Created: {run.created_at:%d %b %Y}', right)]]],
                colWidths=[W * 0.45, W * 0.55])
    top.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LINEBELOW', (0, 0), (-1, 0), 0.8, GREY),
                             ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))

    cols = ['#', 'Employee Code', 'Name', 'Gross', 'LOP', 'Arrears', 'Reimb.', 'Deductions', 'Net Pay']
    rows = [[Paragraph(c, head if i in (0, 1, 2) else head_r) for i, c in enumerate(cols)]]
    tot = {k: Decimal('0') for k in ('gross', 'lop', 'arr', 'reimb', 'ded', 'net')}
    lines = list(run.lines.select_related('employee').order_by('employee__employee_code'))
    for i, ln in enumerate(lines, start=1):
        vals = [ln.gross_salary, ln.lop_amount, ln.arrears, ln.reimbursements, ln.total_deductions, ln.net_pay]
        for k, v in zip(tot, vals):
            tot[k] += Decimal(v or 0)
        rows.append([Paragraph(str(i), n), Paragraph(ln.employee.employee_code, n), Paragraph(ln.employee.full_name, n)]
                    + [Paragraph(_inr(v), right_b if j == 5 else right) for j, v in enumerate(vals)])
    rows.append([Paragraph('', n), Paragraph('', n), Paragraph(f'Total ({len(lines)} employee' + ('' if len(lines) == 1 else 's') + ')', bold)]
                + [Paragraph(_inr(tot[k]), right_b) for k in tot])
    t = Table(rows, colWidths=[W * x for x in (0.04, 0.12, 0.24, 0.11, 0.08, 0.08, 0.08, 0.12, 0.13)], repeatRows=1)
    style = [('BACKGROUND', (0, 0), (-1, 0), GREEN), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
             ('TOPPADDING', (0, 0), (-1, -1), 5), ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
             ('LINEBELOW', (0, 1), (-1, -2), 0.3, colors.HexColor('#e5e7eb')),
             ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#e6f4ea')), ('LINEABOVE', (0, -1), (-1, -1), 0.8, GREEN)]
    for r in range(2, len(rows) - 1, 2):
        style.append(('BACKGROUND', (0, r), (-1, r), colors.HexColor('#f8fafb')))
    t.setStyle(TableStyle(style))

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont('Helvetica', 7.5)
        canvas.setFillColor(colors.HexColor('#6b7280'))
        canvas.drawString(12 * mm, 8 * mm, f'{name} - Payroll {run.month} (computer generated)')
        canvas.drawRightString(landscape(A4)[0] - 12 * mm, 8 * mm, f'Page {d.page}')
        canvas.restoreState()

    doc.build([top, Spacer(1, 4 * mm), t], onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


@company_owner_required
def payroll_run_download_pdf(request, pk):
    from .views import _get_run_scoped
    run = _get_run_scoped(request, pk)
    resp = HttpResponse(build_payroll_run_pdf(run), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="Payroll_{run.month.replace(" ", "_")}.pdf"'
    log_action(request, 'OTHER', run, details='Downloaded payroll run as PDF')
    return resp


urlpatterns = [path('payroll_run/<int:pk>/download/pdf/', payroll_run_download_pdf, name='payroll_run_download_pdf')]
