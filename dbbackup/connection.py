import os
import sqlite3
import subprocess
from pathlib import Path
from dbbackup.config import ConnectionConfig, DbType

TIMEOUT_SECONDS = 15


class ConnectionTestError(Exception):
    """A connection check failed. The message is safe to show to the user."""


def _run(cmd, env=None):
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, env=env
        )
    except FileNotFoundError:
        raise ConnectionTestError(
            f"'{cmd[0]}' was not found. Install the PostgreSQL client tools "
            "and add their 'bin' folder to your PATH."
        ) from None
    except subprocess.TimeoutExpired:
        raise ConnectionTestError(
            f"'{cmd[0]}' timed out after {TIMEOUT_SECONDS} seconds."
        ) from None


def check_postgres(cfg: ConnectionConfig) -> None:
    ready = _run(["pg_isready", "-h", cfg.host, "-p", str(cfg.port)])
    if ready.returncode != 0:
        raise ConnectionTestError(
            f"The server at {cfg.host}:{cfg.port} is not accepting connections."
        )

    cmd = ["psql", "-h", cfg.host, "-p", str(cfg.port), "-d", cfg.database,
           "-w", "-tAc", "SELECT 1"]
    if cfg.user:
        cmd += ["-U", cfg.user]
    env = {**os.environ, "PGPASSWORD": cfg.password}

    login = _run(cmd, env=env)
    if login.returncode != 0:
        err = login.stderr.strip()
        if "password authentication failed" in err or "no password supplied" in err:
            raise ConnectionTestError(
                "Authentication failed: wrong username or password "
                "(set the password in the DB_PASSWORD environment variable)."
            )
        if "database" in err and "does not exist" in err:
            raise ConnectionTestError(f"Database '{cfg.database}' does not exist.")
        raise ConnectionTestError(f"Login failed: {err}")

def check_sqlite(cfg: ConnectionConfig) -> None:
    path = Path(cfg.database)
    if not path.is_file():
        raise ConnectionTestError(f"SQLite database file not found: {path}")
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=TIMEOUT_SECONDS)
        try:
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        finally:
            conn.close()
    except sqlite3.DatabaseError as error:
        if "not a database" in str(error) or "malformed" in str(error):
            raise ConnectionTestError(f"'{path}' is not a valid SQLite database ({error}).") from None
        raise ConnectionTestError(f"Cannot open '{path}': {error}") from None    


def check_connection(cfg: ConnectionConfig) -> None:
    if cfg.db_type == DbType.postgres:
        check_postgres(cfg) 
        
    elif cfg.db_type == DbType.sqlite:
        check_sqlite(cfg)
    else:
        raise ConnectionTestError(
            f"Connection checks for {cfg.db_type.value} are not implemented yet."
        )