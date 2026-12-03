"""CTC -> salary breakup. Pure calculation, no pages.

How a monthly CTC is split:
  1. Basic is worked out first (from the CTC, a fixed amount or a formula).
  2. Employer contributions are taken off the CTC: employer PF (on Basic, up to the PF wage ceiling), employer ESI
     (only while the gross is within the ESI limit) and any custom employer contribution (e.g. gratuity).
  3. Variable pay targets (not paid every month) are taken off too.
  4. What is left is the monthly Gross. The other earnings are worked out from Basic / Gross / formulas,
     and the line marked "Balance" (usually Special Allowance) takes whatever is left of the Gross.
"""
import ast
import datetime
import operator
import re
from decimal import Decimal, ROUND_HALF_UP

D = Decimal
CODE_RE = re.compile(r'^[A-Z][A-Z0-9_]{0,19}$')
STRUCTURE_FIELDS = {'BASIC': 'basic', 'HRA': 'hra', 'CONVEYANCE': 'conveyance', 'SPECIAL': 'special_allowance'}
DEFAULT_ER_PF, DEFAULT_ER_ESI = D('12'), D('3.25')


def q(x):
    return D(x).quantize(D('0.01'), rounding=ROUND_HALF_UP)


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def safe_eval(expr, names):
    """Evaluate + - * / ( ) with numbers and the given upper-case names. Anything else is an error (ValueError)."""
    try:
        tree = ast.parse((expr or '').strip(), mode='eval')
    except SyntaxError:
        raise ValueError('The formula is not valid.')

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return D(str(n.value))
        if isinstance(n, ast.Name):
            key = n.id.upper()
            if key not in names:
                raise ValueError(f'Unknown name {n.id} in the formula. Use a component code that is worked out before it.')
            return names[key]
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Div) and b == 0:
                raise ValueError('The formula divides by zero.')
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        raise ValueError('A formula can only use numbers, component codes and + - * / ( ).')

    return ev(tree)


def rates(company):
    """Employee and employer percentages, plus the PF wage ceiling and ESI limit in force today."""
    from .accounting_models import AccountingSettings
    from .models import CompanySettings
    from .payroll_engine import pf_ceiling_on
    from .statutory_rules import esi_limit_on
    today = datetime.date.today()
    cs = CompanySettings.objects.filter(company=company).first()
    acc = AccountingSettings.objects.filter(company=company).first()
    return {
        'ee_pf': D(cs.pf_percentage) if cs else D('12'), 'ee_esi': D(cs.esi_percentage) if cs else D('0.75'),
        'er_pf': D(acc.employer_pf_percent) if acc and acc.employer_pf_percent > 0 else DEFAULT_ER_PF,
        'er_esi': D(acc.employer_esi_percent) if acc and acc.employer_esi_percent > 0 else DEFAULT_ER_ESI,
        'pf_ceiling': D(pf_ceiling_on(today)), 'esi_limit': D(esi_limit_on(today)),
    }


def _er_pf(basic, r):
    return q(min(basic, r['pf_ceiling']) * r['er_pf'] / 100)


def employer_for_gross(gross, basic, r):
    """Employer PF and ESI on a known gross and basic."""
    esi = q(gross * r['er_esi'] / 100) if gross <= r['esi_limit'] else D('0')
    return _er_pf(basic, r), esi


