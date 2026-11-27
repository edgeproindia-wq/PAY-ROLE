"""Settings > Statutory Rates. PF wage ceiling and ESI gross limit, each with the day it starts.

The built-in values stay in payroll_engine.py as the starting table. A row added here either adds a new start day or
replaces the built-in value for the same day, so nothing changes until someone adds a row.
"""
import datetime
from decimal import Decimal, InvalidOperation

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


def defaults_for(kind):
    return pf_defaults() if kind == 'PF_CEILING' else list(ESI_DEFAULTS)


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
                messages.error(request, 'Choose which limit you are changing.')
            elif day is None:
                messages.error(request, 'Enter the date the new limit starts from.')
            elif value is None:
                messages.error(request, 'Enter the limit as a positive amount.')
            else:
                row, created = StatutoryRule.objects.update_or_create(kind=kind, effective_from=day, defaults={'value': value, 'note': (request.POST.get('note') or '').strip()[:200]})
                log_action(request, 'CREATE' if created else 'UPDATE', row, details=f'Statutory rate: {row}')
                messages.success(request, f'Saved. From {day:%d %b %Y} the limit is Rs {value:,.2f}.')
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
