"""Public 'Take a tour' page: payroll-only guided tour with tabs and step pills (own content, no login)."""
from django.http import Http404
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import path


def T(head, rows, chip=''):
    return {'type': 'table', 'head': head, 'rows': rows, 'chip': chip}


def S(items):
    return {'type': 'steps', 'items': items}


def F(fields, button):
    return {'type': 'form', 'fields': fields, 'button': button}


def K(kpis, bars):
    return {'type': 'kpi', 'kpis': kpis, 'bars': bars}


def P(title, amount, lines):
    return {'type': 'phone', 'title': title, 'amount': amount, 'lines': lines}


def I(title, text, screen, name=''):
    return {'title': title, 'text': text, 'screen': screen, 'name': name or title}


TABS = [
    {'id': 'setup', 'name': 'Payroll Setup', 'heading': 'Employee & Payroll Setup', 'items': [
        I('Employee Master', 'Keep every employee in one place: personal, job, bank and statutory details, with a bulk import from Excel.',
          T(['Code', 'Name', 'Department', 'Status'], [['EMP-001', 'Sample Employee A', 'Detailing', 'Active'], ['EMP-002', 'Sample Employee B', 'Accounts', 'Active'], ['EMP-003', 'Sample Employee C', 'HR', 'Active']], 'Import from Excel')),
        I('Salary Structure', 'Set basic, HRA, conveyance and special allowance once per employee. The same structure is used for every payroll month.',
          F([['Employee', 'EMP-001'], ['Basic', '20,000'], ['HRA', '8,000'], ['Special allowance', '5,000']], 'Save structure')),
        I('Pay Components', 'Define the earnings and deductions your company uses, so salary structures stay consistent.',
          T(['Component', 'Type', 'Status'], [['Basic', 'Earning', 'Active'], ['House rent allowance', 'Earning', 'Active'], ['Provident fund', 'Deduction', 'Active'], ['Professional tax', 'Deduction', 'Active']], 'Company-wide')),
        I('Salary Revisions', 'Record a hike with its effective date. Earlier months keep the old salary and new months use the revised one.',
          T(['Effective from', 'Gross', 'Note'], [['01 Apr 2026', '30,000', 'Opening'], ['01 Oct 2026', '34,600', 'Revision']], 'History kept')),
        I('Loans & Advances', 'Create a loan or advance with the amount, the months and the EMI. The EMI is recovered from salary automatically.',
          T(['Loan', 'EMI', 'Balance'], [['LN-2026-001', '5,000', '25,000'], ['ADV-002', '2,500', '10,000']], 'Active')),
    ]},
    {'id': 'attendance', 'name': 'Attendance', 'heading': 'Attendance & Shifts', 'items': [
        I('Shift Setup', 'Create day and night shifts with timings and an optional shift allowance per day or per month.',
          F([['Shift', 'Night'], ['Timing', '22:00 - 06:00'], ['Allowance', '250 per day']], 'Save shift')),
        I('Shift Assignment', 'Assign a shift to many employees at once from an effective date. Assigned employees get a notification.',
          F([['Shift', 'Night'], ['Effective from', '15 Dec 2026'], ['Employees', '12 ticked']], 'Assign to ticked employees')),
        I('Daily Attendance', 'Mark or correct present, absent, half day and weekly off on a month calendar.', {'type': 'cal'}),
        I('Attendance Import', 'Upload punches from a CSV or Excel file and review what will change before anything is saved.',
          T(['Employee', 'Date', 'Status'], [['EMP-001', '01 Dec', 'P'], ['EMP-002', '01 Dec', 'A'], ['EMP-003', '01 Dec', 'HD']], 'Preview')),
        I('Monthly Attendance', 'See present days, absent days, weekly offs and paid days for each employee before salary is processed.',
          T(['Employee', 'Present', 'Absent', 'Paid days'], [['EMP-001', '21', '0', '30'], ['EMP-002', '20', '1', '29'], ['EMP-003', '19', '2', '28']], 'Ready for payroll')),
        I('Shift Allowance Review', 'Review the expected allowance for each employee for the month. It flows into payroll as its own line.',
          T(['Employee', 'Days', 'Allowance'], [['EMP-004', '22', '5,500'], ['EMP-005', '20', '5,000']], 'Reviewed')),
    ]},
    {'id': 'leave', 'name': 'Leave', 'heading': 'Leave Management', 'items': [
        I('Leave Types', 'Set up the leave types your policy uses, such as casual, sick and earned leave.',
          T(['Leave type', 'Per year', 'Carry forward'], [['Casual leave', '12', 'No'], ['Sick leave', '6', 'No'], ['Earned leave', '15', 'Yes']], 'Policy')),
        I('Leave Request', 'Employees apply for leave from their own login, with dates and a reason.',
          S([['Apply for leave', 'Done'], ['Manager review', 'Pending'], ['Balance updated', '']])),
        I('Approve or Reject', 'Approvers decide each request. The employee is notified and the balance updates after the decision.',
          T(['Employee', 'Dates', 'Decision'], [['EMP-002', '18-19 Dec', 'Approved'], ['EMP-006', '22 Dec', 'Pending']], 'Notifies employee')),
        I('Employees on Leave', 'See who is on leave today and this month, so attendance and payroll stay in step.',
          T(['Employee', 'Leave', 'Days'], [['EMP-002', 'Casual', '2'], ['EMP-007', 'Sick', '1']], 'This month')),
    ]},
    {'id': 'processing', 'name': 'Pay Processing', 'heading': 'Pay Processing', 'items': [
        I('Payroll Preview', 'Pick the month and see every employee gross, deductions and net first. Nothing is saved until you create the run.',
          T(['Employee', 'Gross', 'Net'], [['EMP-001', '30,000', '29,200'], ['EMP-002', '30,000', '29,280'], ['EMP-003', '30,000', '27,600']], 'Preview only')),
        I('Create and Validate', 'Create the payroll run and run the checks. Problems are listed so you can fix them before approval.',
          S([['Create payroll run', 'Done'], ['Validate', 'Done'], ['Approve', 'Pending'], ['Release', '']])),
        I('Approval', 'The owner approves the run. Approved figures are kept, and a correction becomes a new version with a reason.',
          K([['Employees', '118'], ['Total gross', '31.9L'], ['Net pay', '29.3L']], [48, 62, 55, 74, 68, 88])),
        I('Release and Payslips', 'Release the run and publish payslips so employees can see them. Publishing is a separate, deliberate step.',
          P('Payslip - Nov 2026', '29,200', ['Earnings', 'Deductions', 'Net pay in words'])),
        I('Arrears', 'Pay the difference for earlier months after a salary revision, as a separate line in the run.',
          T(['Employee', 'Months', 'Arrears'], [['EMP-001', 'Oct - Nov', '9,200']], 'Added to run')),
    ]},
    {'id': 'benefits', 'name': 'Benefits', 'heading': 'Benefits & Recoveries', 'items': [
        I('Reimbursements', 'Employees submit claims with a receipt. Approvers decide, and approved claims are added to the month salary.',
          S([['Claim submitted', 'Done'], ['Receipt checked', 'Done'], ['Approved', 'Pending'], ['Paid with salary', '']])),
        I('Loan Recovery', 'Active loans are recovered month by month, and the last EMI is capped at the balance.',
          T(['Month', 'EMI', 'Balance'], [['Oct 2026', '5,000', '30,000'], ['Nov 2026', '5,000', '25,000'], ['Dec 2026', '5,000', '20,000']], 'Auto deduction')),
        I('Employee Insurance', 'Keep insurance details for each employee so they are ready with the payroll records.',
          F([['Employee', 'EMP-001'], ['Policy', 'Group health'], ['Cover', '3,00,000']], 'Save insurance')),
    ]},
    {'id': 'tax', 'name': 'Tax & Compliance', 'heading': 'Tax & Compliance', 'items': [
        I('Statutory Rules', 'Set PF, ESI and professional tax rules once in the company settings.',
          F([['PF rate', '12%'], ['ESI', 'Enabled'], ['Professional tax', 'State slabs']], 'Save rules')),
        I('Deductions in Every Line', 'Each payroll line shows PF, ESI, professional tax and TDS next to gross and net.',
          T(['Employee', 'PF', 'ESI', 'PT'], [['EMP-001', '1,800', '0', '200'], ['EMP-002', '1,800', '0', '200']], 'Checked')),
        I('Investment Declarations', 'Employees declare investments and upload proof. HR reviews them for the income tax calculation.',
          T(['Employee', 'Section', 'Status'], [['EMP-001', '80C', 'Proof uploaded'], ['EMP-002', '80D', 'Pending']], 'HR review')),
        I('Form 16 and Tax Documents', 'Prepare employee tax documents from the same payroll figures and let employees download them.',
          K([['Documents', '118'], ['Ready', '110'], ['Pending', '8']], [60, 64, 62, 70, 72, 75])),
    ]},
    {'id': 'settlement', 'name': 'Settlement & Payments', 'heading': 'Settlement & Bank Payments', 'items': [
        I('Full and Final Settlement', 'Work out the last pay, leave encashment and recoveries when an employee leaves.',
          T(['Item', 'Amount'], [['Last month salary', '18,400'], ['Leave encashment', '6,000'], ['Loan recovery', '-5,000'], ['Net settlement', '19,400']], 'Draft')),
        I('Bank Payment Batch', 'Create a payment batch from the released run and get it approved before any file is made.',
          S([['Validated', 'Done'], ['Approved', 'Done'], ['File ready', 'Pending'], ['Reconciled', '']])),
        I('Bank File and Reconciliation', 'Download the bank file, upload it to your bank portal, then bring the result back to reconcile.',
          T(['Batch', 'Amount', 'Status'], [['BATCH-001', '29,27,187', 'File ready']], 'Open')),
    ]},
    {'id': 'reports', 'name': 'Reports', 'heading': 'Reports & Exports', 'items': [
        I('Payroll Reports', 'Month-wise payroll summaries and analytics, with exports to Excel and CSV.',
          T(['Month', 'Employees', 'Net pay'], [['Oct 2026', '116', '28.9L'], ['Nov 2026', '118', '29.3L']], 'Export')),
        I('Payroll Cost', 'See the total cost of payroll including employer contributions, by month.',
          K([['Gross', '31.9L'], ['Employer PF', '2.1L'], ['Total cost', '34.0L']], [52, 58, 61, 66, 70, 74])),
        I('Payslip History', 'Find and download any payslip as a PDF, for one employee or in bulk.',
          T(['Employee', 'Month', 'File'], [['EMP-001', 'Nov 2026', 'PDF'], ['EMP-001', 'Oct 2026', 'PDF']], 'Download')),
        I('Audit Trail', 'Every important change records who did it and when.',
          T(['Action', 'By', 'When'], [['Payroll approved', 'Owner', '14 Dec'], ['Loan approved', 'Owner', '13 Dec']], 'Logged')),
    ]},
    {'id': 'dashboards', 'name': 'Dashboards', 'heading': 'Dashboards & Self-Service', 'items': [
        I('Owner Dashboard', 'Headcount, pending approvals and this month payroll at a glance.',
          K([['Employees', '118'], ['Pending', '3'], ['New joiners', '4']], [40, 55, 50, 68, 72, 80])),
        I('Employee Self-Service', 'Employees see payslips, leave, attendance and their profile on phone or desktop.',
          P('My payslip', '29,200', ['Payslips', 'Apply for leave', 'My attendance'])),
        I('Notifications', 'Employees and approvers are told about payslips, shift changes and decisions without calling HR.',
          T(['Notice', 'When'], [['Payslip published', 'Today'], ['Shift assigned', 'Yesterday']], 'New')),
        I('Roles and Access', 'Platform admin, company owner, payroll admin and employee each see only what they should.',
          T(['Role', 'Can'], [['Owner', 'Approve payroll'], ['Payroll admin', 'Prepare payroll'], ['Employee', 'View own data']], 'Role-based')),
    ]},
]

