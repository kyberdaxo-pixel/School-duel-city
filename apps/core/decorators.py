from functools import wraps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def role_required(*roles):
    """Allow superusers everywhere, otherwise require one of the given roles."""
    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def wrapped(request, *args, **kwargs):
            user = request.user
            if not user.is_superuser and user.role not in roles:
                raise PermissionDenied
            return view_func(request, *args, **kwargs)
        return wrapped
    return decorator


def staff_required(view_func):
    return role_required('superadmin', 'school_admin', 'finance_admin', 'support_agent')(view_func)
