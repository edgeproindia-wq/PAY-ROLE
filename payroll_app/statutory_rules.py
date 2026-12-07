"""Settings > Statutory Rates. PF wage ceiling and ESI gross limit, each with the day it starts.

The built-in values stay in payroll_engine.py as the starting table. A row added here either adds a new start day or
replaces the built-in value for the same day, so nothing changes until someone adds a row.
"""
import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import path

from .audit import log_action
from .permissions import company_owner_required
from .statutory_rule_models import StatutoryRule

ESI_DEFAULTS = [(datetime.date(1900, 1, 1), Decimal('21000'))]
MAX_VALUE = Decimal('10000000')


def pf_defaults():
    from .payroll_engine import PF_WAGE_CEILINGS
    return list(PF_WAGE_CEILINGS)


# Built-in starting values for the percentages. A row added in Settings > Statutory Rates takes over from its start day.
PCT_DEFAULTS = {'PF_EE_PCT': Decimal('12'), 'PF_ER_PCT': Decimal('12'), 'EPS_PCT': Decimal('8.33'), 'EDLI_PCT': Decimal('0.5'),
                'EPF_ADM_PCT': Decimal('0.5'), 'ESI_EE_PCT': Decimal('0.75'), 'ESI_ER_PCT': Decimal('3.25'),
                # Starting values for the pay-by days, gratuity and bonus rules. Add a dated row in Statutory Rates to change any of them.
                'DUE_PF': Decimal('15'), 'DUE_ESI': Decimal('15'), 'DUE_PT': Decimal('20'), 'DUE_TDS': Decimal('7'), 'DUE_LWF': Decimal('15'),
                'GRAT_YEARS': Decimal('5'), 'GRAT_DAYS': Decimal('15'), 'GRAT_DIV': Decimal('26'), 'GRAT_CAP': Decimal('2000000'),
                'BONUS_ELIG': Decimal('21000'), 'BONUS_CALC': Decimal('7000'), 'BONUS_MINP': Decimal('8.33'), 'BONUS_MAXP': Decimal('20')}


def defaults_for(kind):
    if kind == 'PF_CEILING':
        return pf_defaults()
    if kind in PCT_DEFAULTS:
        return [(datetime.date(1900, 1, 1), PCT_DEFAULTS[kind])]
    return list(ESI_DEFAULTS)


def saved_value_on(kind, day):
    """The value from a row saved in Statutory Rates that is in force on this day, or None when no row has started yet."""
    row = StatutoryRule.objects.filter(kind=kind, effective_from__lte=day).order_by('-effective_from').first()
    return Decimal(row.value) if row else None


def table_for(kind, defaults=None):
    """Sorted [(first day, value)] : the built-in rows, with every saved row added or replacing the same day."""
    rows = dict(defaults if defaults is not None else defaults_for(kind))
    for r in StatutoryRule.objects.filter(kind=kind):
        rows[r.effective_from] = Decimal(r.value)
    return sorted(rows.items())


def value_on(kind, day, defaults=None):
    table = table_for(kind, defaults)
    out = table[0][1]
    for first_day, value in table:
        if day >= first_day:
            out = value
    return out


def esi_limit_on(day):
    return value_on('ESI_LIMIT', day)


def _money(v):
    return Decimal(v).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def employee_contributions(basic, gross, start, end, company=None):
    """PF and ESI for one person for the period start..end, employee and employer shares, from the rates in force on the last day.
    PF wages follow the wage ceiling of every day of the period; ESI applies while gross is within the ESI limit."""
    from .payroll_engine import _company_rates, pf_wage_for_month
    pf_ee, esi_ee = _company_rates(company, end)
    pf_wages = pf_wage_for_month(basic, start, end)
    pct = lambda kind: value_on(kind, end) / 100
    eligible = Decimal(gross) <= esi_limit_on(end)
    er_total = pf_wages * pct('PF_ER_PCT')
    eps = min(pf_wages * pct('EPS_PCT'), er_total)
    return {
        'pf_wages': _money(pf_wages), 'pf_employee': _money(pf_wages * pf_ee), 'pf_employer': _money(er_total),
        'eps': _money(eps), 'epf': _money(er_total - eps), 'edli': _money(pf_wages * pct('EDLI_PCT')), 'admin': _money(pf_wages * pct('EPF_ADM_PCT')),
        'esi_eligible': eligible, 'esi_employee': _money(Decimal(gross) * esi_ee) if eligible else Decimal('0.00'),
        'esi_employer': _money(Decimal(gross) * pct('ESI_ER_PCT')) if eligible else Decimal('0.00'),
    }


def rates_in_force(day, company=None):
    """Every rate and limit that applies on this day, for display."""
    from .payroll_engine import _company_rates
    pf_ee, esi_ee = _company_rates(company, day)
    out = []
    for kind, label in StatutoryRule.KINDS:
        if kind == 'PF_EE_PCT':
            value = pf_ee * 100
        elif kind == 'ESI_EE_PCT':
            value = esi_ee * 100
        else:
            value = value_on(kind, day)
        out.append({'kind': kind, 'label': label, 'value': value.quantize(Decimal('1')) if value == value.to_integral() else value.normalize()})
    return out


def _clean_value(text):
    try:
        v = Decimal((text or '').replace(',', '').strip())
    except InvalidOperation:
        return None
    return v.quantize(Decimal('0.01')) if 0 < v <= MAX_VALUE else None


@company_owner_required
def statutory_rules(request):
    if request.method == 'POST':
        act = request.POST.get('act', '')
        if act == 'add':
            kind = request.POST.get('kind', '')
            value = _clean_value(request.POST.get('value'))
            try:
                day = datetime.date.fromisoformat(request.POST.get('effective_from', ''))
            except ValueError:
                day = None
            if kind not in dict(StatutoryRule.KINDS):
                messages.error(request, 'Choose which rate or limit you are changing.')
            elif day is None:
                messages.error(request, 'Enter the date the new limit starts from.')
            elif value is None:
                messages.error(request, 'Enter the limit as a positive amount.')
            else:
                row, created = StatutoryRule.objects.update_or_create(kind=kind, effective_from=day, defaults={'value': value, 'note': (request.POST.get('note') or '').strip()[:200]})
                log_action(request, 'CREATE' if created else 'UPDATE', row, details=f'Statutory rate: {row}')
                messages.success(request, f'Saved. From {day:%d %b %Y} the value is {value:,.2f}.')
        elif act == 'delete':
            row = StatutoryRule.objects.filter(pk=request.POST.get('pk') or 0).first()
            if row is None:
                messages.error(request, 'That entry was not found.')
            else:
                log_action(request, 'DELETE', row, details=f'Statutory rate removed: {row}')
                row.delete()
                messages.success(request, 'Removed. The earlier limit applies again.')
        return redirect('statutory_rules')
    sections = []
    for kind, label in StatutoryRule.KINDS:
        saved = {r.effective_from: r for r in StatutoryRule.objects.filter(kind=kind)}
        built_in = dict(defaults_for(kind))
        rows = [{'day': d, 'value': v, 'row': saved.get(d), 'source': 'Saved by you' if d in saved else 'Built in'} for d, v in table_for(kind)]
        sections.append({'kind': kind, 'label': label, 'rows': rows, 'built_in': built_in})
    return render(request, 'statutory_rules/rules.html', {'sections': sections, 'kinds': StatutoryRule.KINDS, 'today': datetime.date.today()})


urlpatterns = [path('settings/statutory-rates/', statutory_rules, name='statutory_rules')]
