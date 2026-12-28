"""Monthly Attendance Report (company owner): one page to look at, and the same report as an Excel file or a PDF.

Summary sheet: for each employee the days present, half days, absent, on leave, weekly offs, holidays, days not marked, late
arrivals, early check-outs, missing punches and the hours worked. Daily sheet: one row per employee with a code for every day
(P present, HD half day, A absent, L leave, WO weekly off, H holiday, - not marked). It reads attendance only; it changes nothing.
"""
import base64
import datetime
import io
import re
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from .attendance_control import Rules, _mins, _tm, day_facts, month_bounds
from .audit import log_action
from .models import Attendance, CompanySettings, Employee
from .pay_cycle_calc import CalendarRules, pattern_for, pattern_key
from .permissions import company_owner_required

CENT = Decimal('0.01')
MAX_EMPLOYEES = 1500
SUMMARY_COLUMNS = [('code', 'Code'), ('name', 'Employee'), ('dept', 'Department'), ('present', 'Present'), ('half', 'Half day'), ('absent', 'Absent'),
                   ('leave', 'On leave'), ('week_off', 'Weekly off'), ('holiday', 'Holiday'), ('not_marked', 'Not marked'), ('late', 'Late'),
                   ('early', 'Early out'), ('missing', 'Missing punch'), ('hours', 'Hours worked')]
NUMERIC = {'present', 'half', 'absent', 'leave', 'week_off', 'holiday', 'not_marked', 'late', 'early', 'missing', 'hours'}
CODE_LABELS = [('P', 'Present'), ('HD', 'Half day'), ('A', 'Absent'), ('L', 'On leave'), ('WO', 'Weekly off'), ('H', 'Holiday'), ('-', 'Not marked')]
CODE_COLORS = {'P': 'DCFCE7', 'HD': 'FEF3C7', 'A': 'FEE2E2', 'L': 'DBEAFE', 'WO': 'E5E7EB', 'H': 'E5E7EB', '-': 'FFF7ED'}
STATUS_CODE = {'PRESENT': 'P', 'HALF_DAY': 'HD', 'ABSENT': 'A', 'LEAVE': 'L'}


def _safe(value):
    """A text cell that starts with = + - @ is read as a formula by Excel; make it plain text."""
    s = str(value)
    return "'" + s if s[:1] in ('=', '+', '-', '@', '\t', '\r') else s


def parse_month(text):
    today = timezone.localdate()
    m = re.fullmatch(r'(\d{4})-(\d{2})', (text or '').strip())
    year, month = (int(m.group(1)), int(m.group(2))) if m else (today.year, today.month)
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        year, month = today.year, today.month
    return month_bounds(year, month)


class FastRules(Rules):
    """The same rules as the Attendance pages, but the calendars and shifts are loaded once instead of once per day."""

    def __init__(self, company):
        super().__init__(company)
        from .models_phase4 import ShiftAssignment
        from .pay_cycle_models import WorkingCalendar
        self._default_cal = WorkingCalendar.objects.filter(company=company, is_default=True).first()
        self._patterns = {}
        self._shifts = defaultdict(list)
        for a in ShiftAssignment.objects.filter(employee__company=company).select_related('shift'):
            self._shifts[a.employee_id].append(a)

    def _calendar(self, emp):
        try:
            return emp.calendar_assignment.calendar
        except Exception:
            return self._default_cal

    def kind(self, emp, day):
        cal = self._calendar(emp)
        key = (cal.pk if cal else None, pattern_key(emp))
        if key not in self._patterns:
            self._patterns[key] = pattern_for(emp, CalendarRules.load(cal))
        return self._patterns[key].kind(day)

    def _shift(self, emp, day):
        for a in self._shifts.get(emp.pk, ()):
            if a.effective_from <= day and (a.effective_to is None or a.effective_to >= day):
                return a.shift
        return None

    def times(self, emp, day):
        sh, p = self._shift(emp, day), self.policy
        if sh:
            start, end, brk, late = _mins(sh.start_time), _mins(sh.end_time), sh.break_minutes, sh.grace_minutes
        else:
            start, end, brk, late = _mins(_tm(p.standard_start)), _mins(_tm(p.standard_end)), p.break_minutes, p.late_grace_minutes
        overnight = end <= start
        sched = max((end + 1440 if overnight else end) - start - brk, 0)
        return {'start': start, 'end': end, 'break': brk, 'sched': sched, 'late': late,
                'early': p.early_grace_minutes, 'overnight': overnight, 'shift': sh}


