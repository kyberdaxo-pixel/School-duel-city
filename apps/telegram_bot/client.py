"""Tiny Telegram Bot API client built on the standard library only.

All credentials come from ``.env`` (``TELEGRAM_BOT_TOKEN`` in settings).
Every failure is logged and reported as ``False`` so the web platform keeps
working even when the bot token is missing or Telegram is unreachable.
"""
import io
import json
import logging
import urllib.error
import urllib.request
import uuid

from django.conf import settings

logger = logging.getLogger(__name__)


def bot_enabled():
    return bool(getattr(settings, 'TELEGRAM_ENABLED', False) and getattr(settings, 'TELEGRAM_BOT_TOKEN', ''))


def _api_url(method):
    return f'https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/{method}'


def _post_json(method, payload, timeout=15):
    if not bot_enabled():
        return None
    data = json.dumps(payload).encode('utf-8')
    request = urllib.request.Request(
        _api_url(method), data=data,
        headers={'Content-Type': 'application/json'}, method='POST',
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode('utf-8'))
    except (urllib.error.URLError, ValueError, TimeoutError) as exc:
        logger.warning('Telegram %s failed: %s', method, exc)
        return None


def send_message(chat_id, text, parse_mode=None):
    """Send a text message, splitting long texts into 4000-char chunks."""
    if not chat_id or not bot_enabled():
        return False
    text = str(text or '')
    ok = False
    for start in range(0, max(len(text), 1), 4000):
        chunk = text[start:start + 4000]
        if not chunk:
            break
        payload = {'chat_id': str(chat_id), 'text': chunk}
        if parse_mode:
            payload['parse_mode'] = parse_mode
        result = _post_json('sendMessage', payload)
        ok = bool(result and result.get('ok'))
        if not ok:
            return False
    return ok


def send_photo(chat_id, photo_bytes, caption=''):
    """Send a PNG chart image (multipart/form-data, stdlib only)."""
    if not chat_id or not bot_enabled() or not photo_bytes:
        return False
    boundary = 'sdc' + uuid.uuid4().hex
    body = io.BytesIO()

    def field(name, value):
        body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())

    field('chat_id', str(chat_id))
    if caption:
        field('caption', str(caption)[:1000])
    body.write(
        f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="chart.png"\r\n'
        f'Content-Type: image/png\r\n\r\n'.encode()
    )
    body.write(photo_bytes)
    body.write(f'\r\n--{boundary}--\r\n'.encode())
    request = urllib.request.Request(
        _api_url('sendPhoto'), data=body.getvalue(),
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'}, method='POST',
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode('utf-8'))
        return bool(result.get('ok'))
    except (urllib.error.URLError, ValueError, TimeoutError) as exc:
        logger.warning('Telegram sendPhoto failed: %s', exc)
        return False


def get_updates(offset=None, timeout=20):
    """Long-poll getUpdates. Returns (updates, next_offset)."""
    if not bot_enabled():
        return [], offset
    payload = {'timeout': int(timeout), 'allowed_updates': ['message']}
    if offset is not None:
        payload['offset'] = int(offset)
    result = _post_json('getUpdates', payload, timeout=timeout + 10)
    if not result or not result.get('ok'):
        return [], offset
    updates = result.get('result') or []
    next_offset = offset
    for update in updates:
        next_offset = update.get('update_id', next_offset)
    if next_offset is not None:
        next_offset = int(next_offset) + 1
    return updates, next_offset


def set_webhook(url, secret_token=''):
    """Register the serverless webhook (works on Vercel)."""
    payload = {'url': url, 'allowed_updates': ['message']}
    if secret_token:
        payload['secret_token'] = secret_token
    result = _post_json('setWebhook', payload)
    return bool(result and result.get('ok'))
