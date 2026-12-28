from django.urls import path
from django.contrib.auth import views as auth_views
from . import credentials as _cred
from . import views
from .home_entry import home_entry as _home_entry
from .forms import LoginForm

urlpatterns = [
    # ---- Public / auth ----------------------------------------------------
    path('welcome/', views.landing, name='landing'),
    path('request-demo/', views.request_demo, name='request_demo'),
    path('register/', views.company_register, name='company_register'),
    path('login/', auth_views.LoginView.as_view(
        template_name='auth/login.html', authentication_form=LoginForm, redirect_authenticated_user=True,
    ), name='login'),
    path('verify-email/', views.verify_email, name='verify_email'),
    path('logout/', views.logout_view, name='logout'),
    path('post-login/', views.post_login_redirect, name='post_login_redirect'),
    path('password-reset/', auth_views.PasswordResetView.as_view(
        template_name='auth/password_reset.html',
        email_template_name='auth/password_reset_email.html',
        subject_template_name='auth/password_reset_subject.txt',
    ), name='password_reset'),
    path('password-reset/done/', auth_views.PasswordResetDoneView.as_view(
        template_name='auth/password_reset_done.html'), name='password_reset_done'),
    path('reset/<uidb64>/<token>/', _cred.ClearFlagResetConfirmView.as_view(), name='password_reset_confirm'),
    path('reset/done/', auth_views.PasswordResetCompleteView.as_view(
        template_name='auth/password_reset_complete.html'), name='password_reset_complete'),
    path('account/password-change/', _cred.ForcedPasswordChangeView.as_view(), name='password_change'),
    path('account/password-change/done/', auth_views.PasswordChangeDoneView.as_view(
        template_name='auth/password_change_done.html'), name='password_change_done'),

    # ---- Admin panel (platform ADMIN only) --------------------------------
    path('admin-panel/', views.admin_dashboard, name='admin_dashboard'),
    path('admin-panel/demo-requests/', views.admin_demo_requests, name='admin_demo_requests'),
    path('admin-panel/demo-requests/<int:pk>/decide/', views.admin_demo_request_decide, name='admin_demo_request_decide'),
    path('admin-panel/company-approvals/', views.admin_company_approvals, name='admin_company_approvals'),
    path('admin-panel/company-approvals/<int:pk>/decide/', views.admin_company_decide, name='admin_company_decide'),
    path('admin-panel/companies/', views.admin_company_list, name='admin_company_list'),
    path('admin-panel/complaints/', views.admin_client_complaints, name='admin_client_complaints'),
    path('admin-panel/complaints/<int:pk>/respond/', views.admin_complaint_respond, name='admin_complaint_respond'),
    path('admin-panel/requests/', views.admin_client_requests, name='admin_client_requests'),
    path('admin-panel/requests/<int:pk>/respond/', views.admin_request_respond, name='admin_request_respond'),
    path('admin-panel/audit-log/', views.admin_audit_log, name='admin_audit_log'),

    # ---- Client (company owner) workflows ----------------------------------
    path('client/complaints/', views.client_complaints, name='client_complaints'),
    path('client/requests/', views.client_requests, name='client_requests'),
    path('employee/<int:pk>/create-account/', views.employee_create_account, name='employee_create_account'),

    # ---- Core payroll app (existing routes, now access-controlled) --------
    path('', _home_entry, name='dashboard'),

    path('employee_master/', views.employee_master, name='employee_master'),
    path('employee_master/export/csv/', views.employee_master_export_csv, name='employee_master_export_csv'),
    path('employee/<int:pk>/edit/', views.employee_edit, name='employee_edit'),
    path('employee/<int:pk>/delete/', views.employee_delete, name='employee_delete'),

    path('salary_structure/', views.salary_structure, name='salary_structure'),
    path('attendance/', views.attendance, name='attendance'),
    path('attendance/check-<str:action>/', views.attendance_check, name='attendance_check'),
    path('leave_management/', views.leave_management, name='leave_management'),
    path('leave_management/<int:pk>/decide/', views.leave_decision, name='leave_decision'),
    path('reimbursement/', views.reimbursement, name='reimbursement'),
    path('reimbursement/<int:pk>/decide/', views.reimbursement_decision, name='reimbursement_decision'),
    path('reimbursement/<int:pk>/receipt/', views.reimbursement_receipt, name='reimbursement_receipt'),

    path('payslips/', views.payslips, name='payslips'),
    path('payslips/<int:pk>/', views.payslip_detail, name='payslip_detail'),
    path('payslips/<int:pk>/pdf/', views.payslip_pdf, name='payslip_pdf'),
    path('payslips/export/csv/', views.payslips_export_csv, name='payslips_export_csv'),
    path('payslips/export/excel/', views.payslips_export_excel, name='payslips_export_excel'),

    path('statutory_compliance/', views.statutory_compliance, name='statutory_compliance'),
    path('investment_declaration/', views.investment_declaration, name='investment_declaration'),
    path('income_tax/', views.income_tax, name='income_tax'),
    path('compliance_reports/', views.compliance_reports, name='compliance_reports'),

    path('total_employees/', views.total_employees_report, name='total_employees_report'),
    path('new_joiners/', views.new_joiners_report, name='new_joiners_report'),
    path('payroll_cost/', views.payroll_cost_report, name='payroll_cost_report'),
    path('pending_payroll/', views.pending_payroll_report, name='pending_payroll_report'),
    path('employees_on_leave/', views.employees_on_leave_report, name='employees_on_leave_report'),

    path('payroll_run/<int:pk>/', views.payroll_run_detail, name='payroll_run_detail'),
    path('payroll_run/<int:pk>/download/docx/', views.payroll_run_download_docx, name='payroll_run_download_docx'),
    path('payroll/', views.payroll_combined, name='payroll_combined'),
    path('payroll_processing/', views.payroll_combined, name='payroll_processing'),
    path('payroll_preview/', views.payroll_combined, name='payroll_preview'),
    path('payroll_validation/', views.payroll_combined, name='payroll_validation'),
    path('payroll_approval/', views.payroll_combined, name='payroll_approval'),
    path('payroll_release/', views.payroll_combined, name='payroll_release'),

    path('arrears/', views.arrears, name='arrears'),
    path('full_final_settlement/', views.full_final_settlement, name='full_final_settlement'),

    path('bank_transfer/', views.bank_transfer, name='bank_transfer'),
    path('bank_transfer/payment/<int:pk>/update/', views.bank_payment_update, name='bank_payment_update'),
    path('bank_transfer/download_pdf/', views.download_pdf, name='download_pdf'),
    path('bank_transfer/failed_transaction_report/', views.failed_transaction_report, name='failed_transaction_report'),
    path('bank_transfer/payment_states/', views.payment_states, name='payment_states'),
    path('bank_transfer/salary_transfer_file/', views.salary_transfer_file, name='salary_transfer_file'),

    path('reports_analytics/', views.reports_analytics, name='reports_analytics'),
    path('ess/', views.ess, name='ess'),
    path('notifications/', views.notifications, name='notifications'),
    path('notifications/<int:pk>/read/', views.notification_mark_read, name='notification_mark_read'),
    path('user_roles_permissions/', views.user_roles_permissions, name='user_roles_permissions'),
    path('settings/', views.settings_view, name='settings'),

    path('payslip_history/', views.payslip_history, name='payslip_history'),
    path('email_payslip/', views.email_payslip, name='email_payslip'),
    path('generate_payslip/', views.generate_payslip, name='generate_payslip'),

    path('page/<path:template_path>/', views.generic_page, name='generic_page'),
]

