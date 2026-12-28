"""Daily Attendance Report (company owner): one date, every employee, with check-in, check-out, hours and a note. Excel and PDF too.
Reads attendance only; it changes nothing."""
import datetime
import io
import re
from decimal import Decimal
from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from .attendance_control import day_facts
from .attendance_report import (MAX_EMPLOYEES, STATUS_CODE, CODE_COLORS, FastRules, _hm, _hours, _safe, company_title)
from .audit import log_action
from .models import Attendance, Employee
from .permissions import company_owner_required

HEAD = ['Date', 'Code', 'Employee', 'Department', 'Status', 'Check in', 'Check out', 'Hours', 'Note']
LABEL = {'P': 'Present', 'HD': 'Half day', 'A': 'Absent', 'L': 'On leave', 'WO': 'Weekly off', 'H': 'Holiday', '-': 'Not marked', '': ''}


def parse_day(text):
    today = timezone.localdate()
    try:
        d = datetime.datetime.strptime((text or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return today
    return d if datetime.date(2000, 1, 1) <= d <= datetime.date(2100, 12, 31) else today


def build_day(company, day, dept='', q=''):
    """(rows, counts). One row per employee for this date."""
    today = timezone.localdate()
    recs = {a.employee_id: a for a in Attendance.objects.filter(employee__company=company, date=day)}
    rules = FastRules(company)
    rows = []
    counts = {'P': 0, 'HD': 0, 'A': 0, 'L': 0, 'WO': 0, 'H': 0, '-': 0}
    for e in Employee.objects.filter(company=company).select_related('calendar_assignment__calendar').order_by('employee_code')[:MAX_EMPLOYEES]:
        if e.date_of_joining and e.date_of_joining > day:
            continue
        rec = recs.get(e.pk)
        if rec is None and e.employment_status not in ('ACTIVE', 'ON_LEAVE'):
            continue
        if dept and (e.department or '') != dept:
            continue
        if q and q not in f'{e.employee_code} {e.full_name} {e.department}'.lower():
            continue
        f = day_facts(e, rec, day, rules, today)
        code, cin, cout, hours, notes = '', '', '', '', []
        if rec is not None and rec.status in STATUS_CODE:
            code = STATUS_CODE[rec.status]
            cin, cout = _hm(rec.check_in), _hm(rec.check_out)
            h = _hours(rec)
            hours = f'{h:.2f}' if h is not None else ''
            if f['late']:
                notes.append('Late %d min' % f['late_min'])
            if f['early']:
                notes.append('Early out %d min' % f['early_min'])
            if f['missing']:
                notes.append('Missing punch')
            elif rec.check_in and not rec.check_out and day >= today:
                notes.append('Still in / check-out pending')
        elif f['kind'] == 'WEEKLY_OFF':
            code = 'WO'
        elif f['kind'] == 'HOLIDAY':
            code = 'H'
        elif day < today:
            code = '-'
        else:
            notes.append('Not punched yet')
        if code in counts:
            counts[code] += 1
        rows.append({'date': f'{day:%d %b %Y}', 'code': e.employee_code, 'name': e.full_name, 'dept': e.department or '', 'status': LABEL[code], 'sc': code,
                     'cin': cin, 'cout': cout, 'hours': hours, 'note': ', '.join(notes)})
    return rows, counts


def cells(r):
    return [r['date'], r['code'], r['name'], r['dept'], r['status'], r['cin'], r['cout'], r['hours'], r['note']]


def build_xlsx(company, day, rows, counts, dept=''):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    wb = Workbook()
    ws = wb.active
    ws.title = 'Daily'
    ws['A1'] = company_title(company)
    ws['A1'].font = Font(bold=True, size=14)
    ws['A2'] = f'Daily Attendance Report - {day:%A, %d %B %Y}' + (f' - {dept}' if dept else '')
    ws['A3'] = '   '.join(f'{LABEL[k]}: {v}' for k, v in counts.items())
    fill = PatternFill('solid', fgColor='15803D')
    thin = Side(style='thin', color='D1D5DB')
    BOX = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i, h in enumerate(HEAD, 1):
        c = ws.cell(row=5, column=i, value=h)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = fill
        c.alignment = Alignment(horizontal='center')
    for ri, r in enumerate(rows, start=6):
        for ci, v in enumerate(cells(r), 1):
            ws.cell(row=ri, column=ci, value=_safe(v)).border = BOX
        col = CODE_COLORS.get(r['sc'])
        if col:
            ws.cell(row=ri, column=5).fill = PatternFill('solid', fgColor=col)
    for letter, w in zip('ABCDEFGHI', (13, 12, 28, 18, 14, 11, 11, 9, 36)):
        ws.column_dimensions[letter].width = w
    ws.freeze_panes = 'A6'
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_pdf(company, day, rows, counts, dept=''):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    green = colors.HexColor('#15803d')
    name = company_title(company)
    base = getSampleStyleSheet()['Normal']
    n = ParagraphStyle('n', parent=base, fontName='Helvetica', fontSize=8, leading=10)
    head = ParagraphStyle('h', parent=n, fontName='Helvetica-Bold', textColor=colors.white, alignment=1)
    title = ParagraphStyle('t', parent=n, fontName='Helvetica-Bold', fontSize=14, leading=18)
    sub = ParagraphStyle('s', parent=n, fontSize=9.5, leading=13, textColor=colors.HexColor('#4b5563'))
    center = ParagraphStyle('c', parent=n, alignment=1)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title=f'Daily Attendance {day:%d %b %Y}')
    W = landscape(A4)[0] - 20 * mm
    summary = '   '.join(f'{LABEL[k]}: <b>{v}</b>' for k, v in counts.items())
    story = [Paragraph(escape(name), title), Paragraph(f'Daily Attendance Report - {day:%A, %d %B %Y}' + (f' | {escape(dept)}' if dept else ''), sub),
             Paragraph(summary, sub), Spacer(1, 3 * mm)]
    data = [[Paragraph(h, head) for h in HEAD]]
    for r in rows:
        data.append([Paragraph(escape(str(c)), n if i in (2, 3, 8) else center) for i, c in enumerate(cells(r))])
    widths = [0.09, 0.08, 0.19, 0.12, 0.1, 0.07, 0.07, 0.06, 0.22]
    t = Table(data, colWidths=[W * w for w in widths], repeatRows=1)
    style = [('BACKGROUND', (0, 0), (-1, 0), green), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('TOPPADDING', (0, 0), (-1, -1), 2.5),
             ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5), ('LINEBELOW', (0, 1), (-1, -1), 0.3, colors.HexColor('#e5e7eb'))]
    for ri, r in enumerate(rows, start=1):
        col = CODE_COLORS.get(r['sc'])
        if col:
            style.append(('BACKGROUND', (4, ri), (4, ri), colors.HexColor('#' + col)))
    style.append(('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#d1d5db')))
    t.setStyle(TableStyle(style))
    story.append(t)

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont('Helvetica', 7.5)
        canvas.setFillColor(colors.HexColor('#6b7280'))
        canvas.drawString(10 * mm, 8 * mm, f'{name} - {day:%d %b %Y} (computer generated)')
        canvas.drawRightString(landscape(A4)[0] - 10 * mm, 8 * mm, f'Page {d.page}')
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


