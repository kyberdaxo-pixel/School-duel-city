def platform_context(request):
    user = getattr(request, 'user', None)
    school = getattr(user, 'school', None) if user and user.is_authenticated else None
    if user and user.is_authenticated and user.is_superuser:
        school_id = request.GET.get('school')
        if school_id:
            from apps.schools.models import School
            school = School.objects.filter(pk=school_id).first()
        elif request.path in ('/', '/dashboard/'):
            school = None
    return {
        'current_school': school,
        'platform_name': 'School Duel City',
        'developer_name': 'Xalilulloh',
    }
