"""Backup publication and listing with local archives and a fake dump."""
import errno
import io
import os
from pathlib import Path
import stat
import sys
import tarfile

import pytest
from security_support import app_env, load_backup, load_source, make_client
from test_security_backup import make_backup


@pytest.fixture
def backup(app_env, monkeypatch):
    service, directory = load_backup(app_env)
    # Never include files from a developer's Docker mount.
    for attr in ('isdir', 'isfile'):
        check = getattr(os.path, attr)
        monkeypatch.setattr(os.path, attr, lambda path, check=check:
                            not str(path).startswith('/code/') and check(path))

    def dump(cmd, *args, **kwargs):
        target = next(arg.split('=', 1)[1] for arg in cmd if arg.startswith('--archive='))
        Path(target).write_bytes(b'dummy dump')

    service.run_command_streaming.side_effect = dump
    return service, directory


def test_backup_visible_only_after_close(backup, monkeypatch):
    service, directory = backup
    add = tarfile.TarFile.add
    observed = []

    def observe(tar, *args, **kwargs):
        observed.append(list(directory.glob('arl_backup_*.tar.gz')))
        return add(tar, *args, **kwargs)

    monkeypatch.setattr(tarfile.TarFile, 'add', observe)
    result = service.create_backup_archive(False)
    assert observed and not any(observed)
    path = directory / result['archive_name']
    assert path.stat().st_size == result['size']
    assert service.list_all_backups()[0]['valid']


def test_write_failure_leaves_no_partial_archive(backup, monkeypatch):
    service, directory = backup

    def fail(*args, **kwargs):
        raise OSError('disk full')

    monkeypatch.setattr(tarfile.TarFile, 'add', fail)
    with pytest.raises(OSError, match='disk full'):
        service.create_backup_archive(False)
    assert not list(directory.glob('arl_backup_*'))
    assert not list(directory.glob('.work_*'))


def test_name_collision_preserves_existing_archive(backup, monkeypatch):
    service, directory = backup
    start = service.progress_tracker.start

    def collide(action, name, operation_id):
        (directory / name).write_bytes(b'original')
        start(action, name, operation_id)

    monkeypatch.setattr(service.progress_tracker, 'start', collide)
    with pytest.raises(FileExistsError):
        service.create_backup_archive(False)
    assert [p.read_bytes() for p in directory.glob('arl_backup_*')] == [b'original']
    assert not list(directory.glob('.work_*'))


def test_list_skips_deleted_archive(backup, monkeypatch):
    service, directory = backup
    other = make_backup(directory).rename(directory / 'arl_backup_other.tar.gz')
    removed = make_backup(directory)
    read = service.read_archive_manifest

    def concurrent_delete(path):
        if Path(path) == removed:
            removed.unlink()
        return read(path)

    monkeypatch.setattr(service, 'read_archive_manifest', concurrent_delete)
    assert [item['filename'] for item in service.list_all_backups()] == [other.name]


def test_mixed_creation_dates_do_not_break_listing(backup):
    service, directory = backup
    make_backup(directory, manifest_change=lambda m: m.update(created_at=123)).rename(
        directory / 'arl_backup_old.tar.gz')
    make_backup(directory, manifest_change=lambda m: m.update(created_at='2026-01-01'))
    assert [item['created_at'] for item in service.list_all_backups()] == ['2026-01-01', None]


def test_writability_probe_does_not_reuse_shared_path(app_env, monkeypatch):
    service, _ = load_backup(app_env)
    service = load_source(monkeypatch, 'app.services.backup_service', 'app/services/backup_service.py')
    mkdir = os.makedirs

    def local_only(path, **kwargs):
        if str(path).startswith('/code/'):
            raise PermissionError
        mkdir(path, **kwargs)

    monkeypatch.setattr(os, 'makedirs', local_only)
    directory = app_env.tmp / 'data' / 'backups'
    directory.mkdir(parents=True)
    probe = directory / '.perm_test'
    probe.write_text('another worker')
    assert service.get_backup_dir() == str(directory)
    assert probe.read_text() == 'another worker'


@pytest.fixture
def permissive_umask():
    previous = os.umask(0)
    try:
        yield
    finally:
        os.umask(previous)


def test_private_from_first_write(backup, monkeypatch, permissive_umask):
    service, directory = backup
    add = tarfile.TarFile.add
    observed = []

    def observe(tar, *args, **kwargs):
        for staged in directory.glob('.work_*/arl_backup_*.tar.gz'):
            observed.append(stat.S_IMODE(staged.stat().st_mode))
        return add(tar, *args, **kwargs)

    monkeypatch.setattr(tarfile.TarFile, 'add', observe)
    result = service.create_backup_archive(False)
    assert observed and set(observed) == {0o600}
    assert stat.S_IMODE((directory / result['archive_name']).stat().st_mode) == 0o600


def test_cli_output_is_private(backup, app_env, monkeypatch, permissive_umask):
    _, directory = backup
    cli = load_source(monkeypatch, 'arl_backup_cli', '../tools/arl_backup.py')
    monkeypatch.setattr(cli, 'is_running_in_docker', lambda: True)
    output = app_env.tmp / 'export.tar.gz'
    monkeypatch.setattr(sys, 'argv', ['arl_backup.py', 'backup', '--no-screenshots', '--output', str(output)])
    cli.main()
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert not list(directory.glob('arl_backup_*'))


