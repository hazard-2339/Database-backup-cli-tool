import pytest

from dbbackup.config import BackupType, DbType
from dbbackup.manifest import (
    ManifestError,
    list_manifests,
    manifest_path,
    read_manifest,
    verify_backup,
    write_manifest,
)


def make_backup(folder, name, content=b"data", **kwargs):
    path = folder / name
    path.write_bytes(content)
    kwargs.setdefault("db_type", DbType.postgres)
    kwargs.setdefault("database", "shop")
    return path, write_manifest(path, **kwargs)


def test_write_and_read_back(tmp_path):
    path, written = make_backup(tmp_path, "shop_full_1.dump")
    assert manifest_path(path).name == "shop_full_1.dump.manifest.json"
    assert read_manifest(path) == written
    assert written.size == 4
    assert len(written.sha256) == 64
    assert written.backup_type == BackupType.full


def test_no_partial_file_is_left(tmp_path):
    make_backup(tmp_path, "shop_full_1.dump")
    assert not list(tmp_path.glob("*.partial"))


def test_backup_without_manifest(tmp_path):
    path = tmp_path / "old.dump"
    path.write_bytes(b"x")
    assert read_manifest(path) is None
    assert verify_backup(path) is None


def test_broken_manifest_is_an_error(tmp_path):
    path, _ = make_backup(tmp_path, "shop_full_1.dump")
    manifest_path(path).write_text("{ not json", encoding="utf-8")
    with pytest.raises(ManifestError, match="cannot be read"):
        read_manifest(path)


def test_damage_is_caught(tmp_path):
    path, _ = make_backup(tmp_path, "shop_full_1.dump", b"abcd")
    path.write_bytes(b"abce")
    with pytest.raises(ManifestError, match="checksum"):
        verify_backup(path)
    path.write_bytes(b"abc")
    with pytest.raises(ManifestError, match="3 bytes"):
        verify_backup(path)


def test_list_is_oldest_first_and_filters(tmp_path):
    make_backup(tmp_path, "crm_full_1.dump", database="crm")
    make_backup(tmp_path, "shop_full_1.dump")
    make_backup(tmp_path, "shop_incremental_2.dump", backup_type=BackupType.incremental,
                parent="shop_full_1.dump", base_full="shop_full_1.dump")
    (tmp_path / "notes.txt").write_text("not a backup")

    assert [m.file for m in list_manifests(tmp_path)] == [
        "crm_full_1.dump", "shop_full_1.dump", "shop_incremental_2.dump"]
    assert [m.file for m in list_manifests(tmp_path, database="shop")] == [
        "shop_full_1.dump", "shop_incremental_2.dump"]


def test_list_skips_unreadable_manifests(tmp_path):
    make_backup(tmp_path, "shop_full_1.dump")
    (tmp_path / "junk.dump.manifest.json").write_text("garbage", encoding="utf-8")
    assert [m.file for m in list_manifests(tmp_path)] == ["shop_full_1.dump"]


def test_list_of_missing_folder_is_empty(tmp_path):
    assert list_manifests(tmp_path / "nope") == []