def _hours(a):
    from .attendance_hours import net_hours_decimal
    return net_hours_decimal(a)


def build_report(company, first, last, dept='', q='', emp_id=None, branch=''):
    """(day list, rows, totals). Each row has the summary numbers and 'days': one code per day ('' before joining or after today)."""
    today = timezone.localdate()
    days = [first + datetime.timedelta(days=i) for i in range((last - first).days + 1)]
    emps_qs = Employee.objects.filter(company=company).select_related('calendar_assignment__calendar', 'org_allocation').order_by('employee_code')
    recs = defaultdict(dict)
    for a in Attendance.objects.filter(employee__company=company, date__gte=first, date__lte=last):
        recs[a.employee_id][a.date] = a
    rules = FastRules(company)
    rows = []
    for e in emps_qs[:MAX_EMPLOYEES]:
        if e.date_of_joining and e.date_of_joining > last:
            continue
        if e.pk not in recs and e.employment_status not in ('ACTIVE', 'ON_LEAVE'):
            continue
        if emp_id and e.pk != emp_id:
            continue
        if dept and (e.department or '') != dept:
            continue
        if branch:
            _al = getattr(e, 'org_allocation', None)
            _bid = _al.branch_id if _al is not None else None
            if (branch == 'none' and _bid) or (branch != 'none' and str(_bid) != branch):
                continue
        if q and q not in f'{e.employee_code} {e.full_name} {e.department}'.lower():
            continue
        r = {'code': e.employee_code, 'name': e.full_name, 'dept': e.department or '', 'present': 0, 'half': 0, 'absent': 0, 'leave': 0, 'week_off': 0,
             'holiday': 0, 'not_marked': 0, 'late': 0, 'early': 0, 'missing': 0, 'hours': Decimal('0'), 'days': []}
        mine = recs.get(e.pk, {})
        for d in days:
            if e.date_of_joining and d < e.date_of_joining:
                r['days'].append('')
                continue
            rec = mine.get(d)
            f = day_facts(e, rec, d, rules, today)
            if rec is not None and rec.status in STATUS_CODE:
                code = STATUS_CODE[rec.status]
                r[{'P': 'present', 'HD': 'half', 'A': 'absent', 'L': 'leave'}[code]] += 1
                r['late'] += f['late']
                r['early'] += f['early']
                r['missing'] += f['missing']
                h = _hours(rec)
                if h is not None:
                    r['hours'] += h
            elif f['kind'] == 'WEEKLY_OFF':
                code = 'WO'
                r['week_off'] += 1
            elif f['kind'] == 'HOLIDAY':
                code = 'H'
                r['holiday'] += 1
            elif d < today:
                code = '-'                    # no punch and no record: Not marked (never counted as leave)
                r['not_marked'] += 1
            else:
                code = ''
            r['days'].append(code)
        r['hours'] = r['hours'].quantize(CENT, rounding=ROUND_HALF_UP)
        rows.append(r)
    totals = {k: sum((r[k] for r in rows), Decimal('0') if k == 'hours' else 0) for k in NUMERIC}
    return days, rows, totals


def parse_emp(company, text):
    """The employee of this company picked in the page (None for everyone). Another company's id is ignored."""
    try:
        pk = int(text)
    except (TypeError, ValueError):
        return None
    return Employee.objects.filter(company=company, pk=pk).first()


def _hm(t):
    return t.strftime('%H:%M') if t else ''