TABS += [
    {'id': 'company', 'name': 'Organisation Setup', 'heading': 'Organisation & Payroll Configuration', 'items': [
        I('Company Profile', 'Keep the legal name, PAN, PF and ESI registration numbers and the payslip logo in one place. They print on every payslip.',
          F([['Company name', 'Sample Company Pvt Ltd'], ['PAN', 'AAAAA0000A'], ['PF code', 'SAMPLE/00001'], ['ESI code', '00000000000000001']], 'Save profile')),
        I('Branch Master', 'Add each branch with its city so reports and costs can be split branch by branch.',
          T(['Branch', 'City', 'Employees'], [['Head Office', 'City A', '82'], ['Branch 1', 'City B', '41'], ['Branch 2', 'City C', '27']], 'Active')),
        I('Departments and Cost Centres', 'Create departments, designations, cost centres and projects once. Employees pick from these lists.',
          T(['Department', 'Cost centre', 'Employees'], [['Detailing', 'CC-101', '96'], ['Accounts', 'CC-201', '8'], ['HR', 'CC-301', '5']], 'Master list')),
        I('Financial Year and Payroll Calendar', 'Set the financial year and the pay cycle, with the attendance cut-off and pay date for each month.',
          T(['Month', 'Cut-off', 'Pay date'], [['Oct 2026', '25 Oct', '01 Nov'], ['Nov 2026', '25 Nov', '01 Dec'], ['Dec 2026', '25 Dec', '01 Jan']], 'FY 2026-27')),
        I('Statutory Rates', 'PF, ESI and professional tax rates are dated rows. When the law changes you add a new row, nothing else changes.',
          T(['Rate', 'Value', 'Effective from'], [['PF employee', '12%', '01 Apr 2025'], ['ESI employee', '0.75%', '01 Apr 2025'], ['PF wage ceiling', '15,000', '01 Apr 2025']], 'Dated')),
    ]},
    {'id': 'salary', 'name': 'Salary Structure', 'heading': 'Salary Structure & CTC', 'items': [
        I('Structure Templates', 'Build a template once, such as Staff or Manager, and apply it to many employees.',
          T(['Template', 'Basic', 'HRA', 'Special'], [['Staff', '50%', '20%', 'Balance'], ['Manager', '45%', '20%', 'Balance']], 'Reusable')),
        I('CTC Breakup', 'Enter the annual CTC and see the monthly breakup, employer contribution and take-home worked out for you.',
          K([['Annual CTC', '4,20,000'], ['Monthly gross', '33,000'], ['Employer PF', '1,800']], [90, 60, 45, 30, 20])),
        I('Gross, Employer and Net Estimate', 'Check gross salary, employer contributions and the estimated net salary before the first payroll.',
          T(['Item', 'Monthly', 'Annual'], [['Gross salary', '33,000', '3,96,000'], ['Employer PF', '1,800', '21,600'], ['Net estimate', '29,200', '3,50,400']], 'Estimate')),
        I('Increment Management', 'Plan an increment for one employee or a group, with the date it starts.',
          T(['Employee', 'Old gross', 'New gross', 'From'], [['EMP-001', '30,000', '33,000', '01 Apr'], ['EMP-002', '28,000', '30,800', '01 Apr']], 'Planned')),
        I('Salary Structure History', 'Every revision stays on record with its effective date, so old months are never rewritten.',
          T(['Effective from', 'Gross', 'Note'], [['01 Apr 2025', '28,000', 'Opening'], ['01 Apr 2026', '30,800', 'Increment']], 'History kept')),
    ]},
    {'id': 'accounting', 'name': 'Accounting', 'heading': 'Accounting Integration', 'items': [
        I('Salary Expense Journal', 'After payroll is approved, the salary journal is prepared for you, ready to post in your accounts.',
          T(['Account', 'Debit', 'Credit'], [['Salary expense', '10,00,000', ''], ['Salary payable', '', '8,70,000'], ['PF payable', '', '1,30,000']], 'Balanced')),
        I('Ledger Mapping', 'Map each pay item and statutory liability to the right ledger once. Every journal then uses the same mapping.',
          T(['Pay item', 'Ledger'], [['Basic', 'Salary expense'], ['PF employee', 'PF payable'], ['Professional tax', 'PT payable']], 'Mapped')),
        I('Branch-wise Cost Allocation', 'Split the salary cost by branch, department or project for management reports.',
          T(['Branch', 'Cost', 'Share'], [['Head Office', '5,40,000', '54%'], ['Branch 1', '2,80,000', '28%'], ['Branch 2', '1,80,000', '18%']], 'Month cost')),
        I('Employee Ledgers', 'See each employee ledger with salary, recoveries and payments, so loans and advances tie to the books.',
          T(['Date', 'Entry', 'Amount'], [['01 Dec', 'Salary payable', '29,200'], ['01 Dec', 'Loan recovery', '-2,500']], 'Ledger')),
        I('Export and Reconciliation', 'Export the entries for your accounting software and tick them off against what was posted.',
          S([['Journal prepared', 'Done'], ['Exported to accounts', 'Done'], ['Reconciled with books', 'Pending']])),
    ]},
    {'id': 'integrations', 'name': 'Integrations', 'heading': 'Integrations & Data Import', 'items': [
        I('Employee and Attendance Import', 'Bring employees, attendance, leave and joining or exit updates in from Excel or CSV, with a check before saving.',
          T(['File', 'Rows', 'Result'], [['employees.xlsx', '120', 'Ready'], ['attendance.csv', '3,600', 'Ready'], ['leave.csv', '48', '2 to fix']], 'Preview first')),
        I('Biometric Integration', 'Connect a biometric machine so punches reach attendance without typing.',
          S([['Device registered', 'Done'], ['Punches received today', 'Done'], ['Unmatched IDs to review', 'Pending']])),
        I('Bank Integration', 'Prepare the salary payment file for your bank and track the status of each payment.',
          S([['Payment file prepared', 'Done'], ['Approved by owner', 'Done'], ['Bank status updated', 'Pending']])),
        I('Email Integration', 'Payslips and notices go out from your company sender address, with the delivery status shown.',
          F([['Sender name', 'Sample Company HR'], ['Reply to', 'hr@samplecompany.example'], ['Status', 'Connected']], 'Send test email')),
        I('CSV, Excel and API Access', 'Export data as CSV, Excel or PDF, and connect other systems through secure access.',
          T(['Export', 'Format'], [['Payroll register', 'Excel'], ['Bank file', 'CSV'], ['Payslips', 'PDF']], 'Available')),
    ]},
    {'id': 'admin', 'name': 'Security & Admin', 'heading': 'Users, Security & Automation', 'items': [
        I('User Accounts', 'Create logins for payroll staff and employees. Each user belongs to one company.',
          T(['User', 'Role', 'Status'], [['owner.sample', 'Owner', 'Active'], ['payroll.sample', 'Payroll admin', 'Active'], ['emp.sample', 'Employee', 'Active']], 'Company users')),
        I('Role-Based Access', 'Each role opens only its own pages, and the server checks it again, not only the menu.',
          T(['Role', 'Can'], [['Owner', 'Approve payroll'], ['Payroll admin', 'Prepare payroll'], ['Employee', 'View own data']], 'Enforced')),
        I('Notifications and Announcements', 'Send an announcement to everyone and see alerts for payslips, approvals and shift changes.',
          T(['Notice', 'When'], [['Holiday list published', 'Today'], ['Payroll approved', 'Yesterday']], 'Sent')),
        I('Grievances and Requests', 'Employees raise a grievance or request and see its status. The company replies in one place.',
          T(['Request', 'Status'], [['Salary query', 'Open'], ['Bank change', 'Resolved']], 'Tracked')),
    ]},
]
_ORDER = ['company', 'setup', 'salary', 'attendance', 'leave', 'processing', 'benefits', 'tax', 'settlement', 'accounting', 'reports', 'integrations', 'dashboards', 'admin']
TABS.sort(key=lambda t: _ORDER.index(t['id']))

