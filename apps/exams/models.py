from django.db import models


class Exam(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Qoralama'
        REVIEW = 'review', 'Tahrirga muhtoj'
        PUBLISHED = 'published', 'Chop etilgan'
        LOCKED = 'locked', 'Yopiq'

    school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='exams')
    academic_year = models.ForeignKey('schools.AcademicYear', on_delete=models.SET_NULL, null=True, blank=True, related_name='exams')
    subject = models.ForeignKey('schools.Subject', on_delete=models.PROTECT, related_name='exams')
    class_group = models.ForeignKey('schools.ClassGroup', on_delete=models.PROTECT, related_name='exams')
    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    duration_minutes = models.PositiveIntegerField(default=60)
    shuffle_questions = models.BooleanField(default=True)
    shuffle_options = models.BooleanField(default=True)
    max_attempts = models.PositiveSmallIntegerField(default=1)
    passing_score = models.PositiveSmallIntegerField(default=50)
    created_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_exams')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    access_code = models.CharField(max_length=12, blank=True, default='', verbose_name='Kirish kodi')

    class Meta:
        ordering = ['-starts_at']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.access_code:
            import secrets
            alphabet = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
            self.access_code = ''.join(secrets.choice(alphabet) for _ in range(6))
        super().save(*args, **kwargs)

    @property
    def is_open(self):
        from django.utils import timezone
        return self.status == self.Status.PUBLISHED and self.starts_at <= timezone.now() <= self.ends_at


class Question(models.Model):
    class Kind(models.TextChoices):
        SINGLE = 'single', 'Bir javob'
        MULTIPLE = 'multiple', 'Bir nechta javob'
        NUMERIC = 'numeric', 'Raqam / formula'
        ESSAY = 'essay', 'Ochiq javob'

    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='questions')
    text = models.TextField()
    image = models.ImageField(upload_to='exams/questions/', blank=True, null=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.SINGLE)
    points = models.PositiveIntegerField(default=1)
    order = models.PositiveIntegerField(default=0)
    correct_numeric_answer = models.CharField(max_length=255, blank=True)
    explanation = models.TextField(blank=True)

    class Meta:
        ordering = ['order', 'id']

    def __str__(self):
        return self.text[:80]


class QuestionOption(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='options')
    text = models.CharField(max_length=500)
    is_correct = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']


class ExamAttempt(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = 'in_progress', 'Jarayonda'
        SUBMITTED = 'submitted', 'Yuborildi'
        AUTO_SUBMITTED = 'auto_submitted', 'Avtomatik topshirildi'

    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='attempts')
    student = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='exam_attempts')
    attempt_number = models.PositiveIntegerField(default=1)
    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IN_PROGRESS)
    score = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    max_score = models.PositiveIntegerField(default=0)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    tab_switches = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-started_at']

    @property
    def percentage(self):
        return round(float(self.score) * 100 / self.max_score, 1) if self.max_score else 0

    def __str__(self):
        return f'{self.exam} · {self.student}'


class Answer(models.Model):
    attempt = models.ForeignKey(ExamAttempt, on_delete=models.CASCADE, related_name='answers')
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='answers')
    numeric_answer = models.TextField(blank=True)
    is_correct = models.BooleanField(default=False)
    points_awarded = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    selected_options = models.ManyToManyField(QuestionOption, blank=True, related_name='answers')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['attempt', 'question'], name='unique_attempt_question')]


class AbsenceExcuse(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Kutilmoqda'
        APPROVED = 'approved', 'Tasdiqlandi'
        REJECTED = 'rejected', 'Rad etildi'

    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='absence_excuses')
    student = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='absence_excuses')
    reason = models.TextField()
    document = models.ImageField(upload_to='exams/absences/', blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_absences')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['exam', 'student'], name='unique_exam_absence_excuse')]
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.exam} · {self.student}'


class ExamEvent(models.Model):
    class EventType(models.TextChoices):
        TAB_SWITCH = 'tab_switch', 'Varaq almashtirildi'
        RESUME = 'resume', 'Urutinish qayta ochildi'
        SUBMIT = 'submit', 'Yuborildi'
        AUTO_SUBMIT = 'auto_submit', 'Vaqt tugadi'

    attempt = models.ForeignKey(ExamAttempt, on_delete=models.CASCADE, related_name='events')
    event_type = models.CharField(max_length=30, choices=EventType.choices)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class QuizSession(models.Model):
    """Generic random-question quiz (duels, teacher tests)."""

    class Purpose(models.TextChoices):
        DUEL = 'duel', 'Duel'
        TEACHER_TEST = 'teacher_test', 'Ustoz testi'

    class Status(models.TextChoices):
        IN_PROGRESS = 'in_progress', 'Jarayonda'
        FINISHED = 'finished', 'Yakunlandi'

    user = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='quiz_sessions')
    subject = models.ForeignKey('schools.Subject', on_delete=models.CASCADE, related_name='quiz_sessions')
    purpose = models.CharField(max_length=20, choices=Purpose.choices, default=Purpose.TEACHER_TEST)
    duel_match = models.ForeignKey('duels.DuelMatch', on_delete=models.CASCADE, null=True, blank=True, related_name='sessions')
    question_ids = models.JSONField(default=list)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IN_PROGRESS)
    correct_count = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    points_awarded = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Test sessiyasi'
        verbose_name_plural = 'Test sessiyalari'

    def questions(self):
        by_id = {q.pk: q for q in Question.objects.filter(pk__in=self.question_ids).prefetch_related('options')}
        return [by_id[qid] for qid in self.question_ids if qid in by_id]


class Certificate(models.Model):
    code = models.CharField(max_length=16, unique=True)
    user = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='certificates')
    title = models.CharField(max_length=200)
    subject = models.ForeignKey('schools.Subject', on_delete=models.SET_NULL, null=True, blank=True, related_name='certificates')
    score_text = models.CharField(max_length=60, blank=True)
    issued_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='certificates_issued')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Sertifikat'
        verbose_name_plural = 'Sertifikatlar'

    def __str__(self):
        return f'{self.code} · {self.user}'
