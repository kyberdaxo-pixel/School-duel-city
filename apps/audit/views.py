from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.core.decorators import role_required
from .models import AuditLog
from .services import verify_chain


@role_required('superadmin', 'school_admin', 'moderator', 'support_agent', 'finance_admin')
def audit_view(request):
    logs = AuditLog.objects.select_related('actor', 'school').all()
    if not request.user.is_superuser:
        if request.user.school_id:
            logs = logs.filter(school=request.user.school)
        elif request.user.role not in ('moderator', 'support_agent', 'finance_admin'):
            logs = logs.none()
    action = request.GET.get('action')
    if action:
        logs = logs.filter(action__icontains=action)
    return render(request, 'audit/audit.html', {'logs': logs[:200], 'action': action, 'chain_valid': verify_chain()})


@role_required('superadmin')
@require_POST
def audit_verify_view(request):
    if not verify_chain():
        messages.error(request, 'Hash zanjirida o‘zgartirish aniqlandi.')
    else:
        messages.success(request, 'Hash zanjiri to‘liq va o‘zgartirilmagan.')
    return redirect('audit')
