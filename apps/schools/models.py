from decimal import Decimal
from django.db import models


class School(models.Model):
    class Tariff(models.TextChoices):
        PILOT_FREE = 'pilot_free', 'Pilot Free'
        BASE = 'base', 'Baza'
        PREMIUM = 'premium', 'Premium'
        UNLIMITED = 'unlimited', 'Unlimited'

    name = models.CharField(max_length=180)
    official_name = models.CharField(max_length=240, blank=True)
    code = models.CharField(max_length=30, unique=True)
    logo = models.ImageField(upload_to='schools/logos/', blank=True, null=True)
    address = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    signature_text = models.CharField(max_length=180, blank=True)
    stamp_text = models.CharField(max_length=180, blank=True)
    tariff = models.CharField(max_length=20, choices=Tariff.choices, default=Tariff.PILOT_FREE)
    rating = models.PositiveIntegerField(default=1200)
    map_x = models.PositiveSmallIntegerField(default=50)
    map_y = models.PositiveSmallIntegerField(default=50)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def display_name(self):
        return self.official_name or self.name


class AcademicYear(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='academic_years')
    name = models.CharField(max_length=40)
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)

    class Meta:
        ordering = ['-start_date']
        constraints = [models.UniqueConstraint(fields=['school', 'name'], name='unique_school_academic_year')]

    def __str__(self):
        return f'{self.school.name} · {self.name}'


class ClassGroup(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='classes')
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.CASCADE, related_name='classes')
    name = models.CharField(max_length=40)
    grade = models.PositiveSmallIntegerField(default=9)
    is_archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['grade', 'name']
        constraints = [models.UniqueConstraint(fields=['academic_year', 'name'], name='unique_class_name_year')]

    def __str__(self):
        return self.name


class Subject(models.Model):
    """A school subject.

    Subjects created by the platform superadmin (``is_global=True``,
    ``school=None``) form the constant catalogue that is offered to *every*
    school and cannot be edited or deleted by schools.  Subjects created by
    a school itself stay private to that school (``is_global=False``).
    """

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='subjects', null=True, blank=True)
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True)
    is_global = models.BooleanField(default=False)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['school', 'name'], condition=models.Q(is_global=False), name='unique_school_subject'),
            models.UniqueConstraint(fields=['name'], condition=models.Q(is_global=True), name='unique_global_subject_name'),
        ]

    def __str__(self):
        return self.name

    @property
    def is_locked(self):
        """Global subjects are constant for all schools."""
        return self.is_global

    @classmethod
    def catalog_for_school(cls, school):
        """Global (superadmin) subjects plus the school's own subjects."""
        if school is None:
            return cls.objects.filter(is_global=True)
        return cls.objects.filter(models.Q(is_global=True) | models.Q(school=school))


class Enrollment(models.Model):
    student = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='enrollments')
    class_group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name='enrollments')
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.CASCADE, related_name='enrollments')
    is_active = models.BooleanField(default=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['class_group__name', 'student__first_name']
        constraints = [models.UniqueConstraint(fields=['student', 'academic_year'], name='unique_student_year')]

    def __str__(self):
        return f'{self.student} · {self.class_group}'


class TeacherAssignment(models.Model):
    # class_group is optional: a teacher may be assigned to one or more
    # subjects without (yet) being attached to a concrete class.  Such a
    # subject-only assignment must never raise a validation error.
    teacher = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='teacher_assignments')
    class_group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name='teacher_assignments', null=True, blank=True)
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='teacher_assignments')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['teacher', 'class_group', 'subject'], name='unique_teacher_assignment')]

    def __str__(self):
        return f'{self.teacher} · {self.class_group or "sinf biriktirilmagan"} · {self.subject}'


class SchoolSettings(models.Model):
    school = models.OneToOneField(School, on_delete=models.CASCADE, related_name='settings')
    exam_start_time = models.TimeField(default='09:00')
    exam_end_time = models.TimeField(default='14:00')
    min_passing_percent = models.PositiveSmallIntegerField(default=50)
    attendance_threshold = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('95.00'))
    attendance_penalty = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('5.00'))
    allow_excused_absence = models.BooleanField(default=True)
    session_duration_minutes = models.PositiveIntegerField(default=120)
    password_min_length = models.PositiveSmallIntegerField(default=8)
    export_enabled = models.BooleanField(default=True)
    notify_exam_start = models.BooleanField(default=True)
    notify_attendance = models.BooleanField(default=True)
    notify_exports = models.BooleanField(default=True)
    notify_duels = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Settings · {self.school}'


class ParentLink(models.Model):
    parent = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='children_links')
    student = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='parent_links')
    created_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['parent', 'student'], name='unique_parent_child')]

    def __str__(self):
        return f'{self.parent} → {self.student}'


class Attendance(models.Model):
    class Status(models.TextChoices):
        PRESENT = 'present', 'Keldi'
        ABSENT = 'absent', 'Kelmadi'
        LATE = 'late', 'Kech qoldi'
        EXCUSED = 'excused', 'Uzrli'

    student = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='attendance_records')
    class_group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name='attendance_records')
    date = models.DateField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PRESENT)
    marked_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='attendance_marked')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', 'student__first_name']
        constraints = [
            models.UniqueConstraint(fields=['student', 'date'], name='unique_student_attendance_day'),
        ]
        verbose_name = 'Davomat'
        verbose_name_plural = 'Davomat'

    def __str__(self):
        return f'{self.student} · {self.date} · {self.get_status_display()}'
