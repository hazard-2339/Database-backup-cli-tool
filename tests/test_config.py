import pytest
from pydantic import ValidationError

from dbbackup.config import ConnectionConfig, DbType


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