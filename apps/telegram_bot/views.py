"""Serverless endpoints so the bot also works on Vercel.

* POST /telegram/webhook/ — Telegram updates (secret_token verified).
* GET  /api/telegram/hourly/ — cron target: sends the admin platform scan
  (protected by CRON_SECRET; Vercel Hobby cron runs it daily, Pro — hourly).
Local runserver mode keeps using the polling/scheduler threads.
"""
import json

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST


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
    message = update.get('message') or {}
    if message:
        from apps.telegram_bot.services import handle_message
        handle_message(message)
    return JsonResponse({'ok': True})


@csrf_exempt
@require_GET
def telegram_cron_scan(request):
    cron_secret = getattr(settings, 'CRON_SECRET', '')
    provided = request.headers.get('Authorization', '').removeprefix('Bearer ').strip() \
        or request.GET.get('secret', '')
    if cron_secret and provided != cron_secret:
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    if not cron_secret:
        return JsonResponse({'ok': False, 'error': 'CRON_SECRET not configured'}, status=503)
    from apps.telegram_bot.services import send_all_reports
    summary = send_all_reports(since_hours=24)
    return JsonResponse({'ok': True, 'summary': summary})
