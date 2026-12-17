import subprocess
from pathlib import Path

import pytest

from dbbackup import restore
from dbbackup.config import ConnectionConfig, DbType
from dbbackup.manifest import write_manifest
from dbbackup.restore import RestoreError, parse_toc, run_restore, select_entries

# Real output of `pg_restore --list --verbose` for a database with two related tables.
TOC = """\
;
; Archive created at 2026-12-02 09:25:27 UTC
;     dbname: lab
; Selected TOC Entries:
;
3413; 0 0 ENCODING - ENCODING 
3414; 0 0 STDSTRINGS - STDSTRINGS 
3415; 0 0 SEARCHPATH - SEARCHPATH 
3416; 1262 32768 DATABASE - lab postgres
216; 1259 32798 TABLE public customers postgres
215; 1259 32797 SEQUENCE public customers_id_seq postgres
;\tdepends on: 216
3417; 0 0 SEQUENCE OWNED BY public customers_id_seq postgres
;\tdepends on: 215
218; 1259 32811 TABLE public orders postgres
217; 1259 32810 SEQUENCE public orders_id_seq postgres
;\tdepends on: 218
3418; 0 0 SEQUENCE OWNED BY public orders_id_seq postgres
;\tdepends on: 217
3252; 2604 32801 DEFAULT public customers id postgres
;\tdepends on: 215 216 216
3253; 2604 32814 DEFAULT public orders id postgres
;\tdepends on: 217 218 218
3408; 0 32798 TABLE DATA public customers postgres
;\tdepends on: 216
3410; 0 32811 TABLE DATA public orders postgres
;\tdepends on: 218
3419; 0 0 SEQUENCE SET public customers_id_seq postgres
;\tdepends on: 215
3420; 0 0 SEQUENCE SET public orders_id_seq postgres
;\tdepends on: 217
3258; 2606 32806 CONSTRAINT public customers customers_pkey postgres
;\tdepends on: 216
3262; 2606 32818 CONSTRAINT public orders orders_pkey postgres
;\tdepends on: 218
3259; 1259 32809 INDEX public idx_customers_name postgres
;\tdepends on: 216
3263; 2606 32819 FK CONSTRAINT public orders orders_customer_id_fkey postgres
;\tdepends on: 216 218 3258
"""

CFG = ConnectionConfig(db_type=DbType.postgres, database="shop", user="postgres", password="x")


def test_parse_toc_reads_entries_and_dependencies():
    entries = parse_toc(TOC)
    by_id = {e.id: e for e in entries}
    assert len(entries) == 20
    assert by_id[3252].deps == {215, 216}
    assert by_id[216].table == ("public", "customers")
    assert by_id[3408].table is None  # TABLE DATA is not a table definition


def test_selecting_one_table_brings_its_own_objects_only():
    selected = {e.id for e in select_entries(parse_toc(TOC), ["customers"])}
    for wanted in (216, 215, 3417, 3252, 3408, 3419, 3258, 3259):
        assert wanted in selected
    for unwanted in (218, 217, 3253, 3410, 3262, 3263):
        assert unwanted not in selected  # orders objects and the foreign key stay out


def test_foreign_key_is_restored_when_both_tables_are_selected():
    selected = {e.id for e in select_entries(parse_toc(TOC), ["customers", "orders"])}
    assert 3263 in selected


def test_session_setup_entries_are_always_kept():
    selected = {e.id for e in select_entries(parse_toc(TOC), ["orders"])}
    assert {3413, 3414, 3415} <= selected


def test_schema_qualified_name_is_accepted():
    selected = {e.id for e in select_entries(parse_toc(TOC), ["public.orders"])}
    assert 218 in selected


def test_unknown_table_lists_available_tables():
    with pytest.raises(RestoreError, match="public.customers, public.orders"):
        select_entries(parse_toc(TOC), ["nosuchtable"])


def fake_pg_restore(returncode=0, stderr="", calls=None):
    def _fake(cmd, **kwargs):
        if "--list" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=TOC, stderr="")
        if calls is not None:
            calls.append(cmd)
            if "-L" in cmd:
                calls.append(Path(cmd[cmd.index("-L") + 1]).read_text())
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)

    return _fake


def test_dry_run_changes_nothing(monkeypatch, tmp_path):
    backup = tmp_path / "b.dump"
    backup.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(restore.subprocess, "run", fake_pg_restore(calls=calls))
    lines = run_restore(CFG, backup, ["customers"], dry_run=True)
    assert calls == []  # no real restore command was run
    assert any("TABLE public customers" in line for line in lines)
    assert not any("orders" in line for line in lines)


def test_selective_restore_passes_a_filtered_list_file(monkeypatch, tmp_path):
    backup = tmp_path / "b.dump"
    backup.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(restore.subprocess, "run", fake_pg_restore(calls=calls))
    run_restore(CFG, backup, ["customers"], dry_run=False)
    cmd, list_text = calls
    assert "--single-transaction" in cmd and "-L" in cmd
    assert "customers_pkey" in list_text and "orders" not in list_text


def test_full_restore_does_not_use_a_list_file(monkeypatch, tmp_path):
    backup = tmp_path / "b.dump"
    backup.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(restore.subprocess, "run", fake_pg_restore(calls=calls))
    run_restore(CFG, backup, [], dry_run=False)
    assert "-L" not in calls[0]


def test_failure_gives_hint_and_no_changes_note(monkeypatch, tmp_path):
    backup = tmp_path / "b.dump"
    backup.write_bytes(b"x")
    err = 'ERROR:  relation "customers" already exists'
    monkeypatch.setattr(restore.subprocess, "run", fake_pg_restore(returncode=1, stderr=err))
    with pytest.raises(RestoreError, match="(?s)Hint.*No changes were made"):
        run_restore(CFG, backup, [], dry_run=False)


def test_missing_backup_file(tmp_path):
    with pytest.raises(RestoreError, match="Backup file not found"):
        run_restore(CFG, tmp_path / "nope.dump", [], dry_run=True)


def test_pg_restore_not_installed(monkeypatch, tmp_path):
    backup = tmp_path / "b.dump"
    backup.write_bytes(b"x")

    def missing(cmd, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(restore.subprocess, "run", missing)
    with pytest.raises(RestoreError, match="was not found"):
        run_restore(CFG, backup, [], dry_run=True)


def test_unsupported_database_type(tmp_path):
    cfg = ConnectionConfig(db_type=DbType.mysql, database="d")
    with pytest.raises(RestoreError, match="not implemented yet"):
        run_restore(cfg, tmp_path / "x", [], dry_run=True)



def test_damaged_backup_is_refused_before_pg_restore_runs(monkeypatch, tmp_path):
    backup = tmp_path / "b.dump"
    backup.write_bytes(b"good data")
    write_manifest(backup, db_type=DbType.postgres, database="shop")
    backup.write_bytes(b"bad! data")
    calls = []
    monkeypatch.setattr(restore.subprocess, "run", fake_pg_restore(calls=calls))
    with pytest.raises(RestoreError, match="(?s)checksum.*Refusing"):
        run_restore(CFG, backup, [], dry_run=False)
    assert calls == []


def test_intact_backup_with_manifest_restores(monkeypatch, tmp_path):
    backup = tmp_path / "b.dump"
    backup.write_bytes(b"good data")
    write_manifest(backup, db_type=DbType.postgres, database="shop")
    calls = []
    monkeypatch.setattr(restore.subprocess, "run", fake_pg_restore(calls=calls))
    run_restore(CFG, backup, [], dry_run=False)
    assert len(calls) == 1        