def build_detail(company, emp, first, last):
    """One employee, one row per day: status, check-in, check-out, hours and a note (late / early out / missing punch). Returns (rows, summary row)."""
    today = timezone.localdate()
    recs = {a.date: a for a in Attendance.objects.filter(employee=emp, date__gte=first, date__lte=last)}
    rules = FastRules(company)
    rows = []
    for i in range((last - first).days + 1):
        d = first + datetime.timedelta(days=i)
        row = {'date': d, 'dow': d.strftime('%a'), 'status': '', 'cin': '', 'cout': '', 'hours': '', 'note': '', 'code': ''}
        if emp.date_of_joining and d < emp.date_of_joining:
            rows.append(row)
            continue
        rec = recs.get(d)
        f = day_facts(emp, rec, d, rules, today)
        if rec is not None and rec.status in STATUS_CODE:
            row['code'] = STATUS_CODE[rec.status]
            row['status'] = {'P': 'Present', 'HD': 'Half day', 'A': 'Absent', 'L': 'On leave'}[row['code']]
            row['cin'], row['cout'] = _hm(rec.check_in), _hm(rec.check_out)
            h = _hours(rec)
            row['hours'] = f'{h:.2f}' if h is not None else ''
            notes = []
            if f['late']:
                notes.append('Late %d min' % f['late_min'])
            if f['early']:
                notes.append('Early out %d min' % f['early_min'])
            if f['missing']:
                notes.append('Missing punch')
            row['note'] = ', '.join(notes)
        elif f['kind'] == 'WEEKLY_OFF':
            row['code'], row['status'] = 'WO', 'Weekly off'
        elif f['kind'] == 'HOLIDAY':
            row['code'], row['status'] = 'H', 'Holiday'
        elif d < today:
            row['code'], row['status'] = '-', 'Not marked'
        rows.append(row)
    _days, summary_rows, _totals = build_report(company, first, last, emp_id=emp.pk)
    return rows, (summary_rows[0] if summary_rows else None)


DETAIL_HEAD = ['Date', 'Day', 'Status', 'Check in', 'Check out', 'Hours', 'Note']


def detail_cells(r):
    return [r['date'].strftime('%d %b %Y'), r['dow'], r['status'], r['cin'], r['cout'], r['hours'], r['note']]


def _cell(key, value):
    return f'{value:.2f}' if key == 'hours' else value


def company_title(company):
    cs = CompanySettings.objects.filter(company=company).first()
    return (cs.company_name if cs and cs.company_name and cs.company_name != 'My Company' else None) or company.name