# ---- Phase 3: employee dashboard, documents, grievances, announcements, loans, insurance,
#      professional tax, investment proofs and the admin demo-request CRM ----
from . import employee_portal as _ep, features as _fx  # noqa: E402

urlpatterns.insert(0, path('post-login/', _ep.post_login, name='post_login_employee_aware'))
urlpatterns.insert(0, path('admin-panel/demo-requests/', _fx.admin_demo_list, name='admin_demo_list'))
urlpatterns += [
    path('me/', _ep.employee_home, name='employee_home'),
    path('me/documents/<int:pk>/', _ep.document_download, name='employee_document_download'),
    path('hr/tax-documents/', _ep.hr_documents, name='hr_documents'),
    path('hr/tax-documents/<int:pk>/download/', _ep.hr_document_download, name='hr_document_download'),
    path('leave/<int:pk>/cancel/', _fx.leave_cancel, name='leave_cancel'),
    path('grievances/', _fx.grievances, name='grievances'),
    path('grievances/<int:pk>/', _fx.grievance_detail, name='grievance_detail'),
    path('grievances/<int:pk>/attachment/', _fx.grievance_attachment, name='grievance_attachment'),
    path('announcements/', _fx.announcements, name='announcements'),
    path('hr/loans/', _fx.hr_loans, name='hr_loans'),
    path('hr/advances/', _fx.hr_advances, name='hr_advances'),
    path('hr/loans/<int:pk>/', _fx.hr_loan_detail, name='hr_loan_detail'),
    path('hr/insurance/', _fx.hr_insurance, name='hr_insurance'),
    path('hr/professional-tax/', _fx.hr_professional_tax, name='hr_professional_tax'),
    path('hr/declarations/', _fx.hr_declarations, name='hr_declarations'),
    path('declarations/<int:pk>/proof/', _fx.declaration_proof, name='declaration_proof'),
    path('admin-panel/demo-requests/<int:pk>/', _fx.admin_demo_detail, name='admin_demo_detail'),
]

