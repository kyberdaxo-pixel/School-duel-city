"""Tiny Telegram Bot API client built on the standard library only.

All credentials come from ``.env`` (``TELEGRAM_BOT_TOKEN`` in settings).
Every failure is logged and reported as ``False`` so the web platform keeps
working even when the bot token is missing or Telegram is unreachable.
"""
import io
import json
import logging
import re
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


def send_message(chat_id, text, parse_mode='HTML', reply_markup=None):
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
        if reply_markup:
            payload['reply_markup'] = reply_markup
        result = _post_json('sendMessage', payload)
        ok = bool(result and result.get('ok'))
        if not ok and parse_mode:
            plain = {'chat_id': str(chat_id), 'text': re.sub(r'<[^>]+>', '', chunk)}
            if reply_markup:
                plain['reply_markup'] = reply_markup
            result = _post_json('sendMessage', plain)
            ok = bool(result and result.get('ok'))
        if not ok:
            return False
    return ok


def send_photo(chat_id, photo_bytes, caption='', parse_mode='HTML', reply_markup=None):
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
    if parse_mode:
        field('parse_mode', parse_mode)
    if reply_markup:
        field('reply_markup', json.dumps(reply_markup))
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


def send_document(chat_id, data, filename, caption='', parse_mode='HTML'):
    """Send a file (PDF/XLSX backup) to a channel/group chat (multipart)."""
    if not chat_id or not bot_enabled() or not data:
        return False
    filename = str(filename or 'file.bin')
    if filename.lower().endswith('.pdf'):
        mime = 'application/pdf'
    elif filename.lower().endswith(('.xlsx', '.xls')):
        mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    else:
        mime = 'application/octet-stream'
    boundary = 'sdc' + uuid.uuid4().hex
    body = io.BytesIO()

    def field(name, value):
        body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())

    field('chat_id', str(chat_id))
    if caption:
        field('caption', str(caption)[:1000])
    if parse_mode:
        field('parse_mode', parse_mode)
    body.write(
        f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\n'
        f'Content-Type: {mime}\r\n\r\n'.encode()
    )
    body.write(data)
    body.write(f'\r\n--{boundary}--\r\n'.encode())
    request = urllib.request.Request(
        _api_url('sendDocument'), data=body.getvalue(),
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'}, method='POST',
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read().decode('utf-8'))
        return bool(result.get('ok'))
    except (urllib.error.URLError, ValueError, TimeoutError) as exc:
        logger.warning('Telegram sendDocument failed: %s', exc)
        return False


def get_chat(chat_id):
    """Resolve a chat (@username or numeric id) -> result dict or None."""
    if not chat_id or not bot_enabled():
        return None
    result = _post_json('getChat', {'chat_id': str(chat_id)})
    if result and result.get('ok'):
        return result.get('result') or {}
    return None


def get_updates(offset=None, timeout=20):
    """Long-poll getUpdates. Returns (updates, next_offset)."""
    if not bot_enabled():
        return [], offset
    payload = {'timeout': int(timeout), 'allowed_updates': ['message', 'callback_query']}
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
    payload = {'url': url, 'allowed_updates': ['message', 'callback_query'],
               'drop_pending_updates': False}
    if secret_token:
        payload['secret_token'] = secret_token
    result = _post_json('setWebhook', payload)
    return bool(result and result.get('ok'))


def edit_message_text(chat_id, message_id, text, reply_markup=None, parse_mode='HTML'):
    if not chat_id or not message_id or not bot_enabled():
        return False
    payload = {'chat_id': str(chat_id), 'message_id': int(message_id),
               'text': str(text or '')[:4000]}
    if parse_mode:
        payload['parse_mode'] = parse_mode
    if reply_markup:
        payload['reply_markup'] = reply_markup
    result = _post_json('editMessageText', payload)
    return bool(result and result.get('ok'))


def answer_callback_query(callback_query_id, text='', show_alert=False):
    if not callback_query_id or not bot_enabled():
        return False
    payload = {'callback_query_id': str(callback_query_id)}
    if text:
        payload['text'] = str(text)[:200]
    if show_alert:
        payload['show_alert'] = True
    result = _post_json('answerCallbackQuery', payload)
    return bool(result and result.get('ok'))


def get_webhook_info():
    if not bot_enabled():
        return {}
    result = _post_json('getWebhookInfo', {})
    if result and result.get('ok'):
        return result.get('result') or {}
    return {}
