from decimal import Decimal

from django.db import models


class Subscription(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending_verification', 'Tasdiqlanmoqda'
        PAID = 'paid', 'To‘langan'
        OVERDUE = 'overdue', 'Muddat o‘tgan'
        GRACE = 'grace_period', 'Kechikish muhleti'
        EXPIRED = 'expired', 'Tugagan'

    school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='subscriptions')
    plan = models.CharField(max_length=20, choices=[
        ('pilot_free', 'Pilot Free'), ('base', 'Baza'), ('premium', 'Premium'), ('unlimited', 'Unlimited')
    ], default='pilot_free')
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.PENDING)
    base_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    multiplier = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('1.00'))
    student_count = models.PositiveIntegerField(default=0)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def calculated_multiplier(self):
        from .services import price_multiplier
        return price_multiplier(self.plan, self.student_count)

    @property
    def amount(self):
        return self.base_price * self.calculated_multiplier

    def save(self, *args, **kwargs):
        # Keep the denormalized field useful for reports while making the
        # calculated value authoritative for the displayed amount.
        self.multiplier = self.calculated_multiplier
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = set(update_fields) | {'multiplier'}
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.school} · {self.plan}'


class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending_verification', 'Tasdiqlanmoqda'
        PAID = 'paid', 'To‘langan'
        REJECTED = 'rejected', 'Rad etilgan'

    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE, related_name='payments')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=40, default='bank_transfer')
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.PENDING)
    receipt_image = models.ImageField(upload_to='billing/receipts/', blank=True, null=True)
    note = models.TextField(blank=True)
    verified_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.subscription.school} · {self.amount}'
