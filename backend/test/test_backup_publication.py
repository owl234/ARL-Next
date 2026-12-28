"""Backup publication and listing with local archives and a fake dump."""
import os
from pathlib import Path
import tarfile

import pytest
from security_support import app_env, load_backup, load_source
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

    def collide(action, name):
        (directory / name).write_bytes(b'original')
        start(action, name)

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
