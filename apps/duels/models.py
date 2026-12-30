from django.db import models


class LeagueSeason(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Qoralama'
        ACTIVE = 'active', 'Faol'
        COMPLETED = 'completed', 'Yakunlangan'

    name = models.CharField(max_length=120)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Duel(models.Model):
    class Format(models.TextChoices):
        SCHOOL_1V1 = 'school_1v1', '1v1 maktab dueli'
        CLASS = 'class', 'Parallel sinf bahsi'
        LEAGUE = 'league', 'Mavsumiy liga'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Qoralama'
        SCHEDULED = 'scheduled', 'Rejalashtirilgan'
        ACTIVE = 'active', 'Faol'
        COMPLETED = 'completed', 'Yakunlandi'
        CANCELLED = 'cancelled', 'Bekor qilindi'

    name = models.CharField(max_length=180)
    challenger_school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='challenged_duels')
    opponent_school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='opponent_duels')
    class_group = models.ForeignKey('schools.ClassGroup', on_delete=models.SET_NULL, null=True, blank=True, related_name='duels')
    season = models.ForeignKey(LeagueSeason, on_delete=models.SET_NULL, null=True, blank=True, related_name='duels')
    format = models.CharField(max_length=20, choices=Format.choices, default=Format.SCHOOL_1V1)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    description = models.TextField(blank=True)
    created_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-starts_at']

    def __str__(self):
        return self.name


class DuelAppeal(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Kutilmoqda'
        APPROVED = 'approved', 'Tasdiqlandi'
        REJECTED = 'rejected', 'Rad etildi'

    duel = models.ForeignKey(Duel, on_delete=models.CASCADE, related_name='appeals')
    school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='duel_appeals')
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.duel} · {self.school}'


class DuelEntry(models.Model):
    duel = models.ForeignKey(Duel, on_delete=models.CASCADE, related_name='entries')
    school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='duel_entries')
    class_group = models.ForeignKey('schools.ClassGroup', on_delete=models.SET_NULL, null=True, blank=True)
    average_score = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    adjusted_score = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    attendance_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    elo_before = models.PositiveIntegerField(default=1200)
    elo_after = models.PositiveIntegerField(default=1200)
    penalty_applied = models.BooleanField(default=False)
    is_winner = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['duel', 'school', 'class_group'], name='unique_duel_entry')]

    def __str__(self):
        return f'{self.duel} · {self.school}'


class DuelChallenge(models.Model):
    """1v1 student challenge: challenger invites opponent (any class)."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Kutilmoqda'
        SCHEDULED = 'scheduled', 'Rejalashtirilgan'
        ACCEPTED = 'accepted', 'Qabul qilindi'
        DECLINED = 'declined', 'Rad etildi'
        CANCELLED = 'cancelled', 'Bekor qilindi'
        FINISHED = 'finished', 'Yakunlandi'

    challenger = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='duel_challenges_sent')
    opponent = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='duel_challenges_received')
    subject = models.ForeignKey('schools.Subject', on_delete=models.CASCADE, related_name='duel_challenges')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    scheduled_for = models.DateTimeField(null=True, blank=True)
    match = models.ForeignKey('duels.DuelMatch', on_delete=models.SET_NULL, null=True, blank=True, related_name='challenges')
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Duel chaqiruvi'
        verbose_name_plural = 'Duel chaqiruvlari'

    def __str__(self):
        return f'{self.challenger} → {self.opponent} · {self.subject}'


class DuelMatch(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = 'in_progress', 'Jarayonda'
        FINISHED = 'finished', 'Yakunlandi'
        CANCELLED = 'cancelled', 'Bekor qilindi'

    subject = models.ForeignKey('schools.Subject', on_delete=models.CASCADE, related_name='duel_matches')
    question_ids = models.JSONField(default=list)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IN_PROGRESS)
    challenger_score = models.PositiveIntegerField(null=True, blank=True)
    opponent_score = models.PositiveIntegerField(null=True, blank=True)
    winner = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='duel_wins')
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-started_at']
        verbose_name = 'Duel o‘yini'
        verbose_name_plural = 'Duel o‘yinlari'
