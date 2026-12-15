"""Public 'Take a tour' page: searchable interactive walkthroughs of Namma Payroll (no login, no external site)."""
from django.shortcuts import render
from django.urls import path

PRODUCTS = ['Payroll', 'Attendance', 'Self-service', 'Compliance', 'Payments', 'Security']


def _s(title, text, screen):
    return {'title': title, 'text': text, 'screen': screen}


TOURS = [
    {'id': 'payroll-run', 'product': 'Payroll', 'tag': 'Payroll - overview', 'title': 'Run the month with clear steps.',
     'summary': 'Preview every employee, create the run, validate, approve, release and publish payslips in order.',
     'steps': [
         _s('Preview before you create', 'Pick the month and see every employee gross, deductions and net first. Nothing is saved until you create the run.',
            {'type': 'table', 'head': ['Employee', 'Gross', 'Net'], 'rows': [['EMP-001', '30,000', '29,200'], ['EMP-002', '30,000', '29,280'], ['EMP-003', '30,000', '27,600']], 'chip': 'Ready'}),
         _s('Validate and approve', 'Checks run before approval. Approved figures are kept, and a correction becomes a new version with a reason.',
            {'type': 'steps', 'items': [['Create payroll run', 'Done'], ['Validate', 'Done'], ['Approve', 'Pending'], ['Release payments', ''], ['Lock the month', '']]}),
         _s('Release and publish payslips', 'Release the run, then publish payslips so employees can see them. Publishing is a separate, deliberate step.',
            {'type': 'kpi', 'kpis': [['Employees', '118'], ['Total gross', '31.9L'], ['Net pay', '29.3L']], 'bars': [48, 62, 55, 74, 68, 88]})]},
    {'id': 'salary-setup', 'product': 'Payroll', 'tag': 'Salary - setup', 'title': 'Set salaries once, reuse every month.',
     'summary': 'One salary structure per employee, revisions with effective dates, and loans and advances recovered automatically.',
     'steps': [
         _s('Salary structure', 'Basic, HRA, conveyance and special allowance are saved once and used for every payroll month.',
            {'type': 'form', 'fields': [['Employee', 'EMP-001'], ['Basic', '20,000'], ['HRA', '8,000'], ['Special allowance', '5,000']], 'button': 'Save structure'}),
         _s('Revisions with effective dates', 'A hike applies from its effective month. Earlier months keep the old salary.',
            {'type': 'table', 'head': ['Effective from', 'Gross', 'Note'], 'rows': [['01 Apr 2026', '30,000', 'Opening'], ['01 Oct 2026', '34,600', 'Revision']], 'chip': 'Active'}),
         _s('Loans and advances', 'The EMI is deducted each month once the loan is active, and stops when the balance is recovered.',
            {'type': 'table', 'head': ['Loan', 'EMI', 'Balance'], 'rows': [['LN-2026-001', '25,187', '25,000'], ['ADV-EMP-002', '5,000', '10,000']], 'chip': 'Active'})]},
    {'id': 'attendance-import', 'product': 'Attendance', 'tag': 'Attendance - import', 'title': 'Attendance that feeds pay.',
     'summary': 'Bring in punches from a file or a biometric sync, correct them, and let loss of pay flow into the payroll.',
     'steps': [
         _s('Import from a file', 'Upload a CSV or Excel file. You see what will be added or changed before anything is saved.',
            {'type': 'table', 'head': ['Employee', 'Date', 'Status'], 'rows': [['EMP-001', '01 Dec', 'P'], ['EMP-002', '01 Dec', 'A'], ['EMP-003', '01 Dec', 'HD']], 'chip': 'Preview'}),
         _s('Month at a glance', 'Present, absent, half day and weekly offs on one calendar, with corrections in a click.',
            {'type': 'cal'}),
         _s('Straight into payroll', 'Absent days become loss of pay in the payroll month, with no re-typing.',
            {'type': 'kpi', 'kpis': [['Present', '21'], ['Absent', '1'], ['LOP days', '1']], 'bars': [80, 85, 90, 70, 88, 92]})]},
    {'id': 'shifts-allowance', 'product': 'Attendance', 'tag': 'Shifts - allowance', 'title': 'Shifts and shift allowance.',
     'summary': 'Assign shifts in bulk, set an allowance per day or per month, and review it before payroll.',
     'steps': [
         _s('Assign shifts', 'Choose the shift, the effective date and the employees. Assigned employees are notified.',
            {'type': 'form', 'fields': [['Shift', 'Night (22:00 - 06:00)'], ['Effective from', '15 Dec 2026'], ['Allowance', '250 per day']], 'button': 'Assign to ticked employees'}),
         _s('Review the allowance', 'See each employee expected allowance for the month before you process payroll.',
            {'type': 'table', 'head': ['Employee', 'Days', 'Allowance'], 'rows': [['EMP-004', '22', '5,500'], ['EMP-005', '20', '5,000']], 'chip': 'Reviewed'}),
         _s('Paid as a separate line', 'The shift allowance appears as its own line in payroll and on the payslip.',
            {'type': 'phone', 'title': 'Payslip - sample', 'amount': '29,200', 'lines': ['Basic', 'Shift allowance', 'PF']})]},
    {'id': 'employee-portal', 'product': 'Self-service', 'tag': 'Employee self-service', 'title': 'A home page employees actually use.',
     'summary': 'Payslips, leave, attendance and profile in one place, on phone or desktop.',
     'steps': [
         _s('Payslips', 'Employees open and download their own payslip PDFs once they are published.',
            {'type': 'phone', 'title': 'Payslip - Nov 2026', 'amount': '29,200', 'lines': ['Earnings', 'Deductions', 'Net pay in words']}),
         _s('Apply for leave', 'Leave requests go to the approver, and the balance updates after the decision.',
            {'type': 'steps', 'items': [['Apply', 'Done'], ['Manager review', 'Pending'], ['Balance updated', '']]}),
         _s('Notifications', 'Employees hear about new payslips, shift changes and approvals without calling HR.',
            {'type': 'table', 'head': ['Notice', 'When'], 'rows': [['Payslip published', 'Today'], ['Shift assigned', 'Yesterday']], 'chip': 'New'})]},
    {'id': 'statutory-compliance', 'product': 'Compliance', 'tag': 'Compliance - statutory', 'title': 'PF, ESI, PT and TDS, worked out.',
     'summary': 'Statutory deductions are calculated in the payroll, and the reports tie back to every payslip.',
     'steps': [
         _s('Set the rules once', 'PF, ESI and professional tax settings live in the company configuration.',
            {'type': 'form', 'fields': [['PF rate', '12%'], ['ESI', 'Enabled'], ['Professional tax', 'Slabs set']], 'button': 'Save settings'}),
         _s('Deductions in every line', 'Each payroll line shows PF, ESI, PT and TDS next to gross and net.',
            {'type': 'table', 'head': ['Employee', 'PF', 'PT'], 'rows': [['EMP-001', '800', '200'], ['EMP-002', '720', '200']], 'chip': 'Checked'}),
         _s('Reports and Form 16', 'Statutory reports and employee tax documents are generated from the same figures.',
            {'type': 'kpi', 'kpis': [['PF payable', '1.2L'], ['ESI payable', '24K'], ['TDS', '58K']], 'bars': [60, 64, 62, 70, 72, 75]})]},
    {'id': 'bank-accounting', 'product': 'Payments', 'tag': 'Payments - bank and accounts', 'title': 'Bank files and accounting.',
     'summary': 'Approved payment batches, a bank file, reconciliation and salary journals.',
     'steps': [
         _s('Batch and approval', 'Create a payment batch from released payroll and get it approved before a file is made.',
            {'type': 'steps', 'items': [['Validated', 'Done'], ['Approved', 'Done'], ['File ready', 'Pending'], ['Reconciled', '']]}),
         _s('Bank file and reconciliation', 'Download the bank file, upload it to your bank portal, then bring the statement back to reconcile.',
            {'type': 'table', 'head': ['Batch', 'Amount', 'Status'], 'rows': [['BATCH-001', '29,27,187', 'File ready']], 'chip': 'Open'}),
         _s('Salary journals', 'Salary, payment and loan journals are posted with ledger names you control.',
            {'type': 'journal'})]},
    {'id': 'security-audit', 'product': 'Security', 'tag': 'Security - control', 'title': 'Control, approval and audit.',
     'summary': 'Roles, company data separation, admin approval for new companies and a full audit trail.',
     'steps': [
         _s('Roles', 'Platform admin, company owner, payroll admin and employee each see only what they should.',
            {'type': 'table', 'head': ['Role', 'Can'], 'rows': [['Owner', 'Run payroll'], ['Payroll admin', 'Prepare'], ['Employee', 'View own']], 'chip': 'Role-based'}),
         _s('New companies need approval', 'A company that registers cannot sign in until a platform admin approves it.',
            {'type': 'steps', 'items': [['Company registers', 'Done'], ['Admin approves', 'Pending'], ['Owner signs in', '']]}),
         _s('Audit trail', 'Every important change records who did it and when.',
            {'type': 'table', 'head': ['Action', 'By', 'When'], 'rows': [['Payroll approved', 'Owner', '14 Dec'], ['Loan approved', 'Owner', '13 Dec']], 'chip': 'Logged'})]},
]


def product_tour(request):
    return render(request, 'public/product_tour.html', {'tours': TOURS, 'products': PRODUCTS})


urlpatterns = [path('tour/', product_tour, name='product_tour')]