# ---- Phase 4: shifts / working hours and other pay components ----
from . import phase4 as _p4  # noqa: E402

urlpatterns += [
    path('hr/shifts/', _p4.hr_shifts, name='hr_shifts'),
    path('hr/work-hours/', _p4.hr_work_hours, name='hr_work_hours'),
    path('hr/pay-components/', _p4.hr_pay_components, name='hr_pay_components'),
]

# ---- Phase 5: Form 16 Part B drafts, employee document uploads, document verification ----
from . import phase5 as _p5  # noqa: E402

urlpatterns += [
    path('hr/form16/', _p5.hr_form16, name='hr_form16'),
    path('me/documents/upload/', _p5.my_document_upload, name='my_document_upload'),
    path('hr/documents/<int:pk>/action/', _p5.hr_document_action, name='hr_document_action'),
]


# ---- Employee Logins: owner creates all employee sign-ins in one click ----
from . import employee_logins as _el  # noqa: E402

urlpatterns += [path('hr/employee-logins/', _el.hr_employee_logins, name='hr_employee_logins')]


# ---- Import Employees from Excel / CSV ----
from . import employee_import as _ei  # noqa: E402

urlpatterns += [
    path('hr/employee-import/', _ei.hr_employee_import, name='hr_employee_import'),
    path('hr/employee-import/template.xlsx', _ei.hr_employee_import_template, name='hr_employee_import_template'),
]

from . import pay_cycles as _pcy  # noqa: E402
urlpatterns += _pcy.urlpatterns

from . import profile_photo as _pfp  # noqa: E402
urlpatterns += _pfp.urlpatterns

from . import notification_views as _nv  # noqa: E402
urlpatterns += _nv.urlpatterns


from . import data_check as _dcx  # noqa: E402
urlpatterns += _dcx.urlpatterns


from . import move_employees as _mvx  # noqa: E402
urlpatterns += _mvx.urlpatterns

from . import salary_history as _sh  # noqa: E402
urlpatterns += _sh.urlpatterns

from . import stage2 as _s2  # noqa: E402
urlpatterns += _s2.urlpatterns

from . import readiness as _rd  # noqa: E402
urlpatterns += _rd.urlpatterns

from . import pwa as _pwa  # noqa: E402
urlpatterns += _pwa.urlpatterns

from . import employee_import_popup as _emppop  # noqa: E402
urlpatterns += _emppop.urlpatterns

from . import deploy_info as _depinfo  # noqa: E402
urlpatterns += _depinfo.urlpatterns

from . import employee_reset as _empreset  # noqa: E402
urlpatterns += _empreset.urlpatterns

from . import live_notifications as _livenotify  # noqa: E402
urlpatterns += _livenotify.urlpatterns

# ---- Overview page of each numbered section of the payroll structure ----
from . import structure_pages as _sp  # noqa: E402
urlpatterns += _sp.urlpatterns

# ---- Advanced bank payments: validation, batches, approval, files, reconciliation, audit trail ----
from . import bank_batches as _bb  # noqa: E402
urlpatterns += _bb.urlpatterns

# ---- Accounting Integration: journals, payment entries, ledger mapping, export, reconciliation ----
from . import accounting as _acc  # noqa: E402
urlpatterns += _acc.urlpatterns

# ---- Payroll Reports & Analytics: 20 reports and the export centre (read-only) ----
from . import reports as _rep  # noqa: E402
urlpatterns += _rep.urlpatterns

# ---- HRMS & External System Integration: imports with preview, connection pages, import centre ----
from . import hrms_imports as _hrms  # noqa: E402
urlpatterns += _hrms.urlpatterns

