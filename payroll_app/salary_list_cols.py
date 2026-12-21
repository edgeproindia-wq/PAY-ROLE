"""Salary Structure list: the same columns as the Salary Sheet (Gross, Basic, HRA, Other Allowance, PF, PT, Net Salary, Total CTC).
Figures are a full-month estimate from the saved structure (no leaves, no TDS)."""
from decimal import Decimal

D = Decimal


def annotate(structures, company):
    """Put an `sx` dict on every structure of the page."""
    from .salary_calc import q, rates
    from .payroll_extras import professional_tax_for
    r = rates(company)
    for s in structures:
        gross, basic = s.gross_salary, s.basic
        pf_ee = q(min(basic, r['pf_ceiling']) * r['ee_pf'] / 100)
        pf_er = q(min(basic, r['pf_ceiling']) * r['er_pf'] / 100)
        esi_ee = q(gross * r['ee_esi'] / 100) if gross <= r['esi_limit'] else D('0')
        esi_er = q(gross * r['er_esi'] / 100) if gross <= r['esi_limit'] else D('0')
        try:
            pt = q(professional_tax_for(company, gross, None))
        except Exception:
            pt = D('0')
        s.sx = {'other': s.conveyance + s.special_allowance, 'pf_ee': pf_ee, 'pf_er': pf_er, 'pt': pt,
                'net': gross - pf_ee - esi_ee - pt, 'ctc': gross + pf_er + esi_er}
    return structures
