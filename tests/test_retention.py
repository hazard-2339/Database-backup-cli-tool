"""Retention: prune keeps the newest full backups and deletes old chains as a whole."""
from datetime import datetime, timedelta, timezone

import pytest

from dbbackup.config import BackupType, DbType
from dbbackup.manifest import Manifest, manifest_path
from dbbackup.retention import RetentionError, group_into_chains, plan_prune, prune

START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def make_manifest(name, day, backup_type=BackupType.full, base_full=None, database="shop"):
    return Manifest(
        file=name,
        db_type=DbType.postgres,
        database=database,
        backup_type=backup_type,
        created=(START + timedelta(days=day)).isoformat(),
        size=10,
        sha256="0" * 64,
        parent=base_full,
        base_full=base_full,
    )


def save(folder, manifest):
    (folder / manifest.file).write_bytes(b"x" * manifest.size)
    manifest_path(folder / manifest.file).write_text(manifest.model_dump_json(), encoding="utf-8")


def two_chains():
    return [
        make_manifest("f1", 1),
        make_manifest("i2", 2, BackupType.incremental, "f1"),
        make_manifest("i3", 3, BackupType.incremental, "f1"),
        make_manifest("f4", 4),
        make_manifest("d5", 5, BackupType.differential, "f4"),
    ]


def test_chains_are_grouped_newest_first():
    chains, orphans = group_into_chains(two_chains())
    assert [c.files for c in chains] == [["f4", "d5"], ["f1", "i2", "i3"]]
    assert orphans == []


def test_delta_without_its_full_is_an_orphan():
    lost = make_manifest("i9", 9, BackupType.incremental, "gone")
    chains, orphans = group_into_chains(two_chains() + [lost])
    assert len(chains) == 2
    assert orphans == [lost]


def test_plan_keeps_newest_chains():
    plan = plan_prune(two_chains(), keep_full=1)
    assert [c.full.file for c in plan.keep] == ["f4"]
    assert plan.files_to_delete == ["f1", "i2", "i3"]
    assert plan.bytes_to_free == 30


def test_keeping_more_than_exist_deletes_nothing():
    assert plan_prune(two_chains(), keep_full=5).files_to_delete == []


def test_keep_zero_is_refused():
    with pytest.raises(RetentionError, match="at least 1"):
        plan_prune(two_chains(), keep_full=0)


def test_dry_run_deletes_nothing(tmp_path):
    for m in two_chains():
        save(tmp_path, m)
    plan = prune(tmp_path, keep_full=1)
    assert plan.files_to_delete == ["f1", "i2", "i3"]
    assert (tmp_path / "f1").exists()


def test_prune_deletes_whole_chain_and_manifests(tmp_path):
    for m in two_chains():
        save(tmp_path, m)
    (tmp_path / "notes.txt").write_text("not a backup")

    prune(tmp_path, keep_full=1, dry_run=False)

    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["d5", "d5.manifest.json", "f4", "f4.manifest.json", "notes.txt"]


def test_each_database_keeps_its_own_chains(tmp_path):
    for m in two_chains():
        save(tmp_path, m)
    save(tmp_path, make_manifest("crm_f1", 1, database="crm"))

    plan = prune(tmp_path, keep_full=1, dry_run=False)

    assert (tmp_path / "crm_f1").exists()
    assert sorted(c.full.file for c in plan.keep) == ["crm_f1", "f4"]


def test_missing_folder_is_an_error(tmp_path):
    with pytest.raises(RetentionError, match="Folder not found"):
        prune(tmp_path / "nope", keep_full=1)