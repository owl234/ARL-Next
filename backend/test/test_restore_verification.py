"""Exercise restore accounting without a database, broker or external tools."""
import pytest

from security_support import app_env, load_backup
from test_security_backup import make_backup


@pytest.mark.parametrize('stats', [None, [], {'collections': []}, {'collections': {'example': -1}},
                                   {'collections': {'example': True}}, {'summary': []}])
def test_invalid_accounting_rejected_before_restore(app_env, stats):
    service, directory = load_backup(app_env)
    archive = make_backup(directory, manifest_change=lambda m: m.update(mongo_stats=stats))
    with pytest.raises(ValueError):
        service.restore_backup_archive(str(archive))
    service.run_command_streaming.assert_not_called()
    service.RestoreWorkers.assert_not_called()


@pytest.mark.parametrize('expected,actual,verified', [
    ({}, {}, False),
    ({'example': 0}, {}, False),
    ({'example': 2}, {'example': 1}, False),
    ({'example': 2}, {'example': 2, 'extra': 1}, False),
    ({'example': 2}, {'example': 2}, True),
])
def test_restore_requires_complete_count_match(app_env, expected, actual, verified):
    service, directory = load_backup(app_env)
    archive = make_backup(directory, manifest_change=lambda m: m.update(mongo_stats={'collections': expected}))
    service.get_all_collection_counts = lambda: {
        'collections': actual, 'total_documents': sum(actual.values()),
        'total_collections': len(actual), 'summary': {},
    }
    result = service.restore_backup_archive(str(archive))
    assert result['verified'] is verified
    assert service.progress_tracker.get_state()['result']['verified'] is verified
    if expected != actual:
        assert result['discrepancies']


def test_unreadable_count_is_not_zero(app_env):
    service, directory = load_backup(app_env)
    service.get_all_collection_counts = lambda: {
        'collections': {'example': 2}, 'unavailable': ['unreadable'],
        'total_documents': 2, 'total_collections': 1, 'summary': {},
    }
    with pytest.raises(RuntimeError, match='计数不完整'):
        service.create_backup_archive(False)
    service.run_command_streaming.assert_not_called()
    archive = make_backup(directory, manifest_change=lambda m: m.update(
        mongo_stats={'collections': {'example': 2, 'unreadable': 0}}))
    result = service.restore_backup_archive(str(archive))
    assert not result['verified']
    assert result['discrepancies']['unreadable'] == {'expected': 0, 'actual': None}
