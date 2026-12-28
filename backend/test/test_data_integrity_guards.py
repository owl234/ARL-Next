"""Isolated tests of the original migration/ledger methods; no app startup or live DB."""
import ast
from concurrent.futures import ThreadPoolExecutor, as_completed
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from bson import ObjectId
import mongomock
from pymongo import UpdateOne
import pytest

ROOT = Path(__file__).resolve().parents[1] / 'app'


def extract(env, file, *names, owner=None):
    tree = ast.parse((ROOT / file).read_text(encoding='utf-8'))
    if owner:
        tree = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner)
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names)
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), file, 'exec'), env)


@pytest.fixture
def ledger(monkeypatch):
    db = mongomock.MongoClient().isolated
    for name in ('app', 'app.services', 'app.utils', 'app.services.asset_cascade_service'):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    utils = sys.modules['app'].utils = sys.modules['app.utils']
    utils.conn_db = db.__getitem__
    utils.build_ret = lambda error, data: {'code': 999 if isinstance(error, str) else error['code'], 'data': data}
    for name, file in [('app.utils.time', 'utils/time.py'), ('app.services.service_fusion', 'services/service_fusion.py')]:
        spec = importlib.util.spec_from_file_location(name, ROOT / file)
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, mod)
        spec.loader.exec_module(mod)
    clock = sys.modules['app.utils.time']
    utils.curr_date_obj, utils.to_datetime_obj = clock.curr_date_obj, clock.to_datetime_obj
    with ThreadPoolExecutor(3) as pool:
        env = dict(ObjectId=ObjectId, UpdateOne=UpdateOne, conn_db=db.__getitem__, _db=db.__getitem__,
                   logger=Mock(), as_completed=as_completed, CHUNK_SIZE=1000, utils=utils,
                   UNPREFIXED_COLLECTIONS=['site', 'domain'], ASSET_COLLECTIONS=['asset_site'],
                   get_shared_executor=lambda: pool, batch_move_fields=None,
                   TaskStatus=SimpleNamespace(DONE='done', STOP='stop', ERROR='error'),
                   ErrorMsg=SimpleNamespace(Success={'code': 200}, Error={'code': 500}),
                   get_task_bound_scope_ids=Mock(return_value=[]), get_bound_task_ids=Mock(return_value=[]),
                   _get_scope_scheduler_ids=Mock(return_value=[]), _revoke_celery_tasks=Mock(),
                   _cleanup_unreferenced_screenshots=Mock(), bump_asset_cache_versions=Mock())
        extract(env, 'services/asset_cascade_service.py', '_chunked', 'cascade_delete_tasks',
                'cascade_delete_scopes', 'recalculate_tasks_statistics')
        extract(env, 'utils/arlupdate.py', 'migrate_heal_cascade_and_derived_assets',
                'backfill_terminal_task_statistics', '_deduplicate_and_create_unique',
                'migrate_unified_service_assets')
        extract(env, 'routes/assetScope.py', 'post', owner='BatchMoveGroupScope')
        service = sys.modules['app.services.asset_cascade_service']
        service.ASSET_COLLECTIONS = env['ASSET_COLLECTIONS']
        service.recalculate_tasks_statistics = env['recalculate_tasks_statistics']
        service.bump_asset_cache_versions = Mock()
        service.rebuild_scope_derived_collections = Mock()
        service.rebuild_task_derived_collections = Mock()
        yield db, SimpleNamespace(**env)


def bulk_adapter(col):
    # Support PyMongo versions passing unsupported sort= to mongomock's bulk builder.
    def write(ops, **kwargs):
        for op in ops:
            col.update_one(op._filter, op._doc, upsert=bool(op._upsert))
    return write


def test_new_parent_after_snapshot(ledger):
    db, api = ledger
    sid = ObjectId()
    ghost = str(ObjectId())
    db.asset_site.insert_one({'scope_id': ghost})
    distinct = db.asset_site.distinct

    def insert(*args):
        db.asset_scope.insert_one({'_id': sid})
        db.asset_site.insert_many([{'scope_id': str(sid)} for _ in range(517)])
        return distinct(*args)

    with patch.object(db.asset_site, 'distinct', insert):
        api.migrate_heal_cascade_and_derived_assets(False)
    assert db.asset_site.count_documents({'scope_id': str(sid)}) == 517
    assert db.asset_site.count_documents({'scope_id': ghost}) == 0