# ----------------------------------------------------------------------------- Excel
def build_xlsx(company, first, last, days, rows, totals, dept=''):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    name = company_title(company)
    head_fill = PatternFill('solid', fgColor='15803D')
    head_font = Font(bold=True, color='FFFFFF')
    thin = Side(style='thin', color='D1D5DB')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.append([_safe(name)])
    ws.append([f'Attendance Report - {first:%B %Y}' + (f' - {_safe(dept)}' if dept else '')])
    ws.append([f'Generated {timezone.localtime():%d %b %Y %H:%M}'])
    ws['A1'].font = Font(bold=True, size=14)
    ws['A2'].font = Font(bold=True, size=12)
    ws.append([])
    ws.append([label for _k, label in SUMMARY_COLUMNS])
    for c in ws[5]:
        c.fill, c.font, c.border = head_fill, head_font, border
        c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    for r in rows:
        ws.append([_safe(r[k]) if k in ('code', 'name', 'dept') else (float(r[k]) if isinstance(r[k], Decimal) else r[k]) for k, _l in SUMMARY_COLUMNS])
    ws.append(['Total', '', ''] + [float(totals[k]) if isinstance(totals[k], Decimal) else totals[k] for k, _l in SUMMARY_COLUMNS[3:]])
    for row in ws.iter_rows(min_row=6, max_row=ws.max_row):
        for c in row:
            c.border = border
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
        c.fill = PatternFill('solid', fgColor='E6F4EA')
    for i, w in enumerate([12, 28, 18] + [11] * 11, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = 'D6'

    dw = wb.create_sheet('Daily')
    dw.append([_safe(name)])
    dw.append([f'Daily Attendance - {first:%B %Y}' + (f' - {_safe(dept)}' if dept else '')])
    dw.append(['Key: ' + ', '.join(f'{c} = {t}' for c, t in CODE_LABELS)])
    dw['A1'].font = Font(bold=True, size=14)
    dw['A2'].font = Font(bold=True, size=12)
    dw.append([])
    dw.append(['Code', 'Employee', 'Department'] + [d.day for d in days] + ['Present', 'Absent', 'Leave'])
    dw.append(['', '', ''] + [d.strftime('%a')[:2] for d in days] + ['', '', ''])
    for rr in (5, 6):
        for c in dw[rr]:
            c.fill, c.font, c.border = head_fill, head_font, border
            c.alignment = Alignment(horizontal='center', vertical='center')
    for r in rows:
        dw.append([_safe(r['code']), _safe(r['name']), _safe(r['dept'])] + r['days'] + [r['present'] + r['half'] * 0.5, r['absent'], r['leave']])
    n_days = len(days)
    for row in dw.iter_rows(min_row=7, max_row=dw.max_row):
        for j, c in enumerate(row):
            c.border = border
            if 3 <= j < 3 + n_days:
                c.alignment = Alignment(horizontal='center')
                fill = CODE_COLORS.get(c.value)
                if fill:
                    c.fill = PatternFill('solid', fgColor=fill)
    dw.column_dimensions['A'].width = 12
    dw.column_dimensions['B'].width = 28
    dw.column_dimensions['C'].width = 18
    for i in range(4, 4 + n_days):
        dw.column_dimensions[get_column_letter(i)].width = 4.5
    for i in range(4 + n_days, 7 + n_days):
        dw.column_dimensions[get_column_letter(i)].width = 9
    dw.freeze_panes = 'D7'
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ----------------------------------------------------------------------------- PDF
def build_pdf(company, first, last, days, rows, totals, dept=''):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    green = colors.HexColor('#15803d')
    name = company_title(company)
    cs = CompanySettings.objects.filter(company=company).first()
    base = getSampleStyleSheet()['Normal']
    n = ParagraphStyle('n', parent=base, fontName='Helvetica', fontSize=8, leading=10)
    nb = ParagraphStyle('nb', parent=n, fontName='Helvetica-Bold')
    head = ParagraphStyle('h', parent=nb, fontSize=7, leading=9, textColor=colors.white, alignment=1)
    head_l = ParagraphStyle('hl', parent=head, alignment=0)
    title = ParagraphStyle('t', parent=n, fontName='Helvetica-Bold', fontSize=14, leading=18)
    sub = ParagraphStyle('s', parent=n, fontSize=9, leading=12, textColor=colors.HexColor('#4b5563'))
    center = ParagraphStyle('c', parent=n, alignment=1)
    tiny = ParagraphStyle('ty', parent=n, fontSize=6.5, leading=8, alignment=1)
    tiny_l = ParagraphStyle('tl', parent=tiny, alignment=0)
    tiny_h = ParagraphStyle('tyh', parent=tiny, fontName='Helvetica-Bold', textColor=colors.white)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm, bottomMargin=13 * mm,
                            title=f'Attendance Report {first:%B %Y}')
    W = landscape(A4)[0] - 20 * mm

    def header(heading):
        left = [Paragraph(escape(name), title), Paragraph(escape(heading) + (f' &nbsp;|&nbsp; {escape(dept)}' if dept else ''), sub)]
        logo = None
        if cs and cs.logo_data:
            try:
                from PIL import Image as PI
                raw = base64.b64decode(cs.logo_data)
                iw, ih = PI.open(io.BytesIO(raw)).size
                k = min(45 * mm / iw, 14 * mm / ih)
                logo = Image(io.BytesIO(raw), width=iw * k, height=ih * k)
                logo.hAlign = 'RIGHT'
            except Exception:
                logo = None
        t = Table([[left, logo or '']], colWidths=[W * 0.75, W * 0.25])
        t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LINEBELOW', (0, 0), (-1, 0), 0.8, colors.HexColor('#9ca3af')),
                               ('BOTTOMPADDING', (0, 0), (-1, -1), 5)]))
        return t

    story = [header(f'Attendance Summary - {first:%B %Y}'), Spacer(1, 3 * mm)]
    cols = ['#', 'Code', 'Employee', 'Department', 'Present', 'Half day', 'Absent', 'Leave', 'Week off', 'Holiday', 'Not marked', 'Late', 'Early out', 'Missing', 'Hours']
    data = [[Paragraph(c, head_l if i in (1, 2, 3) else head) for i, c in enumerate(cols)]]
    for i, r in enumerate(rows, start=1):
        data.append([Paragraph(str(i), center), Paragraph(escape(r['code']), n), Paragraph(escape(r['name']), n), Paragraph(escape(r['dept']), n)]
                    + [Paragraph(str(_cell(k, r[k])), center) for k, _l in SUMMARY_COLUMNS[3:]])
    data.append([Paragraph('', n), Paragraph('', n), Paragraph(f'Total ({len(rows)} employee{"" if len(rows) == 1 else "s"})', nb), Paragraph('', n)]
                + [Paragraph(f'<b>{_cell(k, totals[k])}</b>', center) for k, _l in SUMMARY_COLUMNS[3:]])
    widths = [0.035, 0.085, 0.19, 0.12] + [0.06] * 10 + [0.07]
    scale = W / sum(widths)
    t = Table(data, colWidths=[w * scale for w in widths], repeatRows=1)
    style = [('BACKGROUND', (0, 0), (-1, 0), green), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('TOPPADDING', (0, 0), (-1, -1), 3),
             ('BOTTOMPADDING', (0, 0), (-1, -1), 3), ('LINEBELOW', (0, 1), (-1, -2), 0.3, colors.HexColor('#e5e7eb')),
             ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#e6f4ea')), ('LINEABOVE', (0, -1), (-1, -1), 0.8, green)]
    for k in range(2, len(data) - 1, 2):
        style.append(('BACKGROUND', (0, k), (-1, k), colors.HexColor('#f8fafb')))
    t.setStyle(TableStyle(style))
    if not rows:
        story.append(Paragraph('No employees to show for this month.', n))
    else:
        story.append(t)
        story += [PageBreak(), header(f'Daily Attendance - {first:%B %Y}'), Spacer(1, 2 * mm),
                  Paragraph('Key: ' + ' &nbsp; '.join(f'<b>{c}</b> {t_}' for c, t_ in CODE_LABELS), sub), Spacer(1, 2 * mm)]
        left_w = [0.075, 0.2]
        day_w = (1 - sum(left_w) - 0.06) / len(days)
        grid = [[Paragraph('Code', tiny_h), Paragraph('Employee', tiny_h)] + [Paragraph(str(d.day), tiny_h) for d in days] + [Paragraph('Days', tiny_h)],
                [Paragraph('', tiny_h), Paragraph('', tiny_h)] + [Paragraph(d.strftime('%a')[:2], tiny_h) for d in days] + [Paragraph('', tiny_h)]]
        for r in rows:
            grid.append([Paragraph(escape(r['code']), tiny), Paragraph(escape(r['name'])[:30], tiny_l)]
                        + [Paragraph(c, tiny) for c in r['days']] + [Paragraph(f"{r['present'] + r['half'] * 0.5:g}", tiny)])
        g = Table(grid, colWidths=[W * left_w[0], W * left_w[1]] + [W * day_w] * len(days) + [W * 0.06], repeatRows=2)
        gs = [('BACKGROUND', (0, 0), (-1, 1), green), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#d1d5db')),
              ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2), ('LEFTPADDING', (0, 0), (-1, -1), 2), ('RIGHTPADDING', (0, 0), (-1, -1), 2)]
        for ri, r in enumerate(rows, start=2):
            for ci, code in enumerate(r['days'], start=2):
                fill = CODE_COLORS.get(code)
                if fill:
                    gs.append(('BACKGROUND', (ci, ri), (ci, ri), colors.HexColor('#' + fill)))
        g.setStyle(TableStyle(gs))
        story.append(g)

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont('Helvetica', 7.5)
        canvas.setFillColor(colors.HexColor('#6b7280'))
        canvas.drawString(10 * mm, 7 * mm, f'{name} - Attendance {first:%B %Y} (computer generated)')
        canvas.drawRightString(landscape(A4)[0] - 10 * mm, 7 * mm, f'Page {d.page}')
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def build_detail_xlsx(company, emp, first, last, rows, summary):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    head_fill = PatternFill('solid', fgColor='15803D')
    head_font = Font(bold=True, color='FFFFFF')
    thin = Side(style='thin', color='D1D5DB')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Employee'
    ws.append([_safe(company_title(company))])
    ws.append([f'Attendance Report - {first:%B %Y}'])
    ws.append([f'{_safe(emp.employee_code)} - {_safe(emp.full_name)}' + (f' - {_safe(emp.department)}' if emp.department else '')])
    ws.append([f'Generated {timezone.localtime():%d %b %Y %H:%M}'])
    ws['A1'].font = Font(bold=True, size=14)
    ws['A2'].font = Font(bold=True, size=12)
    ws['A3'].font = Font(bold=True)
    ws.append([])
    if summary:
        ws.append([label for _k, label in SUMMARY_COLUMNS[3:]])
        for c in ws[ws.max_row]:
            c.fill, c.font, c.border = head_fill, head_font, border
            c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        ws.append([float(summary[k]) if isinstance(summary[k], Decimal) else summary[k] for k, _l in SUMMARY_COLUMNS[3:]])
        for c in ws[ws.max_row]:
            c.border = border
            c.alignment = Alignment(horizontal='center')
        ws.append([])
    ws.append(DETAIL_HEAD)
    hr = ws.max_row
    for c in ws[hr]:
        c.fill, c.font, c.border = head_fill, head_font, border
        c.alignment = Alignment(horizontal='center', vertical='center')
    for r in rows:
        ws.append([r['date'], r['dow'], r['status'], r['cin'], r['cout'], float(r['hours']) if r['hours'] else '', _safe(r['note'])])
        row = ws[ws.max_row]
        row[0].number_format = 'DD MMM YYYY'
        for c in row:
            c.border = border
        fill = CODE_COLORS.get(r['code'])
        if fill:
            row[2].fill = PatternFill('solid', fgColor=fill)
    for i, w in enumerate([14, 11, 13, 11, 11, 11, 28, 11, 11, 11, 11, 11, 11, 11], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = ws.cell(row=hr + 1, column=1)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_detail_pdf(company, emp, first, last, rows, summary):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    green = colors.HexColor('#15803d')
    name = company_title(company)
    base = getSampleStyleSheet()['Normal']
    n = ParagraphStyle('n', parent=base, fontName='Helvetica', fontSize=8.5, leading=11)
    head = ParagraphStyle('h', parent=n, fontName='Helvetica-Bold', textColor=colors.white, alignment=1)
    title = ParagraphStyle('t', parent=n, fontName='Helvetica-Bold', fontSize=14, leading=18)
    sub = ParagraphStyle('s', parent=n, fontSize=9.5, leading=13, textColor=colors.HexColor('#4b5563'))
    center = ParagraphStyle('c', parent=n, alignment=1)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title=f'Attendance {emp.employee_code} {first:%B %Y}')
    W = A4[0] - 24 * mm
    who = f'{escape(emp.employee_code)} - {escape(emp.full_name)}' + (f' | {escape(emp.department)}' if emp.department else '')
    story = [Paragraph(escape(name), title), Paragraph(f'Attendance Report - {first:%B %Y}', sub), Paragraph(f'<b>{who}</b>', sub), Spacer(1, 3 * mm)]
    if summary:
        labels = [l for _k, l in SUMMARY_COLUMNS[3:]]
        vals = [str(_cell(k, summary[k])) for k, _l in SUMMARY_COLUMNS[3:]]
        st = Table([[Paragraph(l, ParagraphStyle('sl', parent=head, fontSize=6.5, leading=8)) for l in labels], [Paragraph(v, center) for v in vals]],
                   colWidths=[W / len(labels)] * len(labels), rowHeights=[10 * mm, None])
        st.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), green), ('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#d1d5db')),
                                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))
        story += [st, Spacer(1, 4 * mm)]
    data = [[Paragraph(h, head) for h in DETAIL_HEAD]]
    for r in rows:
        data.append([Paragraph(escape(str(c)), center if i != 6 else n) for i, c in enumerate(detail_cells(r))])
    widths = [0.14, 0.07, 0.14, 0.115, 0.115, 0.09, 0.32]  # even-columns: 'Check out' no longer wraps
    t = Table(data, colWidths=[W * w for w in widths], repeatRows=1)
    style = [('BACKGROUND', (0, 0), (-1, 0), green), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('TOPPADDING', (0, 0), (-1, -1), 2.5),
             ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5), ('LINEBELOW', (0, 1), (-1, -1), 0.3, colors.HexColor('#e5e7eb')), ('BOX', (0, 0), (-1, -1), 0.3, colors.HexColor('#d1d5db')), ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f9fafb')])]
    for ri, r in enumerate(rows, start=1):
        fill = CODE_COLORS.get(r['code'])
        if fill:
            style.append(('BACKGROUND', (2, ri), (2, ri), colors.HexColor('#' + fill)))
    t.setStyle(TableStyle(style))
    story.append(t)

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont('Helvetica', 7.5)
        canvas.setFillColor(colors.HexColor('#6b7280'))
        canvas.drawString(12 * mm, 8 * mm, f'{name} - {emp.employee_code} - {first:%B %Y} (computer generated)')
        canvas.drawRightString(A4[0] - 12 * mm, 8 * mm, f'Page {d.page}')
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


