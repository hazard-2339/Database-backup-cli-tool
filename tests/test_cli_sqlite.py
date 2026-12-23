import sqlite3

from typer.testing import CliRunner

from dbbackup.cli import app

runner = CliRunner()


def make_shop(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO customers (name) VALUES ('Amina')")
    conn.commit()
    conn.close()


def run(*args):
    return runner.invoke(app, [str(a) for a in args])


def test_sqlite_messages_have_no_host_or_port(tmp_path):
    db = tmp_path / "shop.db"
    make_shop(db)
    checked = run("test-connection", "--db-type", "sqlite", "--database", db)
    backed_up = run("backup", "--db-type", "sqlite", "--database", db, "--output-dir", tmp_path / "out")
    assert checked.exit_code == 0 and backed_up.exit_code == 0
    assert "localhost" not in checked.output
    assert "localhost" not in backed_up.output


def test_full_sqlite_journey(tmp_path):
    db = tmp_path / "shop.db"
    out = tmp_path / "out"
    make_shop(db)
    assert run("backup", "--db-type", "sqlite", "--database", db, "--output-dir", out).exit_code == 0

    listed = run("list", "--folder", out)
    assert "1 backup," in listed.output
    assert run("verify", "--folder", out).exit_code == 0

    backup_file = next(out.glob("*.sqlite.gz"))
    restored = tmp_path / "restored.db"
    result = run("restore", "--db-type", "sqlite", "--database", restored, "--file", backup_file)
    assert "1 item restored" in result.output

    conn = sqlite3.connect(restored)
    assert conn.execute("SELECT name FROM customers").fetchall() == [("Amina",)]
    conn.close()
