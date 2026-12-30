"""Small, explicit role-assignment policy for school and platform administrators."""

# A school administrator may manage people within their own school, but not
# platform-wide finance/moderation/support roles.
SCHOOL_MANAGED_ROLES = frozenset({'school_admin', 'teacher', 'student', 'parent'})
PLATFORM_MANAGED_ROLES = frozenset({'moderator', 'finance_admin', 'support_agent'})
ALL_ASSIGNABLE_ROLES = SCHOOL_MANAGED_ROLES | PLATFORM_MANAGED_ROLES


def roles_for_actor(actor):
    """Return role values an actor may assign through the platform UI."""
    if actor.is_superuser:
        # The initial superuser is created by the management command.  Do not
        # expose superadmin as a public invitation/registration choice.
        return ALL_ASSIGNABLE_ROLES
    if actor.role == 'school_admin':
        return SCHOOL_MANAGED_ROLES
    return frozenset()


def can_manage_user(actor, target):
    if actor.is_superuser:
        return True
    if actor.role != 'school_admin' or target.is_superuser:
        return False
    return target.school_id == actor.school_id and target.role in SCHOOL_MANAGED_ROLES
