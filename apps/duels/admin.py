from django.contrib import admin
from .models import LeagueSeason, Duel, DuelEntry, DuelAppeal

admin.site.register([LeagueSeason, Duel, DuelEntry, DuelAppeal])