@company_owner_required
def attendance_daily(request):
    company = request.user.company
    day = parse_day(request.GET.get('day'))
    dept = (request.GET.get('dept') or '').strip()
    q = (request.GET.get('q') or '').strip().lower()
    fmt = request.GET.get('export')
    rows, counts = build_day(company, day, dept, q)
    if fmt in ('xlsx', 'pdf'):
        stem = f'Attendance_Daily_{day:%Y_%m_%d}'
        log_action(request, 'EXPORT', company=company, details=f'Daily attendance report exported ({day:%Y-%m-%d}, {fmt}, {len(rows)} employees)')
        if fmt == 'xlsx':
            resp = HttpResponse(build_xlsx(company, day, rows, counts, dept), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        else:
            resp = HttpResponse(build_pdf(company, day, rows, counts, dept), content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="{stem}.{fmt}"'
        return resp
    depts = sorted({d for d in Employee.objects.filter(company=company).values_list('department', flat=True) if d})
    ctx = {'day': day.strftime('%Y-%m-%d'), 'day_label': day.strftime('%A, %d %B %Y'), 'dept': dept, 'depts': depts, 'q': request.GET.get('q', ''),
           'prev_day': (day - datetime.timedelta(days=1)).strftime('%Y-%m-%d'), 'next_day': (day + datetime.timedelta(days=1)).strftime('%Y-%m-%d'),
           'month': day.strftime('%Y-%m'), 'head': HEAD, 'rows': [(cells(r), r['sc']) for r in rows], 'count': len(rows),
           'counts': [(LABEL[k], v) for k, v in counts.items()]}
    return render(request, 'attendance_control/daily.html', ctx)


urlpatterns = [path('attendance/daily/', attendance_daily, name='attendance_daily')]
