from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.decorators import role_required
from apps.core.services import record_audit
from apps.schools.models import School
from .forms import SubscriptionForm, PaymentForm
from .models import Subscription, Payment
from .services import price_multiplier, sync_subscription_status


def _global_billing_user(user):
    return user.is_superuser or (user.role == 'finance_admin' and not user.school_id)


def _school(request, required=False):
    if _global_billing_user(request.user):
        school_id = request.GET.get('school') or request.POST.get('school')
        return get_object_or_404(School, pk=school_id) if school_id else None
    if request.user.school:
        return request.user.school
    if required:
        raise PermissionDenied
    return None


@login_required
def billing_view(request):
    school = _school(request)
    if school:
        subscriptions = school.subscriptions.prefetch_related('payments').select_related('school')
        payments = Payment.objects.filter(subscription__school=school).select_related('subscription__school')
    elif _global_billing_user(request.user):
        subscriptions = Subscription.objects.all().select_related('school').prefetch_related('payments')
        payments = Payment.objects.all().select_related('subscription__school')
    else:
        raise PermissionDenied
    for subscription in subscriptions:
        sync_subscription_status(subscription)
    current = subscriptions.first()
    return render(request, 'billing/billing.html', {
        'school': school, 'current': current, 'subscriptions': subscriptions[:20],
        'payments': payments[:50],
        'multiplier': price_multiplier(current.plan, current.student_count) if current else 1,
    })


@role_required('superadmin', 'finance_admin', 'school_admin')
def subscription_create_view(request):
    school = _school(request)
    form = SubscriptionForm(request.POST or None, actor=request.user)
    if request.method == 'POST' and form.is_valid():
        subscription = form.save(commit=False)
        if not _global_billing_user(request.user):
            if request.user.school_id:
                subscription.school = request.user.school
            if request.user.role == 'school_admin':
                subscription.status = Subscription.Status.PENDING
        subscription.multiplier = price_multiplier(subscription.plan, subscription.student_count)
        subscription.save()
        if subscription.school.tariff != subscription.plan:
            subscription.school.tariff = subscription.plan
            subscription.school.save(update_fields=['tariff', 'updated_at'])
        record_audit(request, 'billing.subscription_created', subscription.school, f'Obuna yaratildi: {subscription.plan}')
        messages.success(request, 'Obuna so‘rovi saqlandi.')
        return redirect('billing')
    return render(request, 'billing/subscription_form.html', {'form': form, 'school': school})


@role_required('superadmin', 'finance_admin', 'school_admin')
def payment_create_view(request):
    school = _school(request)
    if not school and not _global_billing_user(request.user):
        raise PermissionDenied
    form = PaymentForm(request.POST or None, request.FILES or None, school=school)
    if request.method == 'POST' and form.is_valid():
        payment = form.save(commit=False)
        if not _global_billing_user(request.user):
            payment.subscription = get_object_or_404(
                Subscription, pk=form.cleaned_data['subscription'].pk, school=school
            )
        payment.status = Payment.Status.PENDING
        payment.save()
        record_audit(request, 'billing.payment_uploaded', payment.subscription.school, 'To‘lov cheki yuklandi')
        messages.success(request, 'Chek yuborildi. Moliya admini tasdiqlaydi.')
        return redirect('billing')
    return render(request, 'billing/payment_form.html', {'form': form, 'school': school})


@role_required('superadmin', 'finance_admin')
@require_POST
def payment_verify_view(request, payment_id):
    payment = get_object_or_404(Payment.objects.select_related('subscription__school'), pk=payment_id)
    if not _global_billing_user(request.user) and payment.subscription.school_id != request.user.school_id:
        raise PermissionDenied
    if payment.status != Payment.Status.PENDING:
        messages.error(request, 'Bu to‘lov avval ko‘rib chiqilgan.')
        return redirect('billing')
    decision = request.POST.get('decision')
    if decision not in ('paid', 'rejected'):
        raise PermissionDenied
    payment.status = decision
    payment.verified_by = request.user
    payment.verified_at = timezone.now()
    payment.save(update_fields=['status', 'verified_by', 'verified_at'])
    subscription = payment.subscription
    if decision == 'paid':
        subscription.status = Subscription.Status.PAID
        subscription.save(update_fields=['status'])
        if subscription.school.tariff != subscription.plan:
            subscription.school.tariff = subscription.plan
            subscription.school.save(update_fields=['tariff', 'updated_at'])
    elif not subscription.payments.filter(status=Payment.Status.PAID).exists():
        subscription.status = Subscription.Status.PENDING
        subscription.save(update_fields=['status'])
    record_audit(request, 'billing.payment_verified', subscription.school, f'To‘lov {decision}')
    return redirect('billing')
