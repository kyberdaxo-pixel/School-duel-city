from django.contrib import admin
from .models import School, AcademicYear, ClassGroup, Subject, Enrollment, TeacherAssignment, SchoolSettings, ParentLink

admin.site.register([School, AcademicYear, ClassGroup, Subject, Enrollment, TeacherAssignment, SchoolSettings, ParentLink])
