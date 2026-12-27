import hashlib
import json
from decimal import Decimal
from django.db import transaction
from django.utils import timezone

from .models import AuditLog


def _default(value):
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _hash_entry(entry):
    payload = {
        'actor_id': entry['actor_id'], 'school_id': entry['school_id'], 'action': entry['action'],
        'object_type': entry['object_type'], 'object_id': entry['object_id'],
        'description': entry['description'], 'ip_address': entry['ip_address'],
        'metadata': entry['metadata'], 'previous_hash': entry['previous_hash'],
        'created_at': entry['created_at'].isoformat() if hasattr(entry['created_at'], 'isoformat') else str(entry['created_at']),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=_default, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _entry_from_log(log):
    return {
        'actor_id': log.actor_id, 'school_id': log.school_id, 'action': log.action,
        'object_type': log.object_type, 'object_id': log.object_id,
        'description': log.description,
        'ip_address': str(log.ip_address) if log.ip_address else None,
        'metadata': log.metadata, 'previous_hash': log.previous_hash, 'created_at': log.created_at,
    }


@transaction.atomic
def append_audit(*, actor=None, school=None, action, obj=None, description='', ip_address=None, metadata=None):
    # A single global chain makes cross-tenant tampering detectable as well.
    previous = AuditLog.objects.select_for_update().order_by('-id').first()
    log = AuditLog.objects.create(
        actor=actor, school=school, action=action,
        object_type=obj.__class__.__name__ if obj is not None else '',
        object_id=str(obj.pk) if obj is not None else '', description=description,
        ip_address=ip_address, metadata=metadata or {}, previous_hash=previous.hash if previous else '', hash='',
    )
    # auto_now_add assigns the database timestamp; hash that exact value.
    log.hash = _hash_entry(_entry_from_log(log))
    log.save(update_fields=['hash'])
    return log


def verify_chain(logs=None):
    """Verify the global chain, or a selected contiguous subset safely.

    When a subset is supplied, the hash of the log immediately before the
    subset is used as its expected previous hash.
    """
    all_logs = list(AuditLog.objects.order_by('id'))
    if logs is None:
        selected = all_logs
    else:
        selected_ids = {log.id for log in logs}
        selected = [log for log in all_logs if log.id in selected_ids]
    if not selected:
        return True
    first_index = all_logs.index(selected[0])
    previous_hash = all_logs[first_index - 1].hash if first_index > 0 else ''
    for index, log in enumerate(selected):
        expected_index = first_index + index
        if expected_index >= len(all_logs) or all_logs[expected_index].id != log.id:
            return False
        if log.previous_hash != previous_hash or _hash_entry(_entry_from_log(log)) != log.hash:
            return False
        previous_hash = log.hash
    return True