# ---- Biometric integration: secure punch API, device keys, ID mapping, punch log ----
from . import biometric as _bio  # noqa: E402
urlpatterns += _bio.urlpatterns

# ---- Tally export of the accounting journals (voucher XML and ledger XML) ----
from . import tally as _tally  # noqa: E402
urlpatterns += _tally.urlpatterns

# ---- Biometric month-end summary ----
from . import biometric_month as _bio_month  # noqa: E402
urlpatterns += _bio_month.urlpatterns
from . import biometric_pairing as _bio_pair  # noqa: E402
urlpatterns += _bio_pair.urlpatterns

# ---- Company Monitoring (platform admins only) ----
from . import company_monitor as _monitor  # noqa: E402
urlpatterns += _monitor.urlpatterns

# ---- Assign Shifts and Daily Working Hours ----
from . import shift_pages as _shift_pages  # noqa: E402
urlpatterns += _shift_pages.urlpatterns

urlpatterns += [
    path('credentials/issued/', _cred.issued_credentials, name='issued_credentials'),
    path('employee/<int:pk>/reset-password/', _cred.employee_reset_password, name='employee_reset_password'),
    path('hr/payroll-admins/', _cred.payroll_admins, name='payroll_admins'),
]

from . import statutory_rules as _sr  # noqa: E402
urlpatterns += _sr.urlpatterns

from . import statutory_phase2 as _sp2  # noqa: E402
urlpatterns += _sp2.urlpatterns

from . import payslip_extras as _psx  # noqa: E402
urlpatterns += _psx.urlpatterns

from . import ess_module as _essm  # noqa: E402
urlpatterns += _essm.urlpatterns

from . import settlement_module as _fnf  # noqa: E402
urlpatterns += _fnf.urlpatterns

from . import advanced_module as _adv  # noqa: E402
urlpatterns += _adv.urlpatterns

from . import ledger_module as _leaveled  # noqa: E402
urlpatterns += _leaveled.urlpatterns
from . import fixes_module13 as _fx13  # noqa: E402
urlpatterns += _fx13.urlpatterns
from . import overtime_module as _ot14  # noqa: E402
urlpatterns += _ot14.urlpatterns

from . import salary_structure_actions as _ssa  # noqa: E402
urlpatterns += _ssa.urlpatterns

from . import payroll_run_pdf as _rpdf  # noqa: E402
urlpatterns += _rpdf.urlpatterns

from . import salary_structure_bulk as _ssb  # noqa: E402
urlpatterns += _ssb.urlpatterns

from . import ledger_views as _led  # noqa: E402
urlpatterns += _led.urlpatterns

from . import org_views as _org  # noqa: E402
urlpatterns += _org.urlpatterns

from . import attendance_control as _acl  # noqa: E402
urlpatterns += _acl.urlpatterns

from . import salary_mgmt as _smg  # noqa: E402
urlpatterns += _smg.urlpatterns

from . import undo as _undo  # noqa: E402
urlpatterns += _undo.urlpatterns
from . import mark_absent_module as _abs  # noqa: E402
urlpatterns += _abs.urlpatterns
from . import bank_edit_module as _bke  # noqa: E402
urlpatterns += _bke.urlpatterns
from . import login_check_module as _lck  # noqa: E402
urlpatterns += _lck.urlpatterns
from . import calendar_mark_module as _calmark  # noqa: E402
urlpatterns += _calmark.urlpatterns
from . import shift_allowance_pages as _sap  # noqa: E402
urlpatterns += _sap.urlpatterns

from . import product_tour as _pt  # noqa: E402
urlpatterns += _pt.urlpatterns
from . import attendance_report as _arep  # noqa: E402
urlpatterns += _arep.urlpatterns
from . import salary_sheet as _ssheet  # noqa: E402
urlpatterns += _ssheet.urlpatterns
from . import salary_structure_clear as _ssclear  # noqa: E402
urlpatterns += _ssclear.urlpatterns
from . import advance_upload as _advup  # noqa: E402
urlpatterns += _advup.urlpatterns
from . import attendance_daily as _adaily  # noqa: E402
urlpatterns += _adaily.urlpatterns
from . import template_run as _tmplrun  # noqa: E402
urlpatterns += _tmplrun.urlpatterns
from . import payroll_check as _pcheck  # noqa: E402
urlpatterns += _pcheck.urlpatterns
from . import branch_tools as _btools  # noqa: E402
urlpatterns += _btools.urlpatterns