def compute_breakup(company, lines, ctc_monthly):
    """lines: list of dicts {code, name, kind, nature, calc_type, value, formula, taxable}.
    Returns {'ok', 'errors', 'warnings', 'earnings', 'variable', 'employer', 'gross', 'ctc', 'basic', 'structure', 'extras'}."""
    r = rates(company)
    ctc = q(ctc_monthly)
    errors, warnings = [], []
    names = {'CTC': ctc}
    out = {'earnings': [], 'variable': [], 'employer': [], 'errors': errors, 'warnings': warnings, 'ctc': ctc, 'rates': r}

    def amount(line, extra_names, allow_gross=True):
        t, v = line['calc_type'], D(line['value'] or 0)
        if t == 'FIXED':
            return q(v)
        if t == 'PERCENT_CTC':
            return q(ctc * v / 100)
        if t == 'PERCENT_BASIC':
            return q(names['BASIC'] * v / 100)
        if t == 'PERCENT_GROSS':
            return q(names['GROSS'] * v / 100)
        if t == 'FORMULA':
            return q(safe_eval(line['formula'], extra_names))
        raise ValueError('This line cannot be worked out.')

    earn = [l for l in lines if l['kind'] == 'EARNING' and l['calc_type'] != 'AUTO']
    contrib = [l for l in lines if l['kind'] == 'EMPLOYER' and l['calc_type'] != 'AUTO']
    basic_line = next((l for l in earn if l['code'] == 'BASIC'), None)
    if basic_line is None:
        errors.append('The template needs a Basic line.')
        out.update(ok=False, gross=D('0'), basic=D('0'), structure={}, extras=[])
        return out
    if basic_line['calc_type'] in ('PERCENT_GROSS', 'BALANCE', 'PERCENT_BASIC'):
        errors.append('Basic must be a fixed amount, a % of CTC or a formula using CTC.')
        out.update(ok=False, gross=D('0'), basic=D('0'), structure={}, extras=[])
        return out
    try:
        basic = amount(basic_line, dict(names))
    except ValueError as e:
        errors.append(f'Basic: {e}')
        out.update(ok=False, gross=D('0'), basic=D('0'), structure={}, extras=[])
        return out
    names['BASIC'] = basic

    # employer contributions and variable targets come off the CTC before the gross is known
    fixed_off = D('0')
    for l in contrib + [l for l in earn if l.get('nature') == 'VARIABLE']:
        if l['calc_type'] in ('PERCENT_GROSS', 'BALANCE'):
            errors.append(f"{l['name']}: it is taken off the CTC before the Gross is known, so it cannot be a % of Gross or a balance.")
            continue
        try:
            a = amount(l, dict(names))
        except ValueError as e:
            errors.append(f"{l['name']}: {e}")
            continue
        fixed_off += a
        (out['employer'] if l['kind'] == 'EMPLOYER' else out['variable']).append({'code': l['code'], 'name': l['name'], 'amount': a})
    if errors:
        out.update(ok=False, gross=D('0'), basic=basic, structure={}, extras=[])
        return out

    er_pf = _er_pf(basic, r)
    g1 = ctc - fixed_off - er_pf
    esi_rate = r['er_esi'] / 100
    gross = q(g1 / (1 + esi_rate))
    if gross <= r['esi_limit']:
        er_esi = q(gross * esi_rate)
        gross = g1 - er_esi
    else:
        gross, er_esi = g1, D('0')
    gross = q(gross)
    out['employer'] = ([{'code': 'ER_PF', 'name': 'Employer PF', 'amount': er_pf}, {'code': 'ER_ESI', 'name': 'Employer ESI', 'amount': er_esi}]
                       + out['employer'])
    names['GROSS'] = gross
    if gross <= 0:
        errors.append('The CTC is too small: after employer contributions nothing is left for the salary.')
        out.update(ok=False, gross=gross, basic=basic, structure={}, extras=[])
        return out

    fixed_earn = [l for l in earn if l.get('nature') != 'VARIABLE']
    balance_line = next((l for l in fixed_earn if l['calc_type'] == 'BALANCE'), None)
    done, why = {}, {}
    pending = [l for l in fixed_earn if l['calc_type'] != 'BALANCE']
    for _pass in range(len(pending) + 1):            # a formula may use a component that comes later in the list
        progressed = False
        for l in list(pending):
            try:
                a = basic if l is basic_line else amount(l, dict(names))
            except ValueError as e:
                why[l['code']] = str(e)
                continue
            done[l['code']] = (l, a)
            names[l['code']] = a
            pending.remove(l)
            progressed = True
        if not pending or not progressed:
            break
    for l in pending:
        errors.append(f"{l['name']}: {why.get(l['code'], 'it could not be worked out.')}")
    if errors:
        out.update(ok=False, gross=gross, basic=basic, structure={}, extras=[])
        return out
    subtotal = sum((a for _l, a in done.values()), D('0'))
    if balance_line is not None:
        bal = q(gross - subtotal)
        if bal < 0:
            errors.append(f"The other earnings ({subtotal}) are more than the Gross ({gross}), so {balance_line['name']} would be negative. "
                          'Lower a component or raise the CTC.')
        done[balance_line['code']] = (balance_line, bal)
    elif q(subtotal) != gross:
        warnings.append(f'The earnings add up to {q(subtotal)} but the Gross is {gross}. Add a "Balance" line (usually Special Allowance) to use the difference.')
    ordered = sorted(done.values(), key=lambda t: (t[0].get('sort', 100), t[0]['code']))
    out['earnings'] = [{'code': l['code'], 'name': l['name'], 'amount': a, 'taxable': l.get('taxable', True)} for l, a in ordered]
    out['gross'] = q(sum((e['amount'] for e in out['earnings']), D('0')))
    out['basic'] = basic
    out['structure'] = {STRUCTURE_FIELDS[e['code']]: e['amount'] for e in out['earnings'] if e['code'] in STRUCTURE_FIELDS}
    for f in STRUCTURE_FIELDS.values():
        out['structure'].setdefault(f, D('0.00'))
    out['extras'] = [e for e in out['earnings'] if e['code'] not in STRUCTURE_FIELDS]
    out['ok'] = not errors
    for key in ('earnings', 'variable', 'employer'):
        for item in out[key]:
            item['annual'] = q(item['amount'] * 12)
    out['gross_annual'], out['ctc_annual'] = q(out['gross'] * 12), q(ctc * 12)
    return out


def employee_deduction_estimate(company, gross, basic, period=None):
    """Rough monthly employee deductions for a full month: PF, ESI, PT and TDS (no loans, no LOP)."""
    from .payroll_engine import monthly_tds
    from .payroll_extras import professional_tax_for
    r = rates(company)
    pf = q(min(basic, r['pf_ceiling']) * r['ee_pf'] / 100)
    esi = q(gross * r['ee_esi'] / 100) if gross <= r['esi_limit'] else D('0')
    try:
        pt = q(professional_tax_for(company, gross, period))
    except Exception:
        pt = D('0')
    tds = q(monthly_tds(gross * 12))
    return {'pf': pf, 'esi': esi, 'pt': pt, 'tds': tds, 'total': pf + esi + pt + tds}
