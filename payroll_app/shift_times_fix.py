"""Sets the three office shifts of company EPRO to the agreed timings. Used by the data migration (and its test)."""
import datetime

COMPANY_NAME = 'EPRO'
TIMINGS = [('First Shift', (6, 0), (14, 30)),
           ('Second Shift', (14, 30), (23, 0)),
           ('General Shift', (10, 0), (20, 0))]


def apply(Company, Shift):
    """Updates the shift rows of the company named EPRO (adds one only when it is missing). Returns a list of messages."""
    out = []
    companies = list(Company.objects.filter(name__iexact=COMPANY_NAME))
    if not companies:
        return ['no company named "%s" was found, so nothing was changed.' % COMPANY_NAME]
    for company in companies:
        for name, (sh, sm), (eh, em) in TIMINGS:
            start, end = datetime.time(sh, sm), datetime.time(eh, em)
            row = Shift.objects.filter(company=company, name__iexact=name).first()
            if row is None:
                Shift.objects.create(company=company, name=name, start_time=start, end_time=end, break_minutes=0, grace_minutes=10, active=True)
                out.append('%s: added' % name)
            elif row.start_time != start or row.end_time != end:
                row.start_time, row.end_time = start, end
                row.save(update_fields=['start_time', 'end_time'])
                out.append('%s: set to %s-%s' % (name, start.strftime('%H:%M'), end.strftime('%H:%M')))
            else:
                out.append('%s: already %s-%s' % (name, start.strftime('%H:%M'), end.strftime('%H:%M')))
    return out
