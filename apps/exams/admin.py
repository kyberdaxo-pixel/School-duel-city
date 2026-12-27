from django.contrib import admin
from .models import Exam, Question, QuestionOption, ExamAttempt, Answer, ExamEvent, AbsenceExcuse

admin.site.register([Exam, Question, QuestionOption, ExamAttempt, Answer, ExamEvent, AbsenceExcuse])
