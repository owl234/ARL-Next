import json
import os
import secrets
import tempfile
import time

try:
    import fcntl
except ImportError:
    fcntl = None

TOKEN_PATHS = {
    'control': '/tmp/arl_update_token',
    'status': '/tmp/arl_update_status_token',
}
STATUS_TOKEN_LOCK_PATH = '/tmp/arl_update_status_token.lock'
STATUS_TOKEN_MAX_SLOTS = 16
TOKEN_TTL_SECONDS = 300


def _write_json_atomic(target_path, payload):
    directory = os.path.dirname(os.path.abspath(target_path)) or '/tmp'
    fd, temporary = tempfile.mkstemp(prefix='arl_update_token_', dir=directory)
    try:
        os.chmod(temporary, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(payload, stream)
        os.replace(temporary, target_path)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _load_active_status_tokens(path, now):
    if not os.path.exists(path):
        return []
    try:
        with open(path, 'r', encoding='utf-8') as stream:
            record = json.load(stream)
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(record, dict) or record.get('purpose') != 'status':
        return []

    raw_items = []
    if isinstance(record.get('tokens'), list):
        raw_items.extend(record['tokens'])
    elif record.get('token') and record.get('expires_at') is not None:
        raw_items.append({'token': record['token'], 'expires_at': record['expires_at']})

    active = []
    seen = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        tok = item.get('token')
        exp = item.get('expires_at')
        if not isinstance(tok, str) or len(tok) < 32 or tok in seen:
            continue
        try:
            exp_val = float(exp)
        except (TypeError, ValueError):
            continue
        if exp_val > now:
            seen.add(tok)
            active.append({'token': tok, 'expires_at': exp_val})
    return active


def issue_updater_token(purpose='control'):
    if not isinstance(purpose, str) or purpose not in TOKEN_PATHS:
        raise ValueError('Invalid updater token purpose')
    target_path = TOKEN_PATHS[purpose]
    token = secrets.token_urlsafe(32)
    now = time.time()
    expires_at = now + TOKEN_TTL_SECONDS

    if purpose != 'status':
        _write_json_atomic(
            target_path,
            {'token': token, 'expires_at': expires_at, 'purpose': purpose},
        )
        return token

    lock_fd = None
    try:
        if fcntl is not None:
            lock_fd = os.open(STATUS_TOKEN_LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        active = _load_active_status_tokens(target_path, now)
        active.append({'token': token, 'expires_at': expires_at})
        if len(active) > STATUS_TOKEN_MAX_SLOTS:
            active = active[-STATUS_TOKEN_MAX_SLOTS:]
        # 保留顶层 token/expires_at 字段以向下兼容旧版单槽 updater.py，同时提供多槽 tokens 列表避免并发 403
        _write_json_atomic(
            target_path,
            {
                'token': token,
                'expires_at': expires_at,
                'purpose': 'status',
                'tokens': active,
            },
        )
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(lock_fd)
            except OSError:
                pass
    return token