@pytest.mark.parametrize('fallback', [False, True])
@pytest.mark.parametrize('collision', [False, True])
def test_upload_private_no_replace(backup, app_env, monkeypatch, permissive_umask, fallback, collision):
    _, directory = backup
    route = load_source(monkeypatch, 'app.routes.backup', 'app/routes/backup.py')
    client = make_client(app_env, route.ns)
    raw = make_backup(app_env.tmp).read_bytes()
    dest = directory / 'arl_backup_test.tar.gz'
    if collision:
        dest.write_bytes(b'existing')
        dest.chmod(0o640)
    if fallback:
        def unsupported(*args):
            raise OSError(errno.EOPNOTSUPP, 'hard links unavailable')
        monkeypatch.setattr(os, 'link', unsupported)
    response = client.post('/api/backup/upload', headers={'Token': app_env.cfg.Config.API_KEY},
                           data={'file': (io.BytesIO(raw), dest.name)})
    assert response.status_code == response.json['code'] == (409 if collision else 200)
    assert dest.read_bytes() == (b'existing' if collision else raw)
    assert stat.S_IMODE(dest.stat().st_mode) == (0o640 if collision else 0o600)
    assert not list(directory.glob('.upload_*'))


def test_archive_permission_failure_aborts_before_dump(backup, monkeypatch):
    service, directory = backup

    def reject_chmod(fd, mode):
        raise PermissionError('cannot protect backup')

    monkeypatch.setattr(os, 'fchmod', reject_chmod)
    with pytest.raises(PermissionError, match='cannot protect backup'):
        service.create_backup_archive(False)
    service.run_command_streaming.assert_not_called()
    assert not list(directory.glob('arl_backup_*'))
    assert not list(directory.glob('.work_*'))


def test_upload_storage_error_is_not_an_invalid_archive(backup, app_env, monkeypatch):
    _, directory = backup
    route = load_source(monkeypatch, 'app.routes.backup', 'app/routes/backup.py')
    client = make_client(app_env, route.ns)

    def reject_link(src, dest):
        raise PermissionError(errno.EACCES, 'storage path must stay private')

    monkeypatch.setattr(os, 'link', reject_link)
    raw = make_backup(app_env.tmp).read_bytes()
    response = client.post('/api/backup/upload', headers={'Token': app_env.cfg.Config.API_KEY},
                           data={'file': (io.BytesIO(raw), 'arl_backup_test.tar.gz')})
    assert response.status_code == response.json['code'] == 500
    assert 'storage path' not in response.json['message']
    assert not list(directory.glob('arl_backup_*'))
    assert not list(directory.glob('.upload_*'))


@pytest.mark.parametrize('collision', [False, True])
def test_no_hardlinks_uses_atomic_publication(backup, monkeypatch, collision):
    service, directory = backup

    def unsupported(src, dest):
        if collision and Path(dest).parent == directory:
            Path(dest).write_bytes(b'original')
        raise OSError(errno.EOPNOTSUPP, 'hard links unavailable')

    monkeypatch.setattr(os, 'link', unsupported)
    if collision:
        with pytest.raises(FileExistsError):
            service.create_backup_archive(False)
        assert [p.read_bytes() for p in directory.glob('arl_backup_*')] == [b'original']
    else:
        result = service.create_backup_archive(False)
        path = directory / result['archive_name']
        assert path.stat().st_size == result['size']
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert service.list_all_backups()[0]['valid']
    assert not list(directory.glob('.work_*'))


def test_unsupported_publication_stops_before_export(backup, monkeypatch):
    service, directory = backup

    def unsupported(src, dest):
        raise OSError('no safe publication method')

    monkeypatch.setattr(service, 'publish_archive', unsupported)
    with pytest.raises(OSError, match='no safe publication method'):
        service.create_backup_archive(False)
    service.run_command_streaming.assert_not_called()
    assert not list(directory.glob('.work_*'))


def test_accepted_operation_matches_progress_snapshot(backup, app_env, monkeypatch):
    from threading import Thread
    from types import SimpleNamespace

    service, directory = backup
    route = load_source(monkeypatch, 'app.routes.backup', 'app/routes/backup.py')
    jobs = []

    def capture_thread(**kwargs):
        jobs.append(Thread(**kwargs))
        return jobs[-1]

    monkeypatch.setattr(route, 'threading', SimpleNamespace(Thread=capture_thread))
    client = make_client(app_env, route.ns)
    headers = {'Token': app_env.cfg.Config.API_KEY}
    operations = set()
    for action, payload in [('create', {}), ('restore', {'filename': make_backup(directory).name})]:
        response = client.post('/api/backup/' + action, json=payload, headers=headers)
        assert response.json['code'] == 200
        op = response.json['data']['operation_id']
        assert op and op not in operations
        operations.add(op)
        jobs[-1].join(timeout=5)
        assert not jobs[-1].is_alive()
        state = client.get('/api/backup/status', headers=headers).json['data']
        assert state['operation_id'] == op
        assert state['status'] == 'success'
        if action == 'restore':
            assert state['result']['verified'] is False
