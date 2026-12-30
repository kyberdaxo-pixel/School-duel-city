def platform_context(request):
    user = getattr(request, 'user', None)
    school = getattr(user, 'school', None) if user and user.is_authenticated else None
    pending_count = 0
    texts = None
    show_announcement = False
    show_terms = False
    unread_announcements = 0
    if user and user.is_authenticated and user.is_superuser:
        school_id = request.GET.get('school')
        if school_id:
            from apps.schools.models import School
            school = School.objects.filter(pk=school_id).first()
        elif request.path in ('/', '/dashboard/'):
            school = None
        from apps.accounts.models import ProfileChangeRequest
        pending_count = ProfileChangeRequest.objects.filter(status='pending').count()
    elif user and getattr(user, 'is_authenticated', False) and user.role == 'school_admin' and user.school_id:
        from apps.accounts.models import ProfileChangeRequest
        pending_count = ProfileChangeRequest.objects.filter(
            status='pending', school=user.school).count()
    # Superadmin-managed announcement + terms popups (shown once per version).
    try:
        from apps.core.models import PlatformText, TextAcknowledgement
        texts = PlatformText.get_solo()
        if user and user.is_authenticated:
            acked = {ack.kind: ack.version for ack in TextAcknowledgement.objects.filter(user=user)}
            if texts.announcement_body.strip() and acked.get(TextAcknowledgement.KIND_ANNOUNCEMENT) != texts.announcement_version:
                show_announcement = True
            if acked.get(TextAcknowledgement.KIND_TERMS) != texts.terms_version:
                show_terms = True
    except Exception:  # pragma: no cover - tables may not exist on fresh DB
        texts = None
    plan_features = frozenset()
    school_tariff = ''
    school_tariff_label = ''
    if user is not None and getattr(user, 'is_authenticated', False):
        try:
            from apps.billing.features import features_for_user, plan_label, user_plan
            plan_features = features_for_user(user)
            school_tariff = user_plan(user) or ''
            school_tariff_label = plan_label(school_tariff) if school_tariff else ''
        except Exception:
            plan_features = frozenset()
        if 'announcements' in plan_features:
            try:
                from apps.core.models import Announcement, AnnouncementRead
                read_ids = AnnouncementRead.objects.filter(user=user).values_list('announcement_id', flat=True)
                unread_announcements = Announcement.objects.filter(is_published=True).exclude(pk__in=read_ids).count()
            except Exception:
                unread_announcements = 0
    return {
        'current_school': school,
        'platform_name': 'School Duel City',
        'developer_name': 'Xalilulloh',
        'pending_change_requests': pending_count,
        'platform_text': texts,
        'show_announcement': show_announcement,
        'show_terms': show_terms,
        'unread_announcements': unread_announcements,
        'plan_features': plan_features,
        'school_tariff': school_tariff,
        'school_tariff_label': school_tariff_label,
    }
