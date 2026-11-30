# install_statutory_rates.ps1 - Settings > Statutory Rates: the PF wage ceiling and the ESI gross limit become dated settings (no longer fixed in the code), and payroll reads them.
# With no row saved, every payroll result is exactly the same as today. Existing employee, salary, attendance and payroll data is not touched; one new table is added.
# Run it from the payroll project folder. It installs, tests and commits on this PC; it pushes only if you type YES. Needs a clean working tree.
& {
$ErrorActionPreference = 'Continue'
$root = $PWD.Path
$enc = New-Object System.Text.UTF8Encoding($false)
if (-not (Test-Path "$root/manage.py") -or -not (Test-Path "$root/payroll_app/payroll_engine.py")) { "STOP: open PowerShell in the payroll project folder (the one with manage.py), then run this again."; return }
"Statutory Rates: PF ceiling and ESI limit as dated settings"
git fetch origin 2>&1 | Out-Null
$dirty = @(git status --porcelain --untracked-files=no)
if ($dirty.Count -gt 0) { "NOTHING WAS CHANGED: you have uncommitted edits to tracked files. Commit or undo them first:"; $dirty | ForEach-Object { "    $_" }; return }
$behind = [int](git rev-list --count HEAD..origin/main)
if ($behind -gt 0) { "NOTHING WAS CHANGED: this PC is $behind commit(s) behind GitHub. Run: git pull --ff-only   then run this again."; return }
$answer = Read-Host "Type YES (capital letters) to also push to GitHub at the end, or just press Enter to stop before pushing"
$push = ($answer.Trim() -ceq 'YES')
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$tmp = [IO.Path]::GetTempPath()
$work = Join-Path $tmp "statrates_$stamp"
New-Item -ItemType Directory -Path $work -Force | Out-Null
$files = [ordered]@{}
$files['patch_sr.py'] = @'
"""Adds Settings > Statutory Rates and makes payroll read the PF ceiling and ESI limit from it. Usage: python patch_sr.py <stamp> <workdir>   (run from the project folder)"""
import os, re, shutil, sys
stamp, work = sys.argv[1], sys.argv[2]
APP = 'payroll_app'
M, U, S, B, E = f'{APP}/models.py', f'{APP}/urls.py', f'{APP}/payroll_structure.py', f'{APP}/templates/base.html', f'{APP}/payroll_engine.py'
if os.path.exists(f'{APP}/statutory_rules.py'):
    print('ALREADY APPLIED: statutory_rules.py is already in the project.'); sys.exit(0)
def rd(p): return open(p, encoding='utf-8', newline='').read()
def fail(m): print('STOP: ' + m + ' Nothing was written.'); sys.exit(1)
for p in (M, U, S, B, E):
    if not os.path.exists(p): fail(f'{p} is missing, so this is not the expected project.')
new = {}
def append(path, text):
    t = new.get(path) if path in new else rd(path)
    nl = '\r\n' if '\r\n' in t else '\n'
    last = [l for l in t.split('\n') if l.strip()][-1]
    if last.startswith((' ', '\t')): fail(f'{path} does not end at the top level.')
    new[path] = t.rstrip() + nl + nl + text.replace('\n', nl) + nl
append(M, 'from . import statutory_rule_models  # noqa: E402,F401')
append(U, 'from . import statutory_rules as _sr  # noqa: E402\nurlpatterns += _sr.urlpatterns')
st = rd(S); nl = '\r\n' if '\r\n' in st else '\n'
a = '  Payroll Calendar|pay_cycles' + nl
if st.count(a) != 1: fail('payroll_structure.py: the Payroll Calendar line was not found exactly once.')
new[S] = st.replace(a, a + '  Statutory Rates (PF and ESI limits)|statutory_rules' + nl)
bt = rd(B); nlb = '\r\n' if '\r\n' in bt else '\n'
m = [x for x in re.finditer(r"^([ \t]*)\{% url 'pay_cycles' as (\w+) %\}[^\n\r]*Payroll Calendar[^\n\r]*\r?\n", bt, re.M)]
if len(m) != 1: fail(f'base.html: the Payroll Calendar menu line was found {len(m)} times (needed exactly 1).')
add = m[0].group(1) + "{% url 'statutory_rules' as u_sr1 %}{% if u_sr1 %}<a href=\"{{ u_sr1 }}\"><span class=\"tx\">Statutory Rates</span></a>{% endif %}" + nlb
new[B] = bt[:m[0].end()] + add + bt[m[0].end():]
et = rd(E); nle = '\r\n' if '\r\n' in et else '\n'
def swap(old, rep):
    global et
    old, rep = old.replace('\n', nle), rep.replace('\n', nle)
    if et.count(old) != 1: fail(f'payroll_engine.py: expected text was found {et.count(old)} times (needed exactly 1): {old.strip()[:70]}')
    et = et.replace(old, rep)
swap("def pf_ceiling_on(day):\n    ceiling = PF_WAGE_CEILINGS[0][1]\n    for first_day, value in PF_WAGE_CEILINGS:\n",
     "def _pf_table():\n    \"\"\"The built-in ceilings above plus any row saved in Settings > Statutory Rates.\"\"\"\n    from .statutory_rules import table_for\n    return table_for('PF_CEILING', PF_WAGE_CEILINGS)\n\n\ndef pf_ceiling_on(day):\n    table = _pf_table()\n    ceiling = table[0][1]\n    for first_day, value in table:\n")
swap("    cuts = [d for d, _ in PF_WAGE_CEILINGS if start < d <= end]\n", "    cuts = [d for d, _ in _pf_table() if start < d <= end]\n")
swap("    esi = q(earned_gross * esi_rate) if gross <= ESI_GROSS_LIMIT else Decimal('0.00')\n",
     "    from .statutory_rules import esi_limit_on\n    esi = q(earned_gross * esi_rate) if gross <= esi_limit_on(period[1] if period else datetime.date.today()) else Decimal('0.00')\n")
new[E] = et
# the old PF ceiling tests used a test class with no database; the ceiling now reads its table, so they need one
TP = f'{APP}/tests_pf_ceiling.py'
if os.path.exists(TP):
    tt = rd(TP)
    if tt.count('class CeilingTests(SimpleTestCase):') == 1:
        new[TP] = tt.replace('class CeilingTests(SimpleTestCase):', 'class CeilingTests(TestCase):')
    elif 'class CeilingTests(SimpleTestCase)' in tt: fail('tests_pf_ceiling.py has more than one CeilingTests class.')
os.makedirs('backups', exist_ok=True)
bk = f'backups/statutory_rates_{stamp}'
for p in new:
    os.makedirs(os.path.dirname(f'{bk}/{p}'), exist_ok=True); shutil.copy2(p, f'{bk}/{p}')
for p, t in new.items(): open(p, 'w', encoding='utf-8', newline='').write(t)
os.makedirs(f'{APP}/templates/statutory_rules', exist_ok=True)
for src, dst in (('statutory_rule_models.py', f'{APP}/statutory_rule_models.py'), ('statutory_rules.py', f'{APP}/statutory_rules.py'), ('rules.html', f'{APP}/templates/statutory_rules/rules.html'), ('tests_statutory_rules.py', f'{APP}/tests_statutory_rules.py')):
    shutil.copy2(os.path.join(work, src), dst)
print('Added Settings > Statutory Rates (/settings/statutory-rates/). Payroll now reads the PF wage ceiling and the ESI limit from it; with no rows saved, every result is exactly as before.')
print('Backup: ' + bk)
extra = [TP] if TP in new else []
print('CHANGED_FILES=' + ' '.join([M, U, S, B, E] + extra + [f'{APP}/statutory_rule_models.py', f'{APP}/statutory_rules.py', f'{APP}/templates/statutory_rules/rules.html', f'{APP}/tests_statutory_rules.py']))
'@
$files['statutory_rule_models.py'] = @'
"""Statutory limits that change by law, kept as dated rows so HR can add a new one without a code change."""
from django.db import models


class StatutoryRule(models.Model):
    KINDS = [('PF_CEILING', 'PF wage ceiling (Rs per month)'), ('ESI_LIMIT', 'ESI gross wage limit (Rs per month)')]
    kind = models.CharField(max_length=12, choices=KINDS)
    effective_from = models.DateField(help_text='The rule applies from this day.')
    value = models.DecimalField(max_digits=12, decimal_places=2)
    note = models.CharField(max_length=200, blank=True, help_text='For example the notification number.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['kind', 'effective_from']
        constraints = [models.UniqueConstraint(fields=['kind', 'effective_from'], name='unique_statutory_rule_day')]

    def __str__(self):
        return f'{self.get_kind_display()} from {self.effective_from}: {self.value}'
'@
$files['statutory_rules.py'] = @'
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
'@
$files['rules.html'] = @'
{% extends "base.html" %}
{% block title %}Statutory Rates{% endblock %}
{% block content %}{% include "features/_ui.html" %}
<div class="fx">
  <div class="fx-card"><h1>Statutory Rates</h1><div class="muted">PF wage ceiling and ESI gross limit, each from the day it starts. Payroll uses the limit in force for the month being processed, so past months keep their old limit. Built-in values are already correct today; add a row only when the law changes.</div></div>
  <div class="fx-card">
    <form method="post" class="fx-filters">{% csrf_token %}<input type="hidden" name="act" value="add">
      <label>Limit <select name="kind">{% for k, l in kinds %}<option value="{{ k }}">{{ l }}</option>{% endfor %}</select></label>
      <label>Starts from <input type="date" name="effective_from" required></label>
      <label>New amount (Rs) <input name="value" inputmode="decimal" required></label>
      <label>Note (optional) <input name="note" maxlength="200" placeholder="Notification number"></label>
      <button class="fx-btn" type="submit">Save</button>
    </form>
  </div>
  {% for s in sections %}
  <div class="fx-card fx-table"><h3>{{ s.label }}</h3>
    <table><tr><th>Starts from</th><th>Limit (Rs)</th><th>Source</th><th></th></tr>
      {% for r in s.rows %}<tr><td>{% if forloop.first %}Before and until the next row{% else %}{{ r.day|date:"d M Y" }}{% endif %}</td><td>{{ r.value }}</td><td>{{ r.source }}{% if r.row.note %} - {{ r.row.note }}{% endif %}</td>
        <td>{% if r.row %}<form method="post">{% csrf_token %}<input type="hidden" name="act" value="delete"><input type="hidden" name="pk" value="{{ r.row.pk }}"><button class="fx-btn danger" type="submit">Remove</button></form>{% endif %}</td></tr>{% endfor %}
    </table></div>
  {% endfor %}
</div>{% endblock %}
'@
$files['tests_statutory_rules.py'] = @'
import datetime
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from .payroll_engine import ESI_GROSS_LIMIT, PF_WAGE_CEILINGS, pf_ceiling_on, pf_wage_for_month
from .statutory_rule_models import StatutoryRule
from .statutory_rules import esi_limit_on, table_for
from .tests import make_company, make_user

DATE = datetime.date


class StatutoryRateTests(TestCase):
    def setUp(self):
        from .models import User
        role = [r[0] for r in User._meta.get_field('role').choices if 'OWNER' in r[0].upper() or 'COMPANY' in r[0].upper()][0]
        self.c = make_company('Acme')
        self.owner = make_user('own', role, self.c)
        self.client.force_login(self.owner)

    def test_nothing_changes_until_a_row_is_added(self):
        self.assertEqual(pf_ceiling_on(DATE(2026, 9, 16)), D('15000'))
        self.assertEqual(pf_ceiling_on(DATE(2026, 9, 17)), D('25000'))
        self.assertEqual(esi_limit_on(DATE(2026, 1, 1)), ESI_GROSS_LIMIT)
        self.assertEqual(table_for('PF_CEILING'), sorted(PF_WAGE_CEILINGS))

    def test_a_saved_pf_row_is_used_from_its_day_only(self):
        StatutoryRule.objects.create(kind='PF_CEILING', effective_from=DATE(2027, 4, 1), value=D('30000'))
        self.assertEqual(pf_ceiling_on(DATE(2027, 3, 31)), D('25000'))
        self.assertEqual(pf_ceiling_on(DATE(2027, 4, 1)), D('30000'))
        # a whole month from the new day uses the new ceiling; a month before it keeps the old one
        self.assertEqual(pf_wage_for_month(D('40000'), DATE(2027, 4, 1), DATE(2027, 4, 30)), D('30000'))
        self.assertEqual(pf_wage_for_month(D('40000'), DATE(2027, 3, 1), DATE(2027, 3, 31)), D('25000'))

    def test_a_saved_row_on_a_built_in_day_replaces_it(self):
        StatutoryRule.objects.create(kind='PF_CEILING', effective_from=DATE(2026, 9, 17), value=D('26000'))
        self.assertEqual(pf_ceiling_on(DATE(2026, 10, 1)), D('26000'))
        self.assertEqual(pf_ceiling_on(DATE(2026, 9, 16)), D('15000'))

    def test_saved_esi_limit_is_used(self):
        StatutoryRule.objects.create(kind='ESI_LIMIT', effective_from=DATE(2027, 1, 1), value=D('25000'))
        self.assertEqual(esi_limit_on(DATE(2026, 12, 31)), D('21000'))
        self.assertEqual(esi_limit_on(DATE(2027, 1, 1)), D('25000'))

    def test_page_opens_and_saves_and_removes(self):
        self.assertEqual(self.client.get(reverse('statutory_rules')).status_code, 200)
        r = self.client.post(reverse('statutory_rules'), {'act': 'add', 'kind': 'ESI_LIMIT', 'effective_from': '2027-01-01', 'value': '25,000', 'note': 'test'}, follow=True)
        self.assertContains(r, 'Saved.')
        row = StatutoryRule.objects.get()
        self.assertEqual(row.value, D('25000.00'))
        self.client.post(reverse('statutory_rules'), {'act': 'delete', 'pk': row.pk}, follow=True)
        self.assertEqual(StatutoryRule.objects.count(), 0)

    def test_bad_input_is_refused(self):
        for data in ({'kind': 'ESI_LIMIT', 'effective_from': 'x', 'value': '1'}, {'kind': 'ESI_LIMIT', 'effective_from': '2027-01-01', 'value': '-5'},
                     {'kind': 'ESI_LIMIT', 'effective_from': '2027-01-01', 'value': 'abc'}, {'kind': 'NOPE', 'effective_from': '2027-01-01', 'value': '5'}):
            self.client.post(reverse('statutory_rules'), dict(data, act='add'), follow=True)
        self.assertEqual(StatutoryRule.objects.count(), 0)

    def test_only_the_company_owner_can_open_it(self):
        self.client.logout()
        self.assertNotEqual(self.client.get(reverse('statutory_rules')).status_code, 200)
'@
foreach ($k in $files.Keys) { [IO.File]::WriteAllText((Join-Path $work $k), ($files[$k] + "`n"), $enc) }
$beforeMig = @(Get-ChildItem (Join-Path $root 'payroll_app/migrations') -Filter '*.py' | ForEach-Object { $_.Name })
$out = @(python (Join-Path $work 'patch_sr.py') $stamp $work 2>&1 | ForEach-Object { "$_" })
$code = $LASTEXITCODE
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
$out | Where-Object { $_ -notmatch '^CHANGED_FILES=' } | ForEach-Object { Write-Host $_ }
if ($code -ne 0) { "Stopped. Nothing was written."; return }
if (($out -join "`n") -match '(?m)^ALREADY APPLIED') { "Already installed. Nothing to do."; return }
$changed = @(($out | Where-Object { $_ -match '^CHANGED_FILES=' }) -replace '^CHANGED_FILES=', '' -split ' ' | Where-Object { $_ })
$trackedChanged = @($changed | Where-Object { git ls-files --error-unmatch -- $_ 2>$null })
$newFiles = @($changed | Where-Object { $trackedChanged -notcontains $_ })
function Undo-All { param($why)
    ""; "NOT COMMITTED: $why"
    git restore -- @($trackedChanged) 2>&1 | Out-Null
    foreach ($f in $newFiles) { Remove-Item (Join-Path $root $f) -Force -ErrorAction SilentlyContinue }
    $now = @(Get-ChildItem (Join-Path $root 'payroll_app/migrations') -Filter '*.py' | ForEach-Object { $_.Name })
    foreach ($m in $now) { if ($beforeMig -notcontains $m) { Remove-Item (Join-Path $root "payroll_app/migrations/$m") -Force -ErrorAction SilentlyContinue } }
    Remove-Item (Join-Path $root 'payroll_app/templates/statutory_rules') -Recurse -Force -ErrorAction SilentlyContinue
    "Everything this installer added has been removed again. Your project is as it was before."
}

# the one new database table
""; "Creating the database migration..."
$mk = @(python manage.py makemigrations payroll_app -n statutory_rules 2>&1 | ForEach-Object { "$_" })
$mk | ForEach-Object { "  $_" }
$newMig = @(Get-ChildItem (Join-Path $root 'payroll_app/migrations') -Filter '*.py' | Where-Object { $beforeMig -notcontains $_.Name })
if ($newMig.Count -ne 1) { Undo-All "expected exactly one new migration, found $($newMig.Count)."; return }
$migText = Get-Content $newMig[0].FullName -Raw
$ops = @([regex]::Matches($migText, 'migrations\.([A-Za-z]+)\('))
$opNames = @($ops | ForEach-Object { $_.Groups[1].Value })
$onlyOk = ($opNames.Count -gt 0) -and (@($opNames | Where-Object { $_ -ne 'CreateModel' -and $_ -ne 'AddConstraint' }).Count -eq 0) -and (@($opNames | Where-Object { $_ -eq 'CreateModel' }).Count -eq 1) -and ($migText -match 'name=[''"]StatutoryRule[''"]')
if (-not $onlyOk) { Undo-All "the migration would change more than the one new table ($($opNames -join ', ')). Send me this line."; return }
"  Migration $($newMig[0].Name): creates only the StatutoryRule table."
$changed += ("payroll_app/migrations/" + $newMig[0].Name)

# the tests, one file at a time
$modules = @('payroll_app.tests_statutory_rules', 'payroll_app.tests_pf_ceiling', 'payroll_app.tests_structure', 'payroll_app.tests_np_nav', 'payroll_app.tests_payroll_deductions', 'payroll_app.tests_e2e_payroll_flow')
foreach ($f in Get-ChildItem (Join-Path $root 'payroll_app') -Filter 'tests*.py') { if ($f.BaseName -match 'payroll|pf_|esi|statutory|compliance|nav|structure|salary|payslip') { $modules += ('payroll_app.' + $f.BaseName) } }
$modules = @($modules | Select-Object -Unique | Where-Object { Test-Path (Join-Path $root ('payroll_app/' + $_.Split('.')[-1] + '.py')) })
""; "Testing $($modules.Count) test files, one at a time. Please do not press Ctrl+C and do not close this window."
$allLog = Join-Path $tmp "statrates_all_$stamp.txt"
'' | Out-File $allLog -Encoding utf8
$bad = @()
$n = 0
foreach ($m in $modules) {
    $n++
    $t0 = Get-Date
    $ml = Join-Path $tmp ("statrates_mod_" + $m.Split('.')[-1] + "_$stamp.txt")
    python manage.py test $m 2>&1 | Out-File $ml -Encoding utf8
    $secs = [int]((Get-Date) - $t0).TotalSeconds
    $res = @(Select-String -Path $ml -Pattern '^(Ran |OK|FAILED)|^(FAIL|ERROR): ' | ForEach-Object { $_.Line })
    $ran = ($res | Where-Object { $_ -match '^Ran (\d+) test' } | Select-Object -First 1)
    $count = if ($ran -match '^Ran (\d+) test') { $Matches[1] } else { '?' }
    $okRun = (@($res | Where-Object { $_ -match '^OK' }).Count -gt 0) -and (@($res | Where-Object { $_ -match '^FAILED' }).Count -eq 0)
    if ($okRun) { "[{0,2}/{1}] OK     {2}   ({3} tests, {4}s)" -f $n, $modules.Count, $m, $count, $secs }
    else {
        $bad += $m
        $names = @($res | Where-Object { $_ -match '^(FAIL|ERROR): ' } | ForEach-Object { ($_ -replace '^(FAIL|ERROR): (\w+).*', '$2') })
        $why = if ($names.Count -eq 0) { 'the test file did not run (it could not be loaded)' } else { ($names -join ', ') }
        "[{0,2}/{1}] FAILED {2}   -> {3}" -f $n, $modules.Count, $m, $why
    }
    Get-Content $ml | Add-Content $allLog
}
if ($bad.Count -gt 0) { Undo-All "$($bad.Count) of $($modules.Count) test files had a failure: $($bad -join ', '). Send me the lines above that say FAILED, and the file $allLog"; return }
$drift = @(python manage.py makemigrations --check --dry-run 2>&1 | ForEach-Object { "$_" })
if ($LASTEXITCODE -ne 0) { Undo-All "the database model check found other unsaved model changes: $($drift -join ' ')"; return }
""; "All $($modules.Count) test files passed."
git add -- @($changed)
git commit -m "Statutory Rates: PF wage ceiling and ESI limit as dated settings read by payroll" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>" -m "Claude-Session: https://claude.ai/code/session_012DNxBSw8YiiRcGGDCeu8rH" 2>&1 | ForEach-Object { "$_" } | Where-Object { $_.Trim() } | ForEach-Object { "  $_" }
if ($LASTEXITCODE -ne 0) { "The commit did not work. Send me the lines above."; return }
if ($push) { git push origin HEAD 2>&1 | ForEach-Object { "$_" } | Where-Object { $_.Trim() -and $_ -notmatch 'RemoteException' } | ForEach-Object { "  $_" } } else { "Committed on this PC, not pushed. To publish it run:  git push origin HEAD" }
""; "DONE. Open Settings > Statutory Rates: you will see the built-in PF ceiling (15,000, then 25,000 from 17 Sep 2026) and the ESI limit (21,000). Add a row only when the law changes."
}
