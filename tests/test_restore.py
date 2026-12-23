import sqlite3
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dbbackup import restore
from dbbackup.backup import run_backup
from dbbackup.cli import app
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


def sqlite_cfg(path):
    return ConnectionConfig(db_type=DbType.sqlite, database=str(path))


def read_names(path):
    conn = sqlite3.connect(path)
    names = [row[0] for row in conn.execute("SELECT name FROM customers ORDER BY id")]
    conn.close()
    return names


def make_sqlite_backup(tmp_path):
    db = tmp_path / "shop.db"
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.executemany("INSERT INTO customers (name) VALUES (?)", [("Amina",), ("Brian",)])
    conn.commit()
    conn.close()
    return run_backup(sqlite_cfg(db), tmp_path / "backups")


def test_sqlite_restore_into_a_new_file(tmp_path):
    backup = make_sqlite_backup(tmp_path)
    target = tmp_path / "restored" / "new.db"
    lines = run_restore(sqlite_cfg(target), backup, [], dry_run=False)
    assert lines == ["TABLE customers (2 rows)"]
    assert read_names(target) == ["Amina", "Brian"]


def test_sqlite_dry_run_creates_nothing(tmp_path):
    backup = make_sqlite_backup(tmp_path)
    target = tmp_path / "new.db"
    assert run_restore(sqlite_cfg(target), backup, [], dry_run=True) == ["TABLE customers (2 rows)"]
    assert not target.exists()


def test_sqlite_restore_never_overwrites_data(tmp_path):
    backup = make_sqlite_backup(tmp_path)
    target = tmp_path / "live.db"
    conn = sqlite3.connect(target)
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO customers (name) VALUES ('Keep me')")
    conn.commit()
    conn.close()
    with pytest.raises(RestoreError, match="already contains data"):
        run_restore(sqlite_cfg(target), backup, [], dry_run=False)
    assert read_names(target) == ["Keep me"]


def test_sqlite_restore_rejects_a_file_that_is_not_a_backup(tmp_path):
    bad = tmp_path / "bad.sqlite.gz"
    bad.write_bytes(b"this is not gzip data")
    target = tmp_path / "new.db"
    with pytest.raises(RestoreError, match="Cannot decompress"):
        run_restore(sqlite_cfg(target), bad, [], dry_run=False)
    assert not target.exists()


def make_shop_backup(tmp_path):
    db = tmp_path / "shop.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, total REAL);
        CREATE INDEX orders_by_customer ON orders (customer_id);
        CREATE TRIGGER no_negative BEFORE INSERT ON orders WHEN NEW.total < 0
        BEGIN SELECT RAISE(ABORT, 'negative total'); END;
        INSERT INTO customers (name) VALUES ('Amina'), ('Brian');
        INSERT INTO orders (customer_id, total) VALUES (1, 1200), (2, 450), (1, 980);
    """)
    conn.close()
    return run_backup(sqlite_cfg(db), tmp_path / "backups")


def schema_names(path):
    conn = sqlite3.connect(path)
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    conn.close()
    return names


def test_sqlite_restores_only_the_chosen_table(tmp_path):
    backup = make_shop_backup(tmp_path)
    target = tmp_path / "new.db"
    lines = run_restore(sqlite_cfg(target), backup, ["Orders"], dry_run=False)
    assert lines == ["TABLE orders (3 rows)"]
    assert schema_names(target) == {"orders", "orders_by_customer", "no_negative"}
    conn = sqlite3.connect(target)
    assert conn.execute("SELECT sum(total) FROM orders").fetchone()[0] == 2630
    conn.close()


def test_sqlite_selected_table_can_join_an_existing_database(tmp_path):
    backup = make_shop_backup(tmp_path)
    target = tmp_path / "live.db"
    run_restore(sqlite_cfg(target), backup, ["customers"], dry_run=False)
    run_restore(sqlite_cfg(target), backup, ["orders"], dry_run=False)
    assert {"customers", "orders"} <= schema_names(target)


def test_sqlite_existing_table_stops_the_whole_restore(tmp_path):
    backup = make_shop_backup(tmp_path)
    target = tmp_path / "live.db"
    run_restore(sqlite_cfg(target), backup, ["orders"], dry_run=False)
    with pytest.raises(RestoreError, match="'orders' already exists"):
        run_restore(sqlite_cfg(target), backup, ["customers", "orders"], dry_run=False)
    assert "customers" not in schema_names(target)


def test_sqlite_unknown_table_lists_the_available_ones(tmp_path):
    backup = make_shop_backup(tmp_path)
    target = tmp_path / "new.db"
    with pytest.raises(RestoreError, match="Available: customers, orders"):
        run_restore(sqlite_cfg(target), backup, ["nothing"], dry_run=False)
    assert not target.exists()


def test_restore_command_can_create_a_new_sqlite_file(tmp_path):
    backup = make_sqlite_backup(tmp_path)
    target = tmp_path / "new.db"
    result = CliRunner().invoke(
        app, ["restore", "--db-type", "sqlite", "--database", str(target), "--file", str(backup)])
    assert result.exit_code == 0
    assert read_names(target) == ["Amina", "Brian"]
