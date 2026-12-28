"""Serverless endpoints so the bot also works on Vercel.

* POST /telegram/webhook/ — Telegram updates (secret_token verified);
  handles both text messages (login flow, commands) and callback queries
  (inline menus and bot settings).
* GET  /api/telegram/hourly/ — cron target (CRON_SECRET): sends the admin
  platform scan when due (DB-configured interval) plus role reports.
* GET  /api/telegram/setup-webhook/ — CRON_SECRET-gated one-shot helper:
  (re)registers the webhook for the deployed host and returns Telegram's
  webhook info. Created so the webhook can be wired up without shell
  access to the production database.
Local runserver mode keeps using the polling/scheduler threads.
"""
import json

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST


def _cron_authorized(request):
    cron_secret = getattr(settings, 'CRON_SECRET', '')
    provided = request.headers.get('Authorization', '').removeprefix('Bearer ').strip() \
        or request.GET.get('secret', '')
    return bool(cron_secret) and provided == cron_secret


@csrf_exempt
@require_POST
def telegram_webhook(request):
    secret = getattr(settings, 'TELEGRAM_WEBHOOK_SECRET', '')
    if secret and request.headers.get('X-Telegram-Bot-Api-Secret-Token') != secret:
        return JsonResponse({'ok': False}, status=403)
    try:
        update = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'ok': False}, status=400)
    from apps.telegram_bot import services
    if update.get('callback_query'):
        services.handle_callback_query(update)
    elif update.get('message'):
        services.handle_message(update['message'])
    return JsonResponse({'ok': True})


@csrf_exempt
@require_GET
def telegram_cron_scan(request):
    if not getattr(settings, 'CRON_SECRET', ''):
        return JsonResponse({'ok': False, 'error': 'CRON_SECRET not configured'}, status=503)
    if not _cron_authorized(request):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    from apps.telegram_bot.services import cron_tick
    summary = cron_tick()
    return JsonResponse({'ok': True, 'summary': summary})


@csrf_exempt
@require_GET
def telegram_setup_webhook(request):
    if not getattr(settings, 'CRON_SECRET', ''):
        return JsonResponse({'ok': False, 'error': 'CRON_SECRET not configured'}, status=503)
    if not _cron_authorized(request):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    from apps.telegram_bot import client
    if not client.bot_enabled():
        return JsonResponse({'ok': False, 'error': 'TELEGRAM_BOT_TOKEN not configured'}, status=503)
    url = getattr(settings, 'TELEGRAM_WEBHOOK_URL', '') or request.build_absolute_uri('/telegram/webhook/')
    ok = client.set_webhook(url, getattr(settings, 'TELEGRAM_WEBHOOK_SECRET', ''))
    return JsonResponse({'ok': ok, 'url': url, 'webhook_info': client.get_webhook_info()})
