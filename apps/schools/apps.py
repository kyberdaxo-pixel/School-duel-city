from django.apps import AppConfig


class SchoolsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.schools'
    label = 'schools'
    verbose_name = 'Maktablar'

    def ready(self):
        from django.db.models.signals import post_save
        from django.dispatch import receiver
        from .models import School, SchoolSettings

        @receiver(post_save, sender=School)
        def ensure_school_settings(sender, instance, created, **kwargs):
            if created:
                SchoolSettings.objects.get_or_create(school=instance)