OVERVIEW = {
    'setup': ('Set up once. Reuse every month.', 'Employee master, salary structures, pay components, revisions with effective dates, loans and advances, all in one place.'),
    'attendance': ('Shifts and attendance that feed pay.', 'Create and assign shifts, import punches, correct the month calendar and review shift allowance before payroll.'),
    'leave': ('Leave without the paperwork.', 'Leave types, requests from employees, approvals and a clear view of who is away.'),
    'processing': ('Preview, validate, approve, release.', 'Check every employee first, then create the run, approve it, release it and publish payslips in order.'),
    'benefits': ('Claims and recoveries, handled.', 'Reimbursement claims with receipts, loan and advance recovery, and employee insurance details.'),
    'tax': ('PF, ESI, PT and TDS, worked out.', 'Statutory rules, deductions on every line, investment declarations and tax documents.'),
    'settlement': ('From last pay to bank file.', 'Full and final settlement, approved payment batches, bank files and reconciliation.'),
    'reports': ('Reports you can trust to tie out.', 'Payroll summaries, cost reports, payslip history, exports and a full audit trail.'),
    'company': ('Your organisation, configured once.', 'Company profile, branches, departments, cost centres, financial year, payroll calendar and dated statutory rates.'),
    'salary': ('CTC to take-home, worked out.', 'Structure templates, CTC breakup, employer cost, net estimate, increments and full salary history.'),
    'accounting': ('Payroll that posts to your books.', 'Salary journals, ledger mapping, branch-wise cost, employee ledgers and reconciliation.'),
    'integrations': ('Bring your data in. Send it out.', 'Excel and CSV imports, biometric punches, bank files, email delivery and exports.'),
    'admin': ('The right access for every user.', 'User accounts, role-based access, notifications, announcements and employee requests.'),
    'dashboards': ('One view for owners and employees.', 'Owner dashboard, employee self-service on phone or desktop, notifications and role-based access.'),
}
for _t in TABS:
    _t['headline'], _t['summary'] = OVERVIEW[_t['id']]


