import os
from enum import Enum

from pydantic import BaseModel, Field, model_validator


class DbType(str, Enum):
    postgres = "postgres"
    mysql = "mysql"
    mongodb = "mongodb"

class BackupType(str, Enum):
    full = "full"
    incremental = "incremental"
    differential = "differential"    


DEFAULT_PORTS = {
    DbType.postgres: 5432,
    DbType.mysql: 3306,
    DbType.mongodb: 27017,
}


class ConnectionConfig(BaseModel):
    db_type: DbType
    host: str = "localhost"
    port: int = Field(default=0, ge=0, le=65535)
    user: str = ""
    password: str = Field(default="", repr=False)
    database: str

    @model_validator(mode="after")
    def apply_default_port(self):
        if self.port == 0:
            self.port = DEFAULT_PORTS[self.db_type]
        return self


def password_from_env() -> str:
    return os.environ.get("DB_PASSWORD", "")