# ----------------------------------------------------------------------------- the page
@company_owner_required
def attendance_report(request):
    company = request.user.company
    first, last = parse_month(request.GET.get('month'))
    dept = (request.GET.get('dept') or '').strip()
    branch_id = (request.GET.get('branch') or '').strip()
    branch_id = branch_id if branch_id == 'none' or branch_id.isdigit() else ''
    from .org_models import Branch
    branches = list(Branch.objects.filter(company=company, is_active=True).order_by('name'))
    branch_name = 'No branch set' if branch_id == 'none' else next((b.name for b in branches if str(b.pk) == branch_id), '')
    label = ' - '.join(x for x in (branch_name, dept) if x)
    q = (request.GET.get('q') or '').strip().lower()
    emp = parse_emp(company, request.GET.get('emp'))
    fmt = request.GET.get('export')
    if emp:
        rows_d, summary = build_detail(company, emp, first, last)
        if fmt in ('xlsx', 'pdf'):
            stem = f'Attendance_{re.sub(r"[^A-Za-z0-9_-]", "", emp.employee_code) or "employee"}_{first:%Y_%m}'
            log_action(request, 'EXPORT', company=company, details=f'Attendance report exported ({first:%Y-%m}, {fmt}, employee {emp.employee_code})')
            if fmt == 'xlsx':
                resp = HttpResponse(build_detail_xlsx(company, emp, first, last, rows_d, summary),
                                    content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                resp['Content-Disposition'] = f'attachment; filename="{stem}.xlsx"'
                return resp
            resp = HttpResponse(build_detail_pdf(company, emp, first, last, rows_d, summary), content_type='application/pdf')
            resp['Content-Disposition'] = f'attachment; filename="{stem}.pdf"'
            return resp
    days, rows, totals = build_report(company, first, last, dept, q, emp_id=emp.pk if emp else None, branch=branch_id)
    if not emp and fmt in ('xlsx', 'pdf'):
        stem = f'Attendance_Report_{first:%Y_%m}' + (('_' + re.sub(r'[^A-Za-z0-9]+', '', branch_name)) if branch_name else '')
        log_action(request, 'EXPORT', company=company, details=f'Attendance report exported ({first:%Y-%m}, {fmt}, {len(rows)} employees)')
        if fmt == 'xlsx':
            resp = HttpResponse(build_xlsx(company, first, last, days, rows, totals, label),
                                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            resp['Content-Disposition'] = f'attachment; filename="{stem}.xlsx"'
            return resp
        resp = HttpResponse(build_pdf(company, first, last, days, rows, totals, label), content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="{stem}.pdf"'
        return resp
    depts = sorted({d for d in Employee.objects.filter(company=company).values_list('department', flat=True) if d})
    people = [(e.pk, f'{e.employee_code} - {e.full_name}') for e in Employee.objects.filter(company=company).order_by('employee_code')[:MAX_EMPLOYEES]]
    shown = [[(_cell(k, r[k]), k in NUMERIC) for k, _l in SUMMARY_COLUMNS] for r in rows]
    total_cells = [('Total' if i == 0 else (_cell(k, totals[k]) if k in totals else ''), k in NUMERIC) for i, (k, _l) in enumerate(SUMMARY_COLUMNS)]
    ctx = {'branch': branch_id, 'branches': branches, 'month': first.strftime('%Y-%m'), 'month_label': first.strftime('%B %Y'), 'dept': dept, 'depts': depts, 'q': request.GET.get('q', ''),
           'prev_month': (first - datetime.timedelta(days=1)).strftime('%Y-%m'), 'next_month': (last + datetime.timedelta(days=1)).strftime('%Y-%m'),
           'cols': [(l, k in NUMERIC) for k, l in SUMMARY_COLUMNS], 'rows': shown, 'totals': total_cells, 'count': len(rows),
           'people': people, 'emp': emp, 'emp_id': emp.pk if emp else '', 'detail_head': DETAIL_HEAD,
           'detail': [(detail_cells(r), r['code']) for r in rows_d] if emp else []}
    return render(request, 'attendance_control/report.html', ctx)


urlpatterns = [path('attendance/report/', attendance_report, name='attendance_report')]
