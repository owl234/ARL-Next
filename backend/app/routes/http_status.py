"""HTTP 状态码多选参数与站点笔记筛选富化基类。"""
import re
from flask import has_request_context, request
from flask_restx import fields
from app.utils import conn_db as conn
from . import ARLResource


def _load_site_note_service():
    import importlib.util
    import sys
    from pathlib import Path

    cached = sys.modules.get('app.services.site_note_service') or sys.modules.get('_arl_site_note_service_standalone')
    if cached is not None:
        return cached
    if 'app.services' in sys.modules:
        try:
            from app.services import site_note_service
            return site_note_service
        except ImportError:
            pass
    try:
        base_dir = Path(__file__).resolve().parents[1] if '__file__' in globals() else Path.cwd() / 'backend' / 'app'
        candidates = [
            base_dir / 'services' / 'site_note_service.py',
            Path.cwd() / 'app' / 'services' / 'site_note_service.py',
            Path.cwd() / 'backend' / 'app' / 'services' / 'site_note_service.py',
        ]
        for svc_path in candidates:
            if svc_path.is_file():
                spec = importlib.util.spec_from_file_location('_arl_site_note_service_standalone', svc_path)
                mod = importlib.util.module_from_spec(spec)
                sys.modules['_arl_site_note_service_standalone'] = mod
                spec.loader.exec_module(mod)
                return mod
    except Exception:
        return None
    return None


def parse_http_status_codes(value):
    """解析逗号分隔的状态码；无效输入必须报错，避免扩大查询范围。"""
    if not isinstance(value, str) or not value.strip() or len(value) > 2000:
        raise ValueError("请提供逗号分隔的 HTTP 状态码，例如 200,301,403")
    tokens = value.split(',')
    if len(tokens) > 500:
        raise ValueError("一次最多提供 500 个状态码")
    codes = []
    for token in tokens:
        token = token.strip()
        if not re.fullmatch(r'[1-5][0-9]{2}', token):
            raise ValueError("HTTP 状态码必须是 100 到 599 的整数")
        codes.append(int(token))
    return sorted(set(codes))


def parse_has_note_flag(value):
    """解析 has_note 筛选参数：空值忽略，仅接受 true/false/1/0/yes/no。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if not isinstance(value, str):
        raise ValueError("has_note 参数仅支持 true 或 false")
    text = value.strip().lower()
    if not text:
        return None
    if text in ('true', '1', 'yes'):
        return True
    if text in ('false', '0', 'no'):
        return False
    raise ValueError("has_note 参数仅支持 true 或 false")


class HttpStatusCodes(fields.String):
    def format(self, value, name=None, op=None):
        if name and has_request_context() and len(request.args.getlist(name)) > 1:
            raise ValueError("请用一个逗号分隔参数提交多个状态码")
        return parse_http_status_codes(value)


class HasNoteFlag(fields.String):
    def format(self, value, name=None, op=None):
        if name and has_request_context() and len(request.args.getlist(name)) > 1:
            raise ValueError("has_note 参数不能重复提交")
        return parse_has_note_flag(value)


class HttpStatusResource(ARLResource):
    site_note_filter_enabled = False

    def build_db_query(self, args):
        # 显式限制字段，不支持任意字段或 MongoDB 操作符输入。
        self._last_note_filter_meta = {}
        filters = {key: args.get(key) for key in ('status__in', 'status_code__in')}
        skip_keys = set(filters.keys())

        raw_has_note = None
        raw_note = None
        if getattr(self, 'site_note_filter_enabled', False):
            raw_has_note = args.get('has_note')
            raw_note = args.get('note')
            skip_keys.update(('has_note', 'note'))

        query = super().build_db_query({key: value for key, value in args.items()
                                       if key not in skip_keys})
        for key, codes in filters.items():
            if codes is None:
                continue
            field = key.removesuffix('__in')
            existing = query.get(field)
            if field in query:
                # 同时传旧单值条件时取交集，结果不依赖参数顺序。
                condition = existing.copy() if isinstance(existing, dict) else {'$eq': existing}
                condition['$in'] = codes
                query[field] = condition
            else:
                query[field] = {'$in': codes}

        if getattr(self, 'site_note_filter_enabled', False) and (
            raw_has_note is not None or (isinstance(raw_note, str) and raw_note.strip())
        ):
            svc = _load_site_note_service()
            if svc is not None:
                query, note_meta = svc.apply_note_filter_to_site_query(
                    query,
                    has_note=raw_has_note,
                    note_keyword=raw_note,
                    db_getter=conn,
                )
                self._last_note_filter_meta = note_meta

        return query

    def build_data(self, args=None, collection=None):
        data = super().build_data(args=args, collection=collection)
        note_meta = getattr(self, '_last_note_filter_meta', None) or {}
        self._last_note_filter_meta = {}

        if isinstance(data, dict) and data.get('code') == 200:
            svc = _load_site_note_service()
            if svc is not None:
                if note_meta and isinstance(data.get('query'), dict):
                    data['query'] = svc.sanitize_echo_query(data['query'], note_meta)
                if collection in ('site', 'asset_site') and data.get('items'):
                    svc.enrich_site_items_with_notes(data['items'], db_getter=conn)
        return data
