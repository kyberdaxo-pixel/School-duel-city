from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.core.decorators import role_required
from apps.billing.features import locked_message, user_has_feature
from .models import AuditLog
from .services import verify_chain


@role_required('superadmin', 'school_admin', 'moderator', 'support_agent', 'finance_admin')
def audit_view(request):
    if request.user.role == 'school_admin' and not user_has_feature(request.user, 'audit_school'):
        messages.error(request, locked_message(request.user, 'audit_school'))
        return redirect('dashboard')
    logs = AuditLog.objects.select_related('actor', 'school').all()
    if not request.user.is_superuser:
        if request.user.school_id:
            logs = logs.filter(school=request.user.school)
        elif request.user.role not in ('moderator', 'support_agent', 'finance_admin'):
            logs = logs.none()
    action = request.GET.get('action')
    if action:
        logs = logs.filter(action__icontains=action)
    selected_school = request.GET.get('school') or ''
    if request.user.is_superuser and selected_school:
        logs = logs.filter(school_id=selected_school)
    from apps.schools.models import School
    schools = School.objects.all() if request.user.is_superuser else School.objects.none()
    payments_pending = 0
    try:
        from apps.billing.models import Payment
        payments_pending = Payment.objects.filter(status=Payment.Status.PENDING).count() if request.user.is_superuser or request.user.role == 'finance_admin' else 0
    except Exception:
        payments_pending = 0
    return render(request, 'audit/audit.html', {'logs': logs[:200], 'action': action, 'chain_valid': verify_chain(), 'schools': schools, 'selected_school': selected_school, 'payments_pending': payments_pending})


@role_required('superadmin')
@require_POST
def audit_verify_view(request):
    if not verify_chain():
        messages.error(request, 'Hash zanjirida o‘zgartirish aniqlandi.')
    else:
        messages.success(request, 'Hash zanjiri to‘liq va o‘zgartirilmagan.')
    return redirect('audit')
