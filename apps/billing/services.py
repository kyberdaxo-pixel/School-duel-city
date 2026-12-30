from datetime import timedelta
from decimal import Decimal

from django.utils import timezone


GRACE_PERIOD = timedelta(days=7)


def price_multiplier(plan, student_count):
    """Return the billing multiplier for a plan and student count.

    The requested bands are inclusive at their upper boundaries: through 600
    students is B (1), through 900 is 1.5×B, and above 900 is 2.25×B.  The
    pilot free plan has no charge.  Small paid schools remain on the base rate.
    """
    if plan == 'pilot_free':
        return Decimal('0.00')
    try:
        count = int(student_count or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError('student_count must be a non-negative integer') from exc
    if count < 0:
        raise ValueError('student_count must be a non-negative integer')
    if count <= 600:
        return Decimal('1.00')
    if count <= 900:
        return Decimal('1.50')
    return Decimal('2.25')


def effective_status(subscription, now=None):
    """Calculate the time-dependent status without writing to the database."""
    now = now or timezone.now()
    status = subscription.status
    if status in ('pending_verification', 'expired'):
        return status
    ends_at = subscription.ends_at
    if status == 'paid':
        if ends_at < now - GRACE_PERIOD:
            return 'expired'
        if ends_at < now:
            return 'grace_period'
        return 'paid'
    if status == 'grace_period':
        return 'expired' if ends_at < now - GRACE_PERIOD else 'grace_period'
    if status == 'overdue':
        return 'expired' if ends_at < now - GRACE_PERIOD else 'overdue'
    return status


def sync_subscription_status(subscription, now=None):
    """Persist a status transition when a billing page or access check runs."""
    new_status = effective_status(subscription, now=now)
    if new_status != subscription.status:
        subscription.status = new_status
        subscription.save(update_fields=['status'])
    return subscription


def can_create_exam(school):
    if not school:
        return False
    subscription = school.subscriptions.order_by('-created_at').first()
    if not subscription:
        # Schools without a paid subscription remain on the pilot/free tier.
        return True
    sync_subscription_status(subscription)
    if subscription.status in ('expired', 'overdue'):
        return False
    # A grace period is deliberately allowed for read/access continuity.  Once
    # the grace window ends, effective_status returns expired and new exams are
    # blocked while old attempts and exports remain available.
    return True