@pytest.mark.parametrize('fault', ['read', 'write'])
def test_failed_backfill_retains_counts_and_allows_retry(ledger, fault):
    db, api = ledger
    ids = [ObjectId() for _ in range(517)]
    db.task.insert_many([{'_id': oid, 'status': 'done', 'statistic': {'site_cnt': 1}} for oid in ids])
    db.site.insert_many([{'task_id': str(oid)} for oid in ids])
    col, method = (db.site, 'aggregate') if fault == 'read' else (db.task, 'bulk_write')
    with patch.object(col, method, side_effect=TimeoutError('fixture')):
        assert api.backfill_terminal_task_statistics() == 0
    assert db.task.count_documents({'statistic.site_cnt': 1}) == 517
    assert not db.system_config.find_one({'status': 'completed'})
    with patch.object(db.task, 'bulk_write', bulk_adapter(db.task)):
        assert api.backfill_terminal_task_statistics() == 517
        assert api.backfill_terminal_task_statistics() == 0
    assert db.task.count_documents({'statistic.site_cnt': 1, 'statistic.domain_cnt': 0}) == 517


@pytest.mark.parametrize('scope', [True, False])
def test_cleanup_timeout_is_partial_failure(ledger, scope):
    db, api = ledger
    oid = ObjectId()
    parent, child, key = ('asset_scope', 'asset_site', 'scope_id') if scope else ('task', 'site', 'task_id')
    db[parent].insert_one({'_id': oid, 'status': 'done'})
    db[child].insert_one({key: str(oid)})
    with patch.object(db[child], 'delete_many', side_effect=TimeoutError('fixture')):
        result = api.cascade_delete_scopes([str(oid)]) if scope else api.cascade_delete_tasks([str(oid)], True)
    assert not result['ok'] and result['data']['partial']
    assert db[child].count_documents({key: str(oid)}) == 1
    api._cleanup_unreferenced_screenshots.assert_not_called()


def test_duplicate_group_names_do_not_break_references(ledger):
    db, api = ledger
    for _ in range(2):
        oid = db.asset_group.insert_one({'name': 'same'}).inserted_id
        db.asset_scope.insert_one({'group_id': str(oid)})
    api._deduplicate_and_create_unique('asset_group', [('name', 1)])
    for row in db.asset_scope.find():
        assert db.asset_group.find_one({'_id': ObjectId(row['group_id'])})


def test_move_reports_actual_changes(ledger):
    db, api = ledger
    oid = str(db.asset_scope.insert_one({}).inserted_id)
    group = str(db.asset_group.insert_one({'name': 'fixture'}).inserted_id)

    def move(ids):
        return api.post(SimpleNamespace(parse_args=lambda _: {'scope_ids': ids, 'group_id': group}))

    for invalid in ('invalid', str(ObjectId())):
        assert move([oid, invalid])['code'] != 200
        assert 'group_id' not in db.asset_scope.find_one()
    assert move([oid, oid])['data'] == {'count': 1, 'matched_count': 1}
    assert move([oid])['data'] == {'count': 0, 'matched_count': 1}


@pytest.mark.parametrize('collection,owner', [('service', 'task_id'), ('asset_service', 'scope_id')])
def test_mixed_legacy_row_survives_in_place_update(ledger, collection, owner):
    db, api = ledger
    col = db[collection]
    rows = [{'ip': '192.0.2.1', 'port_id': i} for i in (10, 20)]
    col.insert_one({owner: str(ObjectId()), **rows[0], 'service_name': 'fixture', 'service_info': rows})
    with patch.object(col, 'bulk_write', side_effect=TimeoutError('fixture')):
        assert not api.migrate_unified_service_assets()
    assert col.find_one()['service_info'] == rows
    with patch.object(col, 'bulk_write', bulk_adapter(col)):
        assert api.migrate_unified_service_assets()
        assert api.migrate_unified_service_assets()
    assert sorted(row['port_id'] for row in col.find()) == [10, 20]


def test_incomplete_legacy_row_is_not_discarded(ledger):
    db, api = ledger
    db.service.insert_one({'task_id': 'legacy', 'service_info': [{}]})
    assert not api.migrate_unified_service_assets()
    assert db.service.count_documents({}) == 1