# Real screenshots of the app (sample data), stored as static/tour/<tab>-<n>.webp. Steps without one use the drawn screen.
SHOTS = set('attendance-1 attendance-2 attendance-3 attendance-4 attendance-5 benefits-0 benefits-1 benefits-2 dashboards-0 dashboards-1 dashboards-2 dashboards-3 leave-0 leave-1 leave-3 processing-0 processing-1 processing-2 processing-3 reports-2 setup-0 setup-1 setup-2 setup-3 setup-4 tax-0 tax-1 tax-2 tax-3'.split())


def _tabs():
    out = []
    for t in TABS:
        t2 = dict(t)
        t2['items'] = []
        for i, it in enumerate(t['items']):
            it2 = dict(it)
            if '%s-%d' % (t['id'], i) in SHOTS:
                it2['img'] = static('tour/%s-%d.webp' % (t['id'], i))
            t2['items'].append(it2)
        out.append(t2)
    return out


def product_tour(request):
    return render(request, 'public/product_tour.html', {'tabs': _tabs(), 'cards': _tabs(), 'focus': None})


def product_tour_detail(request, tab_id):
    tabs = _tabs()
    focus = next((t for t in tabs if t['id'] == tab_id), None)
    if focus is None:
        raise Http404('No such tour')
    others = [t for t in tabs if t['id'] != tab_id]
    return render(request, 'public/product_tour.html', {'tabs': [focus], 'cards': others, 'focus': focus, 'all_tabs': tabs})


urlpatterns = [
    path('tour/', product_tour, name='product_tour'),
    path('tour/<slug:tab_id>/', product_tour_detail, name='product_tour_detail'),
]
