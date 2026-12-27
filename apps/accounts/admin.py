from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, LoginSession, InvitationCode, PasswordResetToken


@admin.register(User)
class PlatformUserAdmin(UserAdmin):
    list_display = ('username', 'get_full_name', 'role', 'school', 'is_active', 'is_superuser')
    list_filter = ('role', 'school', 'is_active')
    fieldsets = UserAdmin.fieldsets + (
        ('Platform', {'fields': ('school', 'role', 'phone', 'telegram_username', 'language', 'timezone', 'avatar', 'must_change_password', 'token_version', 'elo', 'league', 'two_factor_enabled')}),
    )


admin.site.register(LoginSession)
admin.site.register(InvitationCode)
admin.site.register(PasswordResetToken)
