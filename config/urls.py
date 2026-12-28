from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

from apps.accounts import views as account_views
from apps.schools import views as school_views
from apps.exams import views as exam_views
from apps.duels import views as duel_views
from apps.reports import views as report_views
from apps.billing import views as billing_views
from apps.audit import views as audit_views
from apps.telegram_bot import views as telegram_views
from apps.core.views import bootstrap_debug_view, health_view, home_view, migrate_debug_view, not_found_view, server_error_view

handler404 = 'apps.core.views.not_found_view'
handler500 = 'apps.core.views.server_error_view'

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', home_view, name='home'),
    path('login/', account_views.login_view, name='login'),
    path('logout/', account_views.logout_view, name='logout'),
    path('2fa/login/', account_views.two_factor_login, name='two_factor_login'),
    path('2fa/setup/', account_views.two_factor_setup, name='two_factor_setup'),
    path('profile/', account_views.profile_view, name='profile'),
    path('sessions/', account_views.sessions_view, name='sessions'),
    path('sessions/<int:session_id>/revoke/', account_views.revoke_session, name='revoke_session'),
    path('logout-all/', account_views.logout_all_devices, name='logout_all_devices'),
    path('password-reset/', account_views.password_reset_request, name='password_reset'),
    path('password-reset/<str:token>/', account_views.password_reset_confirm, name='password_reset_confirm'),
    path('dashboard/', school_views.dashboard_view, name='dashboard'),
    path('schools/', school_views.schools_view, name='schools'),
    path('schools/create/', school_views.school_create_view, name='school_create'),
    path('subjects/', school_views.subjects_view, name='subjects'),
    path('subjects/<int:subject_id>/edit/', school_views.subject_update_view, name='subject_update'),
    path('subjects/<int:subject_id>/delete/', school_views.subject_delete_view, name='subject_delete'),
    path('sinfim/', school_views.my_class_view, name='my_class'),
    path('sinfim/students/add/', school_views.my_class_add_student, name='my_class_add_student'),
    path('sinfim/import/', school_views.my_class_import, name='my_class_import'),
    path('sinfim/import-template.xlsx/', school_views.my_class_import_template, name='my_class_import_template'),
    path('sinfim/report.xlsx/', school_views.class_report_xlsx_view, name='class_report_xlsx'),
    path('sinfim/report.pdf/', school_views.class_report_pdf_view, name='class_report_pdf'),
    path('sinfim/students/<int:student_id>/', school_views.my_class_student_view, name='my_class_student'),
    path('sinfim/students/<int:student_id>/attempts/<int:attempt_id>/', school_views.my_class_attempt_view, name='my_class_attempt'),
    path('schools/<int:school_id>/public/', school_views.school_public_detail_view, name='school_public'),
    path('schools/<int:school_id>/', school_views.school_detail_view, name='school_detail'),
    path('schools/<int:school_id>/edit/', school_views.school_update_view, name='school_update'),
    path('schools/<int:school_id>/enrollments/', school_views.enrollments_view, name='enrollments'),
    path('schools/<int:school_id>/relationships/', school_views.relationships_view, name='relationships'),
    path('enrollments/create/', school_views.enrollment_create_view, name='enrollment_create'),
    path('enrollments/<int:enrollment_id>/toggle/', school_views.enrollment_toggle_view, name='enrollment_toggle'),
    path('settings/', school_views.school_settings_view, name='school_settings'),
    path('classes/create/', school_views.class_create_view, name='class_create'),
    path('classes/<int:class_id>/delete/', school_views.class_delete_view, name='class_delete'),
    path('schools/<int:school_id>/delete/', school_views.school_delete_view, name='school_delete'),
    path('classes/<int:class_id>/promote/', school_views.class_promote_view, name='class_promote'),
    path('classes/<int:class_id>/archive/', school_views.graduate_archive_view, name='graduate_archive'),
    path('subjects/create/', school_views.subject_create_view, name='subject_create'),
    path('years/create/', school_views.academic_year_create_view, name='academic_year_create'),
    path('users/', account_views.users_view, name='users'),
    path('users/create/', account_views.user_create_view, name='user_create'),
    path('users/<int:user_id>/', account_views.user_detail_view, name='user_detail'),
    path('change-requests/', account_views.change_requests_view, name='change_requests'),
    path('change-requests/<int:request_id>/review/', account_views.change_request_review, name='change_request_review'),
    path('users/<int:user_id>/toggle/', account_views.user_toggle, name='user_toggle'),
    path('users/<int:user_id>/reset-password/', account_views.user_reset_password, name='user_reset_password'),
    path('users/import/', account_views.import_users_view, name='import_users'),
    path('users/import/template.xlsx/', account_views.import_template_view, name='import_template'),
    path('users/<int:user_id>/delete/', account_views.user_delete_view, name='user_delete'),
    path('invitations/create/', account_views.invitation_create_view, name='invitation_create'),
    path('register/<str:code>/', account_views.register_view, name='register'),
    path('exams/', exam_views.exams_view, name='exams'),
    path('exams/create/', exam_views.exam_create_view, name='exam_create'),
    path('exams/<int:exam_id>/', exam_views.exam_detail_view, name='exam_detail'),
    path('exams/<int:exam_id>/edit/', exam_views.exam_update_view, name='exam_update'),
    path('exams/<int:exam_id>/delete/', exam_views.exam_delete_view, name='exam_delete'),
    path('exams/<int:exam_id>/status/', exam_views.exam_status_view, name='exam_status'),
    path('exams/<int:exam_id>/questions/create/', exam_views.question_create_view, name='question_create'),
    path('exams/<int:exam_id>/take/', exam_views.exam_take_view, name='exam_take'),
    path('exams/<int:exam_id>/absence/', exam_views.absence_view, name='absence'),
    path('exams/<int:exam_id>/autosave/', exam_views.exam_autosave_view, name='exam_autosave'),
    path('exams/<int:exam_id>/events/', exam_views.exam_event_view, name='exam_event'),
    path('duels/', duel_views.duels_view, name='duels'),
    path('duels/city/', duel_views.duel_city_view, name='duel_city'),
    path('duels/create/', duel_views.duel_create_view, name='duel_create'),
    path('duels/seasons/create/', duel_views.season_create_view, name='season_create'),
    path('duels/seasons/', duel_views.seasons_view, name='seasons'),
    path('duels/seasons/<int:season_id>/edit/', duel_views.season_update_view, name='season_update'),
    path('duels/seasons/<int:season_id>/activate/', duel_views.season_activate_view, name='season_activate'),
    path('duels/seasons/<int:season_id>/delete/', duel_views.season_delete_view, name='season_delete'),
    path('duels/<int:duel_id>/delete/', duel_views.duel_delete_view, name='duel_delete'),
    path('duels/appeals/<int:appeal_id>/delete/', duel_views.appeal_delete_view, name='appeal_delete'),
    path('duels/<int:duel_id>/', duel_views.duel_detail_view, name='duel_detail'),
    path('duels/<int:duel_id>/result/', duel_views.duel_result_view, name='duel_result'),
    path('duels/<int:duel_id>/appeal/', duel_views.duel_appeal_view, name='duel_appeal'),
    path('duels/appeals/<int:appeal_id>/review/', duel_views.duel_appeal_review_view, name='duel_appeal_review'),
    path('duels/<int:duel_id>/diploma/<int:school_id>/', duel_views.diploma_view, name='diploma'),
    path('reports/', report_views.reports_view, name='reports'),
    path('my-results/', report_views.my_results_view, name='my_results'),
    path('my-results/<int:attempt_id>/', report_views.my_attempt_detail_view, name='my_attempt_detail'),
    path('reports/<int:exam_id>/xlsx/', report_views.export_xlsx_view, name='export_xlsx'),
    path('reports/<int:exam_id>/pdf/', report_views.export_pdf_view, name='export_pdf'),
    path('billing/', billing_views.billing_view, name='billing'),
    path('billing/subscriptions/create/', billing_views.subscription_create_view, name='subscription_create'),
    path('billing/payments/create/', billing_views.payment_create_view, name='payment_create'),
    path('billing/payments/<int:payment_id>/verify/', billing_views.payment_verify_view, name='payment_verify'),
    path('audit/', audit_views.audit_view, name='audit'),
    path('audit/verify/', audit_views.audit_verify_view, name='audit_verify'),
    path('api/health/', health_view, name='health'),
    path('api/__migrate_debug__/', migrate_debug_view, name='migrate_debug'),
    path('api/__bootstrap__/', bootstrap_debug_view, name='bootstrap_debug'),
    path('telegram/webhook/', telegram_views.telegram_webhook, name='telegram_webhook'),
    path('api/telegram/hourly/', telegram_views.telegram_cron_scan, name='telegram_cron_scan'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
