"""Sets the standard hours used for employees with no shift assigned (the General shift) for company EPRO. Used by a data migration and its test."""
import datetime

COMPANY_NAME = 'EPRO'
START = datetime.time(10, 0)
END = datetime.time(20, 0)


def apply(Company, AttendancePolicy):
    out = []
    companies = list(Company.objects.filter(name__iexact=COMPANY_NAME))
    if not companies:
        return ['no company named "%s" was found, so nothing was changed.' % COMPANY_NAME]
    for company in companies:
        pol, _created = AttendancePolicy.objects.get_or_create(company=company)
        if pol.standard_start == START and pol.standard_end == END:
            out.append('standard hours already 10:00-20:00')
            continue
        pol.standard_start, pol.standard_end = START, END
        pol.save(update_fields=['standard_start', 'standard_end'])
        out.append('standard hours set to 10:00-20:00')
    return out
