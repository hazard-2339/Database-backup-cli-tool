import pytest
from pydantic import ValidationError

from dbbackup.config import BACKUP_EXTENSIONS, BackupType, ConnectionConfig, DbType



def test_label_is_the_name_without_folders_or_extension():
    sqlite_cfg = ConnectionConfig(db_type=DbType.sqlite, database="data/shop.db")
    assert sqlite_cfg.label == "shop"
    assert ConnectionConfig(db_type=DbType.postgres, database="shop").label == "shop"


def test_backup_file_endings():
    assert BACKUP_EXTENSIONS[DbType.postgres] == ".dump"
    assert BACKUP_EXTENSIONS[DbType.sqlite] == ".sqlite.gz"

def test_default_ports():
    assert ConnectionConfig(db_type=DbType.postgres, database="d").port == 5432
    assert ConnectionConfig(db_type=DbType.mysql, database="d").port == 3306
    assert ConnectionConfig(db_type=DbType.mongodb, database="d").port == 27017


def test_explicit_port_is_kept():
    assert ConnectionConfig(db_type=DbType.postgres, database="d", port=6543).port == 6543


def test_invalid_port_is_rejected():
    with pytest.raises(ValidationError):
        ConnectionConfig(db_type=DbType.postgres, database="d", port=70000)


def test_password_is_hidden_from_repr():
    cfg = ConnectionConfig(db_type=DbType.postgres, database="d", password="topsecret")
    assert "topsecret" not in repr(cfg)


def test_backup_type_values():
    assert BackupType("full") is BackupType.full
    assert [t.value for t in BackupType] == ["full", "incremental", "differential"]    




def test_sqlite_has_no_port_and_is_file_based():
    cfg = ConnectionConfig(db_type=DbType.sqlite, database="data/app.db")
    assert cfg.port == 0
    assert cfg.is_file_based

    
    assert not ConnectionConfig(db_type=DbType.postgres, database="d").is_file_